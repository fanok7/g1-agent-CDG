# G1 Agent — robot d'accueil vocal

Agent vocal d'accueil pour un robot humanoïde **Unitree G1 EDU**. Il écoute, répond à voix
haute, fait des gestes, affiche des informations sur une tablette et peut appeler un
humain. Deux personnages, choisis au lancement :

| Mode | Personnage | Détails |
| --- | --- | --- |
| `iinterim` (**défaut**) | accueil de l'agence d'intérim I-Interim : rendez-vous, intérimaires inscrits, formations, badges, SMS au directeur | [docs/IINTERIM.md](docs/IINTERIM.md) |
| `cdg` | « Charly », accueil des passagers du Terminal 2F de Paris-CDG : vols, transports, hôtels, multilingue | prompt `SYSTEM_PROMPT_CDG` dans `config.py` |

<p align="center"><img src="docs/schemas/schema_architecture.png" alt="Architecture : cloud OpenAI, Jetson Orin NX, Jetson Thor" width="760"/></p>

Seul le modèle de langage est distant : l'audio part en continu vers l'**API OpenAI Realtime**
(`gpt-realtime-2.1-mini`), qui renvoie la voix à jouer et les tools à appeler. Tout le
reste tourne sur le robot : la **Jetson Orin NX** exécute l'agent, les tools, les gestes,
l'audio et la tablette ; la **Jetson Thor** porte les caméras, la vision sur GPU, le micro
et le visage.

## Démonstrations

[![Démo à l'aéroport](https://img.youtube.com/vi/fDE_c2kgEHU/maxresdefault.jpg)](https://www.youtube.com/watch?v=fDE_c2kgEHU)

[![Démo](https://img.youtube.com/vi/pPBh3XzLi3g/hqdefault.jpg)](https://www.youtube.com/watch?v=pPBh3XzLi3g)


[![Démo](https://img.youtube.com/vi/L2ULhze8dOs/hqdefault.jpg)](youtube.com/shorts/L2ULhze8dOs?feature=share)

## Schémas

Cliquer sur un schéma ouvre la doc qui l'explique. Sources modifiables (draw.io) dans
[docs/schemas/](docs/schemas/).

<table>
  <tr>
    <td align="center"><a href="docs/INFRASTRUCTURE.md"><img src="docs/schemas/schema_infrastructure.png" alt="Vue d'ensemble : Orin NX et Thor" width="380"/></a><br/>Infrastructure : Orin NX et Thor</td>
    <td align="center"><a href="docs/THOR.md"><img src="docs/schemas/schema_thor.png" alt="Vision sur la Thor, réception sur l'Orin NX" width="380"/></a><br/>Vision sur la Thor</td>
  </tr>
  <tr>
    <td align="center"><a href="docs/THOR.md"><img src="docs/schemas/schema_4_cameras.jpg" alt="Les 4 caméras du robot" width="380"/></a><br/>Les 4 caméras du robot</td>
    <td align="center"><a href="docs/TABLETTE.md"><img src="docs/schemas/schema_tablette.png" alt="Tablette et Orin NX : USB, SSE et POST" width="380"/></a><br/>Tablette tactile</td>
  </tr>
  <tr>
    <td align="center"><a href="docs/ASSISTANCE.md"><img src="docs/schemas/schema_assistance.png" alt="Déroulé d'un appel d'assistance" width="380"/></a><br/>Appel d'assistance humaine</td>
    <td></td>
  </tr>
</table>

## Le matériel aujourd'hui

Le robot n'est pas dans sa configuration d'origine. Ces écarts expliquent la plupart des
messages au démarrage : ils sont attendus.

| Élément | État |
| --- | --- |
| Haut-parleur intégré du G1 | **muet** depuis le firmware 1.5.6 : tous les sons sortent sur l'**Anker PowerConf** (USB, sur l'Orin) |
| Micro | celui de la **caméra ugreen** (sur la Thor), son brut, transmis par SSH. L'Anker ne sert plus que de haut-parleur |
| Caméras | 4 sur la Thor : ugreen (visages, objets), nez (regard), main gauche, main droite |
| RealSense D435I | branchée nulle part : `scanner_billet` est sans source |
| Mains Inspire RH56E2 | **démontées**, remplacées par des pinces (téléop) : poignée de main et pierre-feuille-ciseaux coupés |
| Visage | ESP32 + 3 écrans OLED sur la Thor (expressions, bouche, regard) |
| Mode actif (marche) | rétabli le 2026-11-17 : l'accéléromètre de l'IMU du bassin était dans le mauvais repère ([diagnostic](docs/donnees_reparation/README.md)). Par prudence, lancer `~/g1_guardian.py` avant de passer en mode actif |
| Google Maps | coupé (`GOOGLE_MAPS_ENABLED`) : facturation du projet Google Cloud désactivée |
| Détection de chute / feu | code prêt, désactivé (`FALL_DETECTION` / `FIRE_DETECTION` dans `config.py`) |

## Installation

Sur l'Orin NX, avec le **Python 3.8 système** (seule version compatible avec le SDK Unitree
et TensorRT) :

```bash
python3.8 -m pip install -r requirements.txt
```

Déjà en place sur le robot, à ne pas réinstaller : le SDK Unitree
(`/home/unitree/unitree_sdk2_python`), le binaire Piper (`~/piper/`), librespot (Spotify),
le modèle YOLO `/home/unitree/yolo26n.engine`, et dans `models/` (non versionné, trop
lourd) le modèle de voix `ecapa_tdnn.onnx` (export ONNX de `astrolabos/ecapa-tdnn` sur
Hugging Face, sert à reconnaître la voix de Samy) et `deepfilternet3_streaming.onnx`
(débruitage, coupé par défaut).

- La reconnaissance faciale tourne **sur la Thor** : installation et déploiement dans
  [docs/THOR.md](docs/THOR.md).
- Un engine TensorRT se génère sur le Jetson lui-même, il n'est pas portable :
  `python3.8 -c "from ultralytics import YOLO; YOLO('yolo26n.pt').export(format='engine')"`.
- Jetons OAuth, une fois chacun : `scripts/calendar_setup.py` (agenda de Samy),
  `scripts/gmail_setup.py` (e-mails d'alerte), `scripts/spotify_setup.py`,
  `scripts/samy_voice_setup.py` (empreinte de la voix de Samy).

## Configuration

Tous les réglages sont en haut de `config.py` (section RÉGLAGES). Les secrets vont dans
`.env` à la racine du dépôt (ou `~/.env` ; en cas de doublon, celui du dépôt gagne), droits
600. Ils ne sont lus **qu'au lancement** : relancer `main.py` après une modification.

| Variable | Usage |
| --- | --- |
| `OPENAI_API_KEY` | **obligatoire** |
| `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | dossiers de l'agence (intérimaires, formations, badges) |
| `SMS_GATEWAY_URL`, `_USER`, `_PASS`, `_DEVICE_ID`, `SMS_SAMY_PHONE` | SMS au directeur (`signaler_visiteur`) |
| `DAILY_API_KEY` | appel d'assistance ([docs/ASSISTANCE.md](docs/ASSISTANCE.md)) |
| `G1_ADMIN_TOKEN` | protège les routes sensibles des ports 8000, 8080 et 8888 ; **même valeur sur la Thor** |
| `MIC_SOURCE`, `MIC_RMS_THRESHOLD`, `MIC_GAIN`, `MIC_DENOISE` | micro ([docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) § Audio) |
| `BATTERY_ALERT_PHONE`, `BATTERY_ALERT_EMAIL` | alertes batterie du service `g1-battery` |
| `SERPER_API_KEY`, `AIRLABS_API_KEY`, `GOOGLE_MAPS_API_KEY`, `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET` | recherche web, vols, cartes, musique |
| `VISAGE=0`, `G1_NOEL=0`, `G1_VERBOSE_LOGS=1` | couper le visage, couper le ton de Noël, logs détaillés |

## Lancer

```bash
conda deactivate   # si un env conda est actif : main.py veut le Python 3.8 système
cd /home/unitree/unitree_sdk2_python && python3.8 /home/unitree/g1_agent_interim/main.py            # iinterim
cd /home/unitree/unitree_sdk2_python && python3.8 /home/unitree/g1_agent_interim/main.py --mode cdg # Charly (CDG)
```

Le dossier de travail **doit** être `/home/unitree/unitree_sdk2_python` : le SDK y initialise
DDS, et `robot/audio.py` y importe le module `wav`. Lancé ailleurs, le robot ne répond pas.

`main.py` fait le reste : initialisation du robot, serveur de la tablette (port 8000),
vision, connexion à OpenAI (reconnexion automatique), relance des sous-processus qui
plantent. **Arrêt** : `Ctrl+C`. Un `main.py` fantôme tient le port 8000 :
`pkill -f g1_agent_interim/main.py`.

L'agent se lance **à la main** : pas de démarrage automatique (choix du 2026-11-20). Les
services du robot (batterie, Bluetooth de la tablette, superviseur ESP32) démarrent seuls au
boot ; liste dans [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md).

### Vérifier que tout suit

```bash
curl -s localhost:8000/ping        # {"ok":true} : l'agent tourne
ip -br link | grep bnep            # bnep0 présent : la tablette est reliée en Bluetooth
ssh thor 'systemctl --user is-active g1-face-id'   # la vision tourne sur la Thor
```

Voir ce que voit le robot, depuis un PC : `http://192.168.0.128:8080/` (adresse Wi-Fi de
l'Orin ; `192.168.123.x` est le réseau interne du robot). Image fixe :
`python3 scripts/cam_snapshot.py`.

## Dépannage rapide

| Symptôme | Cause probable | Solution |
| --- | --- | --- |
| Le robot ne répond plus | drapeau resté après un plantage | `rm /tmp/agent_responding` |
| Le robot reste muet après un appel d'assistance | sourdine restée | `rm /tmp/ai_paused` |
| Aucun son | Anker débranché | log `[AUDIO] Sons sur PowerConf` ; volume : boutons de l'Anker |
| Le robot ne salue personne, micro jamais ouvert | la Thor n'envoie rien (jeton, service) | [docs/THOR.md](docs/THOR.md) § Dépannage |
| Il se répond à lui-même | écho de sa propre voix | `ECHO_GUARD_S` dans `config.py` |
| Tablette « Robot en veille » | `main.py` arrêté | normal : lancer `main.py` |
| Tablette blanche | ni `main.py` ni `g1-battery` sur le port 8000, ou Bluetooth tombé | [docs/TABLETTE.md](docs/TABLETTE.md) § 7 |
| `Connection to (192.168.123.21x, 6000) failed` | mains Inspire démontées mais `INSPIRE_HANDS=1` | remettre `INSPIRE_HANDS=0` |
| Bouche ESP32 immobile | `dashboard.py` arrêté | `systemctl status g1-dashboard` |
| Heure fausse après un reboot | pas de NTP | `sudo timedatectl set-ntp true` |

## Organisation du dépôt

```text
main.py            point d'entrée : robot, tablette, vision, boucles asyncio
config.py          réglages, personnages (prompts), tools désactivés ou endormis
ipc.py             chemins des fichiers /tmp échangés entre processus
choices.py         libellés des boutons de la tablette et leurs traductions
analytics.py       télémétrie anonyme
agent/             conversation OpenAI Realtime : session, événements, réflexes, visiteurs
robot/             matériel : audio, gestes, bras, batterie, LED, visage, micro de la Thor
tools/             les tools appelés par le modèle (un fichier par domaine)
tablet_server/     serveur de la tablette (FastAPI + SSE) et ses pages
vision/            réception de la vision (Orin), face_id (Thor), chute/feu, jeu PFC
scripts/           installations ponctuelles, OAuth, unités systemd, diagnostics
tests/             tests unitaires (python3.8 -m pytest tests)
docs/              documentation détaillée
dashboard.py       superviseur de l'ESP32 de la bouche (port 8888)
dashboard_stats.py dashboard de télémétrie (Streamlit, port 8501)
tablette_g1link/   appli Android qui garde la tablette reliée au robot
conversation_data/ corpus de conversations (hors git) et son anonymiseur
```

## Documentation

| Doc | Sujet |
| --- | --- |
| [docs/IINTERIM.md](docs/IINTERIM.md) | le métier de l'agence : arbre d'accueil, reconnaissance des candidats avec accord, garde-fous, tools |
| [docs/TABLETTE.md](docs/TABLETTE.md) | écran tactile : Bluetooth, pages par mode, serveur SSE, dépannage |
| [docs/ASSISTANCE.md](docs/ASSISTANCE.md) | appel d'un responsable humain (Daily.co, n8n, sourdine de l'IA) |
| [docs/THOR.md](docs/THOR.md) | la Jetson Thor : caméras, vision, micro, visage, déploiement |
| [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) | machines, réseau, ports, services, batterie, audio |
| [docs/TELEMETRIE.md](docs/TELEMETRIE.md) | statistiques anonymes et dashboard |
| [docs/TELEOP.md](docs/TELEOP.md) | téléopération au casque Quest 3 et pinces |
| [docs/changements/](docs/changements/) | journal daté des décisions (le « pourquoi ») |
| [docs/archives/](docs/archives/) | contexte passé, non tenu à jour |
| [docs/donnees_reparation/](docs/donnees_reparation/) | diagnostics matériels |
| [vision/fall_detection/](vision/fall_detection/README.md), [vision/fire_detection/](vision/fire_detection/README.md) | modules chute et feu (désactivés) |
