from agent.parler_client import send_emotion
import collections
import queue
import json, base64, asyncio, os, time, threading, re
import sounddevice as sd
import numpy as np
from robot.audio import (play_audio, find_microphone, reset_audio, usb_available,
                         stream_voice, wait_voice_done, usb_clear)
from robot.hardware import get_audio_client
from robot.led_manager import led
from robot import visage as _visage   # écrans du visage (Thor)
from robot.gestures import execute_gesture
from tools.registry import call as call_tool
from tools.screenshot_tool import (send_image_email, FALL_RECIPIENT as _FALL_RECIPIENT,
                                   FIRE_RECIPIENT as _FIRE_RECIPIENT)

from agent.text_input import input_queue as _text_input_queue
from agent.session import wake_tool_group, update_transcription_context
import agent.speaker_verify as _speaker_verify
import agent.visages as _visages     # vérification de visage des candidats (accord par la tablette)
import agent.visitors as _visitors   # mémoire des visiteurs (« faux reset »)
import analytics as _analytics   # statistiques anonymes (questions, langues, zones)

try:
    from tablet_server.server import (push_chat, push_status, push_choices, push_lang,
                                       push_lang_user, push_assist_confirm,
                                       push_session_reset, push_battery)
    _TABLET_AVAILABLE = True
except Exception:
    _TABLET_AVAILABLE = False

import choices
import config as _config
import ipc

# Logs verbeux (statuts internes, args de tools, régénérations de langue...) —
# masqués par défaut. Le terminal ne garde que : transcription audio (user +
# robot) et personnes détectées par la vision (§ [Toi]/[G1]/[FACE] ci-dessous),
# plus les vraies erreurs ([TOOL] Erreur / [ERREUR], jamais masquées). Pour
# tout réafficher (debug) : G1_VERBOSE_LOGS=1.
_VERBOSE_LOGS = os.environ.get('G1_VERBOSE_LOGS', '0') == '1'


def _vprint(*args, **kwargs):
    if _VERBOSE_LOGS:
        print(*args, **kwargs)
# Mode interprète (Daneel) : chaque phrase fr/zh est traduite dans l'autre langue.
TRANSLATE_MODE = _config.TRANSLATE_MODE

# Chemins IPC : définis une seule fois dans ipc.py (contrat entre processus).
# Alias locaux pour garder la lecture du fichier inchangée.
_RESPONDING_FLAG  = ipc.RESPONDING_FLAG
# Verrou d'appel d'assistance : tant qu'il existe, l'IA n'écoute plus (micro non
# envoyé) et ne parle plus (audio non joué) — un humain gère l'échange.
_AI_PAUSED_FLAG   = ipc.AI_PAUSED_FLAG
from robot import call_audio as _call_audio   # pont audio de l'appel (micro/HP robot)
_FACE_STATE_FILE  = ipc.FACE_ID_STATE
_FACE_STALE_SECS  = 5.0

# Coupure du micro en l'absence de visage détecté (voir send_audio_loop) — ne
# bloque que le DÉMARRAGE d'une écoute, jamais une conversation déjà engagée.
# Fail-open si face_id est indisponible ou périmé (Thor injoignable,
# vision_server down...) : mieux vaut un micro actif à tort qu'un robot muet à
# cause d'une panne vision annexe.
#
# La fenêtre "conversation en cours" part de _last_voice_activity, alimentée par
# le VAD du serveur (speech_started / transcription), PAS par l'envoi des chunks :
# avec MIC_RMS_THRESHOLD=0 (cas par défaut), le micro envoie en permanence, donc
# une fenêtre basée sur l'envoi se renouvelait à chaque chunk et le micro ne se
# fermait plus jamais. Fenêtre large : une phrase longue ne redéclenche pas
# forcément speech_started, et couper en plein milieu serait pire que garder le
# micro ouvert quelques secondes de trop.
_MIC_PRESENCE_GRACE_S = 12.0
_last_voice_activity  = 0.0   # dernier signe de parole réelle (VAD serveur)


async def _maybe_wake_dormant_tools(ws, transcript: str):
    """Détection par mot-clé (PAS une décision du LLM — simple scan texte côté
    serveur) : si un groupe de tools endormis correspond à ce que vient de
    dire le visiteur, le réveille pour le reste de la session. Voir
    DORMANT_GROUPS_IINTERIM (config.py) et wake_tool_group (agent/session.py).
    No-op hors iinterim (le dict est vide dans ce cas).
    \\b (limite de mot) plutôt qu'un simple "contient" : un mot-clé court comme
    "rer" matchait sinon à l'intérieur d'un mot sans rapport (ex. "je
    préférerais" contient "rer") — trouvé par simulation le 2026-11-12."""
    if _config.ROBOT_MODE != "iinterim" or not transcript:
        return
    low = transcript.lower()
    woke = False
    for group_name, group in _config.DORMANT_GROUPS_IINTERIM.items():
        if any(re.search(r'\b' + re.escape(kw) + r'\b', low) for kw in group["keywords"]):
            if await wake_tool_group(ws, group_name):
                woke = True
    return woke


def _read_presence() -> bool:
    try:
        with open(_FACE_STATE_FILE) as f:
            state = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return False   # pas d'info visage → micro fermé (le clavier reste utilisable)
    if time.time() - state.get('ts', 0) > _FACE_STALE_SECS:
        return False
    return bool(state.get('faces'))


# send_audio_loop appelle _someone_present() à chaque chunk micro (20 ms, soit
# ~50 fois/s) : sans cache, face_id_state.json (embeddings 512-d inclus) était
# relu et décodé à chaque fois sur la boucle asyncio : on le lit au plus toutes
# les 0,5 s (invisible face aux MIC_PRESENCE_HOLD_S de maintien).
_PRESENCE_CACHE_S = 0.5
_last_presence_read = 0.0


# Mémoire de présence : la détection de visage décroche d'une image à l'autre
# (visage juste sous MIN_FACE_HEIGHT_PX, tête tournée…) — sans elle, le micro
# s'ouvrait et se fermait en boucle et le visiteur ne pouvait pas commencer à
# parler (constaté le 2026-11-17). On considère la personne présente tant qu'un
# visage a été vu dans les config.MIC_PRESENCE_HOLD_S dernières secondes.
_last_face_seen = 0.0
_last_real_speech = 0.0


def _someone_present() -> bool:
    global _last_presence_read, _last_face_seen
    now = time.time()
    if now - _last_presence_read >= _PRESENCE_CACHE_S:
        _last_presence_read = now
        if _read_presence():
            _last_face_seen = now
    return now - _last_face_seen < _config.MIC_PRESENCE_HOLD_S


# ── Briques communes aux boucles d'injection (rps, texte, chute, feu, QR,
#    salutation) ──────────────────────────────────────────────────────────────
# Une réponse est en cours de génération côté OpenAI (entre response.created et
# response.done) — mis à jour par receive_events_loop. Pendant ce temps, un
# nouveau response.create est rejeté (« conversation_already_has_active_response »)
# et le message injecté est perdu : _wait_until_silent attend aussi la fin.
_resp_active = False


async def _wait_until_silent(max_wait_s: float, step: float = 0.5) -> None:
    """Attend que le robot ait fini sa phrase en cours (flag RESPONDING) ET que
    la réponse en préparation soit terminée, au plus max_wait_s. Sans ça,
    response.create est rejeté par l'API et le message injecté est perdu."""
    for _ in range(round(max_wait_s / step)):
        if not os.path.exists(_RESPONDING_FLAG) and not _resp_active:
            return
        await asyncio.sleep(step)


def _consume_state(path: str, stale_s: float = None):
    """Lit PUIS supprime un fichier d'état JSON déposé par un autre processus.
    None s'il est absent, illisible, ou plus vieux que stale_s secondes
    (résidu d'un crash précédent)."""
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            state = json.load(f)
        os.remove(path)
    except (OSError, ValueError):   # FileNotFoundError, JSONDecodeError…
        return None
    if stale_s is not None and time.time() - state.get('ts', 0) > stale_s:
        return None
    return state


async def _inject_user_message(ws, text: str, instructions: str = None,
                               respond: bool = True) -> None:
    """Injecte `text` comme un message utilisateur puis (si respond) demande
    une réponse, avec des instructions forcées si fournies."""
    await ws.send(json.dumps({
        'type': 'conversation.item.create',
        'item': {'type': 'message', 'role': 'user',
                 'content': [{'type': 'input_text', 'text': text}]},
    }))
    if respond:
        msg = {'type': 'response.create'}
        if instructions:
            msg['response'] = {'instructions': instructions}
        await ws.send(json.dumps(msg))
_RPS_GO_SIGNAL    = ipc.RPS_GO
_RPS_GO_LEAD      = 0.1   # avance (s) sur la fin du TTS — compense le mouvement des doigts
_FALL_STATE_FILE  = ipc.FALL_STATE
_FALL_STALE_SECS  = 15.0  # au-delà : résidu d'un crash, on ignore
_FIRE_STATE_FILE  = ipc.FIRE_STATE
_FIRE_STALE_SECS  = 15.0
_QR_STATE_FILE    = ipc.QR_STATE
_QR_STALE_SECS    = 15.0

# Tools qui nécessitent une instruction forcée dans response.create
_TOOL_INSTRUCTIONS = {
    'demarrer_pfc': 'Dis exactement et uniquement ce texte, mot pour mot, avec enthousiasme : "3 ! 2 ! 1 ! Go !"',
}

# Analyse de texte sans état pour les réflexes : voir agent/text_analysis.py.
from agent.text_analysis import (  # noqa: E402
    _extract_named_choices, _looks_like_yes_no, _asks_transport, _asks_body_state,
    _proposes_assistance, _looks_fallback, _detect_lang, _LANG_NAMES,
    _translation_target, _in_wrong_lang,
)


async def _interpreter_response(ws, text):
    """Déclenche une réponse interprète pour un texte donné (voix ou clavier) :
    response.create AVEC l'instruction de traduction (éphémère, PAS injectée dans
    l'historique — une injection en français polluerait le contexte et ferait
    répondre le modèle en français). Sans cette instruction (create_response=False),
    le modèle "mini" répondrait dans la langue d'entrée au lieu de traduire.
    Autre langue (ex. anglais) → réponse normale dans sa langue."""
    lang = _detect_lang(text)
    tgt = _translation_target(lang)
    if tgt:
        globals()['_last_detected_lang'] = lang
        globals()['_turn_src'] = lang
        globals()['_turn_tgt'] = tgt
        globals()['_turn_retried'] = 0
        nom_src = _LANG_NAMES.get(lang, lang)
        nom_tgt = _LANG_NAMES.get(tgt, tgt)
        await ws.send(json.dumps({
            'type': 'response.create',
            'response': {'instructions':
                f"INTERPRÈTE — l'interlocuteur vient de parler en {nom_src}. "
                f"Traduis son message en {nom_tgt} UNIQUEMENT : la traduction seule, "
                f"fidèle et complète, sans commentaire, sans question, et JAMAIS en {nom_src}."},
        }))
    elif lang and lang not in ('fr', 'zh'):
        # Autre langue (anglais…) : le modèle traduisait quand même en chinois
        # (essai du 2026-11-18) malgré le prompt — on lui dit explicitement de
        # répondre normalement dans cette langue.
        nom = _LANG_NAMES.get(lang, lang)
        await ws.send(json.dumps({
            'type': 'response.create',
            'response': {'instructions':
                f"L'interlocuteur parle {nom} (ni français ni chinois) : NE TRADUIS PAS. "
                f"Réponds-lui normalement, courtoisement, en {nom}."},
        }))
    else:
        await ws.send(json.dumps({'type': 'response.create'}))


_last_detected_lang = None   # pour n'injecter l'instruction qu'au CHANGEMENT de langue
_turn_src = None             # interprète : langue d'entrée du tour courant
_turn_tgt = None             # interprète : langue cible du tour courant (garde-fou)
_turn_retried = 0            # nombre de regénérations du tour (max 1), interprète ET mode normal
_turn_user_lang = None       # langue détectée du tour courant (garde-fou hors interprète)
_last_user_text = ""         # dernière phrase du visiteur → motif de l'écran d'assistance
_assist_confirm_shown = False  # évite de réafficher l'écran d'assistance en boucle
_q_start = None              # horodatage de la question en cours (mesure de latence)
_speech_started_ts = None    # horodatage du dernier VAD speech_started (diagnostic latence transcription)
_fallback_turn = False       # ce tour a-t-il basculé en recherche web (fallback IA) ?
_body_state_turn = False     # ce tour répond à une question sur l'état physique du robot
                              # (etat_de_mon_corps) → pas de réflexe assistance dessus
_greeting_turn = False       # ce tour est la salutation proactive à un inconnu
                              # (face_greeting_loop) → pas de boutons Oui/Non dessus
_turn_tool_calls = []        # tool_calls du tour en cours ({"name","args","status"}),
                              # accumulés pour _analytics.log_turn (dataset fine-tuning) ;
                              # reset à chaque nouvelle transcription utilisateur

def _response_create(tool_name=None):
    msg = {'type': 'response.create'}
    led.reflechit() 
    if tool_name and tool_name in _TOOL_INSTRUCTIONS:
        msg['response'] = {'instructions': _TOOL_INSTRUCTIONS[tool_name]}
    return msg

# ── Transcriptions fantômes ───────────────────────────────────────────────────
# Sur du bruit ou l'écho de sa propre voix, la transcription invente souvent un
# mot isolé. Ignoré s'il arrive peu après la fin de parole du robot ; les
# formules typiques de sous-titres sont ignorées toujours. « oui »/« non » ne
# sont JAMAIS filtrés (vraies réponses courtes).
_PHANTOM_WORDS = {"bonjour", "d'accord", "ok", "okay", "merci", "euh", "hum", "hmm",
                  "ah", "oh", "bon", "voilà", "salut", "bye"}
_PHANTOM_ALWAYS = ("sous-titr", "merci d'avoir regardé", "abonnez-vous")
_PHANTOM_WINDOW_S = 6.0
_drop_resp = False   # réponse en cours à jeter (déclenchée par un fantôme)


# Ce que le visiteur a réellement dit ou tapé (derniers tours) : signaler_visiteur
# n'envoie un SMS que si le nom y figure — le modèle inventait parfois un nom.
_recent_user_texts = collections.deque(maxlen=15)


def _norm(txt: str) -> str:
    import unicodedata
    txt = unicodedata.normalize('NFKD', txt.lower())
    return ''.join(c for c in txt if not unicodedata.combining(c))


def _name_was_said(nom: str) -> bool:
    """Vrai si au moins un mot du nom (≥ 3 lettres) a été dit par le visiteur."""
    entendu = _norm(' '.join(_recent_user_texts))
    mots = [m for m in re.findall(r"\w+", _norm(nom)) if len(m) >= 3]
    return any(re.search(r'\b' + re.escape(m) + r'\b', entendu) for m in mots)


_OUI = re.compile(r"\b(oui|ouais|d'accord|ok|okay|vas-y|allez-y|volontiers|bien s[uû]r|"
                  r"je veux bien|avec plaisir|s'il vous pla[iî]t|exactement|c'est [cç]a|parfait)\b", re.I)


_ASKS_KNOWN = re.compile(r"\b(tu|vous) (me|nous) (connai|reconnai)|qui (suis-je|je suis)|"
                         r"tu sais qui (je suis|c'est)|tu te souviens de moi", re.I)


# Rappels joints à CHAQUE phrase transmise au modèle : le modèle « mini » oublie
# les consignes générales du prompt (essai du 2026-11-19 : question d'accueil
# reposée 14 fois en 3 min, nom demandé à Anne pourtant reconnue).
_accueil_asked_at = 0.0
_dit_inscrit_at = 0.0          # dernière fois qu'un visiteur a dit « déjà inscrit »
_last_user_speech_at = 0.0     # dernière phrase entendue — bloque le changement de visiteur
_DIT_INSCRIT = re.compile(r"d[ée]j[aà]\s+(inscrit|enregistr)|suis\s+inscrit|inscrit\s+chez\s+vous", re.I)
_identified = (None, 0.0, '')  # (prénom nom, heure, fiche) trouvé par chercher_interimaire / verifier_visage
_filieres_asked_at = 0.0     # dernière fois que le robot a énuméré les 3 filières


def _visible_faces():
    """(prénoms connus, nombre d'inconnus) visibles en ce moment (état < 3 s)."""
    try:
        with open(_FACE_STATE_FILE) as f:
            st = json.load(f)
        if time.time() - st.get('ts', 0) > 3:
            return [], 0
        faces = st.get('faces', [])
        connus = sorted({x['name'] for x in faces if x.get('name', 'Inconnu') != 'Inconnu'})
        return connus, sum(1 for x in faces if x.get('name', 'Inconnu') == 'Inconnu')
    except (OSError, ValueError):
        return [], 0


def _turn_reminders() -> str:
    now, out = time.time(), ["Réponds en 1 ou 2 phrases courtes, pas plus."]
    if _config.ROBOT_MODE == "iinterim":
        out.append("Suis l'arbre d'accueil du prompt sans mélanger les branches (mission ≠ rendez-vous). "
                   "Ne conclus jamais « pas dans nos filières » sur un seul mot douteux : fais d'abord confirmer.")
    qui, t_id, fiche = _identified
    if _config.ROBOT_MODE == "iinterim" and now - _dit_inscrit_at < 300 and not (qui and now - t_id < 600):
        out.append("Il dit être DÉJÀ INSCRIT : avant toute autre étape (filière, diplômes…), demande son "
                   "prénom ET son nom, puis appelle chercher_interimaire. Sa fiche te dira ses formations : "
                   "ne lui pose pas les questions dont la fiche donne la réponse.")

    if qui and now - t_id < 600:
        out.append(f"Visiteur identifié : {qui} (déjà inscrit). Ne redemande JAMAIS son nom ni sa date de naissance. "
                   + (f"Sa fiche : {fiche} Pour toute question sur SES formations ou SON badge, réponds avec "
                      f"cette fiche (à renouveler → oriente vers Samy ou le service formation), sans autre outil. "
                      if fiche else "")
                   + "S'il n'a pas encore été prévenu, propose de prévenir Samy.")
    if _config.ROBOT_MODE == "iinterim" and now - _filieres_asked_at < 120:
        out.append("Tu viens de proposer les filières : un mot qui ressemble à l'une d'elles est cette "
                   "filière (« fermier », « infirmière », « en fermier » → Soins infirmiers ; « sûr », "
                   "« sécurité aéroport » → Sûreté aéroportuaire ; « poids », « chauffeur », « bus » → "
                   "Conduite Poids Lourd ou bus). Confirme-la, puis enchaîne sur l'étape suivante de l'arbre "
                   "(diplômes à jour ? puis nom et prénom, puis prévenir Samy) — ne saute aucune étape.")
    # Qui est devant la caméra MAINTENANT (et non le dernier salué : le prénom
    # restait collé 5 min et Nael se faisait appeler Guillaume — 2026-11-19).
    connus, inconnus = _visible_faces()
    if len(connus) + inconnus > 1:
        out.append("Plusieurs personnes sont devant toi" + (f" (dont {', '.join(connus)})" if connus else "")
                   + " : ne suppose pas qui parle, n'utilise un prénom que si la personne s'identifie.")
    elif connus and _config.ROBOT_MODE == "iinterim":
        name = connus[0]
        out.append(f"La personne devant toi est {name}, reconnue : ne lui demande PAS son nom ; là où il faut un nom (chercher_rdv_personne, signaler_visiteur), utilise directement « {name} ».")
    elif inconnus:
        out.append("La personne devant toi n'est pas reconnue : n'utilise aucun prénom qu'elle ne t'a pas donné.")
    if now - _accueil_asked_at < 300 and _config.ROBOT_MODE == "iinterim":
        out.append("Tu as DÉJÀ posé la question rendez-vous / inscription / mission : ne la repose pas. "
                   "Si cette phrase est clairement dite à quelqu'un d'autre (conversation entre visiteurs), réponds uniquement « … » ; "
                   "si elle peut t'être adressée mais semble déformée, devine le sens ou demande confirmation. "
                   "Un prénom entendu dans une conversation n'est pas un nouveau visiteur.")
    return " [Rappel : " + " ".join(out) + "]"


# ── Enregistrement de diagnostic (G1_MIC_DEBUG=1) ─────────────────────────────
# Écrit dans ~/g1_mic_debug.wav (hors /tmp : survit à un redémarrage) l'audio EXACT envoyé à OpenAI (après seuil et
# pré-roll), 10 min max, écrasé à chaque lancement. Désactivé par défaut :
# c'est un enregistrement des visiteurs, à réserver aux essais.
_DEBUG_WAV = None
if os.environ.get('G1_MIC_DEBUG') == '1':
    import wave as _wave
    _DEBUG_WAV = _wave.open(os.path.expanduser('~/g1_mic_debug.wav'), 'wb')
    _DEBUG_WAV.setnchannels(1); _DEBUG_WAV.setsampwidth(2); _DEBUG_WAV.setframerate(24000)
    print('[MICRO] Diagnostic : audio envoyé enregistré dans ~/g1_mic_debug.wav')
_debug_frames = 0


def _debug_rec(samples) -> None:
    global _DEBUG_WAV, _debug_frames
    if _DEBUG_WAV is None:
        return
    try:
        _DEBUG_WAV.writeframes(samples.tobytes())
        _debug_frames += len(samples)
        if _debug_frames > 24000 * 600:
            _DEBUG_WAV.close(); _DEBUG_WAV = None
    except Exception:
        _DEBUG_WAV = None


def _consent_given(args: dict) -> bool:
    """SMS à Samy : il faut un oui dans la DERNIÈRE phrase du visiteur. Exception :
    le flux badge (accord implicite, voir le prompt)."""
    if 'badge' in (args.get('message') or '').lower():
        return True
    return bool(_OUI.search(_last_user_text.replace('’', "'")))


def _is_phantom(transcript: str) -> bool:
    low = transcript.lower().strip()
    if any(p in low for p in _PHANTOM_ALWAYS):
        return True
    mot = re.sub(r"[^\w']+", " ", low.replace("’", "'")).strip()
    if mot not in _PHANTOM_WORDS:
        return False
    try:
        with open(ipc.LAST_CONVERSATION_END) as f:
            return time.time() - float(f.read()) < _PHANTOM_WINDOW_S
    except (OSError, ValueError):
        return False


def _set_responding(state: bool):
    if state:
        open(_RESPONDING_FLAG, 'w').close()
    else:
        try:
            os.remove(_RESPONDING_FLAG)
        except FileNotFoundError:
            pass
        with open(ipc.LAST_CONVERSATION_END, 'w') as f:
            f.write(str(time.time()))


# ── Salut automatique garanti par le CODE ─────────────────────────────────────
# Le modèle (mini) est surchargé de contexte et oublie parfois d'appeler le geste.
# Dès que le robot DIT bonjour/au revoir, on lance le geste 'saluer' nous-mêmes —
# fiable quel que soit le contexte. Anti-doublon partagé avec face_greeting_loop.
_GREETING_WORDS = ('bonjour', 'bonsoir', 'coucou', 'bienvenue', 'salut',
                   'au revoir', 'au plaisir', 'bonne journée', 'à bientôt',
                   'à très vite', 'enchanté')
_CONGRATS_WORDS = ('félicitation', 'bravo', 'bien joué', 'chapeau', 'hourra',
                   'youpi', 'bonne nouvelle', 'quelle réussite', 'super nouvelle')
_last_gesture = {}              # geste → dernier timestamp (anti-doublon par geste)
_gesture_lock = threading.Lock()
_suppress_gestures_until = 0.0  # timestamp : gestes bloqués pendant scan billet


def _fire_gesture(geste: str, min_gap: float = 6.0) -> bool:
    """Lance un geste (thread), au plus une fois toutes les min_gap s par type de geste."""
    if time.time() < _suppress_gestures_until:
        return False
    with _gesture_lock:
        if time.time() - _last_gesture.get(geste, 0.0) < min_gap:
            return False
        _last_gesture[geste] = time.time()
    threading.Thread(target=execute_gesture, args=(geste,), daemon=True).start()
    return True


def _greet_now() -> bool:
    return _fire_gesture('saluer', min_gap=60.0)


def _maybe_reflex_gesture(text: str):
    """Gestes réflexes garantis par le CODE (le modèle surchargé les oublie) :
    salut quand le robot dit bonjour/au revoir, applaudissements quand il félicite."""
    low = (text or '').lower()
    _visage.reaction(text)                 # expression brève du visage (désolé, content)
    if any(w in low for w in _GREETING_WORDS):
        _fire_gesture('saluer', min_gap=60.0)
    elif any(w in low for w in _CONGRATS_WORDS):
        _fire_gesture('applaudir')

from agent import denoise as _denoise
from robot import thor_mic as _thor_mic
MICRO_INDEX, MICRO_SR = find_microphone()


async def send_audio_loop(ws):
    """Capture micro en continu. Si le micro est indisponible (débranché,
    erreur PortAudio...), NE PLANTE PAS le reste de l'agent : asyncio.gather()
    annulerait toutes les autres boucles (clavier, vision...) si cette
    exception remontait. On tente une seule fois puis on abandonne
    proprement (pas de retry qui spamme les logs) — le clavier
    (text_input_loop) reste utilisable sans micro."""
    loop = asyncio.get_event_loop()
    q = asyncio.Queue()
    # État du seuil à hystérésis (voir commentaire dans cb) — mutable via liste
    # pour rester modifiable depuis la closure du callback (thread audio).
    _gate = {'open': False, 'last_above': 0.0}
    _HANGOVER_S = 0.5  # garde le micro ouvert 500ms après le dernier son fort
    # Après la fin de la parole, on envoie encore ce délai de SILENCE NUMÉRIQUE
    # (zéros) : le VAD serveur a besoin d'entendre le silence qui suit une phrase
    # pour la clore. Sans lui (essai voix du 2026-11-18), aucune phrase n'était
    # transcrite tant qu'un bruit fort ne rouvrait pas le micro — jusqu'à 236 s.
    _TRAILING_SILENCE_S = 3.0
    _preroll = collections.deque(maxlen=20)   # 20 × 20 ms = 0,4 s avant l'ouverture du seuil

    # Dernier passage du callback micro : il tourne 50 fois/s tant que le micro
    # répond (même en silence) — s'il s'arrête alors que le flux est censé être
    # ouvert, l'Anker a été débranché (voir la reconnexion plus bas).
    _last_cb = {'t': time.time()}

    def _cb_brut(indata, frames, t, status):
        _last_cb['t'] = time.time()
        data = indata[::2] if MICRO_SR == 48000 else indata
        samples = np.clip(data * 32767 * _config.MIC_GAIN, -32768, 32767).astype(np.int16)
        # Seuil RMS À HYSTÉRÉSIS : un seuil brut (couper chaque chunk de 20ms sous
        # le seuil) découpe aussi les creux naturels DANS une phrase (entre deux
        # mots, syllabe faible) — le flux envoyé à l'API devient troué, ce qui
        # confond le VAD sémantique côté serveur et gonfle fortement le délai
        # avant transcription (observé : délais de plusieurs secondes à dizaines
        # de secondes avec un seuil brut actif). Ici, une fois qu'un son fort a
        # ouvert la porte, on la laisse ouverte _HANGOVER_S de plus avant de la
        # refermer — les creux internes à une phrase ne coupent plus rien, seul
        # un silence VRAIMENT prolongé (entre phrases, bruit de fond permanent)
        # reste filtré. 0 = désactivé.
        if _config.MIC_RMS_THRESHOLD > 0:
            rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
            now = time.time()
            if rms >= _config.MIC_RMS_THRESHOLD:
                if not _gate['open']:
                    # Pré-roll : la 1re syllabe, plus douce, reste sous le seuil et
                    # était perdue (« inscription » transcrit « action », « question »…
                    # le 2026-11-19). On renvoie les 0,4 s qui précèdent l'ouverture.
                    for prev in _preroll:
                        loop.call_soon_threadsafe(q.put_nowait, prev)
                    _preroll.clear()
                _gate['open'] = True
                _gate['last_above'] = now
            elif now - _gate['last_above'] > _HANGOVER_S:
                _gate['open'] = False
            if not _gate['open']:
                _preroll.append(samples.tobytes())
                if now - _gate['last_above'] > _TRAILING_SILENCE_S:
                    return
                samples = np.zeros_like(samples)   # silence propre : clôt la phrase côté serveur
        # Tap non intrusif pour la vérification du locuteur (agent/speaker_verify.py)
        # — copie du même audio envoyé à OpenAI juste en dessous, jamais modifié ici.
        # Protégé par try/except : une erreur dans ce module ne doit jamais remonter
        # dans ce callback temps réel (thread audio de sounddevice).
        try:
            _speaker_verify.push_audio(samples.tobytes(),
                                        MICRO_SR // 2 if MICRO_SR == 48000 else MICRO_SR)
        except Exception:
            pass
        _debug_rec(samples)
        loop.call_soon_threadsafe(q.put_nowait, samples.tobytes())

    # ── Filtre anti-bruit (agent/denoise.py, DeepFilterNet 3) ────────────────
    # ~4 ms de calcul par 10 ms de son sur l'Orin : trop lourd pour le callback
    # temps réel (risque de coupures). Le callback dépose donc le bloc brut dans
    # une file, un thread le filtre puis appelle _cb_brut (seuil, pré-roll, envoi
    # inchangés). Sans modèle, MIC_DENOISE=0 ou micro pas en 48 kHz : chemin
    # direct comme avant. Si le thread prend du retard, on saute des blocs
    # plutôt que d'accumuler du délai.
    _dn = _denoise.get_denoiser()
    if _dn is not None:
        _dn.reset()
    _dn_q = queue.Queue(maxsize=25)        # 25 × 20 ms = 0,5 s de marge
    _dn_stop = threading.Event()

    def _dn_worker():
        while not _dn_stop.is_set():
            try:
                bloc = _dn_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                propre = _dn.process(bloc[:, 0]).reshape(-1, 1)
            except Exception as e:
                print(f'[MICRO] Erreur du filtre anti-bruit ({e}) : bloc envoyé brut.')
                propre = bloc
            _cb_brut(propre, len(propre), None, None)

    if _dn is not None:
        threading.Thread(target=_dn_worker, daemon=True, name='micro-antibruit').start()

    def cb(indata, frames, t, status):
        if _dn is not None and MICRO_SR == _denoise.SR:
            _last_cb['t'] = time.time()
            try:
                _dn_q.put_nowait(indata.copy())
            except queue.Full:
                pass
            return
        _cb_brut(indata, frames, t, status)

    # Retry court : à la reconnexion WS, cette boucle repart de zéro et retente
    # d'ouvrir le micro pendant que l'ancien flux (connexion précédente) finit
    # tout juste de se libérer côté ALSA (device exclusif) — sans retry, cette
    # race condition désactivait le micro pour le reste de la session.
    async def _ouvrir(essais):
        """Ouvre le micro (index recherché à chaque fois : il change quand l'Anker
        est rebranché). None si impossible."""
        global MICRO_INDEX, MICRO_SR
        derniere_erreur = None
        for attempt in range(essais):
            try:
                if _thor_mic.actif() and not _thor_mic.en_panne():
                    # Caméra Ugreen du Thor (robot/thor_mic.py), même callback que l'Anker.
                    # En panne → l'Anker ci-dessous pendant 60 s.
                    MICRO_INDEX, MICRO_SR = None, _thor_mic.SR
                    s = _thor_mic.ThorMicStream(callback=cb)
                    if attempt == 0:
                        print('[MICRO] Source : micro de la caméra Ugreen (Thor).')
                else:
                    MICRO_INDEX, MICRO_SR = find_microphone()
                    s = sd.InputStream(samplerate=MICRO_SR, channels=1, dtype='float32',
                                       device=MICRO_INDEX, blocksize=int(MICRO_SR * 0.02),
                                       callback=cb)
                s.start()
                _last_cb['t'] = time.time()
                return s
            except Exception as e:
                derniere_erreur = e
                await asyncio.sleep(0.5)
        print(f'[MICRO] Indisponible ({derniere_erreur}) — nouvel essai toutes les 3 s '
              f'(le clavier reste utilisable).')
        return None

    stream = await _ouvrir(4)
    _stream_open = False
    if stream is not None:
        # Fermé au démarrage : il ne s'ouvre qu'à l'arrivée d'un visage proche.
        try:
            stream.stop()
        except Exception:
            pass
        print('[MICRO] Prêt — fermé jusqu\'à ce qu\'un visage proche soit détecté.')
    _retry_at = 0.0
    try:
        while True:
            # Timeout : quand le flux est fermé, plus aucun chunk n'arrive, il faut
            # quand même réévaluer la présence pour le rouvrir.
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=0.5)
            except asyncio.TimeoutError:
                chunk = None
            now = time.time()

            # ── Reconnexion de l'Anker ──────────────────────────────────────────
            # Micro absent, ou plus aucun callback depuis 3 s alors qu'il est censé
            # être ouvert (Anker débranché) : on réinitialise l'audio (PortAudio ne
            # voit un rebranchement qu'à sa réinitialisation) et on réessaie toutes
            # les 3 s. La sortie (robot/audio.py) se rouvre d'elle-même au son suivant.
            if stream is None or (_stream_open and now - _last_cb['t'] > 3.0):
                if stream is not None:
                    print('[MICRO] Plus aucun son du micro (Anker débranché ?) — '
                          'réinitialisation audio…')
                    try:
                        stream.abort()
                        stream.close()
                    except Exception:
                        pass
                    stream = None
                if now >= _retry_at:
                    _retry_at = now + 3.0
                    reset_audio()
                    stream = await _ouvrir(1)
                    _stream_open = stream is not None
                    if stream is not None:
                        print('[MICRO] Micro retrouvé — flux rouvert.')
                continue
            # La parole ne prolonge PLUS l'ouverture (2026-11-18) : chaque bruit pris
            # pour une phrase relançait la fenêtre de 12 s et le micro restait ouvert
            # sans personne devant. Seul un visage proche (≥ MIN_FACE_HEIGHT_PX côté
            # Thor) le garde ouvert, MIC_PRESENCE_HOLD_S après le dernier vu.
            # Seul l'appel d'assistance garde le micro ouvert sans visage (le
            # micro sert alors à l'appel). Le robot qui parle ne compte plus :
            # sans visage, le micro se ferme (demande du 2026-11-18).
            present = os.path.exists(_AI_PAUSED_FLAG) or _someone_present()
            if not present and _stream_open:
                # Personne devant la caméra et pas de conversation : on ferme vraiment
                # le flux ALSA (le micro n'est plus ouvert, pas seulement ignoré).
                try:
                    stream.stop()
                except Exception:
                    pass
                _stream_open = False
                print('[MICRO] Fermé — aucune personne détectée devant la caméra.')
            elif present and not _stream_open:
                try:
                    stream.start()
                except Exception:
                    stream = None      # Anker débranché micro fermé → reconnexion au tour suivant
                    continue
                _last_cb['t'] = time.time()
                _stream_open = True
                print('[MICRO] Ouvert — présence détectée.')
            if chunk is None:
                continue
            if os.path.exists(_RESPONDING_FLAG):
                continue
            if os.path.exists(_AI_PAUSED_FLAG):
                # Appel d'assistance en cours : l'IA n'écoute pas, mais le chunk
                # n'est pas perdu — il alimente l'appel si celui-ci passe par le
                # micro du robot (sans ouvrir un 2e flux sur le même micro ALSA).
                _call_audio.push_mic(chunk)
                continue
            await ws.send(json.dumps({
                'type': 'input_audio_buffer.append',
                'audio': base64.b64encode(chunk).decode()
            }))
    finally:
        _dn_stop.set()
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


async def _flush_results(ws, results):
    """Envoie un batch de résultats de tools + un seul response.create.
    Si un tool du batch exige une instruction forcée (ex: compte à rebours PFC),
    elle est appliquée quelle que soit sa position dans le batch."""
    for cid, name, result in results:
        await ws.send(json.dumps({
            'type': 'conversation.item.create',
            'item': {'type': 'function_call_output', 'call_id': cid, 'output': result}
        }))
    forced = next((n for _, n, _ in results if n in _TOOL_INSTRUCTIONS), None)
    await ws.send(json.dumps(_response_create(forced)))
    return forced


async def receive_events_loop(ws):
    loop = asyncio.get_event_loop()

    audio_buf      = bytearray()
    text_buf       = ''
    responding     = False
    rps_go_pending = False
    _audio_playing = False   # True pendant que play_audio tourne dans l'executor
    streamed = False         # la réponse en cours est déjà lue en flux (Anker)
    globals()['_resp_active'] = False   # nouvelle connexion : aucune réponse en cours
    choix_appele   = False   # True si proposer_choix a été appelé pendant ce tour

    # État multi-tools : keyed par call_id (corrige la corruption scalaire)
    _calls   = {}   # call_id → {'name': str, 'args': str}   — en cours de streaming
    _results = []   # [(call_id, name, result)]               — prêts, batch courant
    _queued  = []   # [(call_id, name, result)]               — différés (robot parlait)

    # Nouvelle connexion OpenAI = conversation vide : aucun visiteur n'y est
    # chargé, face_greeting_loop rechargera la fiche de celui qui est devant.
    _visitors.on_new_session()
    globals()['_identified'] = (None, 0.0, '')   # nouvelle session : aucune fiche héritée
    globals()['_dit_inscrit_at'] = 0.0

    # Statut "écoute" poussé dès la connexion — sans ça, rien n'indique au
    # visiteur que le robot écoute avant la toute première réponse complète,
    # ce qui pousse à répéter sa phrase (et confond le VAD sémantique en
    # retour, cf. délais de 70-90s observés en début de session).
    led.ecoute()
    if _TABLET_AVAILABLE:
        push_status("ecoute")

    async for raw in ws:
        e = json.loads(raw)
        t = e.get('type', '')

        if t == 'input_audio_buffer.speech_started':
            _vprint('[Toi] Parle...')
            # Retour visuel immédiat : LED "entend" (orange) dès que le VAD détecte
            # une voix, distinct de "ecoute" (bleu, attente passive) et "reflechit"
            # (vert, une fois la phrase finie) — confirme au visiteur que le robot
            # l'entend en temps réel, pas seulement après coup. Pas de push_status
            # tablette ici : le frontend n'a pas de style dédié pour ce 4e état.
            led.entend()
            # Horodatage du dernier segment de parole détecté par le VAD — sert à
            # mesurer le délai jusqu'à la transcription (diagnostic latence, pas
            # utilisé ailleurs). Écrasé à chaque détection : le VAD peut se
            # redéclencher plusieurs fois sur une même phrase (pauses courtes).
            globals()['_speech_started_ts'] = time.time()
            # Quelqu'un parle vraiment → maintient le micro ouvert même si la
            # caméra ne voit plus de visage (voir _MIC_PRESENCE_GRACE_S).
            globals()['_last_voice_activity'] = time.time()
            # Pas de barge-in : le robot doit finir sa phrase avant de réécouter.
            # Le micro n'envoie déjà rien pendant qu'il parle (_RESPONDING_FLAG,
            # send_audio_loop) — cet event ne peut donc venir que d'audio envoyé
            # juste avant qu'il commence à répondre ; on ne coupe plus dessus.

        elif t == 'conversation.item.input_audio_transcription.completed':
            transcript = e.get("transcript", "")
            _sst = globals().get('_speech_started_ts')
            if not transcript.strip():
                continue   # rien de compréhensible (bruit) : pas de ligne vide, pas de réponse
            globals()['_last_user_speech_at'] = time.time()
            if _sst is not None:
                print(f'[Toi] {transcript}  (VAD→transcription : {int((time.time() - _sst) * 1000)}ms)')
            else:
                print(f'[Toi] {transcript}')
            if transcript and _is_phantom(transcript):
                # Mot isolé inventé par la transcription sur du bruit / l'écho
                # de la voix du robot (constaté le 2026-11-18 : « Bonjour. »,
                # « D'accord. », « OK. » jamais dits) : on annule la réponse
                # lancée automatiquement et on retire l'énoncé de la conversation.
                print(f'[MICRO] Ignoré (transcription fantôme) : {transcript!r}')
                if TRANSLATE_MODE:   # ailleurs aucune réponse n'est lancée avant la transcription
                    globals()['_drop_resp'] = True
                    await ws.send(json.dumps({'type': 'response.cancel'}))
                if e.get('item_id'):
                    await ws.send(json.dumps({'type': 'conversation.item.delete',
                                              'item_id': e['item_id']}))
                audio_buf.clear()
                text_buf = ''
                responding = False
                _set_responding(False)
                continue
            if transcript:
                _recent_user_texts.append(transcript)
                if _DIT_INSCRIT.search(transcript):
                    globals()['_dit_inscrit_at'] = time.time()
                _visitors.log('visiteur', transcript)
                # Ferme le micro DÈS la transcription, pas seulement au premier delta
                # audio (_set_responding(True) plus bas, idempotent) : entre la fin de
                # la transcription et le début de la réponse (1-3s de "réflexion"), le
                # micro restait ouvert — un visiteur qui reparlait dans cette fenêtre se
                # faisait transcrire et déclenchait un 2e tour pendant que le 1er était
                # encore en cours côté API ('conversation_already_has_active_response'),
                # d'où des réponses décousues/hors-sujet (deux tours mélangés dans le
                # contexte du modèle). _set_responding(False) au response.done referme
                # la boucle normalement.
                _set_responding(True)
                globals()['_last_voice_activity'] = time.time()
                globals()['_last_real_speech'] = time.time()   # phrase réelle (hors fantôme) → maintien du micro
                globals()['_last_user_text'] = transcript   # motif de l'écran d'assistance
                # Départ du chrono latence : la question est enregistrée à la FIN
                # de la réponse du robot (pour mesurer latency_ms + is_fallback).
                globals()['_q_start'] = time.time()
                globals()['_fallback_turn'] = False
                globals()['_turn_tool_calls'] = []   # nouveau tour → reset (dataset)
                # Réponse lancée plus bas, APRÈS ce réveil : les tools réveillés
                # sont déjà là (plus besoin d'annuler/relancer).
                await _maybe_wake_dormant_tools(ws, transcript)
            if transcript:
                globals()['_body_state_turn'] = not TRANSLATE_MODE and _asks_body_state(transcript)
            if transcript and not TRANSLATE_MODE and _ASKS_KNOWN.search(transcript):
                # « Tu me connais ? » : le modèle répondait « non » de mémoire alors
                # que la personne était reconnue — il doit regarder.
                await _inject_user_message(ws, (
                    "[SYSTÈME — instruction interne, n'y réponds pas] On te demande si tu "
                    "reconnais la personne : appelle d'abord identifier_personne et réponds "
                    "d'après son résultat, jamais de mémoire. Reconnue → dis son prénom (et ne "
                    "propose rien) ; inconnue → dis-le, et une fois son nom connu propose de la reconnaître à sa prochaine visite."), respond=False)
            if transcript and not TRANSLATE_MODE and _asks_body_state(transcript):
                # Le modèle répond souvent "tout va bien" de mémoire sans vérifier
                # ses capteurs — on le force à appeler etat_de_mon_corps.
                await ws.send(json.dumps({
                    'type': 'conversation.item.create',
                    'item': {'type': 'message', 'role': 'user',
                             'content': [{'type': 'input_text',
                                          'text': "[SYSTÈME — instruction interne, n'y réponds pas] "
                                                  "On te pose une question sur ton propre état physique. "
                                                  "Tu DOIS appeler le tool etat_de_mon_corps avant de "
                                                  "répondre — ne réponds JAMAIS de mémoire là-dessus. "
                                                  "Si un problème matériel est détecté (panne, capteur "
                                                  "déconnecté, erreur moteur...), signale-le simplement à "
                                                  "l'oral ; NE PROPOSE PAS d'appeler un responsable et "
                                                  "N'APPELLE PAS le tool appeler_assistance pour ça — "
                                                  "ce n'est pas un motif d'assistance visiteur."}]}
                }))
            if transcript and _TABLET_AVAILABLE:
                push_chat("user", transcript)
                _lang = _detect_lang(transcript)
                globals()['_turn_retried'] = 0
                if _lang:
                    globals()['_turn_user_lang'] = _lang
                if _lang and not TRANSLATE_MODE and _config.ROBOT_MODE != "iinterim":
                    # Accueil classique : l'interface suit la langue parlée
                    # (pas en I-Interim, qui reste toujours en français).
                    push_lang_user(_lang)
                    # Le modèle s'accroche parfois à la langue précédente : on lui
                    # force la bascule par une instruction interne (sans déclencher
                    # de réponse — elle agit sur le tour suivant).
                    if _lang != _last_detected_lang:
                        globals()['_last_detected_lang'] = _lang
                        _nom = _LANG_NAMES.get(_lang, _lang)
                        await ws.send(json.dumps({
                            'type': 'conversation.item.create',
                            'item': {'type': 'message', 'role': 'user',
                                     'content': [{'type': 'input_text',
                                                  'text': f"[SYSTÈME — instruction interne, n'y réponds pas] "
                                                          f"L'interlocuteur parle maintenant en {_nom}. "
                                                          f"Réponds en {_nom} à partir de maintenant."}]}
                        }))
                if not responding:   # pas d'overlay "Réflexion" si le robot parle déjà
                    push_status("reflechit")

            # ── INTERPRÈTE (daneel) : déclenchement manuel de la réponse ──────
            # create_response=False (session.py) : c'est NOUS qui envoyons
            # response.create, une fois la transcription arrivée, avec l'instruction
            # de traduction. Sans ça, le modèle "mini" répondrait dans la langue
            # d'entrée. L'interface tablette reste en français (équipe locale).
            if TRANSLATE_MODE and transcript:
                await _interpreter_response(ws, transcript)
            elif transcript and (_resp_active or _calls or _results or _queued):
                # Une réponse ou un tool est en cours : la phrase est ajoutée à la
                # conversation sans response.create (sinon « conversation_already_has_
                # active_response ») — la prochaine réponse (après le tool) la verra.
                await _inject_user_message(ws, f"[Le visiteur a dit pendant ta réponse : « {transcript} »]",
                                           respond=False)
            elif transcript:
                # Le modèle répond au TEXTE transcrit (gpt-transcribe), pas à sa
                # propre écoute de l'audio : essai du 2026-11-18, la transcription
                # avait « m'inscrire à l'agence » et le modèle, qui écoutait l'audio,
                # répondait « masque » et restait bloqué dessus. create_response est
                # donc à False (agent/session.py) et la réponse part d'ici.
                await _inject_user_message(ws, (
                    f"[Transcription fiable de ce que le visiteur vient de dire : « {transcript} » — "
                    f"réponds à CE texte. Un mot peut y être déformé à l'oreille (ex. « tourelle » pour "
                    f"« tour Eiffel », « masque » pour « m'inscrire ») : comprends le sens le plus "
                    f"probable dans le contexte ; demande confirmation (« Vous voulez dire … ? ») "
                    f"SEULEMENT si la phrase est vraiment douteuse — une phrase claire se traite "
                    f"directement, sans la faire répéter.]" + _turn_reminders()))

        elif t == 'response.output_audio.delta':
            _delta = base64.b64decode(e['delta'])
            audio_buf.extend(_delta)
            # Lecture en flux sur l'Anker (hors interprète, qui peut regénérer, et
            # hors appel/réponse à jeter) : le robot parle dès le 1er morceau.
            if (not TRANSLATE_MODE and not _drop_resp and usb_available()
                    and not os.path.exists(_AI_PAUSED_FLAG)):
                stream_voice(_delta)
                streamed = True
            if not responding:
                _vprint('[G1] Parle...')
                _set_responding(True)
                send_emotion("parle")
                led.parle()
                if _TABLET_AVAILABLE:
                    push_status("parle")
                choix_appele = False   # nouveau tour de parole
            responding = True

        elif t == 'response.output_audio_transcript.delta':
            text_buf += e.get('delta', '')
            # ── Garde-fou de langue (interprète daneel) ──
            # Le modèle "mini" sort parfois du rôle et répond dans la langue
            # d'entrée (ex. français → français). On le détecte dès que le
            # transcript de sortie est dans la mauvaise langue, on annule la
            # réponse et on régénère avec une instruction plus dure (1 retry
            # max par tour). Détection robuste via _detect_lang (idéogrammes).
            if TRANSLATE_MODE and _turn_tgt and _turn_retried == 0 \
                    and len(text_buf.strip()) >= 3 and _in_wrong_lang(text_buf, _turn_tgt):
                globals()['_turn_retried'] = 1
                _nom_src = _LANG_NAMES.get(_turn_src or 'fr', 'fr')
                _nom_tgt = _LANG_NAMES.get(_turn_tgt, _turn_tgt)
                print(f'[G1] Réponse en langue source ({_nom_src}) — regénération ({_nom_tgt}).')
                responding = False
                _set_responding(False)
                audio_buf.clear()
                text_buf = ''
                await ws.send(json.dumps({'type': 'response.cancel'}))
                await ws.send(json.dumps({
                    'type': 'response.create',
                    'response': {'instructions':
                        f"ERREUR DE LANGUE DÉTECTÉE — tu as commencé à répondre en {_nom_src} "
                        f"au lieu de {_nom_tgt}. Recommence : traduis UNIQUEMENT en {_nom_tgt}, "
                        f"fidèle et complet, sans préambule, sans commentaire, sans question. "
                        f"Ne commence JAMAIS en {_nom_src}."},
                }))

            # ── Même garde-fou, hors mode interprète ──
            # Le modèle "mini" dévie parfois spontanément de langue (ex. répond
            # en espagnol à une question en français) sans que la détection
            # d'entrée n'ait pu le prévoir. On compare la langue du texte en
            # cours de génération à celle du tour utilisateur ; en cas de
            # désaccord net, on annule et on régénère avec une instruction
            # dure (1 retry max par tour, comme l'interprète).
            elif not TRANSLATE_MODE and _config.ROBOT_MODE != "iinterim" \
                    and _turn_user_lang and _turn_retried == 0 \
                    and len(text_buf.strip()) >= 15:
                # (I-Interim parle toujours français : pas de bascule de langue.)
                _out_lang = _detect_lang(text_buf)
                if _out_lang and _out_lang != _turn_user_lang:
                    globals()['_turn_retried'] = 1
                    _nom = _LANG_NAMES.get(_turn_user_lang, _turn_user_lang)
                    print(f'[G1] Réponse en mauvaise langue ({_out_lang}) — regénération ({_nom}).')
                    usb_clear('voix')      # coupe le début déjà lu en flux
                    streamed = False
                    responding = False
                    _set_responding(False)
                    audio_buf.clear()
                    text_buf = ''
                    await ws.send(json.dumps({'type': 'response.cancel'}))
                    await ws.send(json.dumps({
                        'type': 'response.create',
                        'response': {'instructions':
                            f"ERREUR DE LANGUE DÉTECTÉE — recommence ta réponse UNIQUEMENT en "
                            f"{_nom}, c'est la langue que l'interlocuteur vient de parler."},
                    }))

        elif t == 'response.output_audio.done':
            if os.path.exists(_AI_PAUSED_FLAG) or _drop_resp:
                usb_clear('voix')
                streamed = False
                # Appel d'assistance en cours : on jette la réponse au lieu de la
                # jouer — l'humain parle, l'IA reste muette.
                audio_buf.clear()
                text_buf = ''
                responding = False
                _set_responding(False)
                continue
            if audio_buf and text_buf.strip().strip('.…') == '':
                # Le modèle a choisi de se taire (« … » : phrase pas pour lui).
                usb_clear('voix')
                streamed = False
                audio_buf.clear()
                text_buf = ''
                responding = False
                _set_responding(False)
                _vprint('[G1] (silence : phrase non adressée)')
                continue
            if audio_buf:
                print(f'[G1] {text_buf}')
                _visitors.log('robot', text_buf)
                if not TRANSLATE_MODE:
                    try:
                        await update_transcription_context(ws, text_buf.strip())
                    except Exception as _ex:
                        _vprint(f'[AGENT] Contexte transcripteur non mis à jour : {_ex}')
                _low = text_buf.lower()
                if 'infirmier' in _low and ('sûreté' in _low or 'surete' in _low):
                    globals()['_filieres_asked_at'] = time.time()
                if 'rendez-vous' in _low and 'inscription' in _low and 'mission' in _low:
                    globals()['_accueil_asked_at'] = time.time()
                # Télémétrie : la question du visiteur est enregistrée MAINTENANT
                # (fin de réponse) pour disposer de la latence réelle et de
                # is_fallback. best-effort — n'interrompt jamais la conversation.
                if _last_user_text and _q_start is not None:
                    try:
                        _lat = int((time.time() - _q_start) * 1000)
                        _fb = _fallback_turn or _looks_fallback(text_buf)
                        _analytics.log_question(
                            _last_user_text, _last_detected_lang or "fr",
                            latency_ms=_lat, is_fallback=_fb)
                    except Exception:
                        pass
                    # Dataset de tours (texte brut, question+tool_calls+réponse) —
                    # pour évaluer/fine-tuner le pipeline local. best-effort.
                    try:
                        _analytics.log_turn(
                            _config.ROBOT_MODE, _last_user_text, text_buf,
                            tool_calls=list(_turn_tool_calls),
                            lang=_last_detected_lang or "fr",
                            latency_ms=_lat, is_fallback=_fb)
                    except Exception:
                        pass
                    globals()['_q_start'] = None
                if text_buf and _TABLET_AVAILABLE:
                    push_chat("assistant", text_buf)
                    # Réflexes du mode accueil (assistance / boutons / gestes) —
                    # inutiles et parasites pour un interprète : désactivés en
                    # mode traduction (daneel). Les sous-titres (push_chat) eux
                    # restent actifs : phrase originale + traduction à l'écran.
                    if TRANSLATE_MODE:
                        push_choices([])
                    elif _body_state_turn:
                        # Question sur l'état physique du robot (panne CAN, moteurs,
                        # températures…) : jamais de proposition d'assistance humaine
                        # réflexe ici, même si le robot mentionne "technicien"/
                        # "responsable" — un problème matériel n'est pas un motif
                        # d'appel visiteur→staff comme un fauteuil roulant ou un
                        # bagage perdu.
                        globals()['_assist_confirm_shown'] = False
                    elif _proposes_assistance(text_buf) and not os.path.exists(_AI_PAUSED_FLAG):
                        if not _assist_confirm_shown:
                            globals()['_assist_confirm_shown'] = True
                            push_assist_confirm({
                                "motif": _last_user_text or "Demande d'assistance",
                                "langue": _last_detected_lang or "fr",
                            })
                            _vprint("[ASSIST] Écran de confirmation affiché (réflexe code).")
                    else:
                        globals()['_assist_confirm_shown'] = False
                    # Le modèle (mini) oublie souvent d'appeler proposer_choix après
                    # une question fermée malgré l'instruction dans le prompt — même
                    # classe de problème que les gestes réflexes ci-dessous : on
                    # garantit un fallback Oui/Non par le CODE s'il ne l'a pas fait.
                    if _greeting_turn:
                        # Salutation proactive à un inconnu (avec la question RDV en
                        # iinterim) : jamais de boutons Oui/Non — le visiteur répond
                        # à l'oral, les boutons seraient parasites à ce stade.
                        globals()['_greeting_turn'] = False
                    elif not choix_appele:
                        _named_choices = (_extract_named_choices(text_buf)
                                          if text_buf.strip().endswith('?') else None)
                        if _asks_transport(text_buf):
                            push_choices(choices.TRANSPORT)
                        elif _named_choices:
                            # Choix entre options NOMMÉES ("QR code ou vocal ?") —
                            # ne PAS forcer Oui/Non, ça n'aurait aucun sens ici.
                            push_choices(_named_choices)
                        else:
                            # Réponse qui n'est PAS une question fermée → on
                            # efface les boutons d'un tour précédent pour qu'ils
                            # ne traînent/réapparaissent pas au rechargement.
                            push_choices([])
                if not TRANSLATE_MODE:
                    _maybe_reflex_gesture(text_buf)   # salut/applaudissements auto par le code
                if rps_go_pending:
                    dur = len(audio_buf) / 2 / 24000.0
                    threading.Timer(max(0.0, dur - _RPS_GO_LEAD),
                                    lambda: open(_RPS_GO_SIGNAL, 'w').close()).start()
                    rps_go_pending = False
                pcm = bytes(audio_buf)
                audio_buf.clear()
                # _audio_playing positionné AVANT l'await : response.done peut
                # arriver pendant la lecture et ne touchera pas le flag.
                _audio_playing = True
                if streamed:          # déjà en lecture : on attend juste la fin
                    await loop.run_in_executor(None, wait_voice_done, len(pcm) / 2 / 24000)
                    streamed = False
                else:
                    await loop.run_in_executor(None, play_audio, pcm)
                _audio_playing = False
                send_emotion("content")
                led.ecoute()
                if _TABLET_AVAILABLE:
                    push_status("ecoute")
                text_buf = ''
                responding = False
                _set_responding(False)
                _vprint('[G1] Écoute...')

        elif t == 'response.created':
            globals()['_resp_active'] = True

        elif t == 'response.done':
            globals()['_drop_resp'] = False
            globals()['_resp_active'] = False
            globals()['_turn_tgt'] = None   # garde-fou interprète : tour terminé
            # _turn_retried n'est PAS remis à 0 ici : sinon une réponse régénérée
            # encore dans la mauvaise langue redéclenche le garde-fou indéfiniment
            # (boucle observée en pratique, sans nouvelle parole utilisateur). Le
            # seul reset légitime est sur une NOUVELLE transcription utilisateur
            # (ligne ~482) — un vrai nouveau tour, pas une régénération du même tour.
            # Ne pas retirer le flag si l'audio est encore en lecture :
            # play_audio dans l'executor s'en charge quand il termine.
            to_send = _queued + _results
            _queued.clear()
            _results.clear()
            # Ne pas rouvrir le micro (_set_responding(False)) s'il reste un résultat
            # de tool à envoyer : entre ce retrait de flag et l'envoi du prochain
            # response.create (juste en dessous), le micro captait une nouvelle
            # phrase, et comme create_response=True le serveur générait SA PROPRE
            # réponse pour ce nouveau tour en même temps que notre response.create
            # manuel du résultat de tool → collision 'conversation_already_has_
            # active_response' côté API (observé le 2026-09-30).
            if not _audio_playing and not to_send:
                responding = False
                _set_responding(False)

            if to_send:
                forced = await _flush_results(ws, to_send)
                if forced == 'demarrer_pfc':
                    rps_go_pending = True

        elif t == 'response.output_item.added':
            item = e.get('item', {})
            if item.get('type') == 'function_call':
                cid  = item.get('call_id')
                name = item.get('name')
                _calls[cid] = {'name': name, 'args': ''}
                print(f'[TOOL] Appel : {name}')

        elif t == 'response.function_call_arguments.delta':
            cid = e.get('call_id')
            if cid in _calls:
                _calls[cid]['args'] += e.get('delta', '')

        elif t == 'response.function_call_arguments.done':
            cid = e.get('call_id')
            if cid not in _calls:
                continue
            entry = _calls.pop(cid)
            name  = entry['name']
            if name == 'proposer_choix':
                choix_appele = True
            # Indicateur de chargement : un tool "lent" (carte, hôtels, web…)
            # peut prendre plusieurs secondes — on montre "Réfléchit..." pendant
            # ce temps (sauf tools d'affichage instantanés, et pas pendant que
            # le robot parle déjà).
            if _TABLET_AVAILABLE and not responding and name not in ('proposer_choix', 'definir_langue_ecran'):
                push_status("reflechit")
            # recherche_web = l'IA n'a pas la réponse en propre → ce tour est un
            # fallback (utilisé pour le taux de fallback de la télémétrie).
            if name == 'recherche_web':
                globals()['_fallback_turn'] = True
            _tool_status = "ok"
            try:
                # L'event .done porte les arguments complets — plus fiable que
                # l'accumulation des deltas
                args = json.loads(e.get('arguments') or entry['args'] or '{}')
                _vprint(f'[TOOL] Args : {args}')
                # Exécution dans un thread pool : ne bloque plus la boucle asyncio
                if name == 'signaler_visiteur' and not _consent_given(args):
                    print(f"[TOOL] signaler_visiteur refusé : pas de oui explicite (dernière phrase : {_last_user_text!r})")
                    result = ("SMS NON envoyé : le visiteur n'a pas dit oui. Repose clairement la "
                              "question « Je peux prévenir Samy de votre arrivée ? » et attends un oui.")
                    _tool_status = "error"
                elif name == 'signaler_visiteur' and not _name_was_said(args.get('nom', '')):
                    # Nom inventé par le modèle (essai du 2026-11-18 : SMS pour
                    # « Ahmed » alors que personne n'avait dit ce nom).
                    print(f"[TOOL] signaler_visiteur refusé : {args.get('nom')!r} jamais dit par le visiteur")
                    result = ("SMS NON envoyé : ce nom n'a jamais été dit par le visiteur. "
                              "Redemande-lui clairement son nom et son prénom.")
                    _tool_status = "error"
                else:
                    result = await loop.run_in_executor(
                        None, lambda n=name, a=args: call_tool(n, a)
                    )
            except Exception as ex:
                print(f'[TOOL] Erreur : {ex}')
                result = str(ex)
                _tool_status = "error"
            _res = str(result)
            if 'Inscrit : ' in _res and name in ('chercher_interimaire', 'verifier_visage'):
                _fiche = _res[_res.index('Inscrit : '):].split(' (Ne lis jamais')[0]
                _qui = _fiche[len('Inscrit : '):].split(',')[0].strip()
                globals()['_identified'] = (_qui, time.time(), _fiche[:500])
                _recent_user_texts.append(_qui)     # nom vérifié : valable pour signaler_visiteur
            elif name == 'verifier_visage' and _res.startswith('Vérifié : c\'est bien '):
                _qui = _res[len("Vérifié : c'est bien "):].split(' (')[0]
                globals()['_identified'] = (_qui, time.time(), '')
                _recent_user_texts.append(_qui)
            # Statistique : service sollicité + statut (ok/error). best-effort.
            try:
                _analytics.log_tool(name, _tool_status)
            except Exception:
                pass
            # Mémoire du visiteur : les outils qui font avancer son dossier
            # (rendez-vous trouvé, SMS à Samy…) — pas les outils d'affichage.
            if name not in _VISITOR_LOG_SKIP:
                try:
                    _a = json.dumps(locals().get('args') or {}, ensure_ascii=False)[:150]
                    _visitors.log('outil', f"{name} {_a} → {str(result)[:250]}")
                except Exception:
                    pass
            # Accumulation pour le dataset de tours (log_turn, ci-dessous à la
            # fin de la réponse) — texte brut (args), best-effort.
            try:
                _turn_tool_calls.append({
                    "name": name, "args": locals().get('args'),
                    "status": _tool_status,
                })
            except Exception:
                pass

            # Si le robot parle encore, différer ; sinon accumuler dans le batch courant.
            # Le flush réel se fait sur response.done, pas ici.
            if responding:
                _queued.append((cid, name, str(result)))
            else:
                _results.append((cid, name, str(result)))

        # Suivi des items de la conversation, pour pouvoir la vider au changement
        # de visiteur (_switch_visitor). Noms GA et bêta de l'API acceptés.
        elif t in ('conversation.item.added', 'conversation.item.created',
                   'conversation.item.done'):
            _visitors.note_item((e.get('item') or {}).get('id'))

        elif t == 'conversation.item.deleted':
            _visitors.forget_item(e.get('item_id'))

        elif t == 'error':
            print(f'[ERREUR] {e.get("error", {})}')
            try: _analytics.note_api_error()   # compteur de l'event health
            except Exception: pass


async def rps_result_loop(ws):
    """Injecte le résultat RPS dans la conversation dès que la partie se termine."""
    while True:
        await asyncio.sleep(1)
        result = _consume_state(ipc.RPS_RESULT)
        if result is None:
            continue

        r      = result.get('result', 'rate')
        player = result.get('player') or 'inconnu'
        robot  = result.get('robot', '?')
        sp     = result.get('score_player', 0)
        sr     = result.get('score_robot', 0)

        await _wait_until_silent(15)

        if r == 'rate':
            msg = (f'[RPS] Geste du joueur non détecté. '
                   f'Le robot avait joué {robot}. '
                   f'Annonce que tu n\'as pas vu son geste et propose de rejouer.')
        else:
            verdict = {
                'victoire': 'le joueur gagne, toi (le robot) tu as perdu',
                'defaite':  'toi (le robot) tu gagnes, le joueur a perdu',
                'egalite':  'égalité, personne ne gagne',
            }.get(r, r)
            msg = (f'[RPS] Toi (le robot) tu as joué {robot}, le joueur a joué {player}. '
                   f'Verdict : {verdict}. '
                   f'Score : joueur {sp} — robot {sr}. '
                   f'Annonce le résultat de façon enthousiaste et propose une revanche.')

        await _inject_user_message(ws, msg)


async def text_input_loop(ws):
    """Alternative clavier au micro : lit `input_queue` (alimentée par un
    input() terminal dans un thread dédié — voir main.py) et injecte le
    texte comme un vrai message utilisateur dans la conversation Realtime,
    exactement comme si le micro l'avait capté. Permet de discuter avec le
    robot sans micro (ou en complément), utile pour tester ou dans un
    environnement bruyant."""
    loop = asyncio.get_event_loop()
    while True:
        try:
            text = await loop.run_in_executor(None, _text_input_queue.get, True, 0.5)
        except Exception:
            await asyncio.sleep(0.1)
            continue
        if not text:
            continue

        await _wait_until_silent(30)

        _vprint(f'[TEXTE] {text}')
        _recent_user_texts.append(text)
        if _DIT_INSCRIT.search(text):
            globals()['_dit_inscrit_at'] = time.time()
        if text.strip() == _visages.CONSENT_OUI:
            _visages.mark_consent()      # seul un TOUCHER vaut accord pour enregistrer un visage
        elif text.strip() == _visages.CONSENT_NON:
            _visages.clear_consent()
        _visitors.log('visiteur', text)
        globals()['_last_user_text'] = text   # bouton « Oui » de la tablette = vrai oui (SMS)
        # Texte tapé (terminal/tablette) : mêmes réveils d'outils endormis que la
        # voix — sinon « mets du Daft Punk » tapé ne trouvait jamais Spotify. Ici
        # la réponse n'est pas encore créée : pas besoin d'annuler/relancer.
        await _maybe_wake_dormant_tools(ws, text)
        # Interprète : même déclenchement que pour la voix (traduction fr↔zh).
        await _inject_user_message(ws, text + ('' if TRANSLATE_MODE else _turn_reminders()),
                                   respond=not TRANSLATE_MODE)
        if TRANSLATE_MODE:
            await _interpreter_response(ws, text)


async def fall_alert_loop(ws):
    """Alerte proactive : détecte une chute via /tmp/fall_state.json (écrit par
    AgentToolHandler du module vision/fall_detection) et fait réagir le robot
    immédiatement. Consomme le fichier (lecture + suppression) — l'anti-spam
    (cooldown) est géré côté détecteur."""
    while True:
        await asyncio.sleep(1)
        state = _consume_state(_FALL_STATE_FILE, _FALL_STALE_SECS)
        if state is None:
            continue

        print('[FALL] Chute détectée → alerte proactive', flush=True)
        try: _analytics.log_alert("chute")
        except Exception: pass

        # Envoi de la photo de la chute par email (bloquant réseau → executor).
        # L'image a été sauvegardée par le module fall_detection dans vision/Screenshot.
        image_path = state.get('image')
        loop = asyncio.get_event_loop()
        sent = await loop.run_in_executor(
            None, lambda: send_image_email(
                image_path or '', _FALL_RECIPIENT,
                'ALERTE CHUTE — Homme à terre',
                'Le robot G1 a détecté une personne au sol. Photo en pièce jointe.'))
        print(f'[FALL] Email : {sent}', flush=True)

        # Une chute est urgente : on attend juste que le robot finisse sa phrase
        # en cours (sinon response.create est rejeté), au plus ~3s.
        await _wait_until_silent(3)

        # On force le cri d'alerte exact, puis le robot rassure.
        await _inject_user_message(
            ws,
            '[SYSTÈME URGENT] La caméra vient de détecter une personne au sol '
            '(chute probable). Une photo a été envoyée par email pour prévenir les secours.',
            instructions='Dis fort, avec urgence, exactement ces mots pour commencer : '
                         '"Homme à terre ! Homme à terre !" Puis, calmement, demande si la '
                         'personne va bien et indique que tu as prévenu quelqu\'un par email.')
        await asyncio.sleep(5)


async def fire_alert_loop(ws):
    """Alerte proactive : détecte un feu/fumée via /tmp/fire_state.json (écrit par
    AgentToolHandler du module vision/fire_detection) et fait crier le robot
    immédiatement. Consomme le fichier (lecture + suppression) — l'anti-spam
    (cooldown) est géré côté détecteur. Calqué sur fall_alert_loop."""
    while True:
        await asyncio.sleep(1)
        state = _consume_state(_FIRE_STATE_FILE, _FIRE_STALE_SECS)
        if state is None:
            continue

        event = state.get('event', 'fire')   # 'fire' ou 'smoke'
        quoi  = 'de la fumée' if event == 'smoke' else 'un départ de feu'
        print(f'[FIRE] {event} détecté → alerte proactive', flush=True)
        try: _analytics.log_alert("fumee" if event == "smoke" else "feu")
        except Exception: pass

        # Envoi de la photo de la scène par email (bloquant réseau → executor).
        image_path = state.get('image')
        loop = asyncio.get_event_loop()
        sent = await loop.run_in_executor(
            None, lambda: send_image_email(
                image_path or '', _FIRE_RECIPIENT,
                'ALERTE FEU — Départ de feu détecté',
                f'Le robot G1 a détecté {quoi}. Photo en pièce jointe.'))
        print(f'[FIRE] Email : {sent}', flush=True)

        # Un feu est urgent : on attend juste que le robot finisse sa phrase
        # en cours (sinon response.create est rejeté), au plus ~3s.
        await _wait_until_silent(3)

        # On force le cri d'alerte exact, puis le robot guide vers la sortie.
        await _inject_user_message(
            ws,
            f'[SYSTÈME URGENT] La caméra vient de détecter {quoi} (incendie probable). '
            'Une photo a été envoyée par email pour prévenir les secours.',
            instructions='Dis fort, avec urgence, exactement ces mots pour commencer : '
                         '"Au feu ! Au feu !" Puis, calmement, demande aux personnes de '
                         's\'éloigner et d\'évacuer vers la sortie, et indique que tu as '
                         'prévenu quelqu\'un par email.')
        await asyncio.sleep(5)


async def battery_alert_loop(ws):
    """Alerte batterie basse : sous config.BATTERY_ALERT_PCT, le robot prévient à
    voix haute, puis répète toutes les config.BATTERY_ALERT_REPEAT_S secondes tant
    que la batterie reste basse. Silence pendant la charge, et pendant un appel
    d'assistance (l'IA est en sourdine, sa réponse serait jetée)."""
    from robot import battery
    derniere_alerte = 0.0
    affiche = False   # dernier état envoyé à la tablette (False = rien envoyé)
    while True:
        await asyncio.sleep(5)
        try:
            etat = battery.level()
        except Exception as e:
            print(f'[BATTERIE] Lecture impossible : {e}', flush=True)
            await asyncio.sleep(55)
            continue
        # Niveau affiché dans l'en-tête de la tablette, envoyé seulement s'il
        # change (None = plus de données : l'indicateur se masque).
        pour_tablette = None if etat is None else {'soc': etat[0], 'charging': etat[1]}
        if _TABLET_AVAILABLE and pour_tablette != affiche:
            try:
                push_battery(pour_tablette)
                affiche = pour_tablette
            except Exception as e:
                print(f'[BATTERIE] Envoi tablette impossible : {e}', flush=True)
        if etat is None:
            continue
        soc, en_charge = etat
        if (soc > _config.BATTERY_ALERT_PCT or en_charge
                or os.path.exists(_AI_PAUSED_FLAG)
                or time.time() - derniere_alerte < _config.BATTERY_ALERT_REPEAT_S):
            continue
        derniere_alerte = time.time()
        print(f'[BATTERIE] {soc} % — alerte batterie basse', flush=True)
        await _wait_until_silent(3)
        await _inject_user_message(
            ws,
            f'[SYSTÈME] La batterie du robot est à {soc} %.',
            instructions=f'Dis exactement, calmement : « Attention, ma batterie est faible : '
                         f'{soc} %. Merci de me mettre en charge. » Rien d\'autre.')


async def qr_alert_loop(ws):
    """Détecte les billets scannés passivement et les injecte dans la conversation."""
    while True:
        await asyncio.sleep(1)
        state = _consume_state(_QR_STATE_FILE, _QR_STALE_SECS)
        if state is None:
            continue
        await _wait_until_silent(9, step=0.3)

        passager = state.get('passager', '')
        vol      = state.get('vol', '')
        de       = state.get('de', '')
        vers     = state.get('vers', '')
        pnr      = state.get('pnr', '')

        if passager:
            texte = (
                f"[SYSTÈME] Billet détecté automatiquement par la caméra. "
                f"Passager : {passager}. Vol : {vol}. De {de} vers {vers}. PNR : {pnr}. "
                f"Accueille le passager par son nom, confirme son vol et propose de l'aide."
            )
        else:
            texte = f"[SYSTÈME] Code QR scanné : {state.get('raw','')[:120]}"

        print(f'[QR] Billet injecté : {passager} / {vol}', flush=True)
        # Bloquer les gestes réflexes pendant la réponse QR (bras en mouvement = dangereux
        # quand quelqu'un tient son téléphone ou billet devant la caméra)
        global _suppress_gestures_until
        _suppress_gestures_until = time.time() + 15.0
        await _inject_user_message(ws, texte)
        await asyncio.sleep(3)


# Mémoire des personnes déjà saluées — au niveau du module pour SURVIVRE aux
# reconnexions WebSocket (avant : remise à zéro à chaque reconnexion → le robot
# resaluait les mêmes personnes). Connus : prénom → horodatage ; inconnus :
# (empreinte de visage, horodatage). Mémoire vive seulement, aucune photo.
_greeted_known: dict = {}
_greeted_unknowns: list = []


# ── Salut personnalisé des personnes reconnues ───────────────────────────────
# salutations.json (racine du projet, hors git) : { "Prénom": "note" }. Relu à
# chaque reconnaissance : une note modifiée sert dès le bonjour suivant, sans
# relancer main.py. Prénom absent ou note vide → bonjour habituel.
_SALUTATIONS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 'salutations.json')


def _note_salutation(name: str) -> str:
    try:
        with open(_SALUTATIONS_FILE, encoding='utf-8') as f:
            notes = json.load(f)
    except FileNotFoundError:
        return ''
    except (OSError, ValueError) as ex:
        print(f'[FACE] salutations.json illisible, bonjour habituel : {ex}')
        return ''
    cle = name.strip().lower()
    for k, v in notes.items():
        if not k.startswith('_') and k.strip().lower() == cle and isinstance(v, str):
            return v.strip()
    return ''


# ── Changement de visiteur (« faux reset », agent/visitors.py) ───────────────
# Outils qui ne font pas avancer le dossier du visiteur : pas notés dans sa fiche.
_VISITOR_LOG_SKIP = {'proposer_choix', 'definir_langue_ecran', 'date_heure_actuelle'}


def _already_greeted(vid) -> bool:
    v = _visitors.get(vid) or {}
    now = time.time()
    if v.get('kind') == 'connu':
        return now - _greeted_known.get(vid, 0.0) < _config.GREET_MEMORY_S
    for s in v.get('samples', ()):
        s = np.asarray(s, dtype=np.float32)
        if any(float(np.dot(s, e)) > 0.4 and now - t < _config.GREET_MEMORY_S
               for (e, t) in _greeted_unknowns):
            return True
    return False


def _mark_greeted(vid) -> None:
    v = _visitors.get(vid) or {}
    if v.get('kind') == 'connu':
        _greeted_known[vid] = time.time()
    elif v.get('samples'):
        _greeted_unknowns.append((np.asarray(v['samples'][0], dtype=np.float32), time.time()))


async def _switch_visitor(ws, new_id) -> bool:
    """Met de côté la conversation en cours et charge celle de `new_id` :
    items supprimés de la conversation OpenAI (pas de reconnexion), état par
    visiteur remis à zéro, écran tablette remis à l'accueil, puis, si la
    personne a déjà une fiche, son échange est rechargé et le robot reprend.
    False si le moment est mal choisi (le robot parle, appel en cours) :
    face_greeting_loop réessaie à la seconde suivante."""
    if os.path.exists(_RESPONDING_FLAG) or _resp_active or os.path.exists(_AI_PAUSED_FLAG):
        return False
    old_id = _visitors.active_id
    items = _visitors.take_items()
    for iid in items:
        await ws.send(json.dumps({'type': 'conversation.item.delete', 'item_id': iid}))
    _visitors.set_active(new_id)

    # État propre au visiteur (noms entendus pour signaler_visiteur, étapes de
    # l'accueil déjà faites…) : celui du nouveau, pas celui du précédent.
    _recent_user_texts.clear()
    _recent_user_texts.extend(_visitors.user_texts(new_id)[-15:])
    globals()['_identified'] = (None, 0.0, '')   # la fiche du visiteur précédent ne le suit pas
    globals()['_dit_inscrit_at'] = 0.0
    deja_accueilli = any('rendez-vous' in h['t'].lower() and 'inscription' in h['t'].lower()
                         for h in (_visitors.get(new_id) or {}).get('history', [])
                         if h['r'] == 'robot')
    globals().update(_accueil_asked_at=time.time() if deja_accueilli else 0.0,
                     _filieres_asked_at=0.0, _last_user_text='',
                     _assist_confirm_shown=False, _greeting_turn=False,
                     _turn_tool_calls=[])
    try:
        await update_transcription_context(ws, _visitors.last_robot_text(new_id))
    except Exception:
        pass
    if _TABLET_AVAILABLE:
        try:
            push_session_reset(_visitors.chat_for_tablet(new_id))
        except Exception as ex:
            print(f'[VISITEUR] Écran tablette non remis à zéro : {ex}')

    memoire = _visitors.memory_message(new_id)
    print(f"[VISITEUR] {_visitors.label(old_id) if old_id else 'aucun'} → "
          f"{_visitors.label(new_id)} : "
          f"{'échange rechargé' if memoire else 'nouvelle conversation'}"
          f" ({len(items)} élément(s) de conversation mis de côté)")
    if memoire:
        _mark_greeted(new_id)            # pas de 2e bonjour par la salutation proactive
        _greet_now()
        await _inject_user_message(ws, memoire)
    elif _already_greeted(new_id):
        # Déjà salué (il était là, à côté du visiteur précédent) : pas de 2e bonjour.
        await _inject_user_message(ws, (
            "[SYSTÈME] La conversation précédente était avec quelqu'un d'autre et a été mise "
            "de côté. Tu as déjà dit bonjour à la personne devant toi : demande-lui simplement, "
            "en une phrase, ce que tu peux faire pour elle."))
    else:
        # Nouvelle personne : face_greeting_loop la salue tout de suite (la
        # pause « après conversation » concernait la conversation mise de côté).
        try:
            with open(ipc.LAST_CONVERSATION_END, 'w') as f:
                f.write('0')
        except OSError:
            pass
    return True


async def face_greeting_loop(ws):
    # confirmation : inconnu_id → (embedding accumulé, count)
    _pending_unknowns: dict = {}
    UNKNOWN_SIM_THRESHOLD = 0.4   # même seuil qu'InsightFace — même personne si > 0.4
    UNKNOWN_FORGET_SEC    = _config.GREET_MEMORY_S  # durée avant de resaluer quelqu'un
    CONFIRM_FRAMES        = 3      # frames consécutives avant de saluer
    INCONNU_COOLDOWN      = 25.0  # cooldown post-conversation uniquement

    if TRANSLATE_MODE:
        # Interprète (daneel) : pas de salutation proactive pendant la visio —
        # un "Bonjour Jean !" en pleine traduction couperait l'échange.
        return

    for _ in range(30):
        if os.path.exists(_FACE_STATE_FILE):
            break
        await asyncio.sleep(1)
    else:
        await asyncio.sleep(5)

    # Suivi de l'interlocuteur (mémoire des visiteurs, voir _switch_visitor) :
    # le visiteur au premier plan = le plus grand visage (le plus proche).
    _ABSENT_S = _config.VISITOR_SWITCH_ABSENT_S
    _STABLE_S = _config.VISITOR_SWITCH_STABLE_S
    cand_id, cand_since = None, 0.0
    last_seen_active = 0.0

    while True:
        await asyncio.sleep(1)

        try:
            with open(_FACE_STATE_FILE) as f:
                state = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            state = {}
        now = time.time()
        fresh = now - state.get('ts', 0) <= _FACE_STALE_SECS
        faces = state.get('faces', []) if fresh else []

        for face in faces:
            face['_vid'] = _visitors.identify(face)
        if _visitors.active_id in {f['_vid'] for f in faces}:
            last_seen_active = now
        main = max(faces, default=None,
                   key=lambda f: (f.get('bbox', [0, 0, 0, 0])[2] - f.get('bbox', [0, 0, 0, 0])[0])
                               * (f.get('bbox', [0, 0, 0, 0])[3] - f.get('bbox', [0, 0, 0, 0])[1]))
        main_id = main.get('_vid') if main else None
        if main_id != cand_id:
            cand_id, cand_since = main_id, now
        if (main_id and main_id != _visitors.active_id
                and now - cand_since >= _STABLE_S and now - last_seen_active >= _ABSENT_S
                # Conversation en cours (quelqu'un a parlé récemment) : on ne la vide
                # pas — en groupe, le visage de l'interlocuteur sort souvent du cadre.
                and now - _last_user_speech_at >= _config.VISITOR_SWITCH_QUIET_S):
            if await _switch_visitor(ws, main_id):
                last_seen_active = now
        # Le visiteur dont la conversation est chargée est-il encore là ? Si oui,
        # une 2e personne peut être saluée dans SA conversation (accompagnant) ;
        # sinon, on attend le changement de visiteur avant de saluer.
        active_present = now - last_seen_active < _ABSENT_S

        # Bloquer si le robot parle ou réfléchit
        if os.path.exists(_RESPONDING_FLAG):
            continue

        # Cooldown post-conversation : pas de salutation pendant INCONNU_COOLDOWN
        # secondes après que le robot a fini de parler
        try:
            with open(ipc.LAST_CONVERSATION_END) as f:
                _last_conversation_end = float(f.read().strip())
        except (FileNotFoundError, ValueError):
            _last_conversation_end = 0.0

        if time.time() - _last_conversation_end < INCONNU_COOLDOWN:
            continue

        if not fresh:
            continue

        now = time.time()
        # Tout le monde est salué à son 1er passage — connus par leur prénom ET
        # inconnus, même en pleine conversation (demande du 2026-11-19). Chacun
        # une seule fois (GREET_MEMORY_S), inconnus dédupliqués par empreinte.
        for face in faces:
            name = face.get('name', 'Inconnu')
            # Pas de bonjour dans la conversation d'un visiteur parti : on attend
            # que _switch_visitor ait chargé celle de cette personne.
            if face.get('_vid') != _visitors.active_id and not active_present:
                continue

            # ── Personne connue ───────────────────────────────────────────────
            if name != 'Inconnu':
                if time.time() - _greeted_known.get(name, 0.0) < UNKNOWN_FORGET_SEC:
                    continue
                _greeted_known[name] = time.time()
                led.visage_reconnu()                           # 💜 Violet
                threading.Timer(4.0, led.clear_vision).start()
                print(f'[FACE] Personne reconnue : {name} → salutation')
                _recent_user_texts.append(name)   # nom fiable pour signaler_visiteur
                _greet_now()
                if _config.ROBOT_MODE == "iinterim":
                    _known_instr = (
                        f'[SYSTÈME] {name} est devant toi, déjà reconnu (n\'appelle pas identifier_personne, '
                        f'ne parle pas de caméra). Salue {name} par son prénom, présente-toi en '
                        f'quelques mots (le robot d\'accueil d\'i-intérim) et '
                        f'demande-lui comment ça va aujourd\'hui. C\'est ton SEUL bonjour pour '
                        f'{name} : ne le resalue plus (d\'autres personnes peuvent te parler ensuite : les rappels te disent qui est devant toi). '
                        f'Tu le RECONNAIS : si on te demande si tu le reconnais, réponds oui, c\'est {name}. '
                        f'Ne lui demande JAMAIS son nom : utilise {name} partout où le nom est demandé (recherche de rendez-vous, prévenir Samy…).'
                    )
                else:
                    _known_instr = (
                        f'[SYSTÈME] {name} est devant toi, déjà reconnu (n\'appelle pas identifier_personne, '
                        f'ne parle pas de caméra). Salue {name} '
                        f'chaleureusement par son prénom, puis invite clairement {name} à te '
                        f'parler ou te poser une question. C\'est ton SEUL bonjour pour {name} : '
                        f'ne le resalue plus (d\'autres personnes peuvent te parler ensuite : les rappels te disent qui est devant toi). '
                        f'Tu le RECONNAIS : si on te demande si tu le reconnais, réponds oui, c\'est {name}. '
                        f'Ne lui demande JAMAIS son nom : utilise {name} partout où le nom est demandé (recherche de rendez-vous, prévenir Samy…).'
                    )
                _note = _note_salutation(name)
                if _note:
                    print(f'[FACE] Salut personnalisé pour {name}')
                    _known_instr += (
                        f' Pour personnaliser ce bonjour, voici ce que tu sais de {name} : {_note}. '
                        f'Inspire-t\'en avec naturel, sans réciter la note ni dire qu\'on te l\'a donnée.'
                    )
                await _inject_user_message(ws, _known_instr)
                await asyncio.sleep(5)

            # ── Inconnu ───────────────────────────────────────────────────────
            else:
                # Ignorer si le score est trop proche d'une personne connue
                score = face.get('score', 1.0)
                if score > 0.15:
                    continue

                # Récupérer l'embedding fourni par face_id.py
                emb_raw = face.get('embedding')
                if not emb_raw:
                    continue
                emb = np.array(emb_raw, dtype=np.float32)

                now = time.time()

                # Purger les inconnus oubliés (> UNKNOWN_FORGET_SEC)
                _greeted_unknowns[:] = [
                    (e, t) for (e, t) in _greeted_unknowns
                    if now - t < UNKNOWN_FORGET_SEC
                ]

                # Vérifier si cet inconnu a déjà été salué
                already_greeted = any(
                    float(np.dot(emb, e)) > UNKNOWN_SIM_THRESHOLD
                    for (e, _) in _greeted_unknowns
                )
                if already_greeted:
                    _pending_unknowns.pop('inconnu', None)
                    continue

                # Confirmation sur CONFIRM_FRAMES frames consécutives
                prev_emb, count = _pending_unknowns.get('inconnu', (emb, 0))
                # Vérifier que c'est bien la même personne entre frames
                if float(np.dot(emb, prev_emb)) > UNKNOWN_SIM_THRESHOLD:
                    count += 1
                else:
                    count = 1  # nouvelle tête différente, recommencer
                _pending_unknowns['inconnu'] = (emb, count)

                if count < CONFIRM_FRAMES:
                    continue

                # Confirmé → saluer + mémoriser + réinitialiser le compteur
                _pending_unknowns.pop('inconnu', None)
                _greeted_unknowns.append((emb, now))
                led.visage_inconnu()                           # 🩷 Magenta
                threading.Timer(4.0, led.clear_vision).start()
                print(f'[FACE] Nouvel inconnu confirmé ({CONFIRM_FRAMES} frames) → salutation')
                _greet_now()
                if _config.ROBOT_MODE == "iinterim":
                    _unknown_instr = (
                        '[SYSTÈME] Une nouvelle personne inconnue est devant toi (n\'appelle aucun tool, '
                        'ne parle pas de caméra). Dis-lui bonjour chaleureusement en te présentant '
                        '(le robot d\'accueil d\'i-intérim), puis pose la question d\'accueil prévue (rendez-vous, inscription ou mission). '
                        'Cette personne n\'est pas reconnue : une fois son nom complet connu, propose '
                        '« Voulez-vous que je vous reconnaisse à votre prochaine visite ? » '
                        'et, seulement sur un oui, appelle enregistrer_visage.'
                    )
                else:
                    _unknown_instr = (
                        '[SYSTÈME] Une nouvelle personne inconnue est devant toi (n\'appelle aucun tool, '
                        'ne parle pas de caméra). Dis-lui bonjour chaleureusement, puis '
                        'invite-la clairement à te parler ou te poser une question.'
                    )
                globals()['_greeting_turn'] = True
                await _inject_user_message(ws, _unknown_instr)
                await asyncio.sleep(5)