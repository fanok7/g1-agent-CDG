# Détection de feu et de fumée — désactivée par défaut

YOLOv26 [`SalahALHaismawi/yolov26-fire-detection`](https://huggingface.co/SalahALHaismawi/yolov26-fire-detection),
3 classes (`fire`, `smoke`, `other`). Alerte après 3 images « feu » ou 5 images « fumée »
consécutives, puis 30 s de pause.

- **Source** : lit `/tmp/latest_ugreen.jpg` (frame partagée), n'ouvre aucune caméra.
- **Alerte** : écrit `/tmp/fire_state.json` et une photo annotée dans `vision/Screenshot/`.
  `fire_alert_loop` (`agent/events.py`) fait crier « Au feu ! » au robot et envoie la photo
  par email à `FIRE_RECIPIENT` (`tools/screenshot_tool.py`).

## Activer

1. Exporter le moteur TensorRT, une fois, sur le Jetson :
   `cd vision/fire_detection && python3.8 scripts/export_tensorrt.py`
   (télécharge `best.pt` depuis HuggingFace, écrit `best.engine` à côté, dans le cache HF).
2. `FIRE_DETECTION = True` dans `config.py`. Cela lance le sous-processus, la boucle
   d'alerte et la phrase du prompt qui annonce la capacité.

Test seul : `python3.8 main.py -c config/g1.yaml`. Réglages : `config/base.yaml`, surchargés
par `config/g1.yaml`.
