# Thor — ce qu'il faut installer pour la téléop Quest 3 + pinces

Écrit par l'instance Claude de l'Orin pour celle de la Thor (`192.168.123.166`), 2026-11-30.
Vue d'ensemble PC/Orin/Thor : `TELEOP_PINCES.md` (dépôt `g1_agent_interim` de l'Orin).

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

---

## 1. Service des pinces (à faire en premier)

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

## 2. teleimager (caméra ugreen vers le casque)

`teleimager` exige **Python ≥3.8, <3.11** : le 3.12 système ne convient pas. Venv 3.10 avec uv :

```bash
cd ~ && git clone https://github.com/unitreerobotics/teleimager.git
cd teleimager
uv venv --python 3.10 .venv && source .venv/bin/activate
uv pip install -e .            # suffit pour ZeroMQ (le extra [server] = WebRTC/pyuvc, inutile ici)
```

Vérifier que `opencv-python` s'installe en aarch64 (sinon `opencv-python-headless`).

### Config `~/teleimager/cam_config_server.yaml`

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

### Conflits de caméra — le point bloquant

Une caméra ne s'ouvre qu'une fois. La **ugreen** est tenue par **`g1-face-id`** (relancé par
`g1-face-id-watch`). Pendant la téléop :

```bash
systemctl --user stop g1-face-id-watch g1-face-id
```

et les relancer après (`start`). Ne pas toucher à `g1-visage` / `g1-cameras` (ils utilisent
le **nez**, pas la ugreen). Alternative future : publier la ugreen en ROS 2 via
`g1-cameras` et faire lire teleimager/face_id comme abonnés — pas fait.

### Lancer et tester

```bash
cd ~/teleimager && source .venv/bin/activate
python -m teleimager.image_server          # (pas --rs : la RealSense n'est pas branchée)
```

Test : depuis le PC, `teleimager-client` (ou le client de `xr_teleoperate`) sur
`192.168.123.166:55555`. Côté PC, remplacer l'IP image `.164` par `.166`.

En faire ensuite un service `g1-teleimager` **non activé au boot** (sinon il volerait la
ugreen à face_id) : `ExecStart=%h/teleimager/.venv/bin/python -m teleimager.image_server`,
`WorkingDirectory=%h/teleimager`.

## 3. Ce que la Thor n'installe pas

- `xr_teleoperate` : sur le PC (Python 3.8, pinocchio, DDS — décision déjà prise).
- Driver des mains Inspire : mains démontées.
- Rien côté Orin à part le robot en mode prêt et l'agent vocal arrêté.

## Checklist

- [ ] `g1-pince` actif, `/etat` répond depuis l'Orin
- [ ] Liens `~/cameras/main_*` réparés (si caméras des mains voulues)
- [ ] `teleimager` cloné, venv 3.10, config ugreen par `physical_path`
- [ ] Procédure arrêt/relance `g1-face-id` connue
- [ ] Flux reçu sur le PC via `192.168.123.166:55555`
