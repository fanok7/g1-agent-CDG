import threading
import time
from robot.gestures import execute_gesture, relacher_bras, ACTION_MAP
from tools.registry import register

# Le modèle enchaînait parfois le même geste (ex. applaudir à chaque commande de
# musique, et deux fois quand une réponse était relancée) : un même geste
# demandé par le modèle n'est rejoué qu'après ce délai.
_MIN_GAP_S = 30.0
_dernier = {}          # geste → horodatage du dernier lancement


def _handler(geste: str) -> str:
    now = time.time()
    if now - _dernier.get(geste, 0.0) < _MIN_GAP_S:
        return 'geste déjà fait il y a quelques secondes — ne le refais pas'
    _dernier[geste] = now
    threading.Thread(target=execute_gesture, args=(geste,), daemon=True).start()
    return 'ok'


def _handler_relacher() -> str:
    relacher_bras()
    return 'ok'


register(
    schema={
        'name': 'executer_geste',
        'description': (
            "Seul tool de geste : le nom du geste va dans 'geste'. Seulement si un "
            "geste est demandé ou accompagne un bonjour, un au revoir, des félicitations."
        ),
        'parameters': {
            'type': 'object',
            'properties': {
                'geste': {
                    'type': 'string',
                    'enum': list(ACTION_MAP.keys())
                }
            },
            'required': ['geste']
        }
    },
    handler=_handler
)

register(
    schema={
        'name': 'relacher_bras',
        'description': 'Relâche les bras du robot après un port de charge (mains_levees). Appelle ce tool quand la personne signale que le robot peut reposer les bras (merci, c\'est bon, pose, etc.).',
        'parameters': {
            'type': 'object',
            'properties': {}
        }
    },
    handler=lambda **_: _handler_relacher()
)
