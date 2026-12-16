# 2026-11-25 : micro de la caméra Ugreen, son brut

> **Réglage en place : son BRUT** (`MIC_SOURCE=ugreen`, `MIC_DENOISE=0`, `MIC_RMS_THRESHOLD=600`).
> Les filtres ci-dessous ont été essayés puis écartés : sur 30 s, la transcription OpenAI est moins
> bonne filtrée que brute. Le code reste disponible, désactivé. Essai unique, à confirmer. Le souffle
> du ventilateur (-32 dBFS) dépasse le seuil : le micro envoie en continu tant qu'un visage est là.

## Pourquoi

Le micro de l'Anker comprend mal : son étouffé (95 % de l'énergie sous 600 Hz, rien
au-dessus de 3,4 kHz), coupures de son anti-bruit interne. Le micro de la caméra Ugreen
capte toute la bande, mais entend le ventilateur du robot (souffle constant à
-31 dBFS, raies à 171 Hz et multiples).

## Ce qui change

- `robot/thor_mic.py` (nouveau) : flux du micro de la caméra (Thor) vers l'Orin par
  `ssh thor`, présenté à l'agent comme un flux micro ordinaire. Silence pendant que le
  robot parle (+0,3 s). Retour sur l'Anker en cas de panne.
- `agent/denoise.py` (nouveau) : filtres en continu. `AntiVentilo` (soustraction
  spectrale, empreinte du bruit réapprise sur les moments calmes des 5 dernières
  secondes) et DeepFilterNet 3 (ONNX, écarté).
- `agent/events.py` (`send_audio_loop`) : le filtre tourne dans un thread à part, avant
  le seuil RMS ; ouverture du micro Ugreen si `MIC_SOURCE=ugreen`.
- `.env` : `MIC_SOURCE=ugreen`, `MIC_DENOISE=0`, `MIC_RMS_THRESHOLD=600`.

## Mesures (Orin, 2026-11-25)

| | Souffle | Voix |
|---|---|---|
| Ugreen brut | -32 dBFS | -24 dBFS |
| Ugreen + anti-ventilation | -43 dBFS | -24 dBFS |
| Ugreen + DeepFilterNet 3 | -56 dBFS | -28 dBFS (voix moins naturelle) |

Calcul : 0,2 ms par bloc de 20 ms (anti-ventilation), 3,7 ms (DeepFilterNet).

## Revenir en arrière

`MIC_SOURCE=anker` et `MIC_DENOISE=0` dans `.env`, puis relancer `main.py`. Le code
ajouté ne fait alors plus rien (chemin d'avant).

## À vérifier au premier lancement

- la voix d'un visiteur à 1 m ouvre bien le seuil (`MIC_RMS_THRESHOLD=600`) et le
  souffle filtré ne l'ouvre pas ; ajuster le seuil si besoin ;
- le robot ne s'entend pas lui-même en fin de phrase.

Avec `MIC_DENOISE=dfn` (réglage écarté), le modèle `models/deepfilternet3_streaming.onnx` est
requis et non versionné (sha256 fe5eb64f..., source : huggingface.co/kimtos-labs/denoiser-dfn3).
`DENOISE_ATTEN_DB=0` = sans limite. Retour en arrière complet : remettre aussi
`MIC_RMS_THRESHOLD=600`.
