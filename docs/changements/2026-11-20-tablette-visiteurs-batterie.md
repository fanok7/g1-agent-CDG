# 2026-11-19 / 20 — Tablette sans fil, mémoire des visiteurs, batterie

Journal des changements faits sur le robot ces deux jours, avec leurs raisons. Les
docs vivantes à jour sont le README et les fichiers de `docs/` (IINTERIM, TABLETTE, ASSISTANCE,
INFRASTRUCTURE) ; ce fichier garde le « pourquoi ».

## Tablette : Bluetooth au lieu de l'USB

**Problème** : la tablette n'était reliée au robot que par câble USB (`adb reverse`), le
Wi-Fi des sites isolant les clients entre eux.

**Fait** : réseau Bluetooth PAN, le robot est le serveur (`pan0`, `192.168.50.1`, DHCP
`dnsmasq-pan0`, NAT + pare-feu `pan0-net` qui n'ouvre que le port 8000). Fully Kiosk
pointe sur `http://192.168.50.1:8000`. L'USB reste en secours.

**Écueils trouvés** :
- Android ne démarre pas le réseau Bluetooth tant qu'un Wi-Fi avec Internet est actif :
  Wi-Fi de la tablette coupé, Internet passe par le robot.
- Le pont `pan0` avait le **STP activé** : chaque connexion restait bloquée ~30 s, la
  tablette abandonnait son DHCP au bout de 18 s. STP désactivé (`nmcli`).
- Android ne relance **jamais** seul le profil « Accès Internet », et refuse qu'un robot
  l'initie (testé : `bnep_data_ind: unknown CID`). D'où l'appli **G1 Link** (service
  d'accessibilité, source dans `tablette_g1link/`) qui refait le geste « toucher
  G1-Robot ». Une clé Wi-Fi USB MT7612U faisant du robot un point d'accès serait la
  solution la plus robuste (la carte actuelle RTL8852BU ne sait pas être point d'accès
  et client à la fois).

## Une page tablette par projet

**Problème** : une seule page, devenue i-intérim, servait aussi CDG ; ses traductions
parlaient encore d'« airport agent » et de « wheelchair » à l'agence.

**Fait** : `iinterim.html` (agence, prune, français), `cdg.html` (« Charly », bleu nuit
et jaune, 7 langues, boutons vols / hôtels / itinéraire / information, aucune marque
ADP), `daneel.html` (sous-titres seuls, environ 150 lignes). Choix par `server.py`
(`_page_for_mode`). Textes revus : statut à la première personne, « conseiller »
(agence) ou « agent » (aéroport) partout, plus de « déconnecté » affiché.

**Prix** : `iinterim.html` et `cdg.html` dupliquent leur JavaScript ; une correction de
fonctionnement est à faire dans les deux (piste : `tablet.js` commun).

## Mémoire des visiteurs (« faux reset »)

**Problème** : le modèle gardait toute la conversation du visiteur précédent ; le suivant
héritait de son nom et de sa procédure de rendez-vous.

**Fait** : `agent/visitors.py`. Chaque visiteur a un identifiant (prénom si reconnu,
sinon `V1`, `V2`…) et une fiche d'échange. Au changement d'interlocuteur (absent 10 s,
autre personne au premier plan 3 s), la conversation OpenAI est vidée (items supprimés,
sans reconnexion), l'écran revient à l'accueil, et l'échange du visiteur qui revient est
rechargé. Le même jour, l'équipe a passé cette mémoire **en mémoire vive uniquement**
(pas d'empreinte sur disque sans consentement), et la reconnaissance des candidats en
**vérification 1:1 avec accord** (`agent/visages.py`, AI Act).

## Batterie

- Niveau affiché dans l'en-tête des trois pages (`push_battery`, depuis la boucle
  `battery_alert_loop` existante).
- **Service `g1-battery`** (`robot/battery_service.py`), lancé 2 min après le boot,
  **indépendant de l'agent** : page « Robot en veille » sur le port 8000 tant qu'aucun
  `main.py` ne tourne (il rend le port en moins d'une seconde au lancement de l'agent),
  SMS à **chaque pourcent perdu sous 20 %** (messages de plus en plus suppliants, risque
  de chute dit en clair sous 5 %), e-mail à 20 % et 10 %, journal `~/g1_battery_log.csv`.

## Décisions

- **Pas de démarrage automatique de l'agent** : `main.py` se lance à la main. Un service
  utilisateur `g1-agent` a été installé puis entièrement retiré à la demande.
- `.env` passé en droits 600 (contient les clés API et Supabase).

## Reste à valider en conditions réelles

Changement de visiteur (vérifier dans les logs `[VISITEUR] … N élément(s) mis de côté`
avec N > 0), reconnaissance des candidats, les trois pages et la batterie sur la vraie
tablette, la page de veille, un SMS et un e-mail de test, G1 Link après un redémarrage
complet de la tablette.
