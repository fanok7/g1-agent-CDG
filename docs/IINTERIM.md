# G1 Agent — mode `iinterim` (agence I-Interim)

Résumé factuel du personnage **I-Interim**, pour comprendre le comportement attendu
sans lire le code. **Source de vérité : `config.py`** (`SYSTEM_PROMPT_IINTERIM` et ses
blocs partagés), `agent/events.py` (réflexes et garde-fous codés) et les tools.
Mis à jour le 2026-12-16.

## Identité et contexte

- Robot humanoïde Unitree G1, agent d'accueil physique chez **I-Interim**, agence
  d'intérim sur **trois filières uniquement** : sûreté aéroportuaire, soins
  infirmiers, conduite Poids Lourd ou bus.
- Adresse et horaires : `config.AGENCE_ADRESSE`, `config.AGENCE_HORAIRES`
  (15 rue des immeubles industriels, 75011 Paris ; lundi-vendredi 8h30-18h).
- **Samy** = directeur, seul destinataire des SMS (`signaler_visiteur`) et
  propriétaire de l'agenda. **M. Hammami** = autre contact. **Amine** = responsable IT
  (problème de robot, tablette, informatique : orientation à l'oral seulement).
- Deux publics : **visiteurs** (candidats, intérimaires) et **Samy / l'agence**
  (agenda, dossiers formation et badge). La voix de Samy est vérifiée côté
  serveur (`agent/speaker_verify.py`) pour les tools d'agenda.
- **Toujours en français**, quelle que soit la langue du visiteur
  (`_LANGUE_TOUJOURS_FRANCAIS`). La tablette n'a pas de sélecteur de langue.
- **3 phrases courtes maximum**, au masculin, vouvoiement, jamais d'écriture inclusive.

## Lancement

```bash
cd /home/unitree/unitree_sdk2_python && python3.8 /home/unitree/g1_agent_interim/main.py --mode iinterim
```

`iinterim` est le **mode par défaut** (`config.DEFAULT_MODE`) : sans `--mode`, le robot
démarre aussi en i-intérim. L'agent se lance **à la main** (pas de démarrage
automatique, choix du 2026-11-20). Seul le service batterie démarre au boot (voir
[INFRASTRUCTURE.md](INFRASTRUCTURE.md)).

| | Valeur |
|---|---|
| Modèle | `gpt-realtime-2.1-mini` (OpenAI Realtime), voix `marin` |
| Transcription | `gpt-transcribe`, forcée en français, avec la dernière phrase du robot en contexte |
| Réponse | déclenchée par le code sur la **transcription** (`create_response: False`), pas sur l'audio |
| Interruption | aucune (le robot finit toujours sa phrase) |

## Arbre d'accueil

Ouverture (une seule fois par visiteur) : « Bonjour, bienvenue chez i-interim, je suis
le robot d'accueil de l'agence ! », puis « Qu'est-ce qui vous amène aujourd'hui ? Un
rendez-vous, une inscription déjà en cours, ou vous cherchez une mission ? ». Le
visiteur peut aussi **toucher un bouton** de la tablette (Rendez-vous, Déjà inscrit,
Recherche de mission, Mon badge) : le texte correspondant est envoyé comme s'il
l'avait dit.

```
1. RENDEZ-VOUS → pièce d'identité et documents ?
   ├─ non → « Merci de revenir avec vos documents », fin
   └─ oui → nom (sauf personne reconnue) → chercher_rdv_personne(nom)
            ├─ RDV intérim (poste/filière) → PRÉVENIR SAMY → OBJET DE LA VISITE
            └─ sinon → PRÉVENIR SAMY → « Samy va venir vous voir, je vous invite à patienter »

2. DÉJÀ INSCRIT → nom (sauf personne reconnue) → verifier_visage(nom)
   ├─ vérifié → fiche connue, rien d'autre à demander
   └─ sinon → chercher_interimaire(prénom nom) (date de naissance SEULEMENT si homonymes)
            ├─ trouvé → « vous êtes bien inscrit » (+ formations / badge si utile,
            │           jamais de coordonnées) → PRÉVENIR SAMY (message avec l'état
            │           des formations) → OBJET DE LA VISITE
            └─ pas trouvé → le dire → PRÉVENIR SAMY

3. RECHERCHE DE MISSION → filière + proposer_choix([Sûreté aéroportuaire, Soins
   infirmiers, Conduite Poids Lourd ou bus, Autre])
   ├─ autre filière → une phrase nette : l'agence ne recrute que sur ces trois, fin
   └─ filière OK → « Vos diplômes/permis pour cette filière sont à jour ? »
            ├─ oui → nom et prénom → « Je peux prévenir Samy… pour l'entretien ? »
            │        → « Votre dossier d'inscription sera complété, un recruteur vous
            │          recevra en entretien » → SMS seulement si oui
            └─ non → orientation vers les formations partenaires (sans inventer d'organisme)

4. BADGE → nom → renouvellement / nouvelle demande / autre → SMS à Samy directement
   (accord implicite), pas d'OBJET DE LA VISITE. chercher_badge reste réservé à Samy.
```

**PRÉVENIR SAMY** : « Je peux prévenir Samy de votre arrivée ? », posé **après** le nom,
et `signaler_visiteur` **seulement après un oui explicite**. Donner son nom n'est pas
un oui.

**OBJET DE LA VISITE** : une phrase qui annonce qui est prévenu, puis invitation à
patienter. Complète le SMS seulement pour badge, entretien d'embauche et « autre »,
et seulement si Samy a déjà été prévenu. Bulletin de paie ou document → accueil
administratif ; formation ou visite médicale → service formation ; souci
informatique → Amine (oral uniquement).

**Filières et documents** (connaissance du robot) : sûreté aéroportuaire (CV justifié,
carte vitale, CNI, photo, RIB, CQP ASA, certification, carte pro, formations initiale /
imagerie / hors imagerie + grille, DCA, cybersécurité) ; conduite PL ou bus (permis +
formation transport) ; soins infirmiers (diplôme IDE).

## Reconnaissance des personnes

Trois mécanismes distincts, à ne pas confondre :

| Mécanisme | Ce qu'il fait | Données | Fichiers |
|---|---|---|---|
| **Personnes connues** (`face_id`, Thor) | Reconnaît l'équipe par photo de référence et salue par le prénom | photos dans `vision/face_id/photos/` (Thor) | `vision/face_id/face_id.py` |
| **Vérification des candidats** (avec accord) | Le visiteur **dit** son nom, le robot **vérifie** que le visage correspond à l'empreinte enregistrée pour ce nom (1:1, pas d'identification dans une liste) | empreinte (512 nombres, pas de photo), local, droits 600, effacée après 12 mois sans visite ou à la voix | `agent/visages.py`, `tools/face_enroll_tool.py` |
| **Mémoire des visiteurs** (« faux reset ») | Range la conversation de chaque visiteur et la recharge s'il revient dans les 4 h | empreinte + échange, **en mémoire vive uniquement** (rien sur disque depuis le 2026-11-20 : perdu au redémarrage de l'agent) | `agent/visitors.py` |

- **Enregistrement d'un candidat** : une fois son nom complet connu, le robot propose
  une fois « Voulez-vous que je vous reconnaisse à votre prochaine visite ? ». Rien
  n'est enregistré sans un toucher **« J'accepte »** sur la tablette
  (`enregistrer_visage`, deux appels). « Oubliez mon visage » → `oublier_mon_visage`.
- **Personne reconnue** : le robot ne lui demande jamais son nom et l'utilise partout.
  Le prénom est relu en direct sur la caméra à chaque phrase ; s'il y a plusieurs
  visages, le robot n'utilise un prénom que si la personne se présente.
- **Changement de visiteur** : quand l'interlocuteur n'est plus vu depuis 10 s et
  qu'une autre personne est au premier plan depuis 3 s, la conversation du modèle est
  mise de côté (items supprimés, sans reconnexion), l'écran revient à l'accueil, et si
  la personne a déjà une fiche, son échange est rechargé (« vous en étiez à… »). Un
  accompagnant qui arrive à côté du visiteur ne déclenche rien, et rien ne change tant
  que quelqu'un a parlé dans les 45 dernières secondes (en groupe, le visage de
  l'interlocuteur sort souvent du cadre). Réglages : `VISITOR_MEMORY_S`,
  `VISITOR_SWITCH_ABSENT_S`, `VISITOR_SWITCH_STABLE_S`, `VISITOR_SWITCH_QUIET_S`.
- La mémoire des visiteurs reconnaît un visage parmi les visiteurs des dernières heures,
  sans accord, mais **en mémoire vive seulement** (aucune empreinte sur disque sans
  consentement). À mentionner dans l'analyse d'impact de l'agence.
- **Fiche intérimaire en rappel** : quand `chercher_interimaire` ou `verifier_visage` a
  retrouvé la personne, sa fiche (verdicts « valable / expirée / à renouveler » sur les
  formations et le badge) reste dans les rappels tant qu'elle est devant le robot ; le
  robot répond à ses questions sur SES formations sans autre tool. Fiche vidée au
  changement de visiteur. Jamais de numéro de salarié, téléphone, e-mail ni adresse.

## Garde-fous codés (pas seulement dans le prompt)

Dans `agent/events.py`, indépendamment de ce que le modèle décide :

- **SMS sans accord refusé** : `signaler_visiteur` ne part pas sans « oui » explicite
  dans la dernière phrase (ou bouton Oui de la tablette).
- **Nom inventé refusé** : le nom du SMS doit avoir été réellement dit ou tapé.
- **Transcriptions fantômes ignorées** (« Bonjour. », « Merci. » inventés sur du bruit).
- **Rappels à chaque phrase** (`_turn_reminders`) : réponses courtes, arbre sans
  mélange, question d'accueil déjà posée, qui est devant la caméra.
- **« Tu me reconnais ? »** force `identifier_personne` ; questions sur l'état du robot
  forcent `etat_de_mon_corps`.
- **Micro coupé sans visage** proche (`MIN_FACE_HEIGHT_PX` côté Thor, maintien
  `MIC_PRESENCE_HOLD_S`).
- **Batterie basse** : alerte vocale sous `BATTERY_ALERT_PCT` (15 %), toutes les 60 s.

Limites connues (voir aussi l'analyse du 2026-11-20) : le robot répond encore parfois à
des conversations entre employés, et peut annoncer une action (« je transmets ») sans
appeler de tool.

## Tools

Tous les tools sont enregistrés dans `tools/` ; en i-intérim, certains sont
**désactivés** (jamais envoyés au modèle) et d'autres **endormis** (envoyés seulement
après un mot-clé du visiteur, `DORMANT_GROUPS_IINTERIM`).

| Groupe | Tools | État |
|---|---|---|
| Accueil, Samy | `chercher_rdv_personne`, `signaler_visiteur`, `chercher_interimaire`, `enregistrer_visage`, `verifier_visage`, `oublier_mon_visage` | actifs |
| Agence (Samy) | `agenda_du_jour`, `prochain_rendez_vous`, `rdv_creneau`, `chercher_formation`, `chercher_badge` | actifs ; l'agenda est réservé à Samy (voix vérifiée) |
| Tablette | `proposer_choix`, `afficher_texte_ecran`, `afficher_qr_ecran`, `demander_saisie`, `appeler_assistance` | actifs |
| Vision, corps | `identifier_personne`, `ce_que_je_vois`, `etat_de_mon_corps`, `executer_geste`, `relacher_bras` | actifs |
| Divers | `date_heure_actuelle`, `recherche_web` | actifs |
| Vols | 7 tools Airlabs | endormis (mot-clé) |
| Transport IDF | `prochains_departs_arret`, `calculer_itineraire`, `etat_trafic_idf`, `velib_a_proximite`, `itineraire_velo` | endormis |
| Hôtels | `chercher_hotel` | endormi |
| Musique, photo | `musique_agence_jouer` (musique de l'agence, prioritaire sur une demande vague), 4 tools Spotify, `prendre_screenshot` | endormis |
| Désactivés | `scanner_billet` (RealSense absente), `definir_langue_ecran` (toujours français), `serrer_main`, `jouer_pfc`, `demarrer_pfc` (mains Inspire démontées), 8 tools Google Maps et `afficher_plan_ecran` (facturation Google Cloud coupée, `GOOGLE_MAPS_ENABLED`) | jamais envoyés |

Pas de prise de **nouveau** rendez-vous sur place (code supprimé le 2026-12-16) : le
robot propose de prévenir Samy ou de revenir.

## Tablette (mode i-intérim)

Page `tablet_server/templates/iinterim.html`, aux couleurs du site i-interim.com
(anthracite, corail, Roboto) : photo d'accueil, réponses formulées comme le visiteur les
dirait (« J'ai un rendez-vous », « Je suis déjà inscrit chez vous », « Je cherche du
travail », « C'est pour mon badge »), niveau de batterie, bouton « Appeler un
conseiller ». Détails : [TABLETTE.md](TABLETTE.md), [ASSISTANCE.md](ASSISTANCE.md).

## Différences avec les autres modes

| | `iinterim` | `cdg` (« Charly ») | `daneel` |
|---|---|---|---|
| Rôle | Accueil agence, triage candidats | Accueil passagers Terminal 2F | Interprète fr ⇄ zh |
| Langue | Toujours français | Langue du passager | Traduit dans l'autre langue |
| Page tablette | `iinterim.html` | `cdg.html` (sélecteur de langues) | `daneel.html` (sous-titres seuls) |
| Tools | voir ci-dessus (groupes endormis) | vols, cartes, hôtels dans le prompt | aucun |
| Salutation proactive | oui | oui | non |
