# Infrastructure : machines, réseau, lancement, services, audio

<p align="center"><img src="schemas/schema_infrastructure.png" alt="Vue d'ensemble : Orin NX et Thor" width="760"/></p>

## 1. Machines

| Machine | Adresse | Rôle |
| --- | --- | --- |
| Jetson **Orin NX** (dans le G1) | `192.168.123.164` (eth0), `192.168.0.128` (wlan0) | `main.py`, SDK Unitree, tablette, services ci-dessous |
| Jetson **Thor** | `192.168.123.166` (alias SSH `thor`) | caméras, vision GPU, micro, visage, pinces : [THOR.md](THOR.md) |
| Carte robot (RockChip) | `192.168.123.161` | contrôle bas niveau Unitree |
| Tablette Android | `192.168.50.x` (Bluetooth PAN, robot = `192.168.50.1`) | écran tactile : [TABLETTE.md](TABLETTE.md) |
| OpenAI | cloud | modèle Realtime : écoute, décide des tools, génère la voix |

Le réseau `192.168.123.x` est interne au robot : **depuis un PC, passer par l'adresse wlan0**
de l'Orin. Si le routage ne passe pas : transfert de port VSCode (panneau PORTS), ou
`ssh -N -L 8080:localhost:8080 unitree@192.168.0.128`.

### Ports de l'Orin

| Port | Service |
| --- | --- |
| 8000 | tablette (`tablet_server`, dans `main.py`) ; page « Robot en veille » de `g1-battery` quand l'agent est arrêté |
| 8080 | `vision_server.py` : réception des envois de la Thor, flux MJPEG `/stream` |
| 8090 | `samy-agenda` (agenda de Samy pour son écran ESP32) |
| 8501 | dashboard de télémétrie Streamlit ([TELEMETRIE.md](TELEMETRIE.md)) |
| 8888 | `dashboard.py` : superviseur de l'ESP32 de la bouche |
| 9876 (local) | socket des émotions vers `dashboard.py` |

### Dépannage réseau

```bash
sudo ip route add default via 192.168.0.1 dev wlan0          # route Internet manquante
echo "nameserver 8.8.8.8" | sudo tee /etc/resolv.conf         # DNS
sudo timedatectl set-ntp true && sudo timedatectl set-timezone Europe/Paris   # heure fausse après reboot
```

## 2. Lancer l'agent

Toujours depuis `/home/unitree/unitree_sdk2_python` (le SDK y initialise DDS et
`robot/audio.py` y importe le module `wav`), avec le Python 3.8 **système** :

```bash
conda deactivate   # si un env conda est actif
cd /home/unitree/unitree_sdk2_python && python3.8 /home/unitree/g1_agent_interim/main.py [options]
```

| Option | Effet |
| --- | --- |
| `--mode iinterim` | accueil de l'agence (**défaut** : `DEFAULT_MODE` dans `config.py`) |
| `--mode cdg` | « Charly », accueil des passagers du Terminal 2F de CDG |
| `--mode daneel` | interprète français ⇄ chinois (traduction activée d'office) |
| `--no-translate` | garde le personnage daneel sans traduire |
| `--translate` | force la traduction sur un autre mode (diagnostic) |

Les options inconnues sont ignorées. **Arrêt** : `Ctrl+C`. Un `main.py` fantôme tient le
port 8000 : `pkill -f g1_agent_interim/main.py`.

**Pas de démarrage automatique de l'agent** (choix du 2026-11-20) : il se lance à la main.

## 3. Services de l'Orin

| Service | Rôle | Démarrage |
| --- | --- | --- |
| `g1-battery` (+ `g1-battery.timer`) | batterie : page de veille, SMS, journal, annonces vocales | 2 min après le boot |
| `g1-dashboard` | `dashboard.py`, superviseur ESP32 (bouche), port 8888 | boot |
| `samy-agenda` | `Ecran_de_samy/samy_agenda_server.py`, agenda pour l'écran de Samy | boot |
| `bt-nap-pan0`, `dnsmasq-pan0`, `pan0-net`, `bt-agent` | réseau Bluetooth de la tablette (serveur, DHCP, NAT + pare-feu, appairage) | boot |
| `adb-reverse-tablet` | tunnel USB vers la tablette (secours) | boot |

Unités fournies dans `scripts/` (sauf `samy-agenda`, installée à la main), installées dans
`/etc/systemd/system/`.

```bash
for s in g1-battery g1-battery.timer g1-dashboard samy-agenda bt-nap-pan0 dnsmasq-pan0 pan0-net adb-reverse-tablet; do
  printf "%-22s %s / %s\n" "$s" "$(systemctl is-enabled $s 2>&1)" "$(systemctl is-active $s 2>&1)"
done
```

## 4. Batterie (`g1-battery`)

`robot/battery_service.py`, indépendant de l'agent.

- **Page de veille** : agent arrêté, il sert sur le port 8000 une page « Robot en veille »
  avec le niveau de batterie. Il libère le port en moins d'une seconde quand `main.py`
  démarre, et le reprend à son arrêt.
- **SMS** à chaque pourcent perdu sous `BATTERY_NOTIFY_PCT` (20 %), une fois par valeur,
  aux numéros de `BATTERY_ALERT_PHONE` (séparés par des virgules). **E-mail** sous 20 % puis
  sous `BATTERY_NOTIFY_CRIT_PCT` (10 %), à `BATTERY_ALERT_EMAIL`. Réarmé par la charge.
- **Voix** : agent lancé, c'est l'agent qui prévient (`battery_alert_loop`, sous 15 %,
  toutes les 60 s) ; agent arrêté, c'est le service (20, 15, 10 % puis sous 5 %).
- **Journal** : `~/g1_battery_log.csv` (une ligne par minute et à chaque début ou fin de
  charge) ; log du service : `~/g1_battery.log`.

```bash
systemctl status g1-battery
sudo systemctl restart g1-battery
sudo systemctl disable g1-battery.timer   # ne plus le lancer au boot
```

## 5. Audio

### Sortie : l'Anker PowerConf

Le haut-parleur intégré du G1 est **muet** depuis le firmware 1.5.6 (il accepte le son sans
rien jouer). Tous les sons sortent sur l'**Anker PowerConf**, branché sur l'Orin
(`AUDIO_OUTPUT=usb`, défaut) : voix de l'agent, Spotify, musique de l'agence, voix du
responsable pendant un appel. La sortie USB est exclusive, donc un **mélangeur unique**
(`robot/audio.py`, `_UsbMixer`) les combine. Volume : boutons + / − de l'Anker. Sans
haut-parleur USB, repli sur celui du robot.

**Annonces** (`robot/annonces.py`, voix Piper locale `robot/piper_tts.py`) : le service
batterie refait sur l'Anker les annonces que le robot ne peut plus dire, que l'agent tourne
ou non : changement de mode de locomotion (lu par `GetFsmId`, lecture seule), mise en
charge, batterie faible. Agent lancé, la phrase est déposée dans `/tmp/g1_annonces/` et
`main.py` la joue, micro coupé. Phrases : `FSM_PHRASES`.

### Entrée : le micro de la caméra ugreen

Depuis le 2026-11-30, l'agent écoute le micro de la **caméra ugreen** (tête, branchée sur la
Thor) en son brut. L'Anker ne sert plus que de haut-parleur : son traitement intégré
déformait la voix (test du 2026-11-30, même phrase : ugreen transcrite exactement, Anker
« T'as vu quoi ? »). Transport par `ssh thor` (`robot/thor_mic.py`), voir [THOR.md](THOR.md).

Réglages en place (`.env`) :

| Variable | Valeur | Rôle |
| --- | --- | --- |
| `MIC_SOURCE` | `ugreen` | micro de la caméra ; `anker` sinon |
| `MIC_DENOISE` | `0` | filtres coupés : ils dégradaient la transcription. Existent encore : `ventilo` (soustraction du souffle), `dfn` (DeepFilterNet 3, `models/deepfilternet3_streaming.onnx`) |
| `MIC_RMS_THRESHOLD` | `1500` | ignore ce qui est sous ce niveau (souffle de fond de la caméra ≈ 1100) |
| `MIC_GAIN` | `1.0` | gain avant envoi à OpenAI |

Garde-fous dans `agent/events.py` :

- **Micro ouvert seulement si un visage proche est vu** dans les `MIC_PRESENCE_HOLD_S`
  dernières secondes (8 s).
- **Anti-écho** : micro coupé pendant que le robot parle, puis `ECHO_GUARD_S` (1,2 s).
  Sans ça, la fin de ses phrases repartait vers OpenAI (« Bonjour. » fantômes).
- **3 s de silence** envoyées après la parole : sans elles, la détection de fin de phrase
  d'OpenAI ne se déclenche jamais.
