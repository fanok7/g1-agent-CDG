# G1 Agent — robot d'accueil vocal

Agent vocal d'accueil tournant sur un robot humanoïde **Unitree G1 EDU** (ordinateur
Jetson Orin NX). Trois personnages, choisis au lancement (`--mode`) :

| Mode | Personnage | Doc |
|---|---|---|
| `iinterim` (**par défaut**) | Accueil de l'agence d'intérim I-Interim | [IINTERIM.md](IINTERIM.md) |
| `cdg` | « Charly », accueil passagers du Terminal 2F de Paris-CDG | prompt `SYSTEM_PROMPT_CDG` (`config.py`) |
| `daneel` | Interprète français ⇄ chinois | prompt `SYSTEM_PROMPT_DANEEL` (`config.py`) |

Seul le LLM est distant, l'audio du micro part en streaming vers l'**API OpenAI Realtime**, qui renvoie soit de l'audio à jouer, soit un appel de tool soit les deux. **Tout le reste (capture micro, lecture haut-parleur, gestes, exécution des tools) tourne en local sur le Jetson** ; la vision tourne sur une seconde Jetson (Thor).

```text
┌─ Cloud OpenAI ──────────────┐         ┌─ Jetson Orin NX (local) ──────────────┐
│ gpt-realtime-2.1-mini       │◀──WSS──▶│ main.py (asyncio)                     │
│  • écoute l'audio micro     │ audio + │  • capture micro / joue le HP         │
│  • décide les tool calls    │ events  │  • exécute les tools                  │
│  • génère l'audio réponse   │         │  • supervise vision + librespot       │
└─────────────────────────────┘         └──────────────▲────────────────────────┘
                                                       │ HTTP (push frames + JSON)
                                        ┌──────────────┴────────────────────────┐
                                        │ Jetson Thor — caméra UGREEN           │
                                        │  • InsightFace (visages) + YOLO (GPU) │
                                        └───────────────────────────────────────┘
```

> **La vision ne tourne plus sur l'Orin NX.** InsightFace et YOLO sont déportés sur une
> **Jetson Thor** qui porte la caméra ; l'Orin ne fait plus que recevoir les frames et les
> détections. Voir **[THOR.md](THOR.md)**.

## Vidéo de démonstration 1
[![Demo G1 Agent à l'aéroport](https://img.youtube.com/vi/fDE_c2kgEHU/maxresdefault.jpg)](https://www.youtube.com/watch?v=fDE_c2kgEHU)

## Vidéo de démonstration 2
[![Demo](https://img.youtube.com/vi/pPBh3XzLi3g/hqdefault.jpg)](https://www.youtube.com/watch?v=pPBh3XzLi3g)

## Documentation par fonctionnalité

- **[TABLETTE.md](TABLETTE.md)** — écran tactile du robot : liaison **Bluetooth** (USB en
  secours), une page par mode (`iinterim.html`, `cdg.html`, `daneel.html`), appli
  **G1 Link** de reconnexion, serveur SSE, **dépannage et pistes d'évolution.** À lire
  avant toute intervention sur la tablette.
- **[DASHBOARD.md](DASHBOARD.md)** — dashboard de télémétrie Streamlit : lancement,
  lecture, export Excel. **Mode d'emploi complet.**
- **[STATISTIQUES.md](STATISTIQUES.md)** — la télémétrie côté données (ce qui est
  mesuré, anonymat, fichiers de données).
- **[ASSISTANCE.md](ASSISTANCE.md)** — appel d'assistance humaine (bouton 🆘 + vocal,
  salon Daily, alerte n8n/ntfy, sourdine de l'IA, audio par le robot). Contient la
  procédure de **changement de compte Daily**.
- **[THOR.md](THOR.md)** — vision déportée sur la Jetson Thor : services systemd,
  endpoints de push, diagnostic. **À lire avant toute intervention sur la vision.**
- **[INFRASTRUCTURE.md](INFRASTRUCTURE.md)** — réseau, machines, services, dont la
  **surveillance batterie** (`g1-battery` : page de veille, SMS, journal).
- **[IINTERIM.md](IINTERIM.md)** — le métier côté agence d'intérim : arbre d'accueil,
  reconnaissance des candidats (avec accord), mémoire des visiteurs, garde-fous, tools.

Deux dossiers ne contiennent **pas** de doc vivante :

- **[archives/](archives/)** — contexte passé (passations Thor/SONIC, démos, incidents),
  non tenu à jour.
- **[changements/](changements/)** — journal daté des décisions techniques (pourquoi un
  pipeline local, migration vLLM…).
- **[donnees_reparation/](donnees_reparation/)** — diagnostics matériels (aucun code). Les
  médias lourds (vidéo de constat, manuel constructeur) sont sur le disque du robot mais
  **hors dépôt**.

## Dashboard de télémétrie — démarrage rapide

Streamlit est installé sur le robot. On le lance sur le robot, on le consulte depuis
le PC. **Détails : [DASHBOARD.md](DASHBOARD.md).**

```bash
# sur le robot (SSH) — headless auto
cd /home/unitree/g1_agent_interim && bash scripts/lancer_dashboard.sh
```

Puis, dans le navigateur du PC : **`http://192.168.123.164:8501`**

> **La règle :** le serveur écoute sur `0.0.0.0`, donc les deux adresses du robot
> fonctionnent — il faut prendre **celle du réseau sur lequel ton PC est branché** :
>
> | Comment ton PC est relié au robot | Adresse à utiliser |
> |---|---|
> | Lien direct eth0 (le cas habituel — c'est par là que tu fais SSH) | **`192.168.123.164`** |
> | Même Wi-Fi que le robot | l'IP wlan0, `ip -4 -o addr show wlan0` (aujourd'hui `192.168.0.128`) |
>
> Le `Network URL` imprimé par Streamlit annonce l'adresse Wi-Fi : ce n'est **pas**
> forcément la bonne pour toi. En cas de doute : `ss -tnp | grep :22` sur le robot
> montre l'IP source de ta session SSH — utilise l'adresse du robot sur ce réseau-là.

Le dashboard va chercher les données via `G1_ROBOT_URL`, dont le défaut
(`http://192.168.123.164:8000`) convient tant qu'il tourne **sur le robot** ou sur un PC
relié en eth0. Il n'y a à le surcharger que si le robot n'est joignable que par le Wi-Fi :

```bash
G1_ROBOT_URL="http://<IP-wlan0-du-robot>:8000" bash scripts/lancer_dashboard.sh
```

**Arrêt :** `pkill -f "streamlit run"`.

**Les données brutes sans passer par le dashboard** — `main.py` sert le journal de
télémétrie complet en téléchargement :

```text
http://192.168.123.164:8000/api/export-logs   →  analytics_events_<date>.jsonl
```

C'est la source qu'utilise le dashboard lui-même. Une ligne JSON par événement
(question, tool, note, appel, alerte, santé) — anonyme, voir [STATISTIQUES.md](STATISTIQUES.md).

> ℹ️ L'ancien dashboard `/admin` (Chart.js, servi par la tablette) **a été supprimé**,
> ainsi que le rapport HTML autonome. Le dashboard Streamlit les remplace tous les deux.
>
> ⚠️ `dashboard_stats.py` ≠ `dashboard.py` : ce dernier est le **superviseur ESP32**
> (Flask, port 8888, lancé au boot), à ne pas confondre.

---

## État du matériel aujourd'hui

Le robot n'est pas dans sa configuration nominale. Ces écarts expliquent la plupart des
messages d'erreur au démarrage — **ils sont attendus, il n'y a rien à corriger** :

| Matériel | État | Conséquence |
|---|---|---|
| Micro **Anker PowerConf** | branché, en service, **micro ET haut-parleur** | Remplace le Cubilux cité dans d'anciennes docs. `AUDIO_OUTPUT='usb'` : toute la voix sort par l'Anker |
| **Haut-parleur intégré** du G1 | **muet** depuis le firmware 1.5.6 | Le robot n'a plus de voix si l'Anker est débranché |
| **Carte de contrôle** | **remplacée** le 2026-11-16 | Calibration IMU refaite. Le **mode actif** (marche) reste **en panne** (voir `G1_situation_panne_2026-11-17.md`, hypothèse `basic_demarcate`) : ne pas passer en mode actif sans `~/g1_guardian.py` lancé avant |
| **Batterie** | lue sur `rt/lf/bmsstate` | Niveau affiché sur la tablette, alerte vocale à 15 % (agent), SMS dès 20 % (`g1-battery`) |
| **4 caméras** sur la Thor | en service | ugreen, nez, main gauche, main droite : voir [CAMERAS.md](CAMERAS.md) |
| Caméra **RealSense D435I** | **non branchée** | `/tmp/latest_realsense.jpg` n'est plus écrit → **`scanner_billet` est sans source** |
| **Mains Inspire** RH56E2 | **démontées** | `Connection to (192.168.123.21x, 6000) failed: timed out` au démarrage — sans gravité. Gestes de doigts (RPS, `hand_idle`) inopérants |
| Détection **chute / feu** | code complet mais **commenté** dans `main.py` | Aucune alerte ne partira tant que les 4 lignes ne sont pas décommentées |

## Voir ce que le robot voit

Le flux MJPEG annoté (objets YOLO **et** visages sur la même image) est servi par
`vision_server.py` sur le **port 8080** :

```bash
http://192.168.0.128:8080/          # page avec l'image intégrée  ← le plus confortable
http://192.168.0.128:8080/stream    # le flux brut
http://192.168.0.128:8080/detections # les détections en JSON
```

> **Prendre l'adresse `wlan0` (`192.168.0.128`), pas `192.168.123.164`** : cette dernière
> est sur le réseau interne du robot, injoignable depuis un poste de travail. Si le routage
> ne passe pas, utiliser le transfert de port VSCode (panneau **PORTS** → `8080`) ou
> `ssh -N -L 8080:localhost:8080 unitree@192.168.0.128`, puis ouvrir `localhost:8080`.
>
> L'onglet du navigateur **tourne indéfiniment** sur `/stream` : c'est normal, un flux MJPEG
> est une réponse HTTP qui ne se termine jamais. Ouvrir la racine `/` évite ce symptôme.

Le flux est **plafonné à `STREAM_FPS = 12`** (`vision_server.py`). Sans ce plafond la boucle
réencodait ~95 images/s (~53 Mbit/s) de doublons — la caméra n'en produit qu'~24/s. C'est un
flux de supervision : les boîtes peuvent avoir ~2 s de retard (cadence YOLO).

Pour une image fixe, sans navigateur : `python3 scripts/cam_snapshot.py`.

## Installation

L'agent s'appuie sur **deux interpréteurs Python séparés** sur le Jetson, chacun avec ses dépendances — ils ne sont pas interchangeables :

| Interpréteur | Chemin | Rôle | Pourquoi séparé |
|--------------|--------|------|-----------------|
| **Python 3.8 système** | `/usr/bin/python3.8` | `main.py`, `vision_server.py`, `robot/battery_service.py`, détection chute/feu | Seule version compatible avec le SDK Unitree (DDS) et le runtime TensorRT |
| **Python miniconda** | `/home/unitree/miniconda3/bin/python3` | outils annexes (`g1_boot_watch.py`…) | Historique : `face_id.py` y tournait avant son déplacement sur la Thor |

> ⚠️ **La reconnaissance faciale (`face_id.py`, InsightFace + YOLO) tourne sur la Jetson
> Thor**, pas sur l'Orin : `main.py` la démarre à distance
> (`robot/thor_remote.ensure_thor_vision_running`) et ne reçoit que ses résultats. Les
> étapes 2 et 3 ci-dessous ne concernent plus que l'ancienne installation sur l'Orin ;
> l'installation actuelle est décrite dans [THOR.md](THOR.md).

### 1. Dépendances Python de l'agent (3.8 système)

```bash
python3.8 -m pip install -r requirements.txt
```

Couvre le cœur (audio, WebSocket, tools) **et** la vision embarquée (`ultralytics`, `pyrealsense2`, `opencv`). Le SDK Unitree (`unitree_sdk2py`) est déjà installé sur le robot dans `/home/unitree/unitree_sdk2_python` — **ne pas le réinstaller.**

### 2. Reconnaissance faciale (miniconda)

InsightFace tourne dans l'environnement miniconda. Les modèles (`buffalo_m`) se téléchargent au premier lancement. Vérifier que l'import passe :

```bash
/home/unitree/miniconda3/bin/python3 -c "import insightface; print('OK')"
```

### 3. Modèle YOLO (TensorRT)

`vision_server.py` charge `/home/unitree/yolo26n.engine`. **Un engine TensorRT n'est pas portable** : il est compilé pour un GPU précis et doit être généré *sur le Jetson*. S'il manque, l'exporter depuis les poids `.pt` :

```bash
python3.8 -c "from ultralytics import YOLO; YOLO('yolo26n.pt').export(format='engine')"
mv yolo26n.engine /home/unitree/yolo26n.engine
```

Même logique pour les modules chute/feu (désactivés par défaut) : voir `vision/fall_detection/scripts/export_tensorrt.py`.

### 4. Musique Spotify (optionnel)

La lecture Spotify passe par **librespot** (client Spotify Connect natif), installé via cargo dans `~/.cargo/bin/librespot`. Auth OAuth une seule fois :

```bash
python3.8 scripts/spotify_setup.py
```

### 5. Tokens OAuth Google (optionnel)

Agenda et Gmail nécessitent chacun un token OAuth généré une fois. Les scripts ouvrent un serveur local sur le port 8080 — depuis un poste distant, faire suivre le port : `ssh -L 8080:localhost:8080 unitree@192.168.123.164`.

```bash
python3.8 scripts/calendar_setup.py   # Google Agenda (lecture + création de RDV)
python3.8 scripts/gmail_setup.py      # Gmail (lecture + envoi)
```

---

## Configuration

### Clés API — fichier `.env`

Placé à la racine du repo (ou dans `~/.env`). Seule `OPENAI_API_KEY` est indispensable au démarrage ; les autres n'activent que les tools correspondants.

```text
OPENAI_API_KEY=         # obligatoire — LLM Realtime
SERPER_API_KEY=         # recherche_web
GOOGLE_MAPS_API_KEY=    # lieux / itinéraires
AIRLABS_API_KEY=        # vols temps réel
SPOTIFY_CLIENT_ID=      # musique
SPOTIFY_CLIENT_SECRET=
DAILY_API_KEY=          # appel d'assistance (salon Daily.co) — aujourd'hui dans ~/.env
ASSIST_AUDIO=robot      # 'robot' (défaut) ou 'tablette' — voir ASSISTANCE.md
SUPABASE_URL=           # dossiers de l'agence (formation, badges, intérimaires)
SUPABASE_SERVICE_KEY=
SMS_GATEWAY_URL=        # passerelle SMS (signaler_visiteur, alertes batterie)
SMS_GATEWAY_USER=
SMS_GATEWAY_PASS=
SMS_GATEWAY_DEVICE_ID=
SMS_SAMY_PHONE=         # destinataire des SMS visiteurs
BATTERY_ALERT_PHONE=    # alertes batterie : un ou plusieurs numéros, séparés par des virgules
BATTERY_ALERT_EMAIL=    # facultatif (défaut : destinataire des alertes de chute)
```

Autres réglages facultatifs (valeurs par défaut dans `config.py`) : `BATTERY_ALERT_PCT`
(15, alerte vocale), `BATTERY_NOTIFY_PCT` / `BATTERY_NOTIFY_CRIT_PCT` (20 / 10, SMS et
e-mail), `VISITOR_MEMORY_S`, `VISITOR_SWITCH_ABSENT_S`, `VISITOR_SWITCH_STABLE_S`
(mémoire des visiteurs), `MIC_PRESENCE_HOLD_S`, `GREET_MEMORY_S`.

> Le `.env` contient des secrets : droits **600** (lisible par `unitree` seulement).

> `config.py` charge le `.env` du repo **puis** `~/.env` : les deux emplacements
> fonctionnent, mais en cas de doublon **c'est celui du repo qui gagne** (`load_dotenv`
> n'écrase pas une variable déjà chargée). `DAILY_API_KEY` vit aujourd'hui dans `~/.env`.

### Mode d'accueil

Le personnage et les tools mis en avant dans le prompt dépendent du mode choisi **au
lancement**, via `--mode` :

| Mode | Flag | Usage |
|------|------|-------|
| **I-Interim** | `--mode iinterim` | Accueil agence intérim : RDV déjà pris, intérimaires inscrits, triage des candidats, SMS à Samy, formations/badges, Gmail. Toujours en français. Pas de prise de nouveau RDV sur place. Page tablette `iinterim.html` |
| **CDG** | `--mode cdg` | « Charly », Terminal 2F CDG : vols temps réel, Google Maps, hôtels, transport IDF, multilingue. Page tablette `cdg.html` |
| **Daneel** | `--mode daneel` | Interprète français ⇄ chinois : traduit au lieu de répondre, aucun tool, pas de salutation proactive. Page tablette `daneel.html` (sous-titres seuls) |

Sans `--mode`, `main.py` retombe sur `DEFAULT_MODE` codé en haut de `config.py`
(aujourd'hui `"iinterim"`) — modifiable directement si tu préfères ne jamais avoir à passer le
flag sur ce robot.

---

## Lancement

### Le robot (mode en service aujourd'hui — manuel)

```bash
conda deactivate                       # si un env conda est actif — main.py veut le 3.8 SYSTÈME
cd /home/unitree/unitree_sdk2_python && python3.8 /home/unitree/g1_agent_interim/main.py   # iinterim par défaut
```

`--mode cdg` ou `--mode iinterim` choisit le personnage actif (voir § Mode d'accueil
ci-dessus) — omissible, `main.py` retombe alors sur `DEFAULT_MODE` dans `config.py`.

> **Le répertoire de travail doit être `/home/unitree/unitree_sdk2_python`.** Le SDK Unitree initialise la couche DDS avec des chemins relatifs à ce dossier et lie l'interface `eth0` vers le robot ; lancé ailleurs, la connexion au robot échoue silencieusement.

`main.py` fait tout le reste : init hardware (micro, HP, bras, LED), serveur de la
tablette sur le port 8000, démarrage supervisé des sous-processus vision, connexion
OpenAI, boucles asyncio. Un sous-processus qui crashe est relancé automatiquement, et la
WebSocket OpenAI se reconnecte seule (backoff 2→30 s).

Au démarrage, la console affiche le lien de l'écran :
`[TABLETTE] Ouvre ce lien pour voir l'écran : http://<ip>:8000`.

**Arrêt :** `Ctrl+C`. Si un `main.py` fantôme tient encore le port 8000 :
`pkill -f g1_agent_interim/main.py`.

### Vérifier que la tablette suit

La tablette est reliée **en Bluetooth** (réseau `pan0`, robot = `192.168.50.1`) :

```bash
ip -br link | grep bnep          # bnep0 présent = tablette connectée
cat /var/lib/misc/dnsmasq.leases # adresse donnée à la tablette (192.168.50.x)
curl -s localhost:8000/ping      # {"ok":true} = agent vivant
```

Quand l'agent est arrêté, le port 8000 est tenu par le **service batterie**, qui affiche
« Robot en veille » sur la tablette : `curl -s localhost:8000/api/battery` répond alors
`{"standby": true, ...}`. Détails, pannes et évolutions : **[TABLETTE.md](TABLETTE.md)**.

### Pas de démarrage automatique de l'agent

**L'agent se lance à la main** (choix du 2026-11-20). Le script
`scripts/installer_autostart.sh` (service `g1-main`) existe encore mais **ne doit pas
être installé**. Seule la surveillance batterie démarre seule au boot.

### Services annexes

| Service | Rôle | État |
|---------|------|------|
| `g1-battery` (+ `g1-battery.timer`) | Batterie : page de veille tablette, SMS/e-mail, journal CSV | lancé **2 min après le boot** |
| `bt-nap-pan0`, `dnsmasq-pan0`, `pan0-net`, `bt-agent` | Réseau Bluetooth de la tablette (serveur, DHCP, NAT + pare-feu, appairage) | actifs au boot |
| `adb-reverse-tablet` | Tunnel USB vers la tablette (secours si le Bluetooth ne marche pas) | actif au boot |
| `g1-dashboard` | Superviseur ESP32 `dashboard.py` (Flask, port 8888) | actif au boot |
| `g1-main` | `main.py` au boot | fichier fourni, **à ne pas installer** |

```bash
for s in g1-battery g1-battery.timer bt-nap-pan0 dnsmasq-pan0 pan0-net adb-reverse-tablet g1-dashboard; do
  printf "%-22s %s / %s\n" "$s" "$(systemctl is-enabled $s 2>&1)" "$(systemctl is-active $s 2>&1)"
done
```

