"""
robot/jingle_player.py — Lecteur local des musiques de l'agence (dossier musique/jingles).

Les MP3 sont décodés par ffmpeg (PCM mono 44100 Hz S16 sur stdout) et envoyés
sur l'Anker par le même mélangeur que Spotify (source 'musique', robot/audio.py),
au même niveau : le volume réglé par spotify_volume (robot/spotify_player.py)
s'applique aussi ici.

Différence avec Spotify : quand le robot parle (ou pendant un appel
d'assistance), la lecture est mise en PAUSE (on arrête de lire ffmpeg) au lieu
de continuer en sourdine ; elle reprend là où elle s'était arrêtée.

Une seule lecture à la fois : play() remplace la liste en cours.
"""

import os
import random
import subprocess
import threading
import time

import numpy as np

import ipc
from robot.audio import usb_available, usb_write, usb_clear, voice_level

DOSSIER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       'musique', 'jingles')
_EXT = ('.mp3', '.wav', '.ogg', '.flac', '.m4a')

_RATE     = 44100
_READ_SEC = 0.10
_SOURCE   = 'musique'

_lock      = threading.Lock()
_thread    = None
_cmd       = None          # commande en attente pour le thread : 'stop', 'next', 'prev'
_paused    = False         # pause demandée (spotify_controle pause)
_playlist  = []
_index     = 0
_music_rms = 6000.0


def fichiers() -> list:
    try:
        return sorted(os.path.join(DOSSIER, f) for f in os.listdir(DOSSIER)
                      if f.lower().endswith(_EXT))
    except FileNotFoundError:
        return []


def titre(path: str) -> str:
    """« 05 - Mission Intérim (Disco 1978).mp3 » → « Mission Intérim (Disco 1978) »."""
    nom = os.path.splitext(os.path.basename(path))[0]
    tete, sep, reste = nom.partition(' - ')
    return reste if sep and tete.strip().isdigit() else nom


def is_active() -> bool:
    return _thread is not None and _thread.is_alive()


def en_cours() -> str:
    if not is_active() or not _playlist:
        return ''
    t = titre(_playlist[_index])
    return f'{t} (musique de l\'agence i-intérim), {"en pause" if _paused else "en cours"}.'


def play(melanger: bool = True) -> str:
    """Lance tout le dossier (ordre mélangé par défaut), une fois. '' si rien à jouer."""
    global _thread, _playlist, _index, _cmd, _paused
    liste = fichiers()
    if not liste:
        return ''
    if not usb_available():
        return ''
    stop()
    if melanger:
        random.shuffle(liste)
    with _lock:
        _playlist, _index, _cmd, _paused = liste, 0, None, False
    _thread = threading.Thread(target=_run, daemon=True)
    _thread.start()
    return titre(liste[0])


def stop() -> None:
    global _cmd, _thread
    t = _thread
    if t is not None and t.is_alive():
        with _lock:
            _cmd = 'stop'
        t.join(timeout=2)
    _thread = None
    try:
        usb_clear(_SOURCE)
    except Exception:
        pass


def control(action: str) -> str:
    global _cmd, _paused
    if not is_active():
        return 'Aucune musique de l\'agence en cours.'
    with _lock:
        if action == 'pause':
            _paused = True
        elif action == 'reprendre':
            _paused = False
        elif action == 'suivant':
            _cmd, _paused = 'next', False
        elif action == 'precedent':
            _cmd, _paused = 'prev', False
        else:
            return f'Action inconnue : {action}'
    if action == 'pause':
        try:
            usb_clear(_SOURCE)
        except Exception:
            pass
        return 'Lecture en pause.'
    if action == 'reprendre':
        return 'Lecture reprise.'
    time.sleep(0.3)
    with _lock:
        i = _index
    if is_active() and 0 <= i < len(_playlist):
        return f'Je passe à {titre(_playlist[i])}.'
    return 'Fin de la liste.'


def _gain() -> float:
    try:
        from robot import spotify_player as sp
        return sp._gain / (0.5 * sp._MAX_GAIN)     # 1.0 au volume par défaut (50 %)
    except Exception:
        return 1.0


def _robot_occupe() -> bool:
    return os.path.exists(ipc.RESPONDING_FLAG) or os.path.exists(ipc.AI_PAUSED_FLAG)


def _jouer_fichier(path: str) -> str:
    """Joue un fichier. Retourne 'fin', 'stop', 'next' ou 'prev'."""
    global _cmd, _music_rms
    proc = subprocess.Popen(
        ['ffmpeg', '-nostdin', '-loglevel', 'error', '-i', path,
         '-f', 's16le', '-ac', '1', '-ar', str(_RATE), '-'],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    read_bytes = int(_RATE * _READ_SEC) * 2
    etait_occupe = False
    try:
        while True:
            with _lock:
                cmd, _cmd = _cmd, None
                pause = _paused
            if cmd:
                return cmd
            occupe = _robot_occupe()
            if occupe and not etait_occupe:
                try:
                    usb_clear(_SOURCE)            # priorité à la voix
                except Exception:
                    pass
            etait_occupe = occupe
            if pause or occupe:
                time.sleep(0.1)                   # vraie pause : on ne lit plus ffmpeg
                continue
            t0 = time.time()
            data = proc.stdout.read(read_bytes)
            if not data:
                return 'fin'
            n = len(data) - (len(data) % 2)
            mono = np.frombuffer(data[:n], dtype=np.int16).astype(np.float32)
            if len(mono):
                r = float(np.sqrt(np.mean(mono * mono)))
                if r > 50:
                    _music_rms = 0.97 * _music_rms + 0.03 * r
                g = max(0.02, min((voice_level() / _music_rms) * _gain(), 6.0))
                usb_write(_SOURCE, mono, _RATE, gain=g, max_s=0.5)
            dt = time.time() - t0
            chunk = n / (2.0 * _RATE)
            if dt < chunk:
                time.sleep(chunk - dt)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def _run() -> None:
    global _index
    while True:
        with _lock:
            if not (0 <= _index < len(_playlist)):
                break
            path = _playlist[_index]
        print(f'[JINGLE] Lecture : {titre(path)}', flush=True)
        try:
            fin = _jouer_fichier(path)
        except Exception as e:
            print(f'[JINGLE] Erreur sur {os.path.basename(path)} : {e}', flush=True)
            fin = 'fin'
        if fin == 'stop':
            break
        with _lock:
            _index = max(0, _index - 1) if fin == 'prev' else _index + 1
        try:
            usb_clear(_SOURCE)
        except Exception:
            pass
    print('[JINGLE] Fin de la musique de l\'agence.', flush=True)
