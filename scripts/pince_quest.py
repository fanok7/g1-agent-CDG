"""Pinces du G1 pilotées par les gâchettes du Quest — à copier sur le PC de téléop.

Placer ce fichier dans xr_teleoperate/teleop/ puis, dans teleop_hand_and_arm.py :

    from pince_quest import PinceQuest
    pinces = PinceQuest()                      # avant la boucle principale
    ...
    tele_data = tv_wrapper.get_tele_data()     # ligne déjà présente dans la boucle
    pinces.update(tele_data)                   # <-- ajouter juste après

Gâchette gauche → pince gauche, gâchette droite → pince droite.
Une pression = une bascule (ouvre si fermée, ferme si ouverte).

Le service de la Thor (192.168.123.166:8610) est le seul à parler à l'Arduino ;
ce fichier n'envoie que des requêtes HTTP, depuis un thread, sans jamais bloquer
la boucle (un appel dure ~0,6 s).
"""
import threading
import time
import urllib.request

THOR_URL = "http://192.168.123.166:8610"
SEUIL_APPUI = 0.8      # gâchette enfoncée au-delà
SEUIL_RELACHE = 0.3    # considérée relâchée en dessous (hystérésis : pas de rebond)
DELAI_MIN_S = 1.0      # pas deux bascules de la même pince en moins d'1 s (servos sur USB)

# Noms possibles du champ gâchette selon la version de televuer.
_CHAMPS = {
    "gauche": ("left_ctrl_trigger_value", "left_trigger_value", "left_ctrl_triggerValue"),
    "droite": ("right_ctrl_trigger_value", "right_trigger_value", "right_ctrl_triggerValue"),
}


class PinceQuest:
    def __init__(self, url=THOR_URL):
        self.url = url
        self._appuye = {"gauche": False, "droite": False}
        self._dernier = {"gauche": 0.0, "droite": 0.0}
        self._en_cours = {"gauche": False, "droite": False}
        self._champ = {}
        threading.Thread(target=self._verifier_thor, daemon=True).start()

    def update(self, tele_data):
        """À appeler à chaque pas de la boucle. Ne bloque jamais."""
        for main in ("gauche", "droite"):
            valeur = self._lire(tele_data, main)
            if valeur is None:
                continue
            if not self._appuye[main] and valeur > SEUIL_APPUI:
                self._appuye[main] = True          # front montant
                self._basculer(main)
            elif self._appuye[main] and valeur < SEUIL_RELACHE:
                self._appuye[main] = False

    def _lire(self, tele_data, main):
        if main not in self._champ:
            nom = next((c for c in _CHAMPS[main] if hasattr(tele_data, c)), None)
            self._champ[main] = nom
            if nom is None:
                print(f"[PINCE] Aucun champ gâchette {main} dans tele_data — "
                      f"champs dispo : {[a for a in dir(tele_data) if not a.startswith('_')]}")
        nom = self._champ[main]
        return float(getattr(tele_data, nom)) if nom else None

    def _basculer(self, main):
        now = time.monotonic()
        if self._en_cours[main] or now - self._dernier[main] < DELAI_MIN_S:
            return
        self._dernier[main] = now
        self._en_cours[main] = True
        threading.Thread(target=self._appel, args=(main,), daemon=True).start()

    def _appel(self, main):
        try:
            with urllib.request.urlopen(f"{self.url}/pince/{main}", timeout=3) as r:
                print(f"[PINCE] {main} : {r.read().decode().strip()}")
        except Exception as e:
            print(f"[PINCE] {main} : échec ({e}) — si plus rien ne bouge, couper/remettre le 5 V")
        finally:
            self._en_cours[main] = False

    def _verifier_thor(self):
        try:
            with urllib.request.urlopen(f"{self.url}/etat", timeout=3) as r:
                print(f"[PINCE] Service Thor : {r.read().decode().strip()}")
        except Exception as e:
            print(f"[PINCE] Service Thor injoignable ({e}) — pince_service.py est-il lancé ?")


if __name__ == "__main__":
    # Test sans casque : python pince_quest.py gauche
    import sys
    p = PinceQuest()
    time.sleep(1)
    p._appel(sys.argv[1] if len(sys.argv) > 1 else "gauche")
