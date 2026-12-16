"""robot/visage.py : visage du robot (ESP32 + 3 écrans OLED, branché sur la Thor).

Envoie au firmware g1_face v2, par `ssh thor` (~/visage/visage_pont.py) :
  - l'expression, calée sur l'état de l'agent (LedManager.set_gpt) ;
  - le volume de la voix, mesuré dans le mélangeur de l'Anker (bouche) ;
  - une expression brève selon ce que dit le robot (désolé, content).
Le regard et la veille sont gérés sur la Thor par le service g1-visage (caméra du nez).
Aucun moteur n'est commandé. VISAGE=0 dans .env le désactive. Si la Thor ou le visage
ne répondent pas, tout est ignoré et un nouvel essai a lieu toutes les 10 s.
"""
import math
import os
import subprocess
import threading
import time

import numpy as np

PERIODE = 0.04
CMD = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3', '-o', 'ServerAliveInterval=3',
       '-o', 'ClearAllForwardings=yes', 'thor', 'exec python3 -u ~/visage/visage_pont.py']
ETATS = {'ecoute': 'accueil', 'entend': 'ecoute', 'reflechit': 'reflechit', 'parle': 'parle',
         'idle': 'accueil'}
MOTS = (('desole', ('désolé', 'malheureusement', 'je regrette')),
        ('content', ('félicitation', 'bravo', 'avec plaisir', 'bonne journée', 'parfait')))

_lock = threading.Lock()
_etat = 'accueil'
_bref = (None, 0.0)
_vol, _vol_t = 0, 0.0
_thread = None


def actif() -> bool:
    return os.environ.get('VISAGE', '1').strip() not in ('0', 'non', 'false', '')


def _demarrer():
    global _thread
    with _lock:
        if _thread is None and actif():
            _thread = threading.Thread(target=_boucle, daemon=True, name='visage')
            _thread.start()


def etat(nom: str) -> None:
    """État de l'agent (noms de led_manager). Ne bloque jamais."""
    global _etat
    e = ETATS.get(nom)
    if e:
        _etat = e
        _demarrer()


def reaction(texte: str) -> None:
    """Expression brève selon la phrase du robot."""
    global _bref
    low = (texte or '').lower()
    for e, mots in MOTS:
        if any(m in low for m in mots):
            _bref = (e, time.time() + 3.0)
            return


def volume(int16) -> None:
    """Morceau de voix en cours de lecture (callback audio : calcul minimal)."""
    global _vol, _vol_t
    try:
        rms = float(np.sqrt(np.mean(np.square(int16, dtype=np.float32)))) if len(int16) else 0.0
        _vol = int(max(0.0, min(1.0, (20 * math.log10(rms / 32768 + 1e-6) + 42) / 30)) * 100)
        _vol_t = time.time()
    except Exception:
        pass


def _boucle():
    proc, essai, dit = None, 0.0, False
    expr, t_expr, vol_env, t_vol = None, 0.0, -1, 0.0
    while True:
        time.sleep(PERIODE)
        now = time.time()
        if proc is None or proc.poll() is not None:
            if now - essai < 10:
                continue
            essai, expr = now, None
            try:
                proc = subprocess.Popen(CMD, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
                if not dit:
                    print('[VISAGE] Liaison avec le visage (Thor) lancée.')
                    dit = True
            except Exception as e:
                print(f'[VISAGE] Indisponible ({e}).')
                proc = None
                continue
        lignes = []
        e = _etat
        if now < _bref[1] and e in ('accueil', 'parle'):
            e = _bref[0]
        if e != expr or now - t_expr > 5:      # rappel : l'ESP32 a pu redémarrer
            expr, t_expr = e, now
            lignes.append('e ' + e)
        # Bouche = la voix réellement jouée, rien d'autre. Pendant « parle », le volume est
        # renvoyé toutes les 0,2 s même à 0 : sans nouvelles depuis 0,7 s, le firmware
        # animait une bouche simulée et le robot remuait les lèvres en silence (attente
        # d'un tool, fin de réponse, avant le 1er son).
        v = _vol if now - _vol_t < 0.15 else 0
        if v != vol_env or (_etat == 'parle' and now - t_vol > 0.2):
            vol_env, t_vol = v, now
            lignes.append('v %d' % v)
        if not lignes:
            continue
        try:
            proc.stdin.write(('\n'.join(lignes) + '\n').encode())
            proc.stdin.flush()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            proc = None
