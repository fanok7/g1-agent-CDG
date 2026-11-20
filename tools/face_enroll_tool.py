"""
enregistrer_visage / oublier_mon_visage — reconnaissance des candidats, avec
leur ACCORD oral explicite (biométrie : RGPD art. 9).

enregistrer_visage : prend l'empreinte du plus grand visage « Inconnu » de
/tmp/face_id_state.json et l'enregistre dans Supabase (table visages_candidats,
agent/visages.py) sous « Prénom Nom », reliée au dossier de l'intérimaire s'il
vient d'être retrouvé (chercher_interimaire). Aucune photo.
Repli si la table n'existe pas encore : photo recadrée envoyée sur la Thor sous
le prénom (ancien fonctionnement).

oublier_mon_visage : efface l'empreinte de la personne devant la caméra.
"""
import json
import os
import re
import subprocess
import time

import cv2

import ipc
from agent import visages
from tools.registry import register

_THOR = "unitree@192.168.123.166"
_THOR_PHOTOS = "g1_face_id/vision/face_id/photos"
_LOCAL_PHOTOS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "vision", "face_id", "photos")
_NOM_OK = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ' -]{1,40}$")


def _plus_grand_inconnu():
    """→ (embedding, bbox) du plus grand visage non reconnu, ou message d'erreur (str)."""
    try:
        with open(ipc.FACE_ID_STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return "Photo impossible : la caméra ne répond pas."
    if time.time() - state.get("ts", 0) > 3:
        return "Photo impossible : la caméra ne répond pas."
    faces = [x for x in visages.resolve(state.get("faces", []))
             if x.get("name") == "Inconnu" and x.get("bbox") and x.get("embedding")]
    if not faces:
        return "Je ne vois pas de visage inconnu bien en face : demande-lui de se placer face à toi."
    f = max(faces, key=lambda x: (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]))
    return f["embedding"], f["bbox"]


def _photo_thor(prenom, bbox) -> str:
    """Ancien fonctionnement (table absente) : photo recadrée → Thor, sous le prénom."""
    existants = {os.path.splitext(f)[0].lower() for f in os.listdir(_LOCAL_PHOTOS)} \
        if os.path.isdir(_LOCAL_PHOTOS) else set()
    if prenom.lower() in existants:
        return f"Une personne nommée {prenom} est déjà enregistrée : réessaie avec « {prenom} + initiale »."
    img = cv2.imread(ipc.UGREEN_FRAME)
    if img is None:
        return "Photo impossible : pas d'image de la caméra."
    x1, y1, x2, y2 = bbox
    h, w = img.shape[:2]
    mx, my = int((x2 - x1) * 0.6), int((y2 - y1) * 0.6)
    crop = img[max(0, y1 - my):min(h, y2 + my), max(0, x1 - mx):min(w, x2 + mx)]
    os.makedirs(_LOCAL_PHOTOS, exist_ok=True)
    local = os.path.join(_LOCAL_PHOTOS, f"{prenom}.jpg")
    cv2.imwrite(local, crop)
    try:
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                        local, f"{_THOR}:{_THOR_PHOTOS}/{prenom}.jpg"], check=True, timeout=15)
    except Exception as e:
        print(f"[ENROLL] Envoi Thor échoué : {e}")
        return "Photo prise mais pas enregistrée (liaison caméra indisponible)."
    return f"C'est fait : {prenom} est enregistré."


def _handler(prenom: str = "", nom: str = "", accord: bool = False, **_):
    prenom, nom = (prenom or "").strip(), (nom or "").strip()
    if not accord:
        return ("NON enregistré : demande d'abord « Voulez-vous que je vous reconnaisse à votre "
                "prochaine visite ? » et attends un oui. Refuser ne change rien au service.")
    if not _NOM_OK.match(prenom) or re.search(r"pr[ée]nom|inconnu", prenom, re.I):
        return "NON enregistré : demande-lui son vrai prénom."
    prenom = prenom[0].upper() + prenom[1:]
    r = _plus_grand_inconnu()
    if isinstance(r, str):
        return r
    emb, bbox = r

    if visages.disponible():
        if not _NOM_OK.match(nom) or re.search(r"\bnom\b|inconnu", nom, re.I):
            return "NON enregistré : il me faut aussi son nom de famille."
        nom = nom[0].upper() + nom[1:]
        from tools import interimaire_tool
        d = interimaire_tool.DERNIER
        lien = d.get("id") if d and visages._client() and \
            prenom.lower() in (d.get("prenom") or "").lower() and nom.lower() in (d.get("nom") or "").lower() else None
        try:
            visages.enroll(prenom, nom, emb, lien)
        except Exception as e:
            print(f"[ENROLL] Supabase : {e}")
            return "Enregistrement impossible pour l'instant. Dis-le simplement."
        print(f"[ENROLL] {prenom} {nom} enregistré (empreinte{', dossier relié' if lien else ''})")
        return (f"C'est fait : {prenom} {nom} sera reconnu à ses prochaines visites (pendant 12 mois "
                f"sans visite au maximum). Il peut demander à tout moment « oubliez mon visage ».")
    return _photo_thor(prenom, bbox)


def _handler_oubli(**_):
    try:
        with open(ipc.FACE_ID_STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return "Impossible pour l'instant : la caméra ne répond pas."
    faces = [x for x in state.get("faces", []) if x.get("embedding")]
    if not faces or not visages.disponible():
        return ("Je n'ai pas d'empreinte enregistrée pour la personne en face de moi. Si elle a été "
                "enregistrée par l'agence avec une photo, Samy peut la retirer.")
    f = max(faces, key=lambda x: (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]))
    qui = visages.forget(f["embedding"])
    if not qui:
        return "Je n'ai pas d'empreinte enregistrée pour la personne en face de moi."
    print(f"[ENROLL] Empreinte de {qui} effacée à sa demande")
    return f"C'est fait : l'empreinte de {qui} est effacée, je ne la reconnaîtrai plus."


register({
    "type": "function",
    "name": "enregistrer_visage",
    "description": ("Enregistre le visage d'une personne NON reconnue (prénom + nom) pour la "
                    "reconnaître à ses prochaines visites. Seulement après son OUI explicite à "
                    "« Voulez-vous que je vous reconnaisse à votre prochaine visite ? »."),
    "parameters": {
        "type": "object",
        "properties": {
            "prenom": {"type": "string"},
            "nom": {"type": "string", "description": "Nom de famille"},
            "accord": {"type": "boolean", "description": "True seulement si elle a dit oui"},
        },
        "required": ["prenom", "nom", "accord"],
    },
}, _handler)

register({
    "type": "function",
    "name": "oublier_mon_visage",
    "description": "Efface l'empreinte de visage de la personne en face, quand elle demande à ne plus être reconnue (« oubliez mon visage »).",
    "parameters": {"type": "object", "properties": {}},
}, _handler_oubli)
