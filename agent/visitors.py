"""
agent/visitors.py — Mémoire des visiteurs (« faux reset »)
==========================================================
Le robot parle à plusieurs personnes à la suite. Sans cette mémoire, le modèle
gardait TOUTE la conversation du visiteur précédent (nom, rendez-vous en cours…)
et le suivant en héritait ; un vrai reset, lui, faisait tout oublier, même à
quelqu'un qui revenait une minute plus tard.

Ici chaque visiteur a une fiche :
  - identifiant : son prénom s'il est reconnu par face_id, sinon « V1 », « V2 »…
    attribué par empreinte de visage (embedding InsightFace) ;
  - son échange : ce qu'il a dit, ce que le robot a répondu, les outils appelés
    (recherche de rendez-vous, SMS à Samy…).

Au changement de visiteur (agent/events.py, face_greeting_loop) : la conversation
du modèle est vidée (items supprimés, pas de reconnexion), et si la nouvelle
personne a déjà une fiche, son échange est rechargé → le robot sait qui c'est
et où il en était.

Données : MÉMOIRE VIVE UNIQUEMENT depuis le 2026-11-20 (RGPD art. 9 : une empreinte
de visage conservée sur disque sans consentement n'est pas permise) — tout est
effacé à l'arrêt de l'agent. save() ne fait que purger :
  - visiteur sans aucun échange (simple passant) : oublié après 10 min ;
  - visiteur avec échange : oublié après config.VISITOR_MEMORY_S (4 h par défaut).
Aucune photo : seulement l'empreinte (512 nombres), qui reste une donnée
biométrique → durée de conservation courte, à mentionner dans l'affichage RGPD.
"""

import threading
import time

import numpy as np

import config as _config

MEMORY_S = _config.VISITOR_MEMORY_S
PASSERBY_FORGET_S = 600        # passant sans échange : oublié après 10 min
SIM_THRESHOLD = 0.4            # même seuil que face_id / face_greeting_loop
NEW_SAMPLE_BELOW = 0.7         # empreinte assez différente des autres → ajoutée
MAX_SAMPLES = 8                # empreintes gardées par visiteur (angles, lumière)
AMBIGUOUS_SCORE = 0.15         # inconnu trop proche d'un connu : on ne l'identifie pas
MAX_HISTORY = 40
MAX_TEXT = 400

_lock = threading.RLock()
_visitors: dict = {}           # id → fiche
_next_num = 1

# Visiteur dont l'échange est actuellement chargé dans le modèle (None = aucun,
# p. ex. juste après une (re)connexion OpenAI).
active_id = None

# Items de la conversation OpenAI en cours (ids), pour pouvoir la vider.
_items: list = []
_items_set: set = set()


# ── Purge ─────────────────────────────────────────────────────────────────────

def _purge(now: float) -> None:
    for vid in list(_visitors):
        v = _visitors[vid]
        age = now - v.get('last_seen', 0)
        if age > MEMORY_S or (not v.get('history') and age > PASSERBY_FORGET_S):
            del _visitors[vid]


def save(force: bool = False) -> None:
    """Purge la mémoire vive (passants après 10 min, fiches après VISITOR_MEMORY_S).
    Rien n'est écrit sur disque (voir en tête de fichier)."""
    with _lock:
        _purge(time.time())


# ── Identification ───────────────────────────────────────────────────────────

def _unit(v) -> np.ndarray:
    a = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return a / n if n > 0 else a


def identify(face: dict):
    """Identifiant du visiteur pour un visage de face_id_state.json, ou None si
    on ne peut pas trancher (inconnu sans empreinte, ou trop proche d'un connu)."""
    global _next_num
    now = time.time()
    name = face.get('name', 'Inconnu')
    with _lock:
        if name != 'Inconnu':
            v = _visitors.setdefault(name, {'id': name, 'kind': 'connu', 'name': name,
                                            'first_seen': now, 'history': []})
            v['last_seen'] = now
            return name
        if face.get('score', 0.0) > AMBIGUOUS_SCORE or not face.get('embedding'):
            return None
        emb = _unit(face['embedding'])
        best_id, best = None, -1.0
        for vid, v in _visitors.items():
            for s in v.get('samples', ()):
                sim = float(np.dot(emb, np.asarray(s, dtype=np.float32)))
                if sim > best:
                    best_id, best = vid, sim
        if best_id is not None and best >= SIM_THRESHOLD:
            v = _visitors[best_id]
            if best < NEW_SAMPLE_BELOW:
                v['samples'] = (v['samples'] + [emb.round(4).tolist()])[-MAX_SAMPLES:]
            v['last_seen'] = now
            return best_id
        vid = f'V{_next_num}'
        _next_num += 1
        _visitors[vid] = {'id': vid, 'kind': 'inconnu', 'name': None,
                          'samples': [emb.round(4).tolist()],
                          'first_seen': now, 'last_seen': now, 'history': []}
        return vid


def get(vid):
    with _lock:
        return _visitors.get(vid)


def label(vid) -> str:
    v = get(vid) or {}
    return v.get('name') or vid or '?'


# ── Échange ──────────────────────────────────────────────────────────────────

def log(role: str, text: str) -> None:
    """Ajoute une ligne à l'échange du visiteur actif ('visiteur', 'robot', 'outil')."""
    text = (text or '').strip()
    if not text or active_id is None:
        return
    with _lock:
        v = _visitors.get(active_id)
        if v is None:
            return
        v['history'] = (v.get('history', []) + [{'r': role, 't': text[:MAX_TEXT],
                                                 'ts': round(time.time())}])[-MAX_HISTORY:]
        v['last_seen'] = time.time()
    save()


def user_texts(vid) -> list:
    v = get(vid) or {}
    return [h['t'] for h in v.get('history', []) if h['r'] == 'visiteur']


def last_robot_text(vid) -> str:
    v = get(vid) or {}
    for h in reversed(v.get('history', [])):
        if h['r'] == 'robot':
            return h['t']
    return ''


def chat_for_tablet(vid, n: int = 6) -> list:
    v = get(vid) or {}
    roles = {'visiteur': 'user', 'robot': 'assistant'}
    lines = [{'role': roles[h['r']], 'text': h['t']}
             for h in v.get('history', []) if h['r'] in roles]
    return lines[-n:]


def memory_message(vid) -> str:
    """Texte injecté dans le modèle pour reprendre l'échange d'un visiteur."""
    v = get(vid) or {}
    hist = v.get('history', [])
    if not hist:
        return ''
    minutes = max(1, round((time.time() - hist[-1]['ts']) / 60))
    who = (f"{v['name']} (reconnu par la caméra)" if v.get('name')
           else "un visiteur non reconnu par la caméra, que tu reconnais à son visage")
    noms = {'visiteur': 'Visiteur', 'robot': 'Toi', 'outil': 'Outil'}
    lignes = '\n'.join(f"- {noms.get(h['r'], h['r'])} : {h['t']}" for h in hist[-30:])
    return (
        f"[SYSTÈME — mémoire visiteur, n'en parle pas comme d'un fichier] La personne devant toi "
        f"est {who}. Vous vous êtes déjà parlé, il y a environ {minutes} min. Voici votre échange "
        f"(du plus ancien au plus récent) :\n{lignes}\n"
        f"Reprends là où vous en étiez : salue-la brièvement en montrant que tu te souviens "
        f"d'elle (par son prénom seulement s'il apparaît ci-dessus), rappelle en une phrase où "
        f"vous en étiez, et propose de continuer. Ne refais pas les étapes déjà faites."
    )


# ── Conversation OpenAI en cours ─────────────────────────────────────────────

def note_item(item_id) -> None:
    if item_id and item_id not in _items_set:
        _items_set.add(item_id)
        _items.append(item_id)


def forget_item(item_id) -> None:
    if item_id in _items_set:
        _items_set.discard(item_id)
        try:
            _items.remove(item_id)
        except ValueError:
            pass


def take_items() -> list:
    out = list(_items)
    _items.clear()
    _items_set.clear()
    return out


def on_new_session() -> None:
    """Nouvelle connexion OpenAI : conversation vide, aucun visiteur chargé."""
    global active_id
    take_items()
    active_id = None


def set_active(vid) -> None:
    global active_id
    active_id = vid

