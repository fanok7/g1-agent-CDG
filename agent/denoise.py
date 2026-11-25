"""agent/denoise.py : filtres anti-bruit du micro, en continu (48 kHz).

Choix par MIC_DENOISE (.env) :
  ventilo  AntiVentilo : retire le souffle de ventilation (bruit stationnaire).
           Défaut avec MIC_SOURCE=ugreen (caméra sur la tête, près du ventilateur).
  dfn      DeepFilterNet 3 (ci-dessous). Avec DENOISE_ATTEN_DB=0 (sans limite),
           même résultat qu'une séparation Moises sur 30 s de caméra Ugreen
           (2026-11-25) : écart voix / souffle 44 dB (Moises 40, anti-ventilation 13).
           Bridé à 24 dB, il laissait du souffle et l'oreille préférait le brut.
  0        aucun filtre. Défaut avec l'Anker (il n'entend pas le ventilateur).

AntiVentilo : soustraction spectrale. L'empreinte du bruit est réapprise en continu
sur les 30 % de moments les plus calmes des 5 dernières secondes (le ventilateur
change de régime avec la chauffe), puis retirée fréquence par fréquence. Essai du
2026-11-25 sur la Ugreen : souffle -32 → -43 dBFS, voix intacte (-24 → -25 dBFS).
Moins d'1 ms de calcul par bloc de 20 ms, 21 ms de retard.

DeepFilterNet 3 : réseau DeepFilterNet 3 (Schröter et al., licence MIT ou Apache-2.0) exporté en un
seul fichier ONNX, trame par trame (export « torchDF »). Il enlève les bruits
parasites (ventilation, brouhaha, clics) et garde la voix.

  - entrée : audio 48 kHz, trames de 480 échantillons (10 ms) ;
  - l'état du réseau est passé d'une trame à l'autre (45304 valeurs) ;
  - DENOISE_ATTEN_DB plafonne l'atténuation : on n'efface pas tout le bruit,
    une voix lointaine abîmée se transcrit plus mal qu'une voix un peu bruitée.

Fonctionne sur CPU (onnxruntime), sans torch. Si le modèle ou onnxruntime manque,
get_denoiser() renvoie None et le micro marche comme avant, sans filtre.
"""
import os
import threading

import numpy as np

FRAME = 480                     # 10 ms à 48 kHz
SR = 48000
MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'models',
                          'deepfilternet3_streaming.onnx')


class Denoiser:
    def __init__(self, model_path=MODEL_PATH, atten_lim_db=24.0, threads=2):
        # 2 threads : ~3,9 ms par trame de 10 ms sur l'Orin NX (5,3 ms avec 1)
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        self._sess = ort.InferenceSession(model_path, sess_options=so,
                                          providers=['CPUExecutionProvider'])
        n_states = self._sess.get_inputs()[1].shape[0]
        self._states0 = np.zeros(n_states, dtype=np.float32)
        self._atten = np.array(float(atten_lim_db), dtype=np.float32)
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._states = self._states0.copy()
            self._in = np.zeros(0, dtype=np.float32)
            self._out = np.zeros(0, dtype=np.float32)
            self.lsnr = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        """x : float32 mono 48 kHz, longueur quelconque. Renvoie la même longueur
        (quelques ms de retard au tout début, comblées par du silence)."""
        x = np.asarray(x, dtype=np.float32).reshape(-1)
        with self._lock:
            self._in = np.concatenate([self._in, x])
            sorties = [self._out]
            while len(self._in) >= FRAME:
                trame, self._in = self._in[:FRAME], self._in[FRAME:]
                y, self._states, lsnr = self._sess.run(
                    None, {'input_frame': trame, 'states': self._states,
                           'atten_lim_db': self._atten})
                self.lsnr = float(lsnr[0])
                sorties.append(y)
            out = np.concatenate(sorties)
            if len(out) < len(x):
                out = np.concatenate([np.zeros(len(x) - len(out), dtype=np.float32), out])
            res, self._out = out[:len(x)], out[len(x):]
            return res


class AntiVentilo:
    """Soustraction spectrale en continu (voir l'en-tête). process() comme Denoiser."""
    N, H = 1024, 256                  # fenêtre 21 ms, recouvrement 75 %
    HISTO = 940                       # ~5 s de trames pour apprendre le bruit
    MAJ = 50                          # empreinte recalculée toutes les ~0,27 s

    def __init__(self, alpha=2.5, reduction_db=25.0):
        self.alpha = alpha
        self.plancher = 10 ** (-reduction_db / 20)
        self._win = np.sqrt(np.hanning(self.N + 1)[:-1]).astype(np.float32)
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._in = np.zeros(self.N, dtype=np.float32)   # dernière fenêtre
            self._attente = np.zeros(0, dtype=np.float32)    # entrée pas encore traitée
            self._ola = np.zeros(self.N, dtype=np.float32)   # recouvrement-addition
            self._out = np.zeros(0, dtype=np.float32)
            self._histo = np.zeros((self.HISTO, self.N // 2 + 1), dtype=np.float32)
            self._energie = np.full(self.HISTO, np.inf, dtype=np.float32)
            self._pos = 0
            self._compte = 0
            self._bruit = None
            self._g = np.ones(self.N // 2 + 1, dtype=np.float32)

    def _apprendre(self):
        e = self._energie
        valides = np.isfinite(e)
        if valides.sum() < 100:                       # moins de 0,5 s de son : pas encore
            return
        seuil = np.percentile(e[valides], 30)
        self._bruit = self._histo[valides & (e <= seuil)].mean(axis=0)

    def _trame(self, nouveaux):
        self._in = np.concatenate([self._in[self.H:], nouveaux])
        X = np.fft.rfft(self._in * self._win)
        P = (X.real ** 2 + X.imag ** 2).astype(np.float32)
        e = float(P.sum())
        if e > 1e-10:                 # silence numérique (robot qui parle, Anker) : ignoré
            self._histo[self._pos] = P
            self._energie[self._pos] = e
            self._pos = (self._pos + 1) % self.HISTO
            self._compte += 1
            if self._compte % self.MAJ == 0:
                self._apprendre()
        if self._bruit is not None:
            g = np.sqrt(np.maximum(1 - self.alpha * self._bruit / np.maximum(P, 1e-12), 0))
            g = np.maximum(g, self.plancher)
            # montée immédiate (attaque de la voix), descente lissée (pas de « bulles »)
            self._g = np.where(g > self._g, g, 0.7 * self._g + 0.3 * g).astype(np.float32)
        y = np.fft.irfft(X * self._g, self.N).astype(np.float32) * self._win * 0.5
        self._ola += y
        sortie = self._ola[:self.H].copy()
        self._ola = np.concatenate([self._ola[self.H:], np.zeros(self.H, dtype=np.float32)])
        return sortie

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32).reshape(-1)
        with self._lock:
            self._attente = np.concatenate([self._attente, x])
            sorties = [self._out]
            while len(self._attente) >= self.H:
                bloc, self._attente = self._attente[:self.H], self._attente[self.H:]
                sorties.append(self._trame(bloc))
            out = np.concatenate(sorties)
            if len(out) < len(x):
                out = np.concatenate([np.zeros(len(x) - len(out), dtype=np.float32), out])
            res, self._out = out[:len(x)], out[len(x):]
            return res


_instance = None
_tried = False


def mode() -> str:
    m = os.environ.get('MIC_DENOISE', '').strip().lower()
    if not m:
        m = 'ventilo' if os.environ.get('MIC_SOURCE', '').strip().lower() == 'ugreen' else '0'
    if m in ('1', 'dfn', 'deepfilternet'):
        return 'dfn'
    if m in ('ventilo', 'ventilation'):
        return 'ventilo'
    return '0'


def get_denoiser():
    """Instance partagée, ou None si aucun filtre (voir l'en-tête) ou indisponible."""
    global _instance, _tried
    if _tried:
        return _instance
    _tried = True
    m = mode()
    if m == '0':
        return None
    try:
        if m == 'ventilo':
            _instance = AntiVentilo()
            print('[MICRO] Filtre anti-ventilation actif.')
            return _instance
        att = float(os.environ.get('DENOISE_ATTEN_DB', '0'))   # 0 = sans limite
        _instance = Denoiser(atten_lim_db=att)
        print('[MICRO] Filtre anti-bruit DeepFilterNet 3 actif '
              f"({'sans limite' if att == 0 else f'atténuation max {att:g} dB'}).")
    except Exception as e:
        print(f'[MICRO] Filtre anti-bruit indisponible ({e}) : micro sans filtre.')
        _instance = None
    return _instance


if __name__ == '__main__':
    # Test hors ligne : python3 agent/denoise.py entree.wav sortie.wav [atten_db]
    import sys
    import time
    import wave
    src, dst = sys.argv[1], sys.argv[2]
    att = float(sys.argv[3]) if len(sys.argv) > 3 else 24.0
    model = sys.argv[4] if len(sys.argv) > 4 else MODEL_PATH
    with wave.open(src) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    x = pcm.reshape(-1, ch)[:, 0].astype(np.float32) / 32768
    if sr != SR:
        sys.exit(f'{src} : {sr} Hz, il faut du 48 kHz')
    d = Denoiser(model, att)
    t0 = time.time()
    y = np.concatenate([d.process(x[i:i + 960]) for i in range(0, len(x), 960)])
    dt = time.time() - t0
    print(f'{len(x) / SR:.1f} s traitées en {dt:.2f} s '
          f'({dt / (len(x) / SR) * 1000 / 100:.2f} ms par trame de 10 ms, '
          f'charge {dt / (len(x) / SR) * 100:.0f} % d\'un coeur)')
    with wave.open(dst, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(np.clip(y * 32768, -32768, 32767).astype(np.int16).tobytes())
