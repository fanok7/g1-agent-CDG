"""
Visages des candidats — VÉRIFICATION 1:1, avec accord donné sur la tablette.
(agent/visages.py : stockage local, aucune photo, effacement auto 12 mois.)

enregistrer_visage(prenom, nom) : n'enregistre RIEN sans un toucher « J'accepte »
  sur la tablette. Premier appel → affiche l'écran d'information + les boutons ;
  le toucher revient comme un message, le modèle rappelle le tool → enregistrement
  de l'empreinte du visage en face, reliée au dossier si chercher_interimaire
  vient de le retrouver.
verifier_visage(nom) : « Vous êtes bien X ? » → compare le visage en face à
  l'empreinte enregistrée POUR CE NOM seulement → fiche du dossier si c'est lui.
oublier_mon_visage(nom) : efface la fiche du nom dit si le visage correspond.
"""
import json
import re
import time

import ipc
from agent import visages
from tools.registry import register

try:
    from tablet_server.server import push_display, push_choices
except Exception:
    push_display = push_choices = None

_NOM_OK = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ' -]{1,40}$")
_INFO = ("Si vous acceptez, le robot garde une empreinte numérique de votre visage (pas de photo), "
         "uniquement sur le robot, pour confirmer votre identité quand vous donnerez votre nom à vos "
         "prochaines visites. C'est facultatif : refuser ne change rien à l'accueil.\n\n"
         "Conservation : 12 mois après votre dernière visite, puis effacement automatique.\n"
         "Vous pouvez la faire effacer à tout moment : dites « oubliez mon visage » ou demandez à "
         "l'accueil (responsable : I-Interim).")


def _visage_en_face():
    """→ empreinte du plus grand visage visible, ou message d'erreur (str)."""
    try:
        with open(ipc.FACE_ID_STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return "Impossible pour l'instant : la caméra ne répond pas."
    if time.time() - state.get("ts", 0) > 3:
        return "Impossible pour l'instant : la caméra ne répond pas."
    faces = [x for x in state.get("faces", []) if x.get("embedding") and x.get("bbox")]
    if not faces:
        return "Je ne vois pas son visage bien en face : demande-lui de se placer face à toi."
    f = max(faces, key=lambda x: (x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]))
    return f["embedding"]


def _handler(prenom: str = "", nom: str = "", **_):
    prenom, nom = (prenom or "").strip(), (nom or "").strip()
    if not _NOM_OK.match(prenom) or not _NOM_OK.match(nom) or re.search(r"pr[ée]nom|\bnom\b|inconnu", f"{prenom} {nom}", re.I):
        return "NON enregistré : il me faut son vrai prénom et son nom de famille."
    if not visages.consent_recent():
        if push_display:
            push_display({"type": "text", "titre": "Reconnaissance du visage — votre accord",
                          "contenu": _INFO, "qr_url": None, "qr_mode": "aucun"})
            push_choices([visages.CONSENT_OUI, visages.CONSENT_NON])
        return ("PAS ENCORE enregistré : l'écran d'information et les boutons « J'accepte » / « Non merci » "
                "sont affichés. Dis-lui en une phrase de lire l'écran et de toucher « J'accepte » s'il est "
                "d'accord. N'enregistre que s'il touche « J'accepte » (rappelle alors ce tool) ; un oui oral "
                "ne suffit pas.")
    emb = _visage_en_face()
    if isinstance(emb, str):
        return emb
    prenom, nom = prenom[0].upper() + prenom[1:], nom[0].upper() + nom[1:]
    from tools import interimaire_tool
    d = interimaire_tool.DERNIER
    lien = d.get("id") if d and prenom.lower() in (d.get("prenom") or "").lower() \
        and nom.lower() in (d.get("nom") or "").lower() else None
    visages.enroll(prenom, nom, emb, lien)
    visages.clear_consent()
    if push_choices:
        push_choices([])
    print(f"[VISAGE] {prenom} {nom} enregistré (accord tablette{', dossier relié' if lien else ''})")
    return (f"C'est fait : à sa prochaine visite, quand il donnera son nom, tu pourras confirmer que c'est "
            f"bien {prenom} {nom}.")


def _handler_verif(nom: str = "", **_):
    if not visages.has_name(nom):
        return "Pas d'empreinte enregistrée à ce nom : continue normalement (date de naissance si déjà inscrit)."
    emb = _visage_en_face()
    if isinstance(emb, str):
        return emb
    r = visages.verify(nom, emb)
    if not r:
        return ("Le visage ne correspond pas à l'empreinte enregistrée pour ce nom. Ne dis pas pourquoi ; "
                "continue normalement (demande la date de naissance si déjà inscrit).")
    qui = f"{r['prenom']} {r['nom']}"
    out = f"Vérifié : c'est bien {qui} (visage confirmé). Ne lui redemande ni son nom ni sa date de naissance."
    if r.get("interimaire_id"):
        from tools import interimaire_tool
        fiche = interimaire_tool.fiche_par_id(r["interimaire_id"])
        if fiche:
            out += " Dossier : " + fiche
    return out


def _handler_oubli(nom: str = "", **_):
    emb = _visage_en_face()
    if isinstance(emb, str):
        return emb
    qui = visages.forget(nom, emb)
    if not qui:
        return ("Je n'ai pas d'empreinte enregistrée qui corresponde à cette personne et à ce nom. Si elle a "
                "été enregistrée autrement, Samy peut s'en occuper.")
    print(f"[VISAGE] Empreinte de {qui} effacée à sa demande")
    return f"C'est fait : l'empreinte de {qui} est effacée."


register({
    "type": "function",
    "name": "enregistrer_visage",
    "description": ("Propose d'enregistrer le visage d'un candidat (prénom + nom) pour confirmer son "
                    "identité à ses prochaines visites. Affiche l'écran d'accord sur la tablette ; "
                    "n'enregistre qu'après le toucher « J'accepte »."),
    "parameters": {"type": "object",
                   "properties": {"prenom": {"type": "string"}, "nom": {"type": "string", "description": "Nom de famille"}},
                   "required": ["prenom", "nom"]},
}, _handler)

register({
    "type": "function",
    "name": "verifier_visage",
    "description": ("Quand un visiteur donne son nom : vérifie que son visage correspond à l'empreinte "
                    "enregistrée pour CE nom (s'il en a une) et renvoie alors sa fiche."),
    "parameters": {"type": "object",
                   "properties": {"nom": {"type": "string", "description": "Prénom et nom dits par le visiteur"}},
                   "required": ["nom"]},
}, _handler_verif)

register({
    "type": "function",
    "name": "oublier_mon_visage",
    "description": "Efface l'empreinte de visage de la personne en face quand elle le demande (« oubliez mon visage »). Il faut son nom.",
    "parameters": {"type": "object",
                   "properties": {"nom": {"type": "string", "description": "Prénom et nom de la personne"}},
                   "required": ["nom"]},
}, _handler_oubli)
