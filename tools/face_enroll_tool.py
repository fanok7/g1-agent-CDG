"""
enregistrer_visage — enrôle une personne INCONNUE dans la reconnaissance faciale,
APRÈS son accord oral explicite (photo = donnée personnelle).

Prend le plus grand visage « Inconnu » de /tmp/face_id_state.json, le recadre dans
/tmp/latest_ugreen.jpg, et l'enregistre sous son prénom :
  - sur la Thor (dossier lu par face_id.py, rechargé à chaud en ~5 s) ;
  - en copie locale dans vision/face_id/photos/ (ignoré par git).
"""
import json
import os
import re
import subprocess
import time

import cv2

import ipc
from tools.registry import register

_THOR = "unitree@192.168.123.166"
_THOR_PHOTOS = "g1_face_id/vision/face_id/photos"
_LOCAL_PHOTOS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "vision", "face_id", "photos")
_PRENOM_OK = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ' -]{1,30}$")


def _handler(prenom: str = "", accord: bool = False, **_):
    prenom = (prenom or "").strip()
    if not accord:
        return "Photo NON prise : demande d'abord son accord (« Je peux vous prendre en photo pour vous reconnaître la prochaine fois ? ») et attends un oui."
    if not _PRENOM_OK.match(prenom) or re.search(r"pr[ée]nom|inconnu", prenom, re.I):
        return "Photo NON prise : prénom invalide. Demande-lui son vrai prénom."
    prenom = prenom[0].upper() + prenom[1:]
    existants = {os.path.splitext(f)[0].lower() for f in os.listdir(_LOCAL_PHOTOS)} \
        if os.path.isdir(_LOCAL_PHOTOS) else set()
    if prenom.lower() in existants:
        return f"Une personne nommée {prenom} est déjà enregistrée : demande-lui son nom de famille et réessaie avec « {prenom} + initiale »."

    try:
        with open(ipc.FACE_ID_STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return "Photo impossible : la caméra ne répond pas."
    if time.time() - state.get("ts", 0) > 3:
        return "Photo impossible : la caméra ne répond pas."
    inconnus = [x for x in state.get("faces", []) if x.get("name") == "Inconnu" and x.get("bbox")]
    if not inconnus:
        return "Je ne vois pas de visage inconnu bien en face : demande-lui de se placer face à toi, puis réessaie."
    x1, y1, x2, y2 = max(inconnus, key=lambda x: (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]))["bbox"]

    img = cv2.imread(ipc.UGREEN_FRAME if hasattr(ipc, "UGREEN_FRAME") else "/tmp/latest_ugreen.jpg")
    if img is None:
        return "Photo impossible : pas d'image de la caméra."
    h, w = img.shape[:2]
    mx, my = int((x2 - x1) * 0.6), int((y2 - y1) * 0.6)   # marge : le détecteur veut tout le visage
    crop = img[max(0, y1 - my):min(h, y2 + my), max(0, x1 - mx):min(w, x2 + mx)]

    os.makedirs(_LOCAL_PHOTOS, exist_ok=True)
    local = os.path.join(_LOCAL_PHOTOS, f"{prenom}.jpg")
    cv2.imwrite(local, crop)
    try:
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                        local, f"{_THOR}:{_THOR_PHOTOS}/{prenom}.jpg"],
                       check=True, timeout=15)
    except Exception as e:
        print(f"[ENROLL] Envoi Thor échoué : {e}")
        return "Photo prise mais pas enregistrée (liaison caméra indisponible). Dis-le simplement."
    print(f"[ENROLL] {prenom} enregistré ({crop.shape[1]}x{crop.shape[0]} px)")
    return f"C'est fait : {prenom} est enregistré, tu le reconnaîtras dans quelques secondes et les prochaines fois."


register({
    "type": "function",
    "name": "enregistrer_visage",
    "description": ("Enregistre le visage d'une personne INCONNUE sous son prénom pour la "
                    "reconnaître ensuite. Seulement après son OUI explicite à la question "
                    "« Je peux vous prendre en photo pour vous reconnaître la prochaine fois ? »."),
    "parameters": {
        "type": "object",
        "properties": {
            "prenom": {"type": "string", "description": "Prénom donné par la personne"},
            "accord": {"type": "boolean", "description": "True seulement si elle a dit oui à la photo"},
        },
        "required": ["prenom", "accord"],
    },
}, _handler)
