# Données de réparation

Documents et mesures liés au diagnostic matériel du G1 (hors code).

- `DIAGNOSTIC_ACTIVE_MODE.pdf` / `_EN.pdf` — rapport de diagnostic en mode actif (FR / EN).
  ⚠️ **Conclusion obsolète** : le rapport (26/10/2026) attribue la panne à la calibration de
  la jambe droite. La cause réelle, trouvée le 17/11/2026, est l'**accéléromètre de l'IMU du
  bassin dans le mauvais repère** (gravité lue sur −Y puis sur −Z au lieu de +Z), que
  l'estimateur intègre à la bascule en active mode. Les mesures et graphiques (vitesse
  fantôme à la bascule) restent justes ; seule l'interprétation est fausse. Contrôle à
  faire en premier : accéléromètre de `rt/lowstate` au repos ≈ (0, 0, +9,8).
  Données brutes et scripts de l'enquête : `~/archives_panne_g1_2026.tar.gz`.
- `RH56DFTP-E2 SOP.pdf` — documentation constructeur des mains Inspire
  (registres Modbus utilisés par `scripts/inspire_sop_check.py`).
- `graphiques/` — graphiques du rapport (profil, zoom engagement, directions, jambe),
  en français et en anglais (`*_en.png`).
- `media/` — captures et vidéos de constat (caméra, panne de jambe).
