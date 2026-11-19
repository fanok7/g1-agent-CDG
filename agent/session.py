import json
import websockets
from config import (REALTIME_URL, OPENAI_API_KEY, VOICE, SYSTEM_PROMPT, TRANSLATE_MODE,
                    ROBOT_MODE, DORMANT_GROUPS_IINTERIM, DISABLED_TOOLS)
from tools.registry import get_schemas
from tools.datetime_tool import date_heure_fr

# Tools endormis au démarrage de la session (voir DORMANT_GROUPS_IINTERIM,
# config.py) — noms à exclure de la liste envoyée au modèle tant qu'aucun mot-
# clé ne les a réveillés (agent/events.py détecte, wake_tool_group() ci-dessous
# applique). Vide hors iinterim : les autres modes gardent tout actif.
def _dormant_tool_names() -> set:
    if ROBOT_MODE != "iinterim":
        return set()
    names = set()
    for group in DORMANT_GROUPS_IINTERIM.values():
        names.update(group["tools"])
    return names

# Tools jamais envoyés au modèle dans ce personnage (config.DISABLED_TOOLS).
_DISABLED = set(DISABLED_TOOLS.get(ROBOT_MODE, ()))

# État de session courant (une seule connexion WS à la fois dans ce process) :
# noms de tools actifs envoyés au modèle, et groupes déjà réveillés (réveil
# définitif, pas de rendormissement — voir config.py).
_active_tool_names: set = set()
_awakened_groups: set = set()


def build_instructions() -> str:
    """Contexte temporel (heure de Paris au démarrage) + SYSTEM_PROMPT actif.
    Partagé entre le chemin OpenAI Realtime (connect() ci-dessous) et le
    pipeline local (agent_local/orchestrator.py) — une seule source pour
    cette logique plutôt qu'une copie par chemin."""
    import pytz
    from datetime import timedelta
    _paris = pytz.timezone("Europe/Paris")
    _now   = __import__("datetime").datetime.now(_paris)
    _demain = _now + timedelta(days=1)
    _apres  = _now + timedelta(days=2)
    # Consignes de tools seulement si le modèle a ces tools (pas en interprète,
    # pas l'agenda de Samy en CDG) : sinon on lui parle d'outils qu'il n'a pas.
    consignes = ""
    if not TRANSLATE_MODE:
        consignes += "Pour l'heure exacte EN COURS DE CONVERSATION, appelle le tool date_heure_actuelle.\n"
        if "agenda_du_jour" not in _DISABLED:
            consignes += "Pour l'agenda d'un jour précis, passe le paramètre date au format YYYY-MM-DD à agenda_du_jour.\n"
    return (
        f"CONTEXTE TEMPOREL (heure de Paris au démarrage) :\n"
        f"  Aujourd'hui  : {date_heure_fr()}  — date ISO : {_now.strftime('%Y-%m-%d')}\n"
        f"  Demain       : {_demain.strftime('%A %d/%m/%Y').lower()} — date ISO : {_demain.strftime('%Y-%m-%d')}\n"
        f"  Après-demain : {_apres.strftime('%A %d/%m/%Y').lower()} — date ISO : {_apres.strftime('%Y-%m-%d')}\n"
        + consignes + "\n" + SYSTEM_PROMPT
    )


# Indice du transcripteur. Le mode iinterim force le français (visiteurs
# francophones) ; CDG/Daneel détectent la langue. Le prompt donne le vocabulaire
# de l'agence et, après chaque réponse du robot, sa dernière phrase : sans ce
# contexte, un bout de son peu clair devenait un mot au hasard (« Mexicain »,
# « tourelle » pour « tour Eiffel » — essai du 2026-11-19 ; transcrit d'un bloc,
# avec contexte, le même audio donnait bien « tour Eiffel »).
# Pas de liste de mots de l'agence : elle tirait la transcription vers ces mots
# dès qu'on parlait d'autre chose (« je veux aller à la tour Eiffel » →
# « elle a tous les peines » avec la liste, « elle a la tourette » sans —
# essai du 2026-11-19).
_VOCAB_IINTERIM = ("Conversation en français à l'accueil d'une agence d'intérim. Transcris "
                   "fidèlement ce que dit le visiteur, prénoms et noms compris ; si un passage "
                   "est inaudible, ne l'invente pas.")


def transcription_config(derniere_phrase_robot: str = "") -> dict:
    # gpt-transcribe : le plus fidèle sur nos enregistrements. gpt-live-transcribe,
    # essayé le 2026-11-19, ignore language='fr' (« I don't know », « Yep », du
    # japonais) : inutilisable en I-Interim, où le garde-fou de langue basculait
    # alors la réponse en anglais.
    cfg = {'model': 'gpt-transcribe'}
    prompt = ""
    if ROBOT_MODE == 'iinterim':
        cfg['language'] = 'fr'
        prompt = _VOCAB_IINTERIM
    if derniere_phrase_robot:
        prompt += (" Le robot vient de dire au visiteur : « " + derniere_phrase_robot[-300:] +
                   " » — le visiteur y répond.")
    if prompt.strip():
        cfg['prompt'] = prompt.strip()
    return cfg


async def update_transcription_context(ws, derniere_phrase_robot: str) -> None:
    """Après chaque réponse du robot : le transcripteur connaît la question posée."""
    await ws.send(json.dumps({'type': 'session.update', 'session': {
        'type': 'realtime',
        'audio': {'input': {'transcription': transcription_config(derniere_phrase_robot)}}}}))


async def connect():
    headers = {'Authorization': f'Bearer {OPENAI_API_KEY}'}
    print('[AGENT] Connexion OpenAI Realtime...')
    ws = await websockets.connect(REALTIME_URL, extra_headers=headers)
    print('[AGENT] Connecté.')

    instructions = build_instructions()

    global _active_tool_names, _awakened_groups
    _awakened_groups = set()   # nouvelle session (reco WS incluse) → tout rendort

    schemas = get_schemas()
    dormant = _dormant_tool_names()
    active_schemas = [s for s in schemas
                      if s['name'] not in dormant and s['name'] not in _DISABLED]
    _active_tool_names = {s['name'] for s in active_schemas}
    tools = [] if TRANSLATE_MODE else active_schemas
    await ws.send(json.dumps({
        'type': 'session.update',
        'session': {
            'type': 'realtime',
            'instructions': instructions,
            'output_modalities': ['audio'],
            'audio': {
                'input': {
                    'format': {'type': 'audio/pcm', 'rate': 24000},
                    # Micro actuel (Anker PowerConf, conférence 360°/plusieurs
                    # mètres) au lieu de l'ancien Cubilux plus directionnel :
                    # far_field filtre le bruit ambiant AVANT le VAD et la
                    # transcription (vs near_field pour un micro-casque proche).
                    'noise_reduction': None,   # far_field EFFAÇAIT la voix à distance (test du 2026-11-18 : 13 s de parole jamais détectées) — le seuil RMS côté robot filtre déjà le bruit
                    'transcription': transcription_config(),
                    'turn_detection': {
                        'type': 'semantic_vad',
                        # False : le robot doit toujours finir sa phrase avant de
                        # réécouter — pas de barge-in (coupure par un bruit ambiant
                        # ou une reprise de parole pendant que le robot répond).
                        'interrupt_response': False,
                        # En mode interprète (daneel), la réponse n'est PAS auto :
                        # events.py injecte l'instruction de traduction puis envoie
                        # response.create lui-même. Sinon la réponse part avant
                        # l'instruction et le modèle répond dans la mauvaise langue.
                        # False partout depuis le 2026-11-18 : events.py lance la
                        # réponse sur la TRANSCRIPTION (texte fiable), pas sur l'audio.
                        'create_response': False,
                        # 'high' : testé et abandonné le 2026-09-24 (coupe trop tôt, dégrade la
                        # transcription), re-testé et à nouveau problématique le 2026-09-30 sur
                        # ce point précis — remis quand même à la demande explicite du
                        # 2026-09-30. Si la qualité de transcription se dégrade à nouveau,
                        # repasser à 'medium' est le premier réflexe.
                        'eagerness': 'high',
                    },
                },
                'output': {
                    'format': {'type': 'audio/pcm', 'rate': 24000},
                    'voice': VOICE,
                },
            },
            'tools': tools,
            'tool_choice': 'auto',
        }
    }))
    print(f'[AGENT] Session configurée — {len(tools)} tool(s) actif(s)'
          + (f', {len(dormant - _DISABLED)} endormi(s)' if dormant else '')
          + (f', {len(_DISABLED & {x["name"] for x in schemas})} désactivé(s)' if _DISABLED else ''))
    return ws


async def wake_tool_group(ws, group_name: str):
    """Réveille un groupe de tools endormis (iinterim uniquement — voir
    DORMANT_GROUPS_IINTERIM, config.py) : renvoie un session.update avec la
    liste de tools élargie. Appelée par agent/events.py dès qu'un mot-clé du
    groupe apparaît dans la transcription du visiteur — jamais à l'initiative
    du modèle, qui ignore l'existence de ces tools tant qu'ils dorment.
    Réveil définitif pour le reste de la session (pas de rendormissement)."""
    global _awakened_groups
    if group_name in _awakened_groups or group_name not in DORMANT_GROUPS_IINTERIM:
        return
    _awakened_groups.add(group_name)

    # get_schemas() renvoie déjà le format plat {'type':'function','name',...}
    # (voir tools/registry.py) — pas besoin de re-envelopper.
    all_schemas = {s['name']: s for s in get_schemas()}
    deja_actifs = set(_active_tool_names)
    for g in _awakened_groups - {group_name}:
        deja_actifs.update(DORMANT_GROUPS_IINTERIM[g]['tools'])
    nouveaux = (set(DORMANT_GROUPS_IINTERIM[group_name]['tools']) - _DISABLED) - deja_actifs
    if not nouveaux:
        return False      # groupe entièrement désactivé (ex. jeu sans mains) : rien à relancer
    newly_active = (deja_actifs | nouveaux) - _DISABLED
    tools = [all_schemas[name] for name in newly_active if name in all_schemas]

    # 'type': 'realtime' est OBLIGATOIRE dans tout session.update (API GA) : sans
    # lui, OpenAI rejetait la mise à jour (« Missing required parameter:
    # 'session.type' ») et AUCUN groupe ne se réveillait jamais (Spotify, vols…).
    await ws.send(json.dumps({'type': 'session.update',
                              'session': {'type': 'realtime', 'tools': tools}}))
    print(f"[AGENT] Groupe de tools réveillé : {group_name} "
          f"(+{len(DORMANT_GROUPS_IINTERIM[group_name]['tools'])} tool(s), "
          f"{len(tools)} actif(s) au total)")
    return True
