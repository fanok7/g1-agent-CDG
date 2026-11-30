"""robot/thor_mic.py : micro de la caméra Ugreen (branchée sur le Thor), lu depuis l'Orin.

Le son est capté sur le Thor par arecord et arrive par la liaison `ssh thor` déjà
configurée (rien à installer sur le Thor). ThorMicStream imite un
sounddevice.InputStream (start / stop / abort / close + callback 20 ms en float32)
pour se brancher dans send_audio_loop (agent/events.py) à la place de l'Anker.

  MIC_SOURCE=ugreen   active ce micro (sinon : l'Anker, comme avant)

Si le Thor ou la caméra ne répondent pas, en_panne() reste vrai 60 s et send_audio_loop
ouvre l'Anker. Il le garde ensuite jusqu'à la prochaine réouverture du micro
(reconnexion OpenAI, Anker débranché ou relance de main.py).

Écho : la caméra entend le haut-parleur (Anker). Le son arrive avec un léger retard,
donc pendant que le robot parle ET 0,3 s après, on livre du silence (et pas rien :
send_audio_loop croirait le micro débranché au bout de 3 s sans callback).
"""
import os
import subprocess
import threading
import time

import numpy as np

import ipc

SR = 48000
BLOC = 960                       # 20 ms, comme le flux de l'Anker
TRAINE_ECHO_S = 0.3
CMD = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3', '-o', 'ServerAliveInterval=2',
       '-o', 'ClearAllForwardings=yes',   # ne pas prendre le tunnel 8081 de ~/.ssh/config
       'thor', 'exec arecord -q -D plughw:CARD=U2K,DEV=0 -f S16_LE -r 48000 -c 1 -t raw '
               '--buffer-time=40000 --period-time=10000']

_derniere_panne = 0.0
RETARD_MAX = int(SR * 2 * 0.3)   # octets : au-delà de 0,3 s de son en attente, on jette


def _octets_en_attente(f) -> int:
    try:
        import fcntl, termios, array
        a = array.array('i', [0])
        fcntl.ioctl(f.fileno(), termios.FIONREAD, a, True)
        return a[0]
    except Exception:
        return 0


def _jeter(f, n: int) -> None:
    while n > 0:
        morceau = f.read(min(n, 65536))
        if not morceau:
            return
        n -= len(morceau)


def actif() -> bool:
    return os.environ.get('MIC_SOURCE', 'anker').strip().lower() == 'ugreen'


def en_panne() -> bool:
    return time.time() - _derniere_panne < 60


class ThorMicStream:
    def __init__(self, callback, **_kw):
        self._cb = callback
        self._proc = None
        self._thread = None
        self._dernier = 0.0          # dernier bloc reçu (ou démarrage)

    def start(self):
        if self._proc is not None:
            return
        self._dernier = time.time()
        self._proc = subprocess.Popen(CMD, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      stdin=subprocess.DEVNULL, bufsize=0)
        self._thread = threading.Thread(target=self._lire, args=(self._proc,), daemon=True,
                                        name='micro-ugreen')
        self._thread.start()

    def _lire(self, proc):
        global _derniere_panne
        n = BLOC * 2
        recu = False
        fin_parole = 0.0
        etait_sourdine = False
        while True:
            buf = b''
            while len(buf) < n:
                morceau = proc.stdout.read(n - len(buf))
                if not morceau:
                    break
                buf += morceau
            if len(buf) < n:
                break
            recu = True
            if proc is self._proc:
                self._dernier = time.time()
            x = (np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768).reshape(-1, 1)
            parle = os.path.exists(ipc.RESPONDING_FLAG)
            if parle:
                fin_parole = time.time()
            sourdine = time.time() - fin_parole < TRAINE_ECHO_S
            # Retard accumulé dans le tuyau ssh : la sourdine s'applique à l'ARRIVÉE du son,
            # pas à sa capture. Un son capté pendant que le robot parlait pouvait donc
            # arriver après la sourdine et repartir comme si le visiteur l'avait dit
            # (2026-11-30 : « Parfait, je transmettrai ça à Samy… » transcrit côté visiteur).
            # → retard > 0,3 s jeté en permanence, et TOUT le retard jeté en fin de sourdine.
            en_attente = _octets_en_attente(proc.stdout)
            if en_attente > (0 if (etait_sourdine and not sourdine) else RETARD_MAX):
                _jeter(proc.stdout, en_attente - en_attente % 2)
            etait_sourdine = sourdine
            if sourdine:
                x = np.zeros_like(x)
            try:
                self._cb(x, BLOC, None, None)
            except Exception as e:
                print(f'[MICRO] Ugreen : erreur du callback ({e})')
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        if proc is self._proc:
            # Arrêt non demandé (Thor éteint, caméra débranchée…) : panne.
            if not recu or proc.returncode not in (0, -15):
                _derniere_panne = time.time()
                print(f'[MICRO] Ugreen (Thor) muet (code {proc.returncode}) : '
                      'retour sur l\'Anker.')

    def stop(self):
        global _derniere_panne
        p, self._proc = self._proc, None
        if p is not None and time.time() - self._dernier > 2:
            # Fermé par la surveillance de send_audio_loop (3 s sans son) : Thor muet.
            _derniere_panne = time.time()
            print("[MICRO] Ugreen (Thor) sans son depuis 2 s : retour sur l'Anker.")
        if p is not None:
            try:
                p.terminate()
                p.wait(timeout=1)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    abort = stop

    def close(self):
        self.stop()
