"""
Reconnaissance des candidats inscrits, AVEC LEUR ACCORD (table Supabase
visages_candidats — voir scripts/visages_candidats.sql).

La reconnaissance faciale (Thor) fournit l'empreinte de chaque visage
« Inconnu » dans /tmp/face_id_state.json. Ce module la compare aux empreintes
enregistrées après consentement, et remplace « Inconnu » par « Prénom Nom ».
Aucune photo n'est stockée.

RGPD : consentement tracé (consent_at), effacement automatique après
RETENTION_JOURS sans visite, effacement immédiat à la demande (forget()).
Si la table n'existe pas encore, tout est inactif (aucune erreur bloquante).
"""
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np

import config

TABLE = "visages_candidats"
SEUIL = 0.45               # similarité cosinus minimale (face_id.py utilise 0.40 pour les photos)
RETENTION_JOURS = 365      # effacement auto après 12 mois sans visite
_REFRESH_S = 60
_TOUCH_S = 3600            # last_seen_at mis à jour au plus 1 fois par heure et par personne

_lock = threading.Lock()
_cache = []                # [(id, prenom, nom, vecteur)]
_loaded_at = 0.0
_purged_at = 0.0
_touched = {}
_actif = True              # passe à False si la table n'existe pas


def _client():
    try:
        from tools.database import _supabase
        return _supabase
    except Exception:
        return None


def _refresh(force=False):
    global _cache, _loaded_at, _purged_at, _actif
    if not _actif or (not force and time.time() - _loaded_at < _REFRESH_S):
        return
    _loaded_at = time.time()
    sb = _client()
    if sb is None:
        return
    try:
        if time.time() - _purged_at > 3600:
            _purged_at = time.time()
            limite = (datetime.now(timezone.utc) - timedelta(days=RETENTION_JOURS)).isoformat()
            sb.table(TABLE).delete().lt("last_seen_at", limite).execute()
        rows = sb.table(TABLE).select("id, prenom, nom, embedding").limit(5000).execute().data
        with _lock:
            _cache = [(r["id"], r["prenom"], r["nom"], np.asarray(r["embedding"], dtype=np.float32))
                      for r in rows if r.get("embedding")]
    except Exception as e:
        if "visages_candidats" in str(e) or "PGRST205" in str(e) or "does not exist" in str(e):
            _actif = False
            print("[VISAGES] Table visages_candidats absente — reconnaissance des inscrits inactive "
                  "(scripts/visages_candidats.sql à exécuter dans Supabase).")
        else:
            print(f"[VISAGES] Chargement impossible : {e}")


def disponible() -> bool:
    _refresh()
    return _actif and _client() is not None


def match(embedding):
    """→ (id, « Prénom Nom ») si l'empreinte correspond à un inscrit consentant, sinon None."""
    if embedding is None:
        return None
    _refresh()
    v = np.asarray(embedding, dtype=np.float32)
    best, best_s = None, SEUIL
    with _lock:
        for rid, p, n, ref in _cache:
            s = float(np.dot(v, ref))
            if s >= best_s:
                best, best_s = (rid, f"{p} {n}".strip()), s
    if best:
        _touch(best[0])
    return best


def _touch(rid):
    if time.time() - _touched.get(rid, 0) < _TOUCH_S:
        return
    _touched[rid] = time.time()
    sb = _client()

    def _maj():
        try:
            sb.table(TABLE).update({"last_seen_at": datetime.now(timezone.utc).isoformat()}) \
                .eq("id", rid).execute()
        except Exception:
            pass
    if sb is not None:
        threading.Thread(target=_maj, daemon=True).start()


def resolve(faces):
    """Remplace « Inconnu » par le nom des inscrits reconnus (liste de dicts face_id)."""
    out = []
    for f in faces:
        if f.get("name", "Inconnu") == "Inconnu" and f.get("embedding"):
            m = match(f["embedding"])
            if m:
                f = dict(f, name=m[1], inscrit_id=m[0])
        out.append(f)
    return out


def enroll(prenom, nom, embedding, interimaire_id=None) -> str:
    sb = _client()
    if sb is None or not disponible():
        raise RuntimeError("table visages_candidats indisponible")
    row = {"prenom": prenom, "nom": nom,
           "embedding": [round(float(x), 6) for x in embedding]}
    if interimaire_id:
        row["interimaire_id"] = interimaire_id
    res = sb.table(TABLE).insert(row).execute().data
    _refresh(force=True)
    return res[0]["id"] if res else ""


def forget(embedding) -> str:
    """Efface l'empreinte de la personne devant la caméra → son nom, ou '' si inconnue."""
    m = match(embedding)
    if not m:
        return ""
    sb = _client()
    sb.table(TABLE).delete().eq("id", m[0]).execute()
    _refresh(force=True)
    return m[1]
