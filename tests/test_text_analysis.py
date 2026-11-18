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
