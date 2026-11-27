# Les caméras du robot

Source de vérité pour les caméras (2026-11-25). Les quatre sont branchées sur la **Thor**.

![Les 4 caméras du robot](docs/schema_4_cameras.jpg)

| Nom | Emplacement | Modèle | Prise USB | Nom fixe à utiliser | Numéro vu le 2026-11-25 |
|---|---|---|---|---|---|
| **ugreen** | tête, vise la table et les pinces | UGREEN Camera 2K | `usb-0:4.2` | `~/cameras/ugreen` | `/dev/video0` |
| **nez** | nez du visage, regarde devant | HBVCAM | `usb-0:2.1.2` | `~/cameras/nez` | `/dev/video6` |
| **main_gauche** | main gauche | HBVCAM | `usb-0:2.1.3` | `~/cameras/main_gauche` | `/dev/video4` |
| **main_droite** | main droite | HBVCAM | `usb-0:2.2` | `~/cameras/main_droite` | `/dev/video2` |

Le 2026-11-26, le hub a été rebranché ailleurs : le nez est passé de la prise `2.1.4` à `2.1.2` (lien refait avec `~/cameras/creer_liens.sh`). Les numéros `/dev/videoN` ont aussi changé, c'est normal : utiliser les noms fixes. Après tout rebranchement, vérifier les prises et relancer ce script.

La **RealSense D435I n'est pas branchée** (ni sur la Thor, ni sur l'Orin). Tout ce qui en
dépend est sans source : `scanner_billet`, `g1-realsense-push`, `/tmp/latest_realsense.jpg`.

> **À savoir (2026-11-25)** : la ugreen vise la table. `face_id` ne verra donc pas les visages, et
> l'agent risque de ne jamais ouvrir son micro, tant qu'elle n'est pas relevée.

## Règles

- **Ne pas utiliser `/dev/videoN` en dur** : les numéros peuvent changer au redémarrage, et les
  trois HBVCAM sont identiques (même nom, même numéro de série). Seule la **prise USB** les
  distingue. `~/cameras/<nom>` est un lien vers `/dev/v4l/by-path/...`, il suit la prise.
- **Ne pas changer une caméra de prise** sans corriger les liens (et `CAMERA_PATH` dans
  `face_id.py`, `_CAM_BY_PATH` dans le serveur de téléopération, `CAMS` dans `cam_view.py`).
- **Une caméra ne s'ouvre qu'une fois.** Le **nez** est réservé au service `g1-visage` (le libérer :
  `systemctl --user stop g1-visage`). La **ugreen** est prise par `face_id.py` quand l'agent tourne :
  pas de téléopération vidéo en même temps.
- Les trois HBVCAM partagent un même lien USB 2.0 : rester en MJPG.

## Qui utilise quoi

| Caméra | Utilisée par |
|---|---|
| nez | service `g1-visage` : regard des yeux (YuNet, position seulement) |
| ugreen | `face_id.py` : reconnaissance, présence (micro de l'agent), objets ; téléopération ; son : micro de l'agent |
| main_gauche, main_droite | pinces, téléopération |

Les routes nommées « ugreen » (`/push_ugreen_frame`, `latest_ugreen.jpg`) correspondent de nouveau
à la caméra ugreen (2026-11-25).

## Vérifier

```bash
ls -l ~/cameras/                      # sur la Thor : chaque lien doit pointer vers un /dev/videoN
~/cam_view.py                         # voir les images dans un navigateur
```

Recréer les liens : `bash ~/cameras/creer_liens.sh`

## Diffusion ROS 2 (depuis le 2026-11-27)

La caméra du **nez** n'est plus ouverte directement : le conteneur `g1_cameras` (service
utilisateur `g1-cameras` sur la Thor) la diffuse sur le topic ROS 2
`/cameras/nez/image/compressed` (`sensor_msgs/CompressedImage`, JPEG, ROS 2 Jazzy).
Pour la regarder, s'abonner à ce topic au lieu d'ouvrir `~/cameras/nez`.
Les topics restent sur la Thor pour l'instant (`ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`).

La Ugreen et les caméras des mains s'ouvrent toujours directement. Elles pourront être
diffusées de la même façon, une fois leurs programmes passés en abonnés.
Détails : `~/g1_ros_cameras/` (README dans le projet du visage, dossier `ros2/`).
