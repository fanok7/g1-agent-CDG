# Téléopération Quest 3 + pinces

État au 2026-11-30. Pilotage des bras du G1 au casque Quest 3, les gâchettes ouvrent et
ferment les pinces. Rien de tout ça ne tourne en même temps que l'agent vocal. Installation
côté PC en § 1, côté Thor en § 5.

## Qui fait quoi

| Machine | Rôle | Logiciel |
|---|---|---|
| **PC** (relié au Quest 3, réseau `192.168.123.x`) | lit le casque/les manettes, calcule les bras, envoie les commandes ; **déclenche les pinces** | `xr_teleoperate` (env conda `tv`) + `pince_quest.py` |
| **Orin NX** `192.168.123.164` | robot : DDS, contrôle bras/corps | aucun code téléop à ajouter |
| **Thor** `192.168.123.166` | **toutes les caméras** et l'**Arduino des pinces** | serveur image (à installer, voir § 3) + `~/pince/pince_service.py` |

Les mains Inspire sont démontées : **ne pas lancer** `Headless_driver_double.py` (il
chercherait des mains absentes). Les pinces les remplacent.

## 1. Installation sur le PC

1. Repo `xr_teleoperate` cloné, env `tv`, mêmes `cert.pem`/`key.pem` que le robot
   (procédure : `~/TELEOP_G1.md` sur l'Orin).
2. Copier `scripts/pince_quest.py` (dépôt `g1_agent_interim` de l'Orin) dans
   `xr_teleoperate/teleop/` :
   ```bash
   scp unitree@192.168.0.128:g1_agent_interim/scripts/pince_quest.py xr_teleoperate/teleop/
   ```
3. Dans `teleop/teleop_hand_and_arm.py` :
   ```python
   from pince_quest import PinceQuest
   pinces = PinceQuest()                    # avant la boucle principale
   # ... dans la boucle, juste après :
   tele_data = tv_wrapper.get_tele_data()
   pinces.update(tele_data)                 # <-- ajout
   ```
4. Tester sans casque : `python pince_quest.py gauche` puis `droite` → doit afficher
   `G OPEN`/`G CLOSED`.
5. Lancer la téléop en **mode manettes** (pas mains), **sans** option main Inspire/Dex.

**Comportement** : gâchette gauche → pince gauche, droite → droite. Une pression = une
bascule. Front montant + hystérésis (0,8 / 0,3), 1 s mini entre deux bascules d'une même
pince, appel HTTP dans un thread (≈0,6 s, la boucle n'attend jamais).

**À vérifier au premier lancement**
- Nom du champ gâchette : le script essaie `left_ctrl_trigger_value`, `left_trigger_value`,
  `left_ctrl_triggerValue`. S'il n'en trouve aucun, il affiche les champs de `tele_data` :
  corriger `_CHAMPS` en haut du fichier.
- Conflit de bouton : si la gâchette sert déjà à autre chose (enregistrement d'épisode,
  pince Dex1 d'origine…), changer de bouton dans `_CHAMPS` (A/X, poignée). Repérer les
  boutons pris : `grep -rn "button\|trigger\|grip" --include=*.py televuer/ teleop/`.
- Le PC doit joindre `http://192.168.123.166:8610/etat` (le script le teste au démarrage).

## 2. Pinces — rappels

- Arduino UNO R4 en USB **sur la Thor** ; seul `~/pince/pince_service.py` ouvre le port.
  **Pas encore démarré au 2026-11-30** → le lancer sur la Thor avant tout essai.
- `GET /pince/gauche|droite` = **bascule** (pas de consigne absolue), réponse = état réel.
  Ne jamais supposer l'état initial.
- Servos alimentés par l'USB : peu de couple, une fermeture qui cale verrouille la
  protection. « Ça ne répond plus » → **couper/remettre le 5 V**, pas un bug logiciel.
- Pince droite : jamais vue bouger depuis la Thor (courant des hubs USB partagés).

## 3. Caméra du casque — le serveur image doit aller sur la Thor

`teleimager` est installé sur l'Orin (`~/teleimager`, env conda `teleimager`), mais il
**ne peut plus marcher là** : l'Orin n'a plus aucune caméra (`/dev/video*` absent), sa
config vise une UGREEN sur un port USB de l'Orin (`1-3.4`) qui n'existe plus, et
`TELEOP_G1.md` parle encore de `--rs` (RealSense, débranchée). Les 4 caméras sont sur la
Thor (voir [THOR.md](THOR.md) § Caméras).

**Décision recommandée : faire tourner le serveur image sur la Thor.** Il ne fait que
lire une caméra et publier en ZeroMQ (port 55555) ; le PC s'y connecte par IP, peu
importe la machine. Ça ne touche pas la règle « contrôle du corps sur l'Orin ».

À faire sur la Thor (pas encore fait — `~/teleimager` n'y existe pas) :
1. Installer `teleimager` (aarch64 ; Python récent OK, il n'a pas besoin du SDK Unitree).
2. `cam_config_server.yaml` : `head_camera` → **ugreen** (vise la table et les pinces),
   identifiée par `physical_path`/lien fixe `~/cameras/ugreen`, jamais `/dev/videoN`.
   Option : `left_wrist_camera`/`right_wrist_camera` → `~/cameras/main_gauche|main_droite`
   (MJPG, 15 fps — les trois HBVCAM partagent un lien USB 2.0).
3. Côté PC, pointer le client image de `xr_teleoperate` vers `192.168.123.166` (au lieu
   de `.164`).

⚠️ **Une caméra ne s'ouvre qu'une fois** : la ugreen est prise par `face_id.py` quand
l'agent vocal tourne. Téléop et agent ne peuvent pas tourner en même temps (arrêter
`face_id` sur la Thor avant la téléop).

## 4. Ordre de lancement

1. Thor : `pince_service.py`, puis serveur image (ugreen), `face_id` arrêté.
2. Orin : robot en mode prêt (rien d'autre ; agent vocal arrêté).
3. PC : `python pince_quest.py gauche` (test), puis `teleop_hand_and_arm.py`.

## 5. Installation côté Thor (`192.168.123.166`)

La Thor porte les 4 caméras et l'Arduino des pinces : elle doit fournir **deux services
réseau** au PC de téléop. Rien d'autre (pas de `xr_teleoperate`, pas de DDS).

| Service | Port | État au 2026-11-30 |
|---|---|---|
| `~/pince/pince_service.py` (pinces) | 8610 HTTP | écrit, **pas démarré** |
| `teleimager` (caméra → casque) | 55555 ZeroMQ | **absent** de la Thor |

Constaté sur la Thor : Python **3.12** système, `uv` dans `~/.local/bin`, Docker présent,
pas de conda. Liens `~/cameras/*` présents ; `ugreen` résout vers `/dev/video0`, mais
`main_gauche` et `main_droite` **ne résolvent pas** (caméras absentes ou lien cassé →
`bash ~/cameras/creer_liens.sh` après vérification des prises).

### 5.1 Service des pinces (à faire en premier)

Démarrer `pince_service.py` en service utilisateur, comme les autres `g1-*` :

```ini
# ~/.config/systemd/user/g1-pince.service
[Unit]
Description=G1 pinces : service HTTP, seul propriétaire du port série de l'Arduino
After=default.target

[Service]
ExecStart=/usr/bin/python3 %h/pince/pince_service.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload && systemctl --user enable --now g1-pince
curl -s http://127.0.0.1:8610/etat          # "ok <port>" attendu, 503 si Arduino absent
```

À vérifier : `pyserial` disponible pour le Python système ; l'utilisateur dans le groupe
`dialout`. **Depuis l'Orin**, `curl http://192.168.123.166:8610/etat` doit répondre (le PC
passera par le même réseau `192.168.123.x`) — ouvrir le port 8610 si un pare-feu tourne.
Ne **pas** appeler `/pince/*` pendant le test : chaque appel fait bouger une pince.

### 5.2 teleimager (caméra ugreen vers le casque)

`teleimager` exige **Python ≥3.8, <3.11** : le 3.12 système ne convient pas. Venv 3.10 avec uv :

```bash
cd ~ && git clone https://github.com/unitreerobotics/teleimager.git
cd teleimager
uv venv --python 3.10 .venv && source .venv/bin/activate
uv pip install -e .            # suffit pour ZeroMQ (le extra [server] = WebRTC/pyuvc, inutile ici)
```

Vérifier que `opencv-python` s'installe en aarch64 (sinon `opencv-python-headless`).

#### Config `~/teleimager/cam_config_server.yaml`

Seule la tête est utile au départ. Identifier la caméra **par prise**, jamais par numéro
(`/dev/videoN` change, les HBVCAM sont identiques) :

```yaml
head_camera:
  enable_zmq: true
  zmq_port: 55555
  enable_webrtc: false
  webrtc_port: 60001
  webrtc_codec: h264
  type: opencv
  image_shape: [480, 640]
  binocular: false
  fps: 30
  video_id: null
  serial_number: null
  physical_path: /sys/devices/platform/bus@0/a80aa10000.usb/usb1/1-4/1-4.2/1-4.2:1.0   # ugreen, prise usb-0:4.2
left_wrist_camera:
  enable_zmq: false
  # ... (garder la structure du fichier d'origine)
right_wrist_camera:
  enable_zmq: false
```

Le chemin ci-dessus vient de `readlink -f /sys/class/video4linux/video0/device` le
2026-11-30 ; le recalculer si la ugreen change de prise. Caméras des mains plus tard :
`main_gauche`/`main_droite`, `type: opencv`, MJPG, 15 fps (lien USB 2.0 partagé à trois).

#### Conflits de caméra — le point bloquant

Une caméra ne s'ouvre qu'une fois. La **ugreen** est tenue par **`g1-face-id`** (relancé par
`g1-face-id-watch`). Pendant la téléop :

```bash
systemctl --user stop g1-face-id-watch g1-face-id
```

et les relancer après (`start`). Ne pas toucher à `g1-visage` / `g1-cameras` (ils utilisent
le **nez**, pas la ugreen). Alternative future : publier la ugreen en ROS 2 via
`g1-cameras` et faire lire teleimager/face_id comme abonnés — pas fait.

#### Lancer et tester

```bash
cd ~/teleimager && source .venv/bin/activate
python -m teleimager.image_server          # (pas --rs : la RealSense n'est pas branchée)
```

Test : depuis le PC, `teleimager-client` (ou le client de `xr_teleoperate`) sur
`192.168.123.166:55555`. Côté PC, remplacer l'IP image `.164` par `.166`.

En faire ensuite un service `g1-teleimager` **non activé au boot** (sinon il volerait la
ugreen à face_id) : `ExecStart=%h/teleimager/.venv/bin/python -m teleimager.image_server`,
`WorkingDirectory=%h/teleimager`.

### 5.3 Ce que la Thor n'installe pas

- `xr_teleoperate` : sur le PC (Python 3.8, pinocchio, DDS — décision déjà prise).
- Driver des mains Inspire : mains démontées.
- Rien côté Orin à part le robot en mode prêt et l'agent vocal arrêté.

### 5.4 Checklist

- [ ] `g1-pince` actif, `/etat` répond depuis l'Orin
- [ ] Liens `~/cameras/main_*` réparés (si caméras des mains voulues)
- [ ] `teleimager` cloné, venv 3.10, config ugreen par `physical_path`
- [ ] Procédure arrêt/relance `g1-face-id` connue
- [ ] Flux reçu sur le PC via `192.168.123.166:55555`
