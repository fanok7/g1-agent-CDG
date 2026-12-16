"""agent/speaker_verify.py — Vérification du locuteur "est-ce bien Samy ?"
par empreinte vocale (embedding + similarité cosinus), même principe que la
reconnaissance faciale (vision/face_id/face_id.py : InsightFace, seuil 0.4).

Pourquoi ce module existe : agenda_du_jour, prochain_rendez_vous et
rdv_creneau (tools/calendar_tool.py) sont documentés dans config.py comme
"à l'usage de Samy seulement", mais rien ne le vérifiait techniquement —
n'importe quel visiteur pouvait se faire passer pour Samy et obtenir le
planning complet de l'agence (noms/téléphones/emails des candidats). Ce
module ferme CETTE faille précisément — pas plus : chercher_badge/
chercher_formation/chercher_rdv_personne restent inchangés (double usage,
Samy OU le candidat lui-même ; on ne peut pas les protéger avec uniquement
la voix de Samy enrôlée, il faudrait aussi celle de chaque candidat).

Modèle : ECAPA-TDNN (SpeechBrain spkrec-ecapa-voxceleb), export ONNX
communautaire Apache-2.0 par astrolabos (huggingface.co/astrolabos/ecapa-tdnn,
sha256 9acb086d5d9efca07266930ce03772f13cad5fd5a415bcf014ee4d82bed26311) —
choisi plutôt que torchaudio+speechbrain pour éviter les ennuis de
compatibilité ABI entre torchaudio générique et le build PyTorch Jetson déjà
installé (torch 2.0.0+nv23.05). onnxruntime est déjà utilisé sur ce robot
(InsightFace, YOLO) : même dépendance, pas de nouvelle lourdeur.

Contrat du graphe ONNX (vérifié par inspection directe, pas de doc fiable
fournie par le dépôt HuggingFace) :
    entrée  "feats" : (1, frames, 80) float32 — filterbank log-mel 80 bandes
    sortie  "emb"   : (*, 1, 192) float32 — embedding 192 dimensions

Le modèle attend donc des FEATURES pré-calculées (pas la forme d'onde brute).
extract_fbank() ci-dessous réimplémente un filterbank log-mel 80 bandes
(16kHz, fenêtre 25ms, saut 10ms, normalisation par moyenne) en numpy pur —
une approximation raisonnable de la convention Kaldi/SpeechBrain, PAS
garantie bit-exacte avec le pipeline d'entraînement original. Suffisant pour
une comparaison cosinus own-pipeline (le même calcul sert à l'enrôlement ET
à la vérification), mais le seuil ci-dessous (_THRESHOLD) doit être recalibré
avec de vrais enregistrements de Samy avant une mise en prod sérieuse — voir
scripts/samy_voice_setup.py.
"""

import os
import json
import time
import threading

import numpy as np

import ipc

_MODEL_PATH = os.path.join(ipc.REPO_ROOT, "models", "ecapa_tdnn.onnx")
_VOICEPRINT_PATH = os.path.expanduser("~/.samy_voiceprint.npy")

# À RECALIBRER avec la vraie voix de Samy (voir scripts/samy_voice_setup.py
# --test). Valeur de départ choisie à partir d'un test avec 3 voix de synthèse
# Windows (SAPI) différentes, PAS encore de vraie voix humaine : même
# locuteur/phrases différentes → similarité ~0.95 ; locuteurs différents →
# ~0.45-0.62. 0.75 laisse une marge nette des deux côtés sur cet échantillon,
# mais des voix humaines réelles varient probablement plus que des voix de
# synthèse du même moteur — à RE-mesurer avec --test avant une vraie mise en
# prod (l'écart pourrait être plus serré).
_THRESHOLD = 0.75

_WINDOW_SECONDS = 4.0   # fenêtre d'audio récent utilisée pour une vérification
_MIN_SECONDS    = 1.0   # en dessous, pas assez de signal pour un embedding fiable

_SAMPLE_RATE_TARGET = 16000   # fréquence attendue par le filterbank/le modèle

_session = None
_buffer_lock = threading.Lock()
_buffer = []   # liste de (timestamp, np.int16 1-D, sr) — rempli par push_audio()


# ── Tap audio (alimenté par agent/events.py::send_audio_loop) ────────────────

def push_audio(int16_bytes: bytes, sr: int):
    """Copie non intrusive de l'audio micro déjà capturé pour l'envoi à OpenAI
    (send_audio_loop) — ne modifie JAMAIS ce flux, ne fait qu'alimenter un
    buffer glissant local. Doit rester silencieuse en cas d'erreur : appelée
    depuis le callback temps réel de sounddevice, une exception ici ne doit
    jamais remonter et perturber la capture micro."""
    try:
        samples = np.frombuffer(int16_bytes, dtype=np.int16)
        now = time.time()
        with _buffer_lock:
            _buffer.append((now, samples, sr))
            cutoff = now - _WINDOW_SECONDS - 1.0
            while _buffer and _buffer[0][0] < cutoff:
                _buffer.pop(0)
    except Exception:
        pass


def _recent_audio():
    """Dernières _WINDOW_SECONDS d'audio capturé, en float32 [-1, 1], à son
    sample rate d'origine (pas encore rééchantillonné)."""
    with _buffer_lock:
        if not _buffer:
            return None, None
        cutoff = time.time() - _WINDOW_SECONDS
        recent = [b for b in _buffer if b[0] >= cutoff] or _buffer[-1:]
        sr = recent[-1][2]
        chunks = [r[1] for r in recent if r[2] == sr]   # ignore un sr qui aurait changé en cours de fenêtre
    if not chunks:
        return None, None
    audio = np.concatenate(chunks).astype(np.float32) / 32768.0
    return audio, sr


# ── Filterbank log-mel 80 bandes (numpy pur, voir avertissement en tête) ────

def _hz_to_mel(hz):
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel):
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _mel_filterbank(sr: int, n_fft: int, n_mels: int) -> np.ndarray:
    fmin, fmax = 0.0, sr / 2.0
    mel_pts = np.linspace(_hz_to_mel(fmin), _hz_to_mel(fmax), n_mels + 2)
    hz_pts = _mel_to_hz(mel_pts)
    bins = np.floor((n_fft + 1) * hz_pts / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center > left:
            k = np.arange(left, center)
            fb[m - 1, k] = (k - left) / (center - left)
        if right > center:
            k = np.arange(center, right)
            fb[m - 1, k] = (right - k) / (right - center)
    return fb


def _resample_linear(wav: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """Même technique que robot/audio.py::_resample (np.interp) — pas de
    nouvelle dépendance (ni scipy, ni librosa)."""
    if sr_in == sr_out or len(wav) == 0:
        return wav
    n_out = int(round(len(wav) * sr_out / sr_in))
    return np.interp(
        np.linspace(0.0, 1.0, n_out),
        np.linspace(0.0, 1.0, len(wav)),
        wav,
    ).astype(np.float32)


def extract_fbank(wav: np.ndarray, sr: int, n_mels: int = 80,
                   win_ms: float = 25.0, hop_ms: float = 10.0) -> np.ndarray:
    """wav : float32 mono [-1, 1] à `sr` Hz → (frames, n_mels) float32."""
    win_len = int(sr * win_ms / 1000)
    hop_len = int(sr * hop_ms / 1000)
    if len(wav) < win_len:
        return np.zeros((0, n_mels), dtype=np.float32)
    n_fft = 1
    while n_fft < win_len:
        n_fft *= 2
    window = np.hamming(win_len).astype(np.float32)
    n_frames = 1 + (len(wav) - win_len) // hop_len
    frames = np.stack([
        wav[i * hop_len: i * hop_len + win_len] * window
        for i in range(n_frames)
    ])
    spec = np.abs(np.fft.rfft(frames, n=n_fft, axis=1)) ** 2
    fb = _mel_filterbank(sr=sr, n_fft=n_fft, n_mels=n_mels)
    mel = spec @ fb.T
    logmel = np.log(np.maximum(mel, 1e-10)).astype(np.float32)
    return logmel - logmel.mean(axis=0, keepdims=True)   # CMN par utterance


# ── Embedding ONNX ───────────────────────────────────────────────────────────

def _get_session():
    global _session
    if _session is None:
        import onnxruntime as ort
        _session = ort.InferenceSession(_MODEL_PATH, providers=["CPUExecutionProvider"])
    return _session


def extract_embedding(wav: np.ndarray, sr: int):
    """wav : float32 mono [-1, 1] → embedding normalisé (192,) float32, ou
    None si pas assez de signal / modèle indisponible."""
    if wav is None or len(wav) < int(sr * _MIN_SECONDS):
        return None
    if sr != _SAMPLE_RATE_TARGET:
        wav = _resample_linear(wav, sr, _SAMPLE_RATE_TARGET)
    feats = extract_fbank(wav, sr=_SAMPLE_RATE_TARGET)
    if feats.shape[0] == 0:
        return None
    try:
        sess = _get_session()
        out = sess.run(["emb"], {"feats": feats[np.newaxis, :, :].astype(np.float32)})[0]
    except Exception as e:
        print(f"[SPEAKER-VERIFY] Erreur inférence ONNX : {e}", flush=True)
        return None
    emb = np.asarray(out).reshape(-1)[:192].astype(np.float32)
    norm = np.linalg.norm(emb)
    if norm < 1e-9:
        return None
    return emb / norm


# ── API publique ─────────────────────────────────────────────────────────────

def verify_samy() -> bool:
    """Compare l'audio récent (buffer alimenté par push_audio) à l'empreinte
    vocale de Samy enregistrée (scripts/samy_voice_setup.py). Appelée
    directement, de façon synchrone, par les tools qu'on protège
    (tools/calendar_tool.py) — pas de fenêtre de péremption séparée à lire :
    le résultat EST déjà frais (calculé sur l'audio des dernières secondes)."""
    if not os.path.exists(_VOICEPRINT_PATH):
        return False
    wav, sr = _recent_audio()
    emb = extract_embedding(wav, sr) if wav is not None else None
    score = 0.0
    verified = False
    if emb is not None:
        try:
            ref = np.load(_VOICEPRINT_PATH)
            score = float(np.dot(emb, ref))   # déjà normalisés -> similarité cosinus directe
            verified = score >= _THRESHOLD
        except Exception as e:
            print(f"[SPEAKER-VERIFY] Erreur comparaison : {e}", flush=True)
    try:
        tmp = ipc.SPEAKER_VERIFY_STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"verified": verified, "score": score, "ts": time.time()}, f)
        os.replace(tmp, ipc.SPEAKER_VERIFY_STATE)
    except Exception:
        pass
    return verified
