"""
Réflexes de conversation (agent/text_analysis.py) — fonctions pures.

    python3.8 -m pytest tests/test_text_analysis.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("ROBOT_MODE", "iinterim")

from agent.text_analysis import (  # noqa: E402
    _asks_body_state, _asks_transport, _detect_lang, _proposes_assistance,
    _repeats_robot,
)


def test_politesse_ne_declenche_pas_les_capteurs():
    # Avant le 2026-11-18, « ça va ? » forçait etat_de_mon_corps et le robot
    # répondait « bus à 48 volts » à un simple bonjour.
    for phrase in ("Bonjour, comment ça va ?", "Tu vas bien ?", "How are you?"):
        assert not _asks_body_state(phrase), phrase


def test_vraie_question_sur_le_corps():
    for phrase in ("Tu chauffes ?", "Où sont tes bras ?", "Tu es debout ?"):
        assert _asks_body_state(phrase), phrase


def test_question_de_transport():
    assert _asks_transport("Comment vous déplacez-vous ?")
    assert not _asks_transport("Quel est votre nom ?")


def test_detection_de_langue():
    assert _detect_lang("Bonjour, bienvenue chez i-interim, je suis à votre écoute") == "fr"
    assert _detect_lang("Hello, how can I help you today?") == "en"


def test_proposition_d_assistance():
    assert _proposes_assistance(
        "Je peux contacter un responsable pour vous. Touchez « Oui, appeler » sur l'écran pour confirmer.")
    assert not _proposes_assistance("Bonjour, que puis-je faire pour vous ?")


def test_echo_de_la_voix_du_robot():
    # Copies relevées dans l'archive (30/11 et 16/12) : la phrase du robot
    # revient comme si le visiteur l'avait dite.
    robot = "Parfait, je transmettrai ça à Samy. Vous pouvez patienter, il va arriver."
    assert _repeats_robot(robot, robot)
    accueil = ("Bonjour et bienvenue chez i-intérim, je suis le robot d'accueil, ravi de "
               "vous voir. Qu'est-ce qui vous amène aujourd'hui ?")
    assert _repeats_robot(accueil, accueil)
    # Un mot de travers dans la copie : toujours un écho.
    assert _repeats_robot(
        "Parfait, je transmets ça à Samy. Vous pouvez patienter, il va arriver.", robot)


def test_le_visiteur_reprend_une_option_ce_n_est_pas_un_echo():
    question = ("Vous cherchez plutôt une mission en sûreté aéroportuaire, en soins "
                "infirmiers, ou en conduite poids lourd ou bus ?")
    assert not _repeats_robot("Conduite poids lourd ou bus.", question)
    assert not _repeats_robot("Elle a tout ce qu'il faut.",
                              "Vous voulez dire « Elle a tout ce qu'il faut » ?")
    assert not _repeats_robot(
        "Oui, mes diplômes et mon permis sont à jour pour la sûreté.",
        "Vos diplômes/permis pour cette filière sont à jour ?")
