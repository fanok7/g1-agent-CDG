# 2026-11-25 : visage expressif (firmware 2.2.0) et noms des caméras

- **Visage** : ESP32 sur la Thor. `robot/visage.py` (Orin) envoie expression, volume de la voix et
  regard par `ssh thor` à `~/visage/visage_pont.py`, qui tient le port série. Démarre et s'arrête
  avec `main.py`. Accroches : `robot/led_manager.py` (états), `robot/audio.py` (volume),
  `agent/events.py` (désolé, content). `VISAGE=0` dans `.env` : désactivé.
- **Expressions** : accueil, content, ecoute, reflechit, parle, desole, surpris, perplexe, veille
  (veille après 60 s sans visage). `surpris` et `perplexe` existent mais rien ne les déclenche.
- **Regard** : service `g1-visage`, caméra du nez, toujours. Aucun moteur.
- **Caméras** : noms fixes `~/cameras/<nom>` sur la Thor, voir [THOR.md](../THOR.md) § Caméras.
- **Retour** : fichiers d'origine dans `~/sauvegardes_visage_2026-11-25` (Orin) ; flash d'origine
  `~/visage_backup/flash_avant_v2_2026-11-25.bin` (Thor, à réécrire à l'adresse 0).
- **À vérifier agent lancé** : bouche synchronisée, sens du regard, charge de la Thor.

## Suivi autonome (g1-visage, Thor)

- Service systemd utilisateur `g1-visage` (`~/visage/visage_suivi.py`), **actif au démarrage** :
  les yeux suivent les gens même agent arrêté. Il est seul propriétaire du port série ;
  `visage_pont.py` lui relaie les ordres de l'agent.
- Détection YuNet (230 Ko) : position des visages seulement, aucune reconnaissance, aucune image
  enregistrée ni envoyée. Environ 70 Mo de RAM (face_id : 2 Go).
- Le nez est réservé à ce service. **`face_id` passe sur la ugreen** (`CAMERA_PATH`, prise 4.2) ;
  ancien fichier : `~/visage_backup/face_id.py.avant_ugreen` (Thor).
- Désactiver : `systemctl --user disable --now g1-visage`.
