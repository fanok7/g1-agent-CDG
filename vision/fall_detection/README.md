# Détection de chute — désactivée par défaut

YOLOv11 [`melihuzunoglu/human-fall-detection`](https://huggingface.co/melihuzunoglu/human-fall-detection),
3 classes (`fallen`, `sitting`, `standing`). L'alerte ne part que sur `fallen`, après
12 images consécutives (anti faux positifs).

- **Source** : lit `/tmp/latest_ugreen.jpg` (frame partagée), n'ouvre aucune caméra.
- **Alerte** : écrit `/tmp/fall_state.json` et une photo annotée dans `vision/Screenshot/`.
  `fall_alert_loop` (`agent/events.py`) fait réagir le robot et envoie la photo par email
  à `FALL_RECIPIENT` (`tools/screenshot_tool.py`).

## Activer

1. Exporter le moteur TensorRT, une fois, sur le Jetson :
   `cd vision/fall_detection && python3.8 scripts/export_tensorrt.py`
   (télécharge `best.pt` depuis HuggingFace, écrit `best.engine` à côté, dans le cache HF).
2. `FALL_DETECTION = True` dans `config.py`. Cela lance le sous-processus, la boucle
   d'alerte et la phrase du prompt qui annonce la capacité.

Test seul : `python3.8 main.py -c config/g1.yaml`. Réglages : `config/base.yaml`, surchargés
par `config/g1.yaml`.
