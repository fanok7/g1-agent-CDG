import sys, os, time, threading
sys.path.insert(0, '/home/unitree/unitree_sdk2_python/example/g1/audio')

import numpy as np
import sounddevice as sd
from wav import play_pcm_stream
from config import VOLUME_BOOST, AUDIO_OUTPUT, ECHO_GUARD_S
import robot.hardware as hardware
from robot import visage as _visage


# ── Haut-parleur USB (Anker PowerConf) — config.AUDIO_OUTPUT='usb' ─────────────
# TOUS les sons y passent : voix de l'agent, musique Spotify, voix du responsable
# pendant un appel d'assistance. La sortie USB est exclusive (un seul flux ALSA à
# la fois) : on n'ouvre donc qu'UN flux, et chaque source dépose son son dans sa
# file ('voix', 'musique', 'appel') que le callback mélange en continu.

class _UsbMixer:
    def __init__(self, idx, sr, ch):
        self.sr, self.ch = sr, ch
        self._bufs = {}                 # source → bytearray (int16 mono à self.sr)
        self._lock = threading.Lock()
        self._last_cb = time.time()     # le callback tourne en continu (50/s) tant que l'Anker répond
        self._stream = sd.OutputStream(device=idx, samplerate=sr, channels=ch,
                                       dtype='int16', blocksize=int(sr * 0.02),
                                       callback=self._callback)
        self._stream.start()

    def _callback(self, outdata, frames, t, status):
        self._last_cb = time.time()
        mix = np.zeros(frames, dtype=np.int32)
        with self._lock:
            for source, buf in self._bufs.items():
                n = min(len(buf) // 2, frames)
                if n:
                    morceau = np.frombuffer(bytes(buf[:n * 2]), dtype=np.int16)
                    mix[:n] += morceau
                    del buf[:n * 2]
                    if source == 'voix':
                        _visage.volume(morceau)      # bouche du visage
        out = np.clip(mix, -32768, 32767).astype(np.int16)
        outdata[:] = out[:, None] if self.ch == 1 else np.repeat(out[:, None], self.ch, axis=1)

    def write(self, source, pcm, max_s=None):
        with self._lock:
            buf = self._bufs.setdefault(source, bytearray())
            buf += pcm.tobytes()
            if max_s is not None:       # flux temps réel : borne la latence
                excess = len(buf) - int(max_s * self.sr) * 2
                if excess > 0:
                    del buf[:excess]

    def pending(self, source):
        with self._lock:
            return len(self._bufs.get(source, b'')) / 2 / self.sr

    def clear(self, source):
        with self._lock:
            self._bufs.pop(source, None)

    def alive(self):
        """Faux si l'Anker a disparu (le callback ne tourne plus)."""
        return self._stream.active and time.time() - self._last_cb < 1.0

    def close(self):
        try:
            self._stream.abort()
            self._stream.close()
        except Exception:
            pass


_usb_mixer = False          # False = pas encore cherché ; None = indisponible
_usb_lock = threading.Lock()


def _get_usb_mixer():
    """Ouvre le flux USB au premier usage. None → haut-parleur du robot."""
    global _usb_mixer
    with _usb_lock:
        if _usb_mixer is False:
            _usb_mixer = None
            if AUDIO_OUTPUT == 'usb':
                for i, d in enumerate(sd.query_devices()):
                    if d['max_output_channels'] > 0 and 'USB' in d['name'].upper():
                        try:
                            _usb_mixer = _UsbMixer(i, int(d['default_samplerate']),
                                                   min(2, d['max_output_channels']))
                            print(f'[AUDIO] Sons sur {d["name"]}')
                        except Exception as e:
                            print(f'[AUDIO] Sortie USB impossible ({e}) — haut-parleur du robot.')
                        break
                else:
                    print('[AUDIO] Aucun haut-parleur USB trouvé — haut-parleur du robot.')
        return _usb_mixer


def usb_available() -> bool:
    mixer = _get_usb_mixer()
    return mixer is not None and mixer.alive()


def reset_audio() -> None:
    """Réinitialise PortAudio pour retrouver un appareil rebranché (Anker) :
    PortAudio ne voit les branchements qu'à son initialisation. Ferme le
    mélangeur (rouvert au prochain son) ; l'appelant doit avoir fermé ses propres
    flux (micro). Appelé par send_audio_loop quand le micro ne répond plus."""
    global _usb_mixer
    with _usb_lock:
        if _usb_mixer not in (False, None):
            _usb_mixer.close()
        _usb_mixer = False
        try:
            sd._terminate()
            sd._initialize()
        except Exception as e:
            print(f'[AUDIO] Réinitialisation audio impossible : {e}')


# Niveau moyen de la voix du robot (RMS des passages parlés) : la musique s'y aligne
# (robot/spotify_player.py) — demande du 2026-11-30 « la musique doit être au niveau
# de la voix ». Valeur de départ typique de la voix OpenAI, affinée dès qu'il parle.
_voix_rms = 3000.0


def voice_level() -> float:
    return _voix_rms


def usb_write(source: str, mono, src_rate: int, gain: float = 1.0, max_s=None) -> None:
    """Ajoute du son mono (int16 ou float, à src_rate Hz) à la file `source`."""
    global _voix_rms
    mixer = _get_usb_mixer()
    x = np.asarray(mono, dtype=np.float32)
    if mixer is None or len(x) == 0:
        return
    if source == 'voix':
        r = float(np.sqrt(np.mean(x * x)))
        if r > 300:                          # passage parlé (pas un silence entre deux mots)
            _voix_rms = 0.9 * _voix_rms + 0.1 * r
    n_out = max(1, int(round(len(x) * mixer.sr / src_rate)))
    y = np.interp(np.linspace(0.0, 1.0, n_out, endpoint=False),
                  np.linspace(0.0, 1.0, len(x), endpoint=False), x) * gain
    mixer.write(source, np.clip(y, -32768, 32767).astype(np.int16), max_s)


def usb_clear(source: str) -> None:
    mixer = _get_usb_mixer()
    if mixer is not None:
        mixer.clear(source)


def _play_usb(pcm_24k: bytes) -> None:
    """Voix de l'agent (PCM 24 kHz mono d'OpenAI), lecture bloquante. Pas de
    VOLUME_BOOST (calé pour le HP du robot, il saturerait ici) : le volume se
    règle sur l'Anker."""
    mixer = _get_usb_mixer()
    if mixer is None:
        return
    usb_write('voix', np.frombuffer(pcm_24k, dtype=np.int16), 24000)
    # Borne de sécurité : si l'Anker disparaît en pleine phrase, la file ne se vide
    # plus — sans limite, l'agent restait bloqué ici pour toujours.
    fin = time.time() + len(pcm_24k) / 2 / 24000 + 2.0
    while mixer.pending('voix') > 0 and time.time() < fin and mixer.alive():
        time.sleep(0.02)                 # stop_audio() vide la file → sortie immédiate
    time.sleep(ECHO_GUARD_S)   # l'écho arrive encore ~1 s après (mesuré) : micro coupé


def stream_voice(pcm_24k: bytes) -> None:
    """Lecture en flux : ajoute un morceau de la voix (delta OpenAI) dès qu'il
    arrive, au lieu d'attendre la réponse entière (gain 1-3 s par réponse)."""
    usb_write('voix', np.frombuffer(pcm_24k, dtype=np.int16), 24000)


def wait_voice_done(total_s: float) -> None:
    """Attend la fin de la voix mise en flux, puis la garde anti-écho."""
    mixer = _get_usb_mixer()
    fin = time.time() + total_s + 2.0
    while mixer is not None and mixer.pending('voix') > 0 and time.time() < fin and mixer.alive():
        time.sleep(0.02)
    time.sleep(ECHO_GUARD_S)


def stop_audio() -> None:
    """Coupe la voix en cours, quelle que soit la sortie."""
    usb_clear('voix')
    try:
        hardware.get_audio_client().PlayStop('chat')
    except Exception:
        pass


def find_microphone():
    devices = sd.query_devices()
    for i, d in enumerate(devices):
        if d['max_input_channels'] > 0 and 'MIC' in d['name'].upper():
            sr = int(d['default_samplerate'])
            if os.environ.get('G1_VERBOSE_LOGS', '0') == '1':
                print(f'[MICRO] {d["name"]} index={i} sr={sr}')
            return i, sr
    for i, d in enumerate(devices):
        if d['max_input_channels'] > 0 and 'USB' in d['name'].upper():
            sr = int(d['default_samplerate'])
            if os.environ.get('G1_VERBOSE_LOGS', '0') == '1':
                print(f'[MICRO] fallback {d["name"]} index={i} sr={sr}')
            return i, sr
    sr = int(sd.query_devices(0)['default_samplerate'])
    if os.environ.get('G1_VERBOSE_LOGS', '0') == '1':
        print(f'[MICRO] fallback index=0 sr={sr}')
    return 0, sr


def _resample(pcm_24k: bytes) -> list:
    """PCM 24kHz 16-bit mono → PCM 16kHz 16-bit mono + volume boost.
    Retourne list[int] (octets bruts) attendu par play_pcm_stream.
    Traitement in-process : pas de subprocess ffmpeg, pas de fichiers temp."""
    samples = np.frombuffer(pcm_24k, dtype=np.int16).astype(np.float32)
    if len(samples) == 0:
        return []
    n_out = int(round(len(samples) * 16000 / 24000))
    resampled = np.interp(
        np.linspace(0.0, 1.0, n_out),
        np.linspace(0.0, 1.0, len(samples)),
        samples,
    )
    resampled = np.clip(resampled * VOLUME_BOOST, -32768, 32767).astype(np.int16)
    return list(resampled.tobytes())


def play_audio(pcm_bytes: bytes):
    if not pcm_bytes:
        return
    if usb_available():
        _play_usb(pcm_bytes)
        return

    audio_client = hardware.get_audio_client()

    pcm_list = _resample(pcm_bytes)
    if not pcm_list:
        return

    # Durée réelle de l'audio converti (16kHz mono 16-bit = 2 bytes/sample)
    dur = len(pcm_list) / (16000 * 2)

    t0 = time.time()
    # Pacing temps-réel : chunk_size/sleep_time doivent correspondre au débit
    # réel (16kHz, 16-bit = 32000 octets/s), sinon les chunks arrivent plus
    # vite que le temps de lecture et débordent le buffer audio du robot côté
    # SDK — ça coupait les réponses longues en plein milieu de la phrase.
    # Le micro reste libéré au bon moment via le time.sleep(remaining) plus bas.
    _chunk_size = 32000  # 1s d'audio par chunk
    play_pcm_stream(audio_client, pcm_list, 'chat',
                     chunk_size=_chunk_size, sleep_time=_chunk_size / (16000 * 2))

    # Attendre uniquement le temps restant pour que l'audio finisse de jouer,
    # en tenant compte du temps déjà passé dans play_pcm_stream.
    elapsed = time.time() - t0
    remaining = max(0.0, dur - elapsed + 0.5)
    time.sleep(remaining)

    audio_client.PlayStop('chat')
    time.sleep(0.1)
