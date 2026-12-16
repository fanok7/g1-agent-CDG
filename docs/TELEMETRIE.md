# Télémétrie — statistiques anonymes et dashboard

Le robot note de façon **anonyme** ce qui se passe pendant les conversations : questions,
langues, services utilisés, notes de satisfaction, appels d'assistance, alertes, santé.
On les consulte dans un **dashboard Streamlit** (`dashboard_stats.py`, port 8501).

> Ne pas confondre avec `dashboard.py` : c'est le superviseur de l'ESP32 (Flask, port 8888).

## 1. Lancer le dashboard

Sur le robot (SSH) :

```bash
cd /home/unitree/g1_agent_interim
bash scripts/lancer_dashboard.sh                                   # terminal à garder ouvert
nohup bash scripts/lancer_dashboard.sh > /tmp/streamlit.log 2>&1 &  # ou en tâche de fond
```

Puis, dans le navigateur du PC : `http://192.168.0.128:8501` (adresse Wi-Fi du robot,
`ip -4 -o addr show wlan0`). L'adresse `192.168.123.164` n'est joignable que depuis le
réseau interne du robot. Le « Network URL » affiché par Streamlit n'est pas forcément la
bonne adresse pour ton PC.

Arrêt : `Ctrl+C`, ou `pkill -f "streamlit run"`.

**Sur ton PC plutôt que sur le robot** :

```bash
pip install streamlit pandas openpyxl
G1_ROBOT_URL="http://192.168.0.128:8000" bash scripts/lancer_dashboard.sh   # Windows : scripts\lancer_dashboard.bat
```

## 2. Charger les données

Barre latérale, au choix :

1. **🔄 Récupérer depuis le robot** : appelle `GET /api/export-logs` (il faut que `main.py` tourne).
2. **Déposer un fichier** `.xlsx`, `.csv` ou `.jsonl` déjà exporté.
3. **Automatique** : sur le robot, le dashboard lit le fichier local même sans `main.py`.

## 3. Ce qu'on y lit

En-tête : sessions, note moyenne, taux de réponse de repli, latence moyenne, questions
posées, appels d'assistance, alertes, zone la plus sollicitée.

| Section | Contenu |
|---|---|
| Sujets des questions | thèmes déduits des mots-clés (Vols, Hôtels, Transport…) |
| Services utilisés | tools réellement appelés, rangés par zone (fiable dans toutes les langues) |
| Langues | langue détectée dans la voix du visiteur |
| Activité par jour / par heure | fréquentation, heures de pointe |
| Satisfaction | notes 1-5 ★ et **satisfaction par zone** (rouge ≤ 2,5 ★, orange ≤ 3,5 ★) |
| Questions fréquentes | formulations les plus courantes |
| Appels d'assistance | motif, durée, répondu ou non |
| Alertes | chutes, feu, fumée |

Export en bas de page : **Excel lisible** (un onglet par type, colonnes en français) ou
**journal brut `.jsonl`** (rechargeable dans le dashboard).

## 4. Anonymat

- Aucune identité : ni nom, ni visage, ni session reliée à une personne.
- Chiffres masqués dans les questions (badge, téléphone → `#`).
- Horodatage à la minute.

**Exception, séparée** : `conversation_data/` garde le texte intégral des conversations
(fin de session, note ≤ 2 ★, appel d'assistance) et un enregistrement par tour, pour
évaluer le prompt et les tools. Données personnelles possibles, hors git. Voir
[conversation_data/README.md](../conversation_data/README.md).

## 5. Fichiers et code

| Élément | Rôle |
|---|---|
| `tablet_server/analytics_events.jsonl` | tous les événements, une ligne JSON chacun (hors git). Le supprimer remet les stats à zéro |
| `analytics.py` | collecte seulement (`AnalyticsLogger`, écriture asynchrone, session éphémère 2 min, événement `health` toutes les 15 min) : `log_question`, `log_tool`, `log_rating`, `log_call`, `log_alert` |
| `agent/events.py` | capture best-effort (ne bloque jamais la conversation) : transcription, tool appelé, alerte |
| `tablet_server/server.py` | `POST /api/rating` (notes de la tablette), `GET /api/export-logs` |
| `dashboard_stats.py` | toute la visualisation |

Ajouter une zone : compléter `_TOOL_ZONE` (par tool) ou `_KEYWORD_ZONE` (par mots-clés)
dans `analytics.py`.

## 6. Dépannage

| Symptôme | Cause | Solution |
|---|---|---|
| `…:8501` ne répond pas | dashboard non lancé, ou adresse d'un réseau que le PC ne voit pas | relancer `lancer_dashboard.sh` ; prendre l'adresse wlan0 du robot |
| « Robot injoignable » sur 🔄 | `main.py` arrêté | lancer `main.py`, ou lire le fichier local |
| Dashboard vide | pas encore de données | normal, il se remplit avec l'usage |
