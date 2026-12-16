# La Jetson Thor : caméras, vision, micro, visage

Le robot a deux ordinateurs reliés en Ethernet sur le réseau interne `192.168.123.x` :

- **Orin NX** (`192.168.123.164`) : `main.py`, l'agent, le SDK Unitree, la tablette.
- **Thor** (`192.168.123.166`) : toutes les caméras, la vision sur GPU, le micro, le visage,
  l'Arduino des pinces.

L'Orin n'a pas d'`onnxruntime` GPU utilisable : `face_id.py` y montait à 610 % de CPU et
saturait la machine qui gère l'audio temps réel. La Thor (GPU Blackwell, JetPack R38.2.1)
fait donc les calculs, et l'Orin ne fait que recevoir les résultats.

<p align="center"><img src="schemas/schema_thor.png" alt="Vision sur la Thor, réception sur l'Orin NX" width="760"/></p>

## Caméras

Les quatre sont branchées sur la Thor (état au 2026-11-26) :

<p align="center"><img src="schemas/schema_4_cameras.jpg" alt="Les 4 caméras du robot" width="560"/></p>

| Nom | Emplacement | Modèle | Prise USB | Nom fixe | Sert à |
| --- | --- | --- | --- | --- | --- |
| **ugreen** | tête, vise la table et les pinces | UGREEN 2K | `usb-0:4.2` | `~/cameras/ugreen` | `face_id.py` (visages, présence, objets), **micro de l'agent**, téléop |
| **nez** | nez du visage, regarde devant | HBVCAM | `usb-0:2.1.2` | `~/cameras/nez` | regard des yeux (service `g1-visage`) |
| **main_gauche** | main gauche | HBVCAM | `usb-0:2.1.3` | `~/cameras/main_gauche` | pinces, téléop |
| **main_droite** | main droite | HBVCAM | `usb-0:2.2` | `~/cameras/main_droite` | pinces, téléop |

Règles :

- **Jamais de `/dev/videoN` en dur** : les numéros changent au redémarrage et les trois
  HBVCAM sont identiques (même nom, même numéro de série). Seule la prise USB les distingue.
  `~/cameras/<nom>` pointe vers `/dev/v4l/by-path/…` et suit la prise. Après un
  rebranchement : vérifier les prises, puis `bash ~/cameras/creer_liens.sh`.
- **Une caméra ne s'ouvre qu'une fois.** La ugreen est prise par `face_id.py`, le nez par
  `g1-visage`. Pas de téléop vidéo pendant que l'agent tourne.
- Les trois HBVCAM partagent un lien USB 2.0 : rester en MJPG.
- Le nez est diffusé en ROS 2 (conteneur `g1_cameras`, service `g1-cameras`, topic
  `/cameras/nez/image/compressed`, limité à la Thor). Détails : `~/g1_ros_cameras/`.
- La **RealSense D435I n'est branchée nulle part** : `scanner_billet`,
  `/tmp/latest_realsense.jpg` et `vision/realsense_remote_push.py` sont sans source.

Vérifier : `ls -l ~/cameras/` (sur la Thor), `~/cam_view.py` pour voir les images.

## Services sur la Thor

Services `systemd --user` (`loginctl enable-linger unitree` : ils démarrent au boot sans
session ouverte).

| Service | Rôle |
| --- | --- |
| `g1-face-id` | `face_id.py` : InsightFace (`buffalo_m`) + YOLO (`yolo26n.onnx`) sur la même image ugreen, en `CUDAExecutionProvider`. Envoie tout à l'Orin |
| `g1-face-id-watch` | relance `g1-face-id` ; le met en pause quand l'agent est arrêté (flux figé = normal) |
| `g1-visage` | regard des yeux à partir de la caméra du nez (position du visage, aucun moteur) |
| `g1-cameras` | diffusion ROS 2 de la caméra du nez |
| `g1-realsense-push` | **désactivé** (RealSense débranchée) |
| `g1-pince` | pinces, port 8610 : voir [TELEOP.md](TELEOP.md) |

```bash
ssh thor 'systemctl --user status g1-face-id --no-pager -l -n 60'
```

Au lancement, `main.py` redémarre `g1-face-id` par SSH (`robot/thor_remote.py`) pour partir
d'un état propre. Thor injoignable : un log, et l'agent continue sans vision.

## Ce que l'Orin reçoit

`vision/vision_server.py` (Orin, port 8080) ne fait **aucune** inférence. Il reçoit les
envois de la Thor et écrit les fichiers `/tmp` que lisent les tools (chemins dans `ipc.py`) :

| Route | Émetteur | Écrit |
| --- | --- | --- |
| `POST /push_face_state` | `face_id.py` | `/tmp/face_id_state.json` |
| `POST /push_ugreen_frame` | `face_id.py` | `/tmp/latest_ugreen.jpg` |
| `POST /push_yolo_ugreen` | `face_id.py` | fusionné dans `/tmp/vision_state.json` |
| `POST /push_realsense` | `realsense_remote_push.py` | `/tmp/latest_realsense.jpg` (plus alimenté) |
| `GET /stream` (alias `/stream/face`) | — | flux MJPEG : objets et visages sur l'image ugreen |
| `GET /detections` | — | détections courantes en JSON |

Le flux se regarde depuis un PC sur `http://192.168.0.128:8080/stream` (adresse Wi-Fi de
l'Orin). Les boîtes peuvent avoir jusqu'à ~2 s de retard sur l'image : l'annotation se fait
à la demande, avec les dernières détections reçues.

**Jeton** : si `G1_ADMIN_TOKEN` est fixé sur l'Orin, `vision_server.py` refuse (401) tout
envoi sans lui, **sans rien écrire dans le log de l'agent**. La Thor le lit dans
`~/.g1_admin_token.env` (droits 600), chargé par le drop-in
`~/.config/systemd/user/g1-face-id.service.d/jeton.conf`. Il doit être identique des deux côtés.
Symptômes d'un jeton absent ou différent : flux figé, pas de `/tmp/face_id_state.json`,
micro jamais ouvert, pas de salut.

## Micro et visage, par `ssh thor`

L'Orin a un alias SSH `thor` (`~/.ssh/config`, clé `~/.ssh/id_ed25519`, `BatchMode`).

- **Micro** (`robot/thor_mic.py`, `MIC_SOURCE=ugreen`) : `arecord` sur la Thor lit le micro
  de la caméra ugreen, et le son brut arrive par SSH dans `send_audio_loop`. Si la Thor ne
  répond pas, l'agent bascule sur le micro de l'Anker jusqu'à la prochaine réouverture du
  micro (reconnexion OpenAI ou relance de `main.py`).
- **Visage** (`robot/visage.py`, `VISAGE=0` pour couper) : ESP32 et 3 écrans OLED branchés
  sur la Thor. L'Orin envoie l'expression, le volume de la voix (bouche) et les émotions
  brèves à `~/visage/visage_pont.py`. Nouvel essai toutes les 10 s si la Thor ne répond pas.

## Déployer `face_id.py`

La Thor exécute **sa propre copie** dans `~/g1_face_id/`, pas le dépôt. Une correction ici
reste sans effet tant qu'elle n'est pas envoyée :

```bash
./scripts/deploy_thor.sh             # envoie ipc.py, face_id.py, realsense_remote_push.py et les photos, puis redémarre
./scripts/deploy_thor.sh --dry-run   # montre ce qui changerait
```

Les photos de référence (`vision/face_id/photos/prenom.jpg`, hors git) sont synchronisées
avec `--delete` : une photo retirée ici disparaît de la Thor.

## Environnement Python de la Thor

Venv `~/g1_vision_venv` (Python 3.12, Ubuntu 24.04, CUDA 13).

- `onnxruntime-gpu` **compilé depuis les sources** (`~/onnxruntime`, tag `v1.30.0`,
  `CMAKE_CUDA_ARCHITECTURES=native`) : le wheel PyPI ne connaît pas ce GPU
  (`cudaErrorNoKernelImageForDevice`).
- `insightface`, `opencv-python-headless`, `flask`, `requests` : wheels standards.
- YOLO passe par `onnxruntime` directement (export « end-to-end », NMS intégré) : le
  `torch` installé est CPU seulement, donc `ultralytics` ne verrait pas le GPU.

## Dépannage

| Symptôme | Vérifier |
| --- | --- |
| `/tmp/face_id_state.json` ne bouge plus, flux figé | jeton (ci-dessus), puis `ssh thor 'systemctl --user status g1-face-id'` |
| `[THOR] Injoignable (timeout SSH)` au lancement | Thor éteinte ou câble Ethernet : l'agent tourne sans vision |
| Visages vus mais jamais d'objets | logs `g1-face-id` : `YOLO erreur` / `YOLO non chargé` |
| « Address already in use » au lancement de `vision_server` | un ancien `vision_server.py` tient le port 8080 : `pkill -f vision_server.py` |
| Le robot ne voit personne alors que la Thor tourne | la ugreen vise la table : la relever |
