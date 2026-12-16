# Téléopération Quest 3 + pinces — installation (surtout côté PC)

État au 2026-11-30. À lire par la personne (ou l'instance Claude) qui installe la téléop
sur le **PC relié au casque**.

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

## 2. Pinces — rappels (détails : note de la Thor)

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
Thor (voir `CAMERAS.md`).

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

## Ordre de lancement

1. Thor : `pince_service.py`, puis serveur image (ugreen), `face_id` arrêté.
2. Orin : robot en mode prêt (rien d'autre ; agent vocal arrêté).
3. PC : `python pince_quest.py gauche` (test), puis `teleop_hand_and_arm.py`.
