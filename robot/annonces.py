"""robot/annonces.py — l'Anker PowerConf remplace le haut-parleur du G1, en panne.

Le haut-parleur intégré ne joue plus rien (même les annonces du firmware Unitree,
firmware 1.5.6, constaté le 2026-11-17). Ce module refait sur l'Anker les annonces
que le robot faisait seul, à tout moment, que l'agent tourne ou non :

  - changement de mode de locomotion (lu par l'API documentée GetFsmId, 7001,
    en lecture seule : aucune commande n'est envoyée au robot) ;
  - batterie faible et mise en charge (seulement quand l'agent est arrêté :
    sinon c'est l'agent qui le dit, agent/events.py battery_alert_loop).

Deux chemins, parce que la sortie de l'Anker est exclusive (un seul flux ALSA) :

  - agent arrêté : robot/battery_service.py joue lui-même la phrase (Piper) ;
  - agent lancé : la phrase est déposée dans ANNONCE_DIR et main.py la joue dans
    son mélangeur (consumer_loop), micro coupé le temps de la phrase pour que
    l'agent ne s'entende pas.
"""

import json
import os
import threading
import time

ANNONCE_DIR = '/tmp/g1_annonces'      # une annonce = un fichier .txt (contenu = phrase)
ANNONCE_MAX_AGE_S = 30                # au-delà, une annonce en attente est jetée

# Modes du G1 (unitree_sdk2 G1 LocoClient). Une phrase courte, à la première
# personne comme le reste de l'agent. Mode inconnu : phrase générique.
FSM_PHRASES = {
    0: "Attention : moteurs relâchés.",
    1: "Mode amorti.",
    2: "Je m'accroupis.",
    3: "Je m'assois.",
    4: "Je suis debout, position verrouillée.",
    200: "Mode marche activé.",
    500: "Mode marche activé.",
    501: "Mode marche activé.",
    702: "Je me relève.",
    706: "Je change de posture.",
}
FSM_DEFAULT = "Changement de mode."


def phrase_for_fsm(fsm_id: int) -> str:
    return FSM_PHRASES.get(fsm_id, FSM_DEFAULT)


# ── Dépôt d'une annonce pour main.py ─────────────────────────────────────────
def queue_for_agent(text: str) -> None:
    os.makedirs(ANNONCE_DIR, exist_ok=True)
    path = os.path.join(ANNONCE_DIR, f'{time.time():.3f}.txt')
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(path + '.tmp', path)       # atomique : jamais lu à moitié écrit


# ── Lecture directe sur l'Anker (agent arrêté) ───────────────────────────────
_play_lock = threading.Lock()


def _find_usb_output():
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if d['max_output_channels'] > 0 and 'USB' in d['name'].upper():
            return i, int(d['default_samplerate']), min(2, d['max_output_channels'])
    return None


def play_local(text: str) -> bool:
    """Synthèse Piper puis lecture bloquante sur l'Anker. False si impossible
    (Anker absent ou déjà pris, Piper en échec) : on ne réessaie pas, une annonce
    de mode n'a de sens qu'au moment où elle arrive."""
    import numpy as np
    import sounddevice as sd
    from agent_local.tts import synthesize      # PCM 16 bits mono 24 kHz
    with _play_lock:
        pcm = synthesize(text)
        if not pcm:
            return False
        dev = _find_usb_output()
        if dev is None:
            return False
        idx, sr, ch = dev
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        n = max(1, int(round(len(x) * sr / 24000)))
        y = np.interp(np.linspace(0, 1, n, endpoint=False), np.linspace(0, 1, len(x), endpoint=False), x)
        y = np.concatenate([np.zeros(int(sr * 0.15)), y, np.zeros(int(sr * 0.2))])  # ni coupé au début ni à la fin
        out = np.clip(y, -32768, 32767).astype(np.int16)
        if ch > 1:
            out = np.repeat(out[:, None], ch, axis=1)
        try:
            sd.play(out, samplerate=sr, device=idx, blocking=True)
            return True
        except Exception:
            return False
        finally:
            try:
                sd.stop()
            except Exception:
                pass


class Announcer:
    """Point d'entrée du service : dit `text` par le bon chemin."""

    def __init__(self, agent_running, log):
        self._agent_running = agent_running
        self._log = log

    def say(self, text: str) -> None:
        if self._agent_running():
            queue_for_agent(text)
            self._log(f'Annonce (via l\'agent) : {text}')
        else:
            threading.Thread(target=self._play, args=(text,), daemon=True).start()

    def _play(self, text: str) -> None:
        ok = play_local(text)
        self._log(f'Annonce : {text}' if ok else f'Annonce impossible (Anker absent ?) : {text}')


# ── Surveillance du mode (service) ───────────────────────────────────────────
class ModeWatcher(threading.Thread):
    """Lit le mode toutes les secondes et annonce chaque changement. Le premier
    mode lu n'est pas annoncé (redémarrage du service ≠ changement de mode).
    ChannelFactoryInitialize doit déjà avoir été appelé."""

    def __init__(self, announcer: Announcer, log, period_s: float = 1.0):
        super().__init__(daemon=True)
        self._ann, self._log, self._period = announcer, log, period_s

    def run(self) -> None:
        from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
        from unitree_sdk2py.g1.loco.g1_loco_api import ROBOT_API_ID_LOCO_GET_FSM_ID
        client = LocoClient()
        client.SetTimeout(2.0)
        client.Init()
        last, errors = None, 0
        while True:
            try:
                code, data = client._Call(ROBOT_API_ID_LOCO_GET_FSM_ID, json.dumps({}))
                fsm = json.loads(data)['data'] if code == 0 else None
            except Exception:
                fsm = None
            if fsm is None:
                errors += 1
                if errors == 10:
                    self._log('Mode du robot illisible (service de locomotion arrêté ?)')
            else:
                if errors >= 10:
                    self._log('Mode du robot de nouveau lisible')
                errors = 0
                if last is not None and fsm != last:
                    self._log(f'Mode {last} → {fsm}')
                    self._ann.say(phrase_for_fsm(fsm))
                last = fsm
            time.sleep(self._period)


# ── Côté main.py : joue les annonces déposées ────────────────────────────────
def consumer_loop() -> None:
    """Thread de main.py : joue chaque annonce déposée dans ANNONCE_DIR par le
    service, dans le mélangeur de l'Anker, quand l'agent ne parle pas. Le micro
    est coupé pendant la phrase (même drapeau que la voix de l'agent)."""
    import numpy as np
    import ipc
    from agent_local.tts import synthesize
    from config import ECHO_GUARD_S
    from robot.audio import usb_write, _get_usb_mixer

    os.makedirs(ANNONCE_DIR, exist_ok=True)
    while True:
        time.sleep(0.5)
        try:
            files = sorted(f for f in os.listdir(ANNONCE_DIR) if f.endswith('.txt'))
        except OSError:
            continue
        for name in files:
            path = os.path.join(ANNONCE_DIR, name)
            try:
                with open(path, encoding='utf-8') as f:
                    text = f.read().strip()
                os.remove(path)
            except OSError:
                continue
            try:
                if not text or time.time() - float(name[:-4]) > ANNONCE_MAX_AGE_S:
                    continue
            except ValueError:
                continue
            # Ne coupe pas la parole à l'agent : attend qu'il ait fini (max 20 s).
            fin = time.time() + 20
            while os.path.exists(ipc.RESPONDING_FLAG) and time.time() < fin:
                time.sleep(0.2)
            pcm = synthesize(text)
            mixer = _get_usb_mixer()
            if not pcm or mixer is None:
                continue
            created = not os.path.exists(ipc.RESPONDING_FLAG)
            if created:
                open(ipc.RESPONDING_FLAG, 'w').close()      # micro coupé
            try:
                usb_write('annonce', np.frombuffer(pcm, dtype=np.int16), 24000)
                limite = time.time() + len(pcm) / 2 / 24000 + 2.0
                while mixer.pending('annonce') > 0 and time.time() < limite and mixer.alive():
                    time.sleep(0.02)
                time.sleep(ECHO_GUARD_S)
            finally:
                if created:
                    try:
                        os.remove(ipc.RESPONDING_FLAG)
                    except OSError:
                        pass
            print(f'[ANNONCE] {text}', flush=True)
