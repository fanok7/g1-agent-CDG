"""
tools/jingle_tool.py — musique_agence_jouer : joue la musique de l'agence
i-intérim (dossier musique/jingles, lecteur robot/jingle_player.py).

Prioritaire sur Spotify pour une demande vague (« lance une musique »).
Pause, suivant, volume et « qu'est-ce qui passe » passent par les tools
spotify_*, qui renvoient vers ce lecteur quand il est actif.
"""

from robot import jingle_player
from tools.registry import register


def _pause_spotify() -> None:
    """Une seule musique à la fois : coupe Spotify s'il jouait (erreurs ignorées)."""
    try:
        from tools import spotify_tool
        dev = spotify_tool._device_id()
        if dev:
            spotify_tool._api('PUT', '/me/player/pause', params={'device_id': dev})
    except Exception:
        pass


def _jouer_handler() -> str:
    if not jingle_player.fichiers():
        return 'Aucune musique de l\'agence sur le robot. Utilise spotify_jouer.'
    _pause_spotify()
    premier = jingle_player.play()
    if not premier:
        return 'Sortie son (Anker) indisponible : impossible de jouer la musique de l\'agence.'
    return f'Musique de l\'agence lancée ({len(jingle_player.fichiers())} titres), en commençant par {premier}.'


register(
    schema={
        'name': 'musique_agence_jouer',
        'description': ('Joue la musique de l\'agence i-intérim (ses propres titres). '
                        'À utiliser EN PRIORITÉ pour toute demande de musique vague, sans artiste, '
                        'titre ou genre précis (« lance une musique », « mets de la musique », '
                        '« un peu d\'ambiance », « ta musique »).'),
        'parameters': {'type': 'object', 'properties': {}, 'required': []},
    },
    handler=_jouer_handler
)
