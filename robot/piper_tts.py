"""robot/piper_tts.py — synthèse vocale locale (Piper, CPU), sans réseau.

Utilisée par robot/annonces.py : les annonces du robot (batterie, posture…)
sortent sur l'Anker parce que le haut-parleur intégré du G1 est muet.

Piper est piloté par son binaire (sous-processus, entrée/sortie par pipe, pas
de fichier temporaire). Le paquet pip `piper-tts` n'a aucun wheel aarch64/cp38 :
installer le binaire officiel (`rhasspy/piper`, tag `2023.11.14-2`, asset
`piper_linux_aarch64.tar.gz`) dans `~/piper/`, et la voix `fr_FR-siwis-medium`
(.onnx + .onnx.json, `rhasspy/piper-voices`) dans `~/piper_voices/` — chemin
attendu par `config.PIPER_VOICE_MODEL`.

Piper sort du PCM 16 bits mono à la fréquence de la voix (souvent 22050 Hz) :
on le ramène à 24000 Hz, le format qu'attend robot.audio.
"""

import json
import os
import shutil
import subprocess

import numpy as np

import config

def _find_piper_bin() -> str:
    # shutil.which('piper') dépend du PATH du shell courant — absent dans un
    # terminal ouvert avant l'ajout à ~/.bashrc, ou dans un service systemd
    # (qui ne source jamais .bashrc). Repli sur le chemin d'installation
    # connu (~/piper/piper) pour que le TTS marche indépendamment du shell qui a lancé main.py.
    found = shutil.which('piper')
    if found:
        return found
    fallback = os.path.expanduser('~/piper/piper')
    if os.path.isfile(fallback):
        return fallback
    return 'piper'


PIPER_BIN = _find_piper_bin()
_TARGET_RATE = 24000  # attendu par robot.audio.play_audio


def _voice_sample_rate(model_path: str) -> int:
    """Piper publie <model>.onnx.json à côté du .onnx avec la config de la
    voix (dont le sample_rate) — évite de coder le taux en dur."""
    try:
        with open(model_path + '.json') as f:
            return int(json.load(f)['audio']['sample_rate'])
    except (OSError, KeyError, ValueError, json.JSONDecodeError):
        return 22050  # repli : sample rate le plus courant des voix Piper


_VOICE_RATE = _voice_sample_rate(config.PIPER_VOICE_MODEL)


def _resample(pcm: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or len(pcm) == 0:
        return pcm
    n_out = int(round(len(pcm) * dst_rate / src_rate))
    return np.interp(
        np.linspace(0.0, 1.0, n_out),
        np.linspace(0.0, 1.0, len(pcm)),
        pcm,
    )


def synthesize(text: str) -> bytes:
    """Texte -> PCM 16-bit mono 24kHz (format attendu par
    robot.audio.play_audio). Retourne b'' si le texte est vide ou si la
    synthèse échoue (voix manquante, binaire introuvable...)."""
    text = (text or '').strip()
    if not text:
        return b''
    if not os.path.isfile(config.PIPER_VOICE_MODEL):
        print(f'[TTS] Voix Piper introuvable : {config.PIPER_VOICE_MODEL}')
        return b''
    proc = subprocess.run(
        [PIPER_BIN, '--model', config.PIPER_VOICE_MODEL, '--output-raw'],
        input=text.encode('utf-8'),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if proc.returncode != 0 or not proc.stdout:
        print(f'[TTS] Erreur Piper : {proc.stderr.decode(errors="replace")}')
        return b''
    pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32)
    pcm = _resample(pcm, _VOICE_RATE, _TARGET_RATE)
    return pcm.astype(np.int16).tobytes()
