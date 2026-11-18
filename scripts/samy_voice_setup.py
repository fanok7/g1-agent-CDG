"""
scripts/samy_voice_setup.py — Enrôlement de l'empreinte vocale de Samy
(one-shot), pour la vérification du locuteur sur agenda_du_jour/
prochain_rendez_vous/rdv_creneau (voir agent/speaker_verify.py).

Usage normal, depuis le Jetson, Samy présent devant le robot :
    python3.8 scripts/samy_voice_setup.py
  → enregistre 8 secondes via le micro du robot pendant que Samy parle
    (lire quelques phrases à voix normale suffit), calcule l'empreinte,
    la sauvegarde dans ~/.samy_voiceprint.npy.

Validation sans micro (fichier .wav PCM 16-bit déjà enregistré) :
    python3.8 scripts/samy_voice_setup.py --from-wav chemin/vers/fichier.wav

Test de similarité après enrôlement (relit le micro, compare à l'empreinte
déjà sauvegardée, affiche le score — sert à calibrer agent/speaker_verify.py
::_THRESHOLD avec de vrais enregistrements plutôt que la valeur de départ) :
    python3.8 scripts/samy_voice_setup.py --test
    python3.8 scripts/samy_voice_setup.py --test --from-wav autre_fichier.wav
"""

import argparse
import os
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from agent import speaker_verify as sv

RECORD_SECONDS = 8.0


def _record_from_mic(seconds: float) -> tuple:
    """Enregistre `seconds` secondes depuis le micro du robot (même
    périphérique que la conversation, voir robot/audio.py::find_microphone).
    Retourne (float32 mono [-1,1], sample_rate)."""
    import sounddevice as sd
    from robot.audio import find_microphone

    index, sr = find_microphone()
    print(f"[ENROLL] Micro détecté (index={index}, sr={sr}) — parle maintenant "
          f"pendant {seconds:.0f}s (quelques phrases à voix normale suffisent)...")
    audio = sd.rec(int(seconds * sr), samplerate=sr, channels=1, dtype='float32', device=index)
    sd.wait()
    print("[ENROLL] Enregistrement terminé.")
    return audio.flatten(), sr


def _load_wav(path: str) -> tuple:
    """Lecture WAV PCM 16-bit mono/stéréo minimaliste (stdlib `wave`, pas de
    nouvelle dépendance). Stéréo → moyenne des canaux."""
    with wave.open(path, 'rb') as w:
        sr = w.getframerate()
        n_channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Seul le PCM 16-bit est supporté ici (sampwidth={sampwidth}).")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        data = data.reshape(-1, n_channels).mean(axis=1)
    return data, sr


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--from-wav', metavar='PATH',
                         help="Utilise ce fichier .wav (PCM 16-bit) au lieu d'enregistrer via le micro.")
    parser.add_argument('--test', action='store_true',
                         help="Ne sauvegarde rien : compare juste à l'empreinte déjà enregistrée et affiche le score.")
    parser.add_argument('--seconds', type=float, default=RECORD_SECONDS,
                         help=f"Durée d'enregistrement micro en secondes (défaut {RECORD_SECONDS}).")
    args = parser.parse_args()

    if args.from_wav:
        audio, sr = _load_wav(args.from_wav)
        print(f"[ENROLL] Fichier chargé : {args.from_wav} ({len(audio) / sr:.1f}s, {sr}Hz)")
    else:
        audio, sr = _record_from_mic(args.seconds)

    emb = sv.extract_embedding(audio, sr)
    if emb is None:
        print("[ENROLL] ÉCHEC : pas assez de signal exploitable (parole trop courte, ou silence).")
        sys.exit(1)

    if args.test:
        if not os.path.exists(sv._VOICEPRINT_PATH):
            print(f"[ENROLL] Aucune empreinte enregistrée à {sv._VOICEPRINT_PATH} — "
                  f"lance d'abord sans --test.")
            sys.exit(1)
        ref = np.load(sv._VOICEPRINT_PATH)
        score = float(np.dot(emb, ref))
        verdict = "ACCEPTÉ" if score >= sv._THRESHOLD else "REFUSÉ"
        print(f"[ENROLL] Score de similarité : {score:.3f} (seuil actuel {sv._THRESHOLD}) → {verdict}")
        return

    np.save(sv._VOICEPRINT_PATH, emb)
    print(f"[ENROLL] Empreinte vocale sauvegardée dans {sv._VOICEPRINT_PATH}.")
    print("[ENROLL] Relance avec --test (toi-même, puis quelqu'un d'autre) pour vérifier "
          "que le seuil actuel distingue bien les deux avant de considérer ça fiable en prod.")


if __name__ == '__main__':
    main()
