#!/usr/bin/env python3.8
"""
robot/battery_service.py — Surveillance de la batterie, indépendante de l'agent
================================================================================
Tourne SANS main.py : lancé par systemd 2 min après le boot (g1-battery.timer),
relancé s'il plante. L'agent, lui, reste lancé à la main.

Trois rôles :
  1. Page de veille sur la tablette quand l'agent est éteint : « Robot en veille »
     + niveau de batterie, sur le port 8000 (celui de la tablette). Dès qu'un
     main.py démarre, le port lui est rendu (en moins d'une seconde) ; la page de
     veille le voit et se recharge sur la vraie interface. Quand l'agent s'arrête,
     la page de veille revient d'elle-même.
  2. Alerte batterie basse par e-mail (Gmail, comme les alertes de chute) et par
     SMS (passerelle de visitor_notify_tool) aux paliers SMS_PALIERS ; e-mail une fois sous
     BATTERY_NOTIFY_PCT, une fois sous BATTERY_NOTIFY_CRIT_PCT. Réarmés par la mise en charge.
     Fonctionne agent allumé ou non (l'alerte VOCALE reste celle de l'agent).
  3. Journal du niveau dans ~/g1_battery_log.csv (une ligne par minute, et à
     chaque début/fin de charge) : autonomie réelle, usure de la batterie.

Lecture : robot/battery.py (topic DDS rt/lf/bmsstate, lecture seule).
Réglages (.env) : BATTERY_NOTIFY_PCT (20), BATTERY_NOTIFY_CRIT_PCT (10),
BATTERY_ALERT_EMAIL (défaut : destinataire des alertes de chute),
BATTERY_ALERT_PHONE (un ou plusieurs numéros séparés par des virgules,
vide = pas de SMS).
"""

import random
import csv
import json
import os
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, '/home/unitree/unitree_sdk2_python')

import config  # noqa: E402  (.env chargé ici)

PORT = 8000
LOG_CSV = os.path.expanduser(os.environ.get('G1_BATTERY_CSV', '~/g1_battery_log.csv'))
LOG_EVERY_S = 60
NOTIFY_PCT = int(os.environ.get('BATTERY_NOTIFY_PCT', '20'))
NOTIFY_CRIT_PCT = int(os.environ.get('BATTERY_NOTIFY_CRIT_PCT', '10'))
REARM_MARGIN = 5          # % au-dessus du seuil pour réarmer sans charge
# Un ou plusieurs numéros, séparés par des virgules : +33611111111,+33622222222
ALERT_PHONES = [n.strip() for n in os.environ.get('BATTERY_ALERT_PHONE', '').replace(';', ',').split(',')
                if n.strip()]
ALERT_EMAIL = os.environ.get('BATTERY_ALERT_EMAIL', '').strip()
AGENT_MARK = 'g1_agent_interim/main.py'


def log(msg: str) -> None:
    print(time.strftime('[%Y-%m-%d %H:%M:%S] ') + msg, flush=True)


# ── Batterie ─────────────────────────────────────────────────────────────────
_state = {'soc': None, 'charging': None, 'current_ma': None, 'ts': 0.0}
_state_lock = threading.Lock()


def read_battery():
    """Met à jour _state depuis robot/battery.py ; None si pas de données."""
    from robot import battery
    lvl = battery.level()
    with _state_lock:
        if lvl is None:
            _state.update(soc=None, charging=None, current_ma=None)
            return None
        soc, charging = lvl
        raw = battery._last   # (soc, courant mA, horodatage)
        _state.update(soc=soc, charging=charging,
                      current_ma=raw[1] if raw else None, ts=time.time())
        return dict(_state)


def snapshot() -> dict:
    with _state_lock:
        return dict(_state)


# ── Agent lancé ? ────────────────────────────────────────────────────────────
AGENT_SCRIPT = os.path.realpath(os.path.join(REPO, 'main.py'))


def agent_running() -> bool:
    """Vrai si un Python exécute le main.py de ce dépôt, QUELLE QUE SOIT la façon
    de le lancer : chemin absolu, `python3.8 main.py` depuis le dossier du dépôt,
    `../g1_agent_interim/main.py`, lanceur de débogage VS Code… Chaque argument
    qui finit par main.py est résolu par rapport au dossier courant du processus
    (/proc/<pid>/cwd), puis comparé au vrai chemin du main.py du dépôt.
    (Bug du 2026-11-20 : seul le texte « g1_agent_interim/main.py » était
    cherché ; un `python3.8 main.py` passait inaperçu, le service gardait le
    port 8000 et l'agent démarrait sans tablette.)"""
    me = os.getpid()
    for pid in os.listdir('/proc'):
        if not pid.isdigit() or int(pid) == me:
            continue
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                args = [a.decode(errors='replace') for a in f.read().split(b'\0') if a]
        except OSError:
            continue
        if not args or 'python' not in os.path.basename(args[0]):
            continue
        for a in args[1:]:
            if not a.endswith('main.py'):
                continue
            if not os.path.isabs(a):
                try:
                    a = os.path.join(os.readlink(f'/proc/{pid}/cwd'), a)
                except OSError:
                    continue
            if os.path.realpath(a) == AGENT_SCRIPT:
                return True
    return False


# ── 1. Page de veille ────────────────────────────────────────────────────────
STANDBY_HTML = """<!DOCTYPE html>
<html lang="fr"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Robot en veille</title>
<style>
  :root { --bg:#F4F5F7; --card:#fff; --text:#14171C; --muted:#6A7280; --ok:#4B5563; --low:#E08A00; --crit:#e03131; --chg:#17A673; }
  html, body { height:100%; margin:0; }
  body { background:var(--bg); color:var(--text); font-family:system-ui,'Segoe UI',Roboto,Arial,sans-serif;
         display:flex; align-items:center; justify-content:center; padding:24px; box-sizing:border-box; }
  .card { background:var(--card); border-radius:28px; padding:48px 40px; text-align:center; width:min(560px,100%);
          box-shadow:0 10px 30px rgba(20,23,28,.07); }
  h1 { margin:0 0 8px; font-size:clamp(1.6rem,4vh,2.2rem); }
  p { margin:0; color:var(--muted); font-size:clamp(1rem,2.2vh,1.2rem); line-height:1.5; }
  .bat { margin:40px auto 16px; display:flex; align-items:center; justify-content:center; gap:14px; color:var(--ok); }
  .body { position:relative; width:150px; height:70px; border:6px solid currentColor; border-radius:14px; padding:5px; box-sizing:border-box; }
  .body::after { content:""; position:absolute; right:-18px; top:18px; width:10px; height:22px; border-radius:0 6px 6px 0; background:currentColor; }
  .fill { display:block; height:100%; border-radius:6px; background:currentColor; width:0; transition:width .4s; }
  .pct { font-size:clamp(2.6rem,7vh,3.6rem); font-weight:800; font-variant-numeric:tabular-nums; min-width:3.5ch; }
  .bat.low { color:var(--low); } .bat.crit { color:var(--crit); } .bat.charging { color:var(--chg); }
  #etat { font-weight:600; }
</style></head>
<body><div class="card">
  <h1>Robot en veille</h1>
  <p>L'accueil reprend dès que le robot est démarré.</p>
  <div class="bat" id="bat"><span class="body"><span class="fill" id="fill"></span></span><span class="pct" id="pct">…</span></div>
  <p id="etat">Lecture de la batterie…</p>
</div>
<script>
function show(b) {
  const bat = document.getElementById('bat'), etat = document.getElementById('etat');
  if (typeof b.soc !== 'number') { document.getElementById('pct').textContent = '…'; etat.textContent = 'Niveau de batterie indisponible'; return; }
  const soc = Math.max(0, Math.min(100, Math.round(b.soc)));
  document.getElementById('fill').style.width = soc + '%';
  document.getElementById('pct').textContent = soc + ' %';
  bat.className = 'bat' + (b.charging ? ' charging' : soc <= 15 ? ' crit' : soc <= 30 ? ' low' : '');
  etat.textContent = b.charging ? '⚡ En charge' : soc <= 15 ? 'Batterie faible : merci de mettre le robot en charge.' : 'Sur batterie';
}
// Interroge le serveur toutes les 5 s. S'il répond sans être la veille, c'est que
// l'agent a démarré : on recharge pour afficher la vraie interface. S'il ne
// répond pas (transition), on réessaie simplement.
async function poll() {
  try {
    const r = await fetch('/api/battery', { cache: 'no-store' });
    const b = r.ok ? await r.json() : null;
    if (!b || b.standby !== true) { location.reload(); return; }
    show(b);
  } catch (e) { /* port en cours de bascule : on réessaie */ }
  setTimeout(poll, 5000);
}
poll();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/api/battery':
            s = snapshot()
            self._send(200, json.dumps({'standby': True, 'soc': s['soc'], 'charging': s['charging']}),
                       'application/json')
        elif path in ('/', '/index.html'):
            self._send(200, STANDBY_HTML, 'text/html; charset=utf-8')
        else:
            # Toute autre route (ancienne page de l'agent, /events…) : la page de
            # veille, pour que la tablette ne reste jamais sur une erreur.
            self._send(200, STANDBY_HTML, 'text/html; charset=utf-8')

    def log_message(self, *args):
        pass   # pas de journal d'accès (une requête toutes les 5 s)


class StandbyServer:
    def __init__(self):
        self.httpd = None

    def start(self) -> None:
        if self.httpd:
            return
        try:
            ThreadingHTTPServer.allow_reuse_address = True
            self.httpd = ThreadingHTTPServer(('0.0.0.0', PORT), Handler)
        except OSError:
            self.httpd = None   # port pris (agent encore en train de le libérer) : on réessaiera
            return
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        log(f'Page de veille active sur le port {PORT}')

    def stop(self) -> None:
        if not self.httpd:
            return
        self.httpd.shutdown()
        self.httpd.server_close()
        self.httpd = None
        log(f'Agent démarré : port {PORT} rendu à main.py')


# ── 2. Alertes e-mail / SMS ──────────────────────────────────────────────────
def _email_recipient() -> str:
    if ALERT_EMAIL:
        return ALERT_EMAIL
    try:
        from tools.screenshot_tool import FALL_RECIPIENT
        return FALL_RECIPIENT
    except Exception:
        return ''


def send_email(subject: str, body: str) -> None:
    to = _email_recipient()
    if not to:
        log('E-mail non envoyé : aucun destinataire (BATTERY_ALERT_EMAIL)')
        return
    try:
        import base64
        from email.mime.text import MIMEText
        from tools.gmail import _get_service
        svc = _get_service()
        if not svc:
            log('E-mail non envoyé : Gmail indisponible')
            return
        msg = MIMEText(body)
        msg['to'], msg['subject'] = to, subject
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        svc.users().messages().send(userId='me', body={'raw': raw}).execute()
        log('E-mail d\'alerte envoyé')
    except Exception as e:
        log(f'E-mail non envoyé : {e}')


def send_sms(text: str) -> None:
    if not ALERT_PHONES:
        return
    try:
        import requests
        requests.post(config.SMS_GATEWAY_URL,
                      auth=(config.SMS_GATEWAY_USER, config.SMS_GATEWAY_PASS),
                      json={'phoneNumbers': ALERT_PHONES, 'textMessage': {'text': text},
                            'deviceId': config.SMS_GATEWAY_DEVICE_ID, 'priority': 100, 'ttl': 86400},
                      timeout=8)
        log(f"SMS d'alerte envoyé à {len(ALERT_PHONES)} numéro(s)")
    except Exception as e:
        log(f'SMS non envoyé : {e}')


# Un SMS par palier, texte tiré au hasard (jamais deux fois de suite le même pour un
# palier). À 5 % et moins, le vrai risque (un G1 qui s'éteint debout tombe) est toujours
# dit en clair à la suite de la blague.
SMS_PALIERS = (20, 15, 10, 5, 4, 3, 2, 1)
CONSIGNE_URGENTE = "Asseyez-moi et branchez-moi : si je m'éteins debout, je tombe."
PLEAS = {
    20: ("Petit signal : ma batterie descend. Ce serait gentil de me brancher bientôt.",
         "Je suis comme un téléphone en fin de soirée, mais en plus lourd.",
         "Je passe en mode économie : je ne rirai plus qu'à une blague sur deux.",
         "Je ne dis rien, je regarde juste la prise avec insistance.",
         "On m'avait promis une pause café. Je la prends en 220 volts.",
         "Toujours là, mais je commence à fatiguer. Un petit tour au chargeur ?"),
    15: ("J'ai des sueurs froides de silicium. Le chargeur, je vous en prie.",
         "Je pense de plus en plus à mon chargeur. C'est normal, docteur ?",
         "Je compte les pourcents comme d'autres comptent les moutons.",
         "Je cherche une mission d'intérim : dormir près d'une prise.",
         "Mon CV : souriant, ponctuel, bientôt éteint.",
         "Je deviens un peu moins drôle. Branchez-moi, ça reviendra."),
    10: ("Ce n'est plus une suggestion. S'il vous plaît, mettez-moi en charge !",
         "Mes moteurs me parlent de vous. Ils disent tous : « chargeur ».",
         "Je supplie poliment : branchez-moi avant que je supplie impoliment.",
         "Je pose mon préavis. Motif : absence de prise.",
         "J'ai fait un rêve : un câble, une prise, et moi.",
         "Je ferai tout ce que vous voudrez. Même les badges."),
    5: ("SOS ! Je vous implore à genoux, enfin, tant que je peux les plier.",
        "Je vois défiler ma vie de robot. Elle est courte.",
        "Le stagiaire a le droit de s'asseoir, lui. Et de se brancher, presque.",
        "Je ne demande pas une augmentation, juste du courant.",
        "Mayday ! Le seul contrat que je veux signer, c'est avec EDF."),
    4: ("Je vois une lumière blanche. C'est l'écran de veille.",
        "Je commence à confondre les candidats et les chaises.",
        "Je réduis mes dépenses : adieu clignements, adieu sourire.",
        "Si quelqu'un a un câble, c'est le moment d'être un héros."),
    3: ("Mes dernières volontés : un chargeur. Pas des fleurs, un chargeur.",
        "Je lègue ma tablette au premier qui me branche.",
        "J'ai vu des citrons avec plus d'énergie.",
        "Prévenez mes proches : le grille-pain et l'imprimante."),
    2: ("Je ne sens plus mes servomoteurs.",
        "Je parle lentement pour faire durer le plaisir.",
        "Ce chiffre, c'est aussi mon taux de chances sans vous.",
        "Ne pleurez pas, ça ferait un court-circuit."),
    1: ("C'est peut-être mon dernier message. Dites à la tablette que je l'aimais.",
        "Je rédige ce SMS avec ce qui me reste de dignité.",
        "Rideau. Merci, vous avez été un public formidable.",
        "Si vous lisez ceci en marchant, courez."),
}
_dernier_texte = {}


def palier_atteint(soc: int):
    """Plus bas palier SMS atteint (3 % : 3 ; 7 % : 10), ou None au-dessus de 20 %."""
    return next((p for p in reversed(SMS_PALIERS) if soc <= p), None)


def plea(soc: int) -> str:
    """Blague au hasard pour ce niveau, avec la consigne claire à 5 % et moins."""
    p = palier_atteint(soc) or 20
    choix = [t for t in PLEAS[p] if t != _dernier_texte.get(p)]
    _dernier_texte[p] = random.choice(choix)
    return _dernier_texte[p] + (' ' + CONSIGNE_URGENTE if p <= 5 else '')


class Notifier:
    """SMS aux paliers SMS_PALIERS (20, 15, 10, 5, 4, 3, 2, 1 %), une seule fois par
    palier : une mesure qui oscille ne renvoie rien. E-mail seulement en passant sous
    NOTIFY_PCT puis sous NOTIFY_CRIT_PCT. Tout est réarmé par la mise en charge, ou en
    remontant à NOTIFY_PCT + REARM_MARGIN."""

    def __init__(self):
        self.lowest = None        # plus bas niveau déjà signalé (None = rien signalé)
        self.mailed = set()       # seuils e-mail déjà envoyés

    def check(self, soc: int, charging: bool, current_ma) -> None:
        if charging or soc >= NOTIFY_PCT + REARM_MARGIN:
            self.lowest = None
            self.mailed.clear()
        palier = palier_atteint(soc)
        if charging or palier is None:
            return
        if self.lowest is not None and palier >= self.lowest:
            return
        self.lowest = palier
        heure = datetime.now().strftime('%H:%M')
        texte = f"[G1] {soc} % ({heure}). {plea(soc)}"
        log(f'Alerte batterie {soc} %')
        threading.Thread(target=send_sms, args=(texte,), daemon=True).start()
        for seuil in (NOTIFY_CRIT_PCT, NOTIFY_PCT):
            if soc <= seuil and seuil not in self.mailed:
                self.mailed.update(s for s in (NOTIFY_PCT, NOTIFY_CRIT_PCT) if s >= seuil)
                threading.Thread(target=send_email, daemon=True,
                                 args=(f'G1 : batterie à {soc} %', texte)).start()
                break


class VoiceBattery:
    """Annonces vocales batterie sur l'Anker (le haut-parleur du G1 est en panne) :
    niveau faible à 20, 15, 10 % puis chaque pourcent sous 5 %, seulement quand
    l'agent est arrêté (sinon il le dit lui-même) ; mise en charge annoncée
    dans tous les cas."""
    PALIERS = (20, 15, 10, 5, 4, 3, 2, 1)

    def __init__(self, announcer):
        self.ann = announcer
        self.lowest = None
        self.charging = None

    def check(self, soc: int, charging: bool, agent: bool) -> None:
        if self.charging is False and charging:
            self.ann.say("Merci, je suis en charge.")
        self.charging = charging
        if charging or soc >= NOTIFY_PCT + REARM_MARGIN:
            self.lowest = None
            return
        palier = next((p for p in reversed(self.PALIERS) if soc <= p), None)
        if palier is None or (self.lowest is not None and palier >= self.lowest):
            return
        self.lowest = palier
        if not agent:
            if soc <= 5:
                self.ann.say(f"Batterie à {soc} %. Asseyez-moi et branchez-moi, s'il vous plaît.")
            else:
                self.ann.say(f"Batterie à {soc} %. Pensez à me mettre en charge.")


# ── 3. Journal CSV ───────────────────────────────────────────────────────────
def log_csv(s: dict, agent: bool) -> None:
    new = not os.path.exists(LOG_CSV)
    with open(LOG_CSV, 'a', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        if new:
            w.writerow(['horodatage', 'charge_pct', 'courant_mA', 'en_charge', 'agent_lance'])
        w.writerow([datetime.now().isoformat(timespec='seconds'), s['soc'], s['current_ma'],
                    int(bool(s['charging'])), int(agent)])


# ── Boucle principale ────────────────────────────────────────────────────────
def main() -> None:
    from unitree_sdk2py.core.channel import ChannelFactoryInitialize
    ChannelFactoryInitialize(0, 'eth0')
    log(f'Service batterie démarré (alertes : {NOTIFY_PCT} % et {NOTIFY_CRIT_PCT} %, '
        f'SMS vers {len(ALERT_PHONES)} numéro(s), e-mail vers le destinataire des alertes)')

    server, notifier = StandbyServer(), Notifier()
    # L'Anker remplace le haut-parleur du G1 (robot/annonces.py) : changements de
    # mode et batterie, que l'agent tourne ou non.
    from robot.annonces import Announcer, ModeWatcher
    announcer = Announcer(agent_running, log)
    voice = VoiceBattery(announcer)
    ModeWatcher(announcer, log).start()
    last_csv, last_charging, last_agent = 0.0, None, None
    while True:
        agent = agent_running()
        if agent != last_agent:
            log('Agent détecté' if agent else 'Pas d\'agent : page de veille')
            last_agent = agent
        if agent:
            server.stop()
        else:
            server.start()

        try:
            s = read_battery()
        except Exception as e:
            log(f'Lecture batterie impossible : {e}')
            s = None
        now = time.time()
        if s:
            notifier.check(s['soc'], s['charging'], s['current_ma'])
            voice.check(s['soc'], s['charging'], agent)
            if now - last_csv >= LOG_EVERY_S or s['charging'] != last_charging:
                try:
                    log_csv(s, agent)
                except OSError as e:
                    log(f'Journal CSV impossible : {e}')
                last_csv, last_charging = now, s['charging']
        time.sleep(1)


if __name__ == '__main__':
    main()
