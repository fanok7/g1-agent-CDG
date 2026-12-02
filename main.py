"""
G1 Agent Interim — point d'entrée.

python3.8 main.py                  # mode par défaut (config.py::DEFAULT_MODE)
python3.8 main.py --mode iinterim  # personnage agence intérim
python3.8 main.py --mode cdg       # personnage Terminal 2F CDG
"""

import sys
sys.path.insert(0, '/home/unitree/g1_agent_interim')

import argparse
import os

# Logs verbeux (démarrages de sous-processus, statuts routiniers Thor/Spotify/
# mains...) masqués par défaut — le terminal ne garde que la conversation
# ([Toi]/[G1]), les tools appelés ([TOOL]), les gestes ([GESTE]) et les vraies
# erreurs. Pour tout réafficher (debug) : G1_VERBOSE_LOGS=1. Même contrat que
# agent/events.py::_vprint (dupliqué ici, pas de module utils partagé).
_VERBOSE_LOGS = os.environ.get('G1_VERBOSE_LOGS', '0') == '1'


def _vprint(*args, **kwargs):
    if _VERBOSE_LOGS:
        print(*args, **kwargs)

# Doit s'exécuter AVANT le premier `import config` (direct ou transitif via un
# tool) : config.py lit ROBOT_MODE au moment de son import pour choisir
# SYSTEM_PROMPT. `parse_known_args` ignore les flags qu'on ne connaît pas
# (utile si main.py est un jour lancé via un wrapper qui ajoute ses propres
# options) plutôt que de planter dessus.
_parser = argparse.ArgumentParser(description="G1 Agent Interim — agent vocal d'accueil")
_parser.add_argument(
    "--mode", choices=["cdg", "iinterim", "daneel"], default=None,
    help="Personnage actif : 'cdg' (Terminal 2F), 'iinterim' (agence) ou "
         "'daneel' (interprète fr↔zh). Omis = mode par défaut codé dans config.py.",
)
_parser.add_argument(
    "--translate", dest="translate", action="store_true",
    help="Force la traduction interprète (fr↔zh). Activé automatiquement avec --mode daneel.",
)
_parser.add_argument(
    "--no-translate", dest="translate", action="store_false",
    help="Désactive la traduction interprète (persona daneel conversationnel normal).",
)
_parser.add_argument(
    "--engine", choices=["openai", "local"], default="openai",
    help="Moteur conversationnel : 'openai' (API Realtime, défaut, comportement "
         "actuel inchangé) ou 'local' (squelette Ollama+ASR+TTS local — voir "
         "agent_local/, portée réduite : gestes + heure + arbre de décision "
         "visiteur seulement).",
)
_parser.set_defaults(translate=None)
_args, _ = _parser.parse_known_args()
if _args.mode:
    os.environ["ROBOT_MODE"] = _args.mode
if _args.translate is True:
    os.environ["ROBOT_TRANSLATE"] = "1"
elif _args.translate is False:
    os.environ.pop("ROBOT_TRANSLATE", None)
elif _args.mode == "daneel":
    # Par défaut, le mode daneel est interprète ; --no-translate le désactive.
    os.environ.setdefault("ROBOT_TRANSLATE", "1")

if _args.engine == "local" and "G1_LOCAL_LD_PRELOAD_DONE" not in os.environ:
    # ctranslate2 (faster-whisper, agent_local/asr.py) embarque sa propre copie
    # de libgomp et la charge tardivement via dlopen — sur cette Jetson
    # (aarch64/glibc), ça peut lever `cannot allocate memory in static TLS
    # block` selon ce qui a déjà été chargé avant (dépend de l'environnement du
    # shell, pas reproduit systématiquement). Fix standard : précharger une
    # libgomp dès le lancement du process (LD_PRELOAD doit être positionné
    # AVANT le démarrage de l'interpréteur, d'où le re-exec de soi-même) pour
    # qu'elle soit comptée dans le budget TLS statique initial. Limité à
    # --engine local : n'affecte jamais le chemin openai/cdg en service.
    _gomp = ('/home/unitree/.local/lib/python3.8/site-packages/'
             'ctranslate2.libs/libgomp-d22c30c5.so.1.0.0')
    if not os.path.isfile(_gomp):
        _gomp = '/usr/lib/aarch64-linux-gnu/libgomp.so.1'
    os.environ["LD_PRELOAD"] = _gomp + (
        ':' + os.environ["LD_PRELOAD"] if os.environ.get("LD_PRELOAD") else '')
    os.environ["G1_LOCAL_LD_PRELOAD_DONE"] = "1"
    os.execv(sys.executable, [sys.executable] + sys.argv)

import config
# Transmet aux sous-processus (vision_server…) le mode RÉELLEMENT retenu : sans
# --mode, ROBOT_MODE n'était pas dans l'environnement et vision_server retombait
# sur son propre défaut ("cdg") même quand l'agent tournait en iinterim.
os.environ["ROBOT_MODE"] = config.ROBOT_MODE
import ipc

import asyncio
import threading
import subprocess
import time
import json
import robot.hardware as hardware
import robot.spotify_player as spotify_player
from robot import hand_idle
from robot import thor_remote
from robot.gestures import execute_gesture

# Chargement des tools — l'import suffit à les enregistrer dans le registry.
# En mode daneel (interprète), on n'importe QUE les outils minimaux : tous les
# tools importés sont exposés au LLM (quelle que soit la consigne), un
# interprète ne doit donc jamais pouvoir appeler vols/cartes/tablette/assistance.
if config.ROBOT_MODE == "daneel":
    import tools.web_search        # noqa: F401 — recherche_web
    import tools.gesture_tool      # noqa: F401 — executer_geste / relacher_bras
    import tools.datetime_tool     # noqa: F401 — date_heure_actuelle
else:
    import tools.web_search        # noqa: F401
    import tools.database          # noqa: F401
    import tools.gesture_tool      # noqa: F401
    #import tools.gmail             # noqa: F401 — désactivé, plus de capacité email
    import tools.airlabs_tools     # noqa: F401
    import tools.transport_tools   # noqa: F401
    import tools.googlemaps_tools  # noqa: F401
    import tools.face_id_tool      # noqa: F401
    import tools.shake_hand_tool
    import tools.vision_tool       # noqa: F401
    import tools.rps_tool          # noqa: F401
    import tools.spotify_tool      # noqa: F401 — spotify_jouer/en_cours/controle/volume
    import tools.jingle_tool       # noqa: F401 — musique_agence_jouer (dossier musique/jingles)
    import tools.screenshot_tool   # noqa: F401
    import tools.calendar_tool     # noqa: F401
    import tools.qr_tool           # noqa: F401
    import tools.hotel_tools       # noqa: F401 — chercher_hotel (géocodage OSM + webhook n8n)
    import tools.tablet_tools      # noqa: F401 — proposer_choix / afficher_texte_ecran / afficher_qr_ecran / afficher_plan_ecran
    import tools.assistance_tool   # noqa: F401 — appeler_assistance (alerte n8n + salon Jitsi + sourdine IA)
    import tools.body_state_tool   # noqa: F401 — etat_de_mon_corps (proprioception : rt/lowstate)
    import tools.visitor_notify_tool  # noqa: F401 — signaler_visiteur (SMS à Samy)
    import tools.interimaire_tool  # noqa: F401 — chercher_interimaire (fiche d'un inscrit, lecture seule)
    import tools.face_enroll_tool  # noqa: F401 — enregistrer_visage (photo d'un inconnu, avec accord)
from tools.screenshot_tool import SCREENSHOT_DIR
from agent.text_input import input_queue as _text_input_queue

import uvicorn
from tablet_server.server import app as tablet_app

from agent.parler_client import send_emotion
from agent.session import connect
from agent.events import (send_audio_loop, receive_events_loop, face_greeting_loop,
                          rps_result_loop, qr_alert_loop, text_input_loop,
                          fall_alert_loop, fire_alert_loop,
                          battery_alert_loop)
# Réaction verbale pendant la poignée de main capteur-pilotée (tool serrer_main).
# S'auto-désactive si shake_hand_tool n'est pas chargé (mode daneel).
from agent.shake_hand_loop import shake_hand_event_loop



MINICONDA_PYTHON    = "/home/unitree/miniconda3/bin/python3"
PYTHON38            = "/usr/bin/python3.8"
FACE_ID_SCRIPT      = "/home/unitree/g1_agent_interim/vision/face_id/face_id.py"
VISION_SRV_SCRIPT   = "/home/unitree/g1_agent_interim/vision/vision_server.py"
VISION_FALL_SCRIPT  = "/home/unitree/g1_agent_interim/vision/fall_detection/main.py"
VISION_FALL_CONFIG  = "/home/unitree/g1_agent_interim/vision/fall_detection/config/g1.yaml"
VISION_FIRE_SCRIPT  = "/home/unitree/g1_agent_interim/vision/fire_detection/main.py"
VISION_FIRE_CONFIG  = "/home/unitree/g1_agent_interim/vision/fire_detection/config/g1.yaml"
TABLET_PORT         = 8000


def _lan_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _start_tablet_server():
    """Serveur FastAPI/SSE de la tablette annexe — thread daemon séparé
    (uvicorn bloquant), écoute sur toutes les interfaces pour être joignable
    depuis le wifi (192.168.0.x) comme depuis eth0 (192.168.123.x)."""
    uvicorn.run(tablet_app, host="0.0.0.0", port=TABLET_PORT, log_level="warning")


_TABLET_BROWSERS = ["chromium-browser", "chromium", "google-chrome"]


def _open_tablet_display():
    """Ouvre automatiquement l'affichage de la tablette en plein écran (kiosk)
    sur l'écran branché directement au Jetson (localhost — pas besoin du wifi,
    donc pas affecté par l'isolation client du wifi campus). Best-effort :
    si aucun écran/navigateur n'est disponible (robot headless en SSH), ça
    échoue silencieusement sans jamais bloquer le reste de l'agent."""
    if not os.environ.get("DISPLAY"):
        return
    url = f"http://127.0.0.1:{TABLET_PORT}"
    for _ in range(20):
        try:
            import urllib.request
            urllib.request.urlopen(url, timeout=0.5)
            break
        except Exception:
            time.sleep(0.5)
    else:
        return
    for browser in _TABLET_BROWSERS:
        try:
            subprocess.Popen(
                [browser, "--kiosk", "--noerrdialogs", "--disable-infobars", url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return
        except FileNotFoundError:
            continue
    _vprint("[TABLETTE] Aucun navigateur trouvé (chromium-browser/chromium/google-chrome) "
          "— ouvre le lien manuellement.")


def _terminal_input_loop():
    """Alternative clavier au micro : lit le terminal en continu dans un
    thread séparé (input() est bloquant) et pousse chaque ligne dans
    `input_queue` — lue par agent.events.text_input_loop qui l'injecte dans
    la conversation Realtime exactement comme si le micro l'avait captée.
    Utile pour discuter avec le robot sans micro (ou environnement bruyant)."""
    while True:
        try:
            text = input("\nVous : ").strip()
        except (KeyboardInterrupt, EOFError):
            return
        if text:
            _text_input_queue.put(text)

send_emotion("content")

# Sous-processus supervisés (vision_server, etc.) — trackés pour être tués à
# l'arrêt de main.py (Ctrl+C ou crash). Sans ça, un Popen orphelin garde le
# port (8080 pour vision_server) occupé au prochain lancement : main.py
# redémarre alors qu'un ancien process tourne toujours dessus, avec deux
# agents actifs en parallèle (deux face_greeting_loop → double salut du LLM
# sur la même détection).
_child_procs: list = []


def _start_subprocess(script: str, tag: str, python: str = MINICONDA_PYTHON,
                      args=None) -> subprocess.Popen:
    proc = subprocess.Popen(
        [python, script, *(args or [])],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    _child_procs.append(proc)
    _vprint(f"[G1] {tag} démarré (PID {proc.pid})")
    return proc


def _kill_child_procs() -> None:
    for proc in _child_procs:
        if proc.poll() is None:   # encore vivant
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


async def _pipe_logs(proc: subprocess.Popen) -> None:
    loop = asyncio.get_event_loop()
    while True:
        line = await loop.run_in_executor(None, proc.stdout.readline)
        if not line:
            break
        _vprint(line.decode(errors="replace").rstrip())


async def _supervise(script: str, tag: str, python: str, args=None) -> None:
    """Lance, pipe les logs, et redémarre automatiquement si le subprocess crash."""
    while True:
        proc = _start_subprocess(script, tag, python, args)
        await _pipe_logs(proc)
        proc.poll()
        rc = proc.returncode
        print(f"[G1] {tag} terminé (code {rc}) — redémarrage dans 3s")
        await asyncio.sleep(3)


async def _gesture_cmd_loop() -> None:
    """Surveille /tmp/gesture_cmd et exécute le geste demandé. Unique producteur
    aujourd'hui : rps_game_runner, pour les réactions de fin de manche."""
    loop = asyncio.get_event_loop()
    while True:
        await asyncio.sleep(0.1)
        if not os.path.exists(ipc.GESTURE_CMD):
            continue
        try:
            with open(ipc.GESTURE_CMD) as f:
                geste = f.read().strip()
            os.remove(ipc.GESTURE_CMD)
            if geste:
                threading.Thread(target=execute_gesture, args=(geste,), daemon=True).start()
        except Exception as e:
            print(f"[GESTURE] Erreur lecture cmd : {e}")


def _alert_loops(ws) -> list:
    """Boucles d'alerte chute/feu, seulement si le module est activé dans
    config.py (et jamais en daneel, où la vision n'est pas lancée)."""
    if config.ROBOT_MODE == "daneel":
        return []
    return ([fall_alert_loop(ws)] if config.FALL_DETECTION else []) + \
           ([fire_alert_loop(ws)] if config.FIRE_DETECTION else [])


_daneel_intro_done = False


async def _daneel_intro(ws):
    """Daneel se présente en FRANÇAIS puis en CHINOIS (une seule fois par
    processus) avant de commencer à traduire l'échange."""
    intro = (
        "Présente-toi comme Daneel Olivaw, droïde de protocole et interprète de conférence "
        "français⇄chinois. Commence par te présenter en FRANÇAIS (2 phrases max, courtois et "
        "solennel), puis répète la MÊME présentation en CHINOIS (2 phrases max). "
        "Termine en précisant, dans les deux langues, que tu traduiras chaque phrase."
    )
    await ws.send(json.dumps({
        'type': 'conversation.item.create',
        'item': {'type': 'message', 'role': 'user',
                 'content': [{'type': 'input_text',
                              'text': "[SYSTÈME — instruction interne, n'y réponds pas] Présente-toi."}]}
    }))
    await ws.send(json.dumps({
        'type': 'response.create',
        'response': {'instructions': intro},
    }))


async def run():
    # Nettoyage de tous les fichiers IPC — un résidu de crash bloque sinon le
    # micro (agent_responding), la caméra (vision_pause) ou rejoue un geste.
    # La liste exacte et la raison de chaque fichier sont dans ipc.py.
    ipc.cleanup()

    # Vide les dossiers de fichiers générés à chaque lancement : on repart d'une
    # session propre. Les photos de feu/chute sont conservées PENDANT la session
    # (preuve + pièce jointe email), les QR/cartes/notes de la tablette le temps
    # que le visiteur les scanne ; tout est effacé au démarrage suivant.
    # On lit tablet_tools depuis sys.modules plutôt que de l'importer : un import
    # ici ENREGISTRERAIT ses 8 tools dans le registry, y compris en mode daneel
    # qui les exclut volontairement de sa liste d'imports.
    _dossiers_a_vider = [SCREENSHOT_DIR]
    _tablet_tools = sys.modules.get("tools.tablet_tools")
    if _tablet_tools is not None:
        _dossiers_a_vider += list(_tablet_tools.GENERATED_DIRS)
    for dossier in _dossiers_a_vider:
        if not os.path.isdir(dossier):
            continue
        for name in os.listdir(dossier):
            path = os.path.join(dossier, name)
            if os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    hardware.init()
    from robot.led_manager import led
    from robot.hardware import get_audio_client
    led.init(get_audio_client())   
    led.idle()
    spotify_player.start()
    if not config.TRANSLATE_MODE and config.INSPIRE_HANDS:
        # Interprète (daneel) : pas de mouvement idle des doigts — le bruit des
        # moteurs de mains se capte sur le micro du robot pendant la visio.
        # Mains démontées (config.INSPIRE_HANDS = False) : rien à animer, et
        # chaque tentative Modbus finissait en « Connection … failed: timed out ».
        threading.Thread(target=hand_idle.start, daemon=True).start()
    threading.Thread(target=_terminal_input_loop, daemon=True).start()
    threading.Thread(target=_start_tablet_server, daemon=True).start()
    threading.Thread(target=_open_tablet_display, daemon=True).start()
    # Annonces du service g1-battery (changements de mode…) jouées sur l'Anker :
    # le haut-parleur du G1 est en panne (robot/annonces.py).
    from robot.annonces import consumer_loop as _annonces_loop
    threading.Thread(target=_annonces_loop, daemon=True).start()
    # ── Infrastructure PERSISTANTE (indépendante de la connexion OpenAI) ──────
    # Vision + gestes tournent en continu comme tâches de fond : une reconnexion
    # de l'agent ne les coupe JAMAIS (pas de coupure caméra à chaque hoquet
    # réseau). Créées une seule fois pour toute la session.
    infra = []
    if config.ROBOT_MODE == "daneel":
        # Interprète : la vision/face_id ne sert à rien (pas de tools vision,
        # salutation proactive désactivée) et le flux MJPEG occuperait le port
        # 8080 — éventuellement déjà pris par un autre serveur. On les saute.
        print('[G1] Mode daneel : vision/face_id non lancés (inutiles pour l\'interprète).')
    else:
        # face_id + RealSense NE tournent PLUS ici : les deux caméras ont été
        # déplacées sur la Jetson Thor (192.168.123.166) pour son GPU CUDA réel
        # (onnxruntime générique de cet Orin NX est CPU-only). Elles tournent
        # là-bas en services systemd --user persistants (Restart=always) et
        # POST leurs résultats vers vision_server via /push_face_state,
        # /push_ugreen_frame, /push_realsense — voir vision/vision_server.py.
        # On les (re)démarre ici pour un état propre à chaque session, en plus
        # de leur persistance systemd déjà autonome côté Thor.
        thor_remote.ensure_thor_vision_running()
        infra += [
            asyncio.ensure_future(_supervise(VISION_SRV_SCRIPT, "vision_server", PYTHON38)),
            #asyncio.ensure_future(_supervise(FACE_ID_SCRIPT,    "face_id",       MINICONDA_PYTHON)),
        ]
        # Chute / feu : activés par config.FALL_DETECTION / config.FIRE_DETECTION
        # (sous-processus ici + boucle d'alerte dans le gather plus bas).
        if config.FALL_DETECTION:
            infra.append(asyncio.ensure_future(_supervise(
                VISION_FALL_SCRIPT, "fall_detection", PYTHON38, ["-c", VISION_FALL_CONFIG])))
        if config.FIRE_DETECTION:
            infra.append(asyncio.ensure_future(_supervise(
                VISION_FIRE_SCRIPT, "fire_detection", PYTHON38, ["-c", VISION_FIRE_CONFIG])))
    infra += [
        asyncio.ensure_future(_gesture_cmd_loop()),
    ]

    _vprint('=' * 60)
    _vprint(f'[TABLETTE] Ouvre ce lien pour voir l\'écran : http://{_lan_ip()}:{TABLET_PORT}')
    _vprint('=' * 60)
    _vprint('[G1] Prêt. Parle pour commencer, ou tape ton message + Entrée (Ctrl+C pour quitter)')

    # ── Boucle de RECONNEXION de l'agent ─────────────────────────────────────
    # Si la WebSocket OpenAI tombe (coupure réseau, timeout keepalive, fermeture
    # serveur…), on se reconnecte automatiquement au lieu de crasher. Essentiel
    # pour un robot d'accueil autonome qui tourne toute la journée. Backoff
    # exponentiel (2→4→8…→30s max) pour ne pas marteler l'API en cas de panne.
    backoff = 2
    try:
        while True:
            ws = None
            try:
                ws = await connect()
                _vprint('[G1] Connecté à OpenAI — agent actif.')
                backoff = 2   # remise à zéro après une connexion réussie
                global _daneel_intro_done
                if config.ROBOT_MODE == "daneel" and config.TRANSLATE_MODE and not _daneel_intro_done:
                    _daneel_intro_done = True
                    _vprint('[G1] Daneel se présente (fr puis zh)...')
                    await _daneel_intro(ws)
                await asyncio.gather(
                    send_audio_loop(ws),
                    receive_events_loop(ws),
                    face_greeting_loop(ws),
                    rps_result_loop(ws),
                    text_input_loop(ws),
                    qr_alert_loop(ws),
                    battery_alert_loop(ws),
                    shake_hand_event_loop(ws),
                    *_alert_loops(ws),
                )
            except asyncio.CancelledError:
                raise   # arrêt volontaire (Ctrl+C) → surtout ne pas reconnecter
            except Exception as e:
                print(f'[G1] Connexion agent perdue ({type(e).__name__}: {e}) — '
                      f'reconnexion dans {backoff}s…')
            finally:
                # Nettoyage à chaque coupure : ferme la WS, coupe la parole en
                # cours, retire le flag qui bloquerait le micro à la reconnexion.
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception:
                        pass
                from robot.audio import stop_audio
                stop_audio()   # coupe la voix, sur l'Anker comme sur le robot
                try:
                    os.remove(ipc.RESPONDING_FLAG)
                except FileNotFoundError:
                    pass
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
    finally:
        for t in infra:
            t.cancel()


if __name__ == '__main__':
    try:
        if _args.engine == "local":
            # Squelette pipeline local (ASR -> Ollama -> validation -> TTS) —
            # portée minimale, ne démarre ni tablette ni vision ni Spotify.
            # Voir agent_local/orchestrator.py.
            from agent_local.orchestrator import run_local
            asyncio.run(run_local())
        else:
            asyncio.run(run())
    except KeyboardInterrupt:
        print('\n[G1] Au revoir !')
    finally:
        _kill_child_procs()
