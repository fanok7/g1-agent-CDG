# 2026-11-24 : Page tablette i-intérim : refonte « humaine » ; QR des fiches retiré

Mode **i-intérim uniquement** : `cdg.html` et `daneel.html` ne changent pas.

## Nouveau design (`tablet_server/templates/iinterim.html`)

**Pourquoi** : la page (prune, Montserrat, icônes « robot ») ne ressemblait pas à
l'agence. Elle reprend maintenant la charte du site i-interim.com : anthracite
`#303134`, corail `#FB6D48`, Roboto, boutons pilule, fond crème.

- Accueil : photo à gauche (en haut en portrait), « Bonjour ! », et les réponses
  formulées comme le visiteur les dirait (« J'ai un rendez-vous », « Je suis déjà
  inscrit chez vous », « Je cherche du travail », « C'est pour mon badge »).
- Conversation : bulles lisibles (20 px), réponses proposées sous la question, sans
  émojis, saisie « Vous pouvez aussi écrire ici… », espace insécable avant ? ! : ;
- Bas de page avec libellés (« ‹ Accueil », « Affichage », « Conversation ») et
  « Appeler un conseiller » ; avis 👍/👎 seulement en conversation.
- S'adapte seul au paysage et au portrait ; clavier ouvert : conversation lisible.
- Images : `static/img/logo_iinterim_blanc.png` (logo du site),
  `static/img/accueil_iinterim.jpg` (photo du site, à remplacer par une vraie photo
  de l'agence).
- Fonctionnement inchangé : mêmes `id`, même JavaScript (SSE, /respond, appel,
  calendrier, QR d'itinéraire, saisie structurée).

**Revenir en arrière** : l'ancienne page est dans
`tablet_server/templates/archives/iinterim_avant_refonte_2026-11-24_1716.html` ;
la recopier sur `templates/iinterim.html` et recharger la tablette.

## QR « enregistrer la liste » retiré des fiches texte (`tools/tablet_tools.py`)

En i-intérim seulement (`config.ROBOT_MODE`) : le visiteur est déjà à l'agence, peu
scannent, le lien n8n expire en 24 h, et l'appel à n8n retardait l'affichage de la
fiche (jusqu'à 6 s). Gardé en CDG ; le QR de l'itinéraire n'est pas touché. La page
n'affiche plus de cadre vide quand une fiche n'a pas de QR.

## À valider

Sur la vraie tablette, avec `main.py` lancé : accueil, conversation, clavier,
appel d'un conseiller, fiche, calendrier, et tablette tournée en portrait.
