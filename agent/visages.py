"""
Reconnaissance des candidats par VÉRIFICATION, avec leur accord.

Principe (choisi le 2026-11-20 pour l'AI Act) : le robot n'identifie personne
tout seul parmi une liste (« qui est-ce ? » = identification biométrique, haut
risque). Le visiteur DIT son nom, et le robot vérifie que son visage correspond
à l'empreinte enregistrée POUR CE NOM (« vous êtes bien Karim Benali ? » =
vérification 1:1, hors haut risque).

Stockage LOCAL uniquement (rien dans Supabase) : fichier STORE, droits 600.
Chaque fiche : prénom, nom, numéro de dossier interim_contact_information (lien,
pas de copie), empreinte du visage (512 nombres, aucune photo), date de l'accord
(donné par toucher « J'accepte » sur la tablette), date de dernière visite.

RGPD : consentement prouvé (consent_at), effacement auto après RETENTION_JOURS
sans visite, effacement à la demande (forget).
"""
import json
import os
import threading
import time
import unicodedata
import uuid

import numpy as np
from rapidfuzz import fuzz

STORE = os.path.expanduser(os.environ.get("G1_VISAGES_FILE", "~/g1_visages/visages.json"))
SEUIL = 0.45               # similarité cosinus minimale pour « c'est bien la même personne »
SEUIL_NOM = 80             # tolérance sur le nom dit (transcription)
RETENTION_JOURS = 365
CONSENT_VALID_S = 120      # le toucher « J'accepte » vaut pour l'enregistrement qui suit (2 min)

_lock = threading.Lock()
_consent_at = 0.0          # dernier toucher « J'accepte » sur la tablette


# ── Consentement (point 1 : bouton sur la tablette) ─────────────────────────
CONSENT_OUI = "J'accepte"
CONSENT_NON = "Non merci"


def mark_consent() -> None:
    global _consent_at
    _consent_at = time.time()


def consent_recent() -> bool:
    return time.time() - _consent_at < CONSENT_VALID_S


def clear_consent() -> None:
    global _consent_at
    _consent_at = 0.0


# ── Fichier ─────────────────────────────────────────────────────────────────
def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


def _read() -> list:
    try:
        with open(STORE, encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, ValueError):
        return []
    limite = time.time() - RETENTION_JOURS * 86400
    gardes = [r for r in rows if r.get("last_seen_at", 0) >= limite]
    if len(gardes) != len(rows):
        _write(gardes)          # effacement automatique après 12 mois sans visite
    return gardes


def _write(rows: list) -> None:
    os.makedirs(os.path.dirname(STORE), mode=0o700, exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STORE)


def _candidats(nom_dit: str, rows: list) -> list:
    dit = _norm(nom_dit)
    return [r for r in rows
            if max(fuzz.token_set_ratio(dit, _norm(f"{r['prenom']} {r['nom']}")),
                   fuzz.ratio(dit, _norm(r["nom"]))) >= SEUIL_NOM]


# ── API ─────────────────────────────────────────────────────────────────────
def verify(nom_dit: str, embedding):
    """Le visage correspond-il à l'empreinte enregistrée pour CE nom ? → fiche ou None.
    (Vérification 1:1 : seules les fiches portant le nom dit sont comparées.)"""
    if embedding is None:
        return None
    v = np.asarray(embedding, dtype=np.float32)
    with _lock:
        rows = _read()
        best, best_s = None, SEUIL
        for r in _candidats(nom_dit, rows):
            s = float(np.dot(v, np.asarray(r["embedding"], dtype=np.float32)))
            if s >= best_s:
                best, best_s = r, s
        if best:
            best["last_seen_at"] = time.time()
            _write(rows)
    return best


def has_name(nom_dit: str) -> bool:
    with _lock:
        return bool(_candidats(nom_dit, _read()))


def enroll(prenom, nom, embedding, interimaire_id=None) -> None:
    now = time.time()
    with _lock:
        rows = _read()
        rows.append({"id": uuid.uuid4().hex, "prenom": prenom, "nom": nom,
                     "interimaire_id": interimaire_id,
                     "embedding": [round(float(x), 6) for x in embedding],
                     "consent_at": now, "last_seen_at": now})
        _write(rows)


def forget(nom_dit: str, embedding) -> str:
    """Efface la fiche du nom dit si le visage correspond → « Prénom Nom », sinon ''."""
    r = verify(nom_dit, embedding)
    if not r:
        return ""
    with _lock:
        _write([x for x in _read() if x["id"] != r["id"]])
    return f"{r['prenom']} {r['nom']}"
