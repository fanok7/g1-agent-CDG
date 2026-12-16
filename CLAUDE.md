# G1 Agent Interim : contexte pour Claude

Agent vocal d'accueil sur un Unitree G1 EDU (Jetson **Orin NX**). Le LLM (OpenAI Realtime,
`gpt-realtime-2.1-mini`) tourne **dans le cloud** : il écoute le micro, choisit les tools et
génère la voix. Tout le reste s'exécute en local : tools, audio, tablette, gestes. Une
seconde machine, la Jetson **Thor**, porte les caméras, la vision GPU, le micro et le visage.

Présentation et installation : [README.md](README.md). Doc détaillée : [docs/](docs/). Ce
fichier ne garde que ce qu'il faut savoir avant de toucher au code et qu'on ne lit pas
directement dedans.

## Lancer

```bash
cd /home/unitree/unitree_sdk2_python && python3.8 /home/unitree/g1_agent_interim/main.py [--mode iinterim|cdg]
```

- **Toujours ce dossier de travail** (le SDK Unitree, et `robot/audio.py` qui y importe
  `wav`) et **Python 3.8 système** (SDK + TensorRT).
- `--mode` pose `ROBOT_MODE` avant le premier `import config` ; sans lui, `DEFAULT_MODE`
  (`'iinterim'`). Le mode interprète `daneel` a été supprimé le 2026-12-16 : un
  `ROBOT_MODE` inconnu retombe sur `DEFAULT_MODE`.
- **Lancement manuel uniquement** (choix du 2026-11-20) : pas de service `g1-main`, ne pas
  en recréer. Agent arrêté → le port 8000 est tenu par `g1-battery` (page « Robot en
  veille »), qui le rend dès que `main.py` démarre.
- Arrêt : `Ctrl+C`. Fantôme sur le port 8000 : `pkill -f g1_agent_interim/main.py`.
- Lancer l'agent n'est pas anodin (il parle, bouge les bras, envoie des SMS). Pour vérifier
  sans lancer : `py_compile`, imports depuis le dossier ci-dessus, tests (§ Conventions).

## Les deux personnages

| Mode | Personnage | Particularités |
| --- | --- | --- |
| `iinterim` (défaut) | accueil de l'agence i-intérim | RDV candidats (agenda de Samy, lecture seule), dossiers Supabase, visages des candidats, SMS à Samy ; transcription forcée en `fr` ; groupes de tools endormis |
| `cdg` | Charly, Terminal 2F de CDG | vols Airlabs, transport IDF, hôtels ; répond dans la langue de la dernière phrase du visiteur |

Prompts : `SYSTEM_PROMPT_*` dans `config.py`, assemblés à partir de blocs partagés
(`_REGLES_TOOLS`, `_GESTES`, `_VISION`, `_TABLETTE`…). Une page tablette par mode :
`tablet_server/templates/{iinterim,cdg}.html`. Détail du mode I-Interim :
[docs/IINTERIM.md](docs/IINTERIM.md).

## Carte du code

- `main.py` : init hardware, serveur tablette (thread, port 8000), `_supervise(vision_server)`,
  connexion OpenAI, `asyncio.gather` des boucles.
- `config.py` : section RÉGLAGES en tête (**toutes** les variables d'env de l'agent et les
  drapeaux), puis tools désactivés/endormis, puis prompts.
- `agent/` : `session.py` (session.update, tools visibles, réveil des groupes) ; `events.py`
  (boucles micro, événements Realtime, salutations, batterie, injections) ;
  `text_analysis.py` (réflexes, sans état, testé) ; `visitors.py` (mémoire des visiteurs,
  en RAM) ; `visages.py` (vérification 1:1) ; `speaker_verify.py` (« est-ce bien Samy ? »,
  modèle `models/ecapa_tdnn.onnx`, local et non versionné).
- `robot/` : audio (`audio.py`, mélangeur de l'Anker), `thor_mic.py`, `visage.py`,
  `thor_remote.py`, gestes, proprioception, batterie, appel Daily (`call_audio.py`),
  Spotify, jingles, Piper (`piper_tts.py`, `annonces.py`).
- `tools/` : un fichier par famille, `registry.py`. `gmail.py` n'est plus un tool : il ne
  sert qu'à l'envoi par `screenshot_tool.py`.
- `tablet_server/server.py` : FastAPI + SSE. La tablette n'a aucune logique : elle affiche
  ce que les tools poussent et renvoie les taps comme une phrase (`POST /respond`).
- `vision/vision_server.py` : reçoit les envois de la Thor (port 8080), flux MJPEG.
  `vision/face_id/face_id.py` tourne **sur la Thor** (déployé par `scripts/deploy_thor.sh`).
- `dashboard.py` (superviseur de l'ESP32 de la bouche, Flask 8888) ≠ `dashboard_stats.py`
  (télémétrie Streamlit 8501).
- `scripts/` : OAuth une fois pour toutes, unités systemd, workflows n8n, `pince_quest.py`
  (téléop). Aucun tool ici.

## Pièges et invariants

### Configuration

- Les variables sont lues **une seule fois**, à l'import de `config.py` (`.env` du dépôt,
  puis `~/.env` ; le dépôt gagne) : après une modification de `.env`, relancer. Les tools
  lisent `config`, pas `os.getenv`. Exceptions : processus séparés (`tablet_server`,
  vision, Thor, dashboards) et interrupteurs lus dans `os.environ` (`MIC_SOURCE`,
  `VISAGE`, `G1_VISAGES_FILE`).
- `.env` contient des secrets : ne jamais afficher ni commiter ses valeurs.

### Tools

- Un tool existe pour le LLM seulement si son module est importé dans `main.py`
  (`register()` à l'import). 56 sont enregistrés en `iinterim` et `cdg`.
- Ce que le modèle voit dépend de trois réglages de `config.py` :
  - `DISABLED_TOOLS[mode]` : jamais envoyés ;
  - `DORMANT_GROUPS_IINTERIM` : envoyés seulement après un mot-clé du visiteur, et
    `events.py` annule puis relance la réponse en cours ;
  - `GOOGLE_MAPS_ENABLED=False` : facturation Google Cloud coupée depuis le 2026-11-18,
    donc les 8 tools Maps et `afficher_plan_ecran` sont désactivés.
- Résultat aujourd'hui : en `iinterim`, 23 tools visibles et 19 endormis ; en `cdg`, 31
  visibles. Pour recompter sans lancer : avec `ROBOT_MODE` positionné, importer les modules
  `tools.*` que `main.py` importe, puis comparer `tools.registry.get_schemas()` à
  `agent.session._DISABLED` et `_dormant_tool_names()`.
- `date_heure_actuelle` n'est enregistré que grâce à l'import
  transitif `from tools.datetime_tool import date_heure_fr` dans `agent/session.py`.
- Tout `session.update` doit contenir `'type': 'realtime'`. Sans lui, OpenAI le rejette ;
  c'est pour ça qu'aucun groupe ne se réveillait avant le 2026-11-18.
- `registry.call()` renvoie toujours une `str`.

### Tour de parole (Realtime)

- `create_response: False` dans **tous** les modes : `events.py` envoie lui-même
  `response.create` après la transcription, et un seul par tour après les tools
  (`_flush_results`). `interrupt_response: False` : le robot finit toujours sa phrase.
- Toute injection (texte tapé, alerte, salutation) passe par `_wait_until_silent` : on
  attend la fin de la parole **et** de la réponse active (`_resp_active`). Sinon
  `conversation_already_has_active_response`, et le message est perdu.
- Le modèle mini oublie des appels de tools. Les réflexes sont donc garantis par le code :
  `agent/text_analysis.py` (boutons transport, écran d'assistance, langue) et
  `_maybe_reflex_gesture` (salut, applaudissements).

### Audio

- Le haut-parleur intégré du G1 est muet depuis le firmware 1.5.6. Tout sort sur l'Anker
  PowerConf (`AUDIO_OUTPUT='usb'`), par **un seul** mélangeur (`_UsbMixer`) pour la voix,
  la musique et l'appel : la sortie ALSA est exclusive, ne jamais ouvrir un 2e flux.
- Le micro est celui de la caméra ugreen, sur la Thor (`MIC_SOURCE=ugreen`,
  `robot/thor_mic.py`). L'Anker ne sert plus que de haut-parleur.
- Deux délais mesurés, à ne pas toucher sans raison :
  - `ECHO_GUARD_S` (1,2 s) coupe le micro après la voix ; sans lui, des « Bonjour. »
    fantômes apparaissent ;
  - `_TRAILING_SILENCE_S` (3 s de silence envoyés après la parole) ; sans lui, OpenAI ne
    termine jamais la phrase.
- Le prompt du transcripteur contient la dernière phrase du robot
  (`transcription_config`). Sur un son peu clair, il la recopie comme si le visiteur
  l'avait dite. `_is_echo` (`events.py`) jette ces copies : au moins 10 mots, dont 90 %
  repris d'une des deux dernières phrases du robot.
- Drapeaux : `/tmp/agent_responding` (le robot parle, micro coupé) et `/tmp/ai_paused`
  (appel d'assistance, IA en sourdine). S'ils restent après un crash, le robot est muet :
  les supprimer (ils sont aussi effacés au démarrage).

### Processus et fichiers partagés

- L'agent, la vision, le jeu RPS et le dashboard ne partagent que des fichiers `/tmp`, tous
  définis dans [`ipc.py`](ipc.py). `ipc.py` n'importe que la stdlib parce que plusieurs
  interpréteurs le chargent. Ne jamais écrire un chemin en dur ; `ipc.cleanup()` les
  efface au démarrage.
- `main.py` vide aussi au démarrage `vision/Screenshot/` et
  `tablet_server/static/{qrcodes,plans,notes}/`.
- Libellés des boutons tactiles : source unique [`choices.py`](choices.py), utilisée par le
  prompt, le schéma de `proposer_choix`, les réflexes et les traductions de la tablette.
  `tests/test_choices.py` échoue si l'un d'eux diverge.

### Thor

- `G1_ADMIN_TOKEN` doit avoir **la même valeur** dans le `.env` de l'Orin et sur la Thor
  (`~/.g1_admin_token.env`). Sinon les envois de la Thor sont refusés (401) sans message
  visible : flux figé, personne de vue, micro jamais ouvert. Voir [docs/THOR.md](docs/THOR.md).
- Le micro et le visage passent par `ssh thor`. Si la Thor ne répond pas, l'agent continue
  et réessaie.

### Données personnelles

- Visages des candidats : **vérification 1:1**, jamais d'identification parmi une liste
  (AI Act). Le visiteur dit son nom, et on compare son visage à l'empreinte enregistrée
  pour ce nom seulement.
- Enregistrement seulement après le toucher « J'accepte » sur la tablette. Stockage local
  `~/g1_visages/visages.json` (droits 600), effacé après 12 mois sans visite.
- Mémoire des visiteurs : en RAM seulement.
- Jamais dans git : `.env`, `conversation_data/*.jsonl`, `salutations.json`,
  `vision/face_id/photos/`, `tablet_server/analytics_events.jsonl`, `models/`.

## État du matériel (à vérifier avant d'accuser le code)

- Haut-parleur intégré muet (firmware 1.5.6) : le son passe par l'Anker.
- Mains Inspire démontées : `INSPIRE_HANDS=0` ; `serrer_main`, `jouer_pfc` et
  `demarrer_pfc` sont désactivés.
- RealSense branchée nulle part : `scanner_billet` est désactivé.
- Google Maps : facturation coupée (voir § Tools).
- Détection de chute et de feu : `FALL_DETECTION` / `FIRE_DETECTION = False`. Le code est
  complet ; passer le drapeau à `True` active le sous-processus, l'alerte et la phrase du
  prompt.
- Panne du mode actif du 2026-11-17 : résolue (accéléromètre de l'IMU dans le mauvais
  repère). Si elle revient, vérifier ça en premier.

## Conventions

- Commentaires, docs et messages de commit en français.
- Corrections chirurgicales : pas de refactor non demandé du code qui tourne sur le robot.
- Commits sans ligne `Co-Authored-By`.
- Vérifier :
  `cd /home/unitree/unitree_sdk2_python && python3.8 -m pytest -q /home/unitree/g1_agent_interim/tests`
  puis `python3.8 -m py_compile` sur les fichiers touchés. Les pages tablette n'ont pas de
  build : relire la syntaxe du JS.
- Ajouter un tool :
  1. créer `tools/mon_tool.py` avec `register(schema, handler)` à la fin ;
  2. l'importer dans `main.py` ;
  3. l'ajouter à `DISABLED_TOOLS` pour les personnages qui n'en ont pas l'usage ;
  4. le citer dans le prompt du personnage qui l'utilise.

## Documentation

| Fichier | Sujet |
| --- | --- |
| [README.md](README.md) | présentation, installation, configuration, dépannage rapide |
| [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) | machines, ports, services systemd, batterie, audio |
| [docs/THOR.md](docs/THOR.md) | caméras, vision GPU, micro, visage, déploiement, jeton |
| [docs/TABLETTE.md](docs/TABLETTE.md) | écran tactile : Bluetooth, pages, SSE, appli G1 Link, dépannage |
| [docs/ASSISTANCE.md](docs/ASSISTANCE.md) | appel d'un humain (Daily), alerte n8n/ntfy, sourdine de l'IA |
| [docs/IINTERIM.md](docs/IINTERIM.md) | comportement attendu du personnage I-Interim |
| [docs/TELEMETRIE.md](docs/TELEMETRIE.md) | télémétrie anonyme et dashboard Streamlit |
| [docs/TELEOP.md](docs/TELEOP.md) | téléopération Quest 3 et pinces |
| [docs/changements/](docs/changements/) | raisons des grands changements |
| [docs/archives/](docs/archives/) | état passé, non tenu à jour |
| [docs/donnees_reparation/](docs/donnees_reparation/) | PDF de diagnostic matériel |
