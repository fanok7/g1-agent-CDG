"""robot/battery.py — Niveau de batterie du G1, en lecture seule.

Le robot publie l'état de sa batterie sur le topic DDS `rt/lf/bmsstate`
(BmsState_ : `soc` = charge en %, `current` = courant en mA, négatif en
décharge — mesuré −3048 robot allumé). Utilisé par battery_alert_loop
(agent/events.py). ChannelFactoryInitialize doit déjà avoir été appelé
(robot.hardware.init(), au démarrage de main.py).
"""

import sys
import threading
import time

sys.path.insert(0, '/home/unitree/unitree_sdk2_python')

from unitree_sdk2py.core.channel import ChannelSubscriber
from unitree_sdk2py.idl.unitree_hg.msg.dds_ import BmsState_

_lock = threading.Lock()
_last = None      # (soc, courant, horodatage)
_sub = None       # garder la référence, sinon le GC coupe le callback


def _on_bms(msg):
    global _last
    with _lock:
        _last = (int(msg.soc), int(msg.current), time.time())


def level(max_age: float = 10.0):
    """(soc en %, en_charge) — ou None si aucune donnée reçue depuis max_age s.
    Le premier appel s'abonne au topic."""
    global _sub
    if _sub is None:
        _sub = ChannelSubscriber("rt/lf/bmsstate", BmsState_)
        _sub.Init(_on_bms, 10)
    with _lock:
        if _last is None or time.time() - _last[2] > max_age:
            return None
        soc, courant, _ = _last
    return soc, courant > 0
