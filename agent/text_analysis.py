"""agent/text_analysis.py — Analyse de texte SANS état, utilisée par les
réflexes de agent/events.py : question fermée, demande de transport, question
sur le corps du robot, proposition d'assistance, réponse de repli, détection et
garde-fou de langue.

Sorti de events.py le 2026-11-18 : fonctions pures (aucune variable de la boucle
de conversation), donc lisibles et testables isolément.
"""

import re

from config import TRANSLATE_MODE


# Mots interrogatifs EN DÉBUT de phrase = question OUVERTE -> pas de Oui/Non.
# (uniquement en tête : "que" dans "voulez-vous que…" n'est pas interrogatif)
_MOTS_OUVERTS_DEBUT = ('comment', 'quel', 'quelle', 'quels', 'quelles', 'que ', "qu'",
                       'où', 'quand', 'pourquoi', 'combien', 'qui ', 'lequel', 'laquelle',
                       'à quel', 'en quel',
                       # anglais
                       'how', 'what', 'where', 'when', 'why', 'which', 'who', 'whose',
                       # espagnol / allemand / italien (débuts fréquents)
                       'cómo', 'qué', 'dónde', 'cuándo', 'wie', 'was', 'wo', 'come', 'dove')
# Mêmes mots interrogatifs mais recherchés N'IMPORTE OÙ dans la phrase (bornés
# par des espaces) — couvre "pour quelle date... et à quelle heure..." où le
# mot ouvrant n'est pas en toute première position (contrairement au check
# ci-dessus qui ne regarde que le tout début).
# PAS " que "/"qu'" ici : trop ambigu mid-phrase ("voulez-vous QUE je l'affiche"
# est une vraie question fermée, "que" n'y est pas interrogatif) — seulement les
# mots interrogatifs suffisamment distinctifs pour ne jamais apparaître dans une
# tournure fermée normale.
_MOTS_OUVERTS_PARTOUT = (' comment ', ' quel ', ' quelle ', ' quels ', ' quelles ',
                         ' où ', ' quand ', ' pourquoi ', ' combien ',
                         ' qui ', ' lequel ', ' laquelle ',
                         ' how ', ' what ', ' where ', ' when ', ' why ', ' which ',
                         ' who ', ' whose ',
                         ' cómo ', ' qué ', ' dónde ', ' cuándo ',
                         # PAS ' was '/' wo ' (allemand) : collision avec l'anglais
                         # "was" (passé de "be") trop fréquente — reste couvert par
                         # _MOTS_OUVERTS_DEBUT si en tête de phrase.
                         ' wie ', ' come ', ' dove ')
# Tournures typiques d'une vraie question fermée (oui/non), multilingue.
_TOURNURES_FERMEES = ('voulez-vous', 'souhaitez-vous', 'désirez-vous', 'aimeriez-vous',
                      'est-ce que', 'puis-je', 'avez-vous', 'êtes-vous', 'dois-je',
                      'faut-il', 'confirmez-vous', "d'accord", 'peut-on', 'pouvez-vous',
                      # anglais
                      'do you', 'would you', 'are you', 'can i', 'shall i', 'may i',
                      'have you', 'did you', 'is it', 'should i', 'want to',
                      # espagnol / italien / allemand
                      'quieres', 'desea', 'quiere', 'vuoi', 'möchten', 'wollen sie')

# Verbes/tournures en tête de la partie GAUCHE d'un choix "X ou Y ?" — à
# retirer pour ne garder que le nom de l'option (ex: "préférez-vous le QR code
# ou le vocal ?" → "le QR code" une fois le verbe retiré). Triés du plus long
# au plus court à l'usage (évite qu'un préfixe court coupe un préfixe long).
_CHOICE_LEAD_STRIP = (
    "est-ce que vous préférez", "est-ce que tu préfères",
    "vous préférez plutôt", "vous préférez", "tu préfères",
    "voulez-vous plutôt", "voulez-vous", "souhaitez-vous", "aimeriez-vous",
    "préférez-vous", "désirez-vous",
    "would you prefer", "do you prefer", "do you want",
)


def _extract_named_choices(text):
    """Détecte une question à choix NOMMÉS ("X ou Y ?") et en extrait les deux
    options telles quelles, plutôt que de tomber sur un Oui/Non qui n'a aucun
    rapport (ex: "QR code ou vocal ?"). Renvoie une liste de 2 libellés courts,
    ou None si la phrase ne s'y prête pas (pas de séparateur, options trop
    longues/vides → probablement une phrase complexe, pas un vrai choix simple)."""
    q = _derniere_phrase(text).rstrip('?!. ').strip()
    sep = ' ou ' if ' ou ' in q else (' or ' if ' or ' in q else None)
    if sep is None:
        return None
    parts = q.split(sep)
    if len(parts) != 2:
        return None   # garde simple : un seul "ou", pas de choix à 3+ options ici
    left, right = parts[0].strip(), parts[1].strip()
    for lead in _CHOICE_LEAD_STRIP:
        if left.startswith(lead):
            left = left[len(lead):].strip()
            break
    right = right.split(',')[0].strip()   # coupe une clause qui continuerait après la 2e option
    left = left.strip(" ?.!")
    right = right.strip(" ?.!")
    if not left or not right or len(left) > 28 or len(right) > 28:
        return None   # trop long/vide → probablement pas un choix simple, ne pas deviner
    return [left[0].upper() + left[1:], right[0].upper() + right[1:]]


# Le robot enchaîne souvent plusieurs phrases ("Bonjour ... Comment puis-je
# vous aider ?"). Pour juger la question, on ne regarde que la DERNIÈRE phrase,
# pas tout le blabla d'avant.
def _derniere_phrase(text):
    parts = [p.strip() for p in re.split(r'[.!?]+', text or "") if p.strip()]
    return parts[-1].lower() if parts else (text or "").strip().lower()


def _looks_like_yes_no(text):
    """N'affiche des boutons Oui/Non QUE pour une vraie question fermée.
    On analyse la DERNIÈRE phrase : ouverte si elle commence par un mot
    interrogatif (comment/quel/où…) → pas de boutons ; sinon oui/non seulement
    si elle contient une tournure fermée (voulez-vous, avez-vous…)."""
    t = (text or "").strip().lower()
    if not t.endswith('?'):
        return False
    q = _derniere_phrase(t)                  # la vraie question, pas le "Bonjour…" d'avant
    if q.startswith(_MOTS_OUVERTS_DEBUT):    # question ouverte -> pas de boutons
        return False
    padded = ' ' + q + ' '
    if any(w in padded for w in _MOTS_OUVERTS_PARTOUT):  # ouverte ailleurs qu'en tête
        return False                                      # ("pour quelle date...")
    return any(tr in q for tr in _TOURNURES_FERMEES)


# Réflexe code : le petit modèle oublie souvent d'appeler proposer_choix pour le
# mode de transport → on détecte la question et on affiche les 4 boutons nous-mêmes.
# Multilingue : on reconnaît une question qui parle de mode de déplacement, dans
# n'importe quelle langue. Deux signaux : une tournure "comment vous déplacez",
# OU la question liste au moins 2 modes (à pied / voiture / transport / vélo).
_TRANSPORT_PHRASES = ('déplac', 'mode de transport', 'moyen de transport',
                      'how will you travel', 'how would you like to travel', 'how do you want to travel',
                      'getting there', 'cómo va a viajar', 'cómo quiere ir',
                      'wie möchten sie reisen', 'come vuoi viaggiare', 'come vuoi andare')
_MODE_WORDS = {
    'pied':      ('à pied', 'a pied', ' foot', 'walk', 'a pie', 'zu fuß', ' fuß', 'a piedi', '徒歩', '歩'),
    'voiture':   ('voiture', ' car', 'coche', ' auto', 'macchina', ' auto ', '車', '汽车'),
    'transport': ('transport', 'transit', 'öffentlich', 'trasporto', 'transporte', '公共交通', '交通機関'),
    'velo':      ('vélo', 'velo', ' bike', 'bici', 'fahrrad', '自転車', '自行车'),
}


def _asks_transport(text):
    t = " " + (text or "").strip().lower()
    if not t.rstrip().endswith('?'):
        return False
    if any(p in t for p in _TRANSPORT_PHRASES):
        return True
    modes = sum(1 for words in _MODE_WORDS.values() if any(w in t for w in words))
    return modes >= 2   # la question liste plusieurs modes → c'est la question transport


# Réflexe code : le modèle "mini" répond souvent "tout va bien" de mémoire à une
# question sur son propre état physique, sans appeler etat_de_mon_corps (constaté
# en pratique). On détecte la question dans la transcription UTILISATEUR (pas la
# réponse, comme les autres réflexes ci-dessus) et on force l'appel du tool par
# une instruction système injectée avant que le modèle ne réponde.
# Questions EXPLICITES sur le corps du robot. Les politesses (« ça va ? »,
# « tu vas bien ? », « how are you ») en ont été retirées le 2026-11-18 : elles
# forçaient la lecture des capteurs et le robot répondait « bus à 48 volts » à
# un simple bonjour.
_BODY_STATE_PHRASES = (
    'tu fonctionnes', 'tu chauffes', 'tu as chaud',
    'tu as mal', 'tu es blessé', 'dans quelle position',
    'où sont tes bras', 'ou sont tes bras', 'tu es debout', 'tu es penché',
    'quelqu\'un te tient', 'on te tient le bras', 'tes moteurs',
    # anglais
    'are you working', 'are you overheating',
    'what position are you', 'where are your arms',
)


def _asks_body_state(text):
    t = (text or "").strip().lower()
    return any(p in t for p in _BODY_STATE_PHRASES)


# Le robot PROPOSE de contacter un humain. Le modèle "mini" oublie souvent
# d'appeler le tool appeler_assistance (il récite juste la phrase), donc l'écran
# de confirmation ne s'affichait pas. On détecte la proposition DANS ce que le
# robot dit et on affiche l'écran par le CODE — même logique que le fallback
# Oui/Non ci-dessus. Signal robuste : "appeler/contacter" + "responsable/agent/
# quelqu'un", ou l'invitation explicite à toucher l'écran. Multilingue (fr/en/es/
# de/it) car le robot parle dans la langue du visiteur.
_ASSIST_PROPOSE = (
    "oui, appeler", "oui appeler", "appeler un responsable", "contacter un responsable",
    "contacte un responsable", "contacter un agent", "prévenir un responsable",
    "pour confirmer", "sur l'écran", "sur l'ecran",
    "yes, call", "call a staff", "contact a staff", "contact someone", "touch",
    "on the screen", "to confirm",
    "llamar a un responsable", "sí, llamar", "en la pantalla",
    "einen mitarbeiter", "auf dem bildschirm",
    "un responsabile", "sullo schermo",
)


def _proposes_assistance(text):
    t = (text or "").lower()
    return any(p in t for p in _ASSIST_PROPOSE)


# "Fallback" = le robot n'a pas su répondre directement (aveu d'ignorance dans
# sa réponse). Sert au taux de fallback de l'IA dans la télémétrie.
_FALLBACK_PHRASES = (
    "je ne sais pas", "je n'ai pas", "je ne peux pas", "je ne dispose pas",
    "désolé", "je n'ai pas trouvé", "je ne trouve pas",
    "i don't know", "i'm not sure", "i cannot", "i can't", "sorry", "i didn't find",
)


def _looks_fallback(text):
    t = (text or "").lower()
    return any(p in t for p in _FALLBACK_PHRASES)


# Détection de la langue DANS la transcription de l'utilisateur → l'interface
# tablette suit ce que le visiteur PARLE, sans dépendre du robot. Scripts non
# latins = sûrs ; langues latines = score de mots-indices (None si pas assez de
# signal → on ne change rien).
_LANG_HINTS = {
    'en': (' the ', ' you ', ' i ', ' is ', ' are ', ' to ', ' and ', ' want ', ' hello',
           ' please', ' thank', ' where', ' how ', ' need', ' hotel', ' can ', " i'm ", ' would '),
    'es': (' el ', ' la ', ' los ', ' hola', ' gracias', ' quiero', ' dónde', ' por favor',
           ' sí ', ' hotel', ' buenos', ' quiere', ' necesito', ' quisiera'),
    'de': (' der ', ' die ', ' das ', ' ich ', ' und ', ' ein ', ' hallo', ' danke',
           ' möchte', ' wo ', ' hotel', ' brauche', ' bitte', ' ich möchte'),
    # Pas de ' il '/' la ' ici : articles trop courts et ambigus (' il ' = pronom
    # français très fréquent, ' la ' = partagé fr/es/it) — ils faisaient gagner
    # l'italien à égalité sur une phrase française banale ("Il me faut...").
    # Score décidé sur des marqueurs propres à l'italien uniquement.
    'it': (' sono', ' ciao', ' grazie', ' voglio', ' dove', ' per favore',
           ' hotel', ' vorrei', ' bisogno', ' buongiorno', ' che ', ' questo ',
           ' vorrei ', ' posso '),
    'fr': (' le ', ' la ', ' les ', ' je ', ' vous ', ' un ', ' une ', ' est ', ' et ',
           ' bonjour', ' merci', ' oui', ' non', ' hôtel', ' où ', ' veux', ' voudrais', ' besoin'),
}


def _detect_lang(text):
    t = " " + (text or "").strip().lower() + " "
    if re.search(r'[぀-ヿ]', t):   # hiragana / katakana → japonais
        return 'ja'
    if re.search(r'[一-鿿]', t):   # idéogrammes (sans kana) → chinois
        return 'zh'
    if re.search(r'[؀-ۿ]', t):   # arabe
        return 'ar'
    scores = {lang: sum(1 for w in hints if w in t) for lang, hints in _LANG_HINTS.items()}
    # Léger biais pro-français : la majorité des visiteurs parlent français, donc
    # en cas d'égalité stricte avec une autre langue, le français gagne plutôt que
    # de rester ambigu (une vraie langue étrangère marque toujours plusieurs points
    # d'écart sur une phrase de taille normale, donc ce +0.5 ne l'empêche pas de
    # l'emporter légitimement).
    scores['fr'] += 0.5
    top = max(scores.values())
    if top < 1:
        return None   # pas assez de signal → ne change rien
    winners = [lang for lang, s in scores.items() if s == top]
    if len(winners) > 1:
        return None   # égalité entre plusieurs langues → ambigu, ne change rien
    return winners[0]


# Nom lisible de la langue, pour l'instruction injectée au modèle.
_LANG_NAMES = {'fr': 'français', 'en': 'anglais', 'es': 'espagnol', 'de': 'allemand',
               'it': 'italien', 'ar': 'arabe', 'zh': 'chinois', 'ja': 'japonais'}


def _translation_target(lang):
    """Langue cible de l'interprète (mode daneel) : chinois→français,
    français→chinois. Langue NON détectée → on suppose un locuteur francophone
    → cible chinois (évite la réponse en français par défaut). Autre langue
    (en/es/de...) → None (conversation normale, le modèle s'adapte)."""
    if not TRANSLATE_MODE:
        return None
    if lang == 'zh':
        return 'fr'
    if lang in ('fr', None):
        return 'zh'
    return None


def _in_wrong_lang(out_text, tgt):
    """Garde-fou interprète : la réponse en cours est-elle dans la mauvaise
    langue (celle d'entrée au lieu de la cible) ?
    Robustesse : le chinois = idéogrammes. Cible=fr → tout idéogramme est un
    échec. Cible=zh → aucun idéogramme = pas du chinois : échec dès qu'on a
    assez de texte (ou qu'une vraie langue est détectée) — mais on attend
    l'idéogramme si le début n'est qu'un nom de marque latin (« Monoprix 是的 »)."""
    has_cjk = bool(re.search(r'[一-鿿]', out_text))
    if tgt == 'fr':
        return has_cjk
    if not has_cjk:
        olang = _detect_lang(out_text)
        if olang not in (None, 'zh'):
            return True
        return len(out_text.strip()) >= 12
    return False
