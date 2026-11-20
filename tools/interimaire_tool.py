"""
chercher_interimaire — fiche d'un intérimaire DÉJÀ INSCRIT (lecture seule).

Recherche par PRÉNOM + NOM (tolérante aux erreurs de transcription, rapidfuzz).
La date de naissance n'est demandée qu'en cas d'homonymes. Le numéro de salarié
n'est jamais donné (inutile à l'accueil). (Risque assumé, demande du 2026-11-20 : connaître le
nom de quelqu'un suffit à obtenir l'état de ses formations — à mentionner dans
l'analyse d'impact de l'agence.)

Croise trois tables Supabase :
  - interim_contact_information : inscription (date) ;
  - formation                   : FPI, FPHI, certification, carte pro ;
  - badges_corsur               : état et date de fin du badge aéroport.

Ne renvoie JAMAIS téléphone, e-mail ni adresse (ils ne sont pas lus).
"""
import re
import unicodedata
from datetime import date

from rapidfuzz import fuzz

from tools.registry import register

try:
    from tools.database import _supabase
except Exception:            # base injoignable au démarrage
    _supabase = None

_MOIS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
         "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
         "décembre": 12, "decembre": 12}
_SEUIL_NOM = 80
DERNIER = {}      # dernière fiche trouvée {"id", "nom", "prenom"} — relie l'empreinte au dossier


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return re.sub(r"[^a-z ]", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()


def _fr(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def _validite(valeur):
    """Date de fin de validité → (texte clair, expirée ?). Prévient 2 mois avant."""
    try:
        d = date.fromisoformat(str(valeur)[:10])
    except (TypeError, ValueError):
        return "non renseignée", False
    reste = (d - date.today()).days
    if reste < 0:
        return f"expirée depuis le {_fr(d)} (à renouveler)", True
    if reste <= 60:
        return f"valable jusqu'au {_fr(d)} (expire bientôt, à renouveler)", True
    return f"valable jusqu'au {_fr(d)}", False


def _parse_date(texte: str):
    """« 1990-03-12 », « 12/03/1990 », « 12 mars 1990 » → date, sinon None."""
    t = (texte or "").strip().lower()
    try:
        m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.search(r"(\d{1,2})[/. -](\d{1,2})[/. -](\d{4})", t)
        if m:
            return date(int(m[3]), int(m[2]), int(m[1]))
        m = re.search(r"(\d{1,2}|1er)\s+([a-zéû]+)\s+(\d{4})", t)
        if m and m[2] in _MOIS:
            return date(int(m[3]), _MOIS[m[2]], 1 if m[1] == "1er" else int(m[1]))
    except ValueError:
        return None
    return None


def _proche(nom_dit: str, nom: str, prenom: str) -> bool:
    dit = _norm(nom_dit)
    cand = [_norm(nom), _norm(f"{prenom} {nom}"), _norm(f"{nom} {prenom}")]
    return max(fuzz.token_set_ratio(dit, c) for c in cand) >= _SEUIL_NOM


def fiche_par_id(dossier_id) -> str:
    """Résumé (inscription, formations, badge) d'un dossier dont le visage vient d'être vérifié."""
    if _supabase is None or not dossier_id:
        return ""
    try:
        r = _supabase.table("interim_contact_information").select("nom, prenom, date_naissance") \
            .eq("id", dossier_id).limit(1).execute().data
        if not r:
            return ""
        return _handler(nom=f"{r[0]['prenom']} {r[0]['nom']}", date_naissance=r[0]["date_naissance"])
    except Exception as e:
        print(f"[INTERIMAIRE] Erreur fiche_par_id : {e}")
        return ""


_COLS = "id, nom, prenom, date_inscription, date_naissance"
_tous, _tous_at = [], 0.0
_SEUIL_NOM_SEUL = 88       # plus strict quand on n'a que le nom (pas de date de naissance)


def _tous_les_inscrits() -> list:
    """Toute la table (≈1 200 lignes), en cache 10 min, pour chercher par prénom + nom."""
    global _tous, _tous_at
    import time
    if time.time() - _tous_at > 600:
        rows, off = [], 0
        while True:
            lot = _supabase.table("interim_contact_information").select(_COLS) \
                .range(off, off + 999).execute().data
            rows += lot
            if len(lot) < 1000:
                break
            off += 1000
        _tous, _tous_at = rows, time.time()
    return _tous


def _handler(nom: str = "", date_naissance: str = "", **_):
    """Prénom + nom suffisent (demande du 2026-11-20). La date de naissance ne sert
    qu'à départager des homonymes."""
    if _supabase is None:
        return "Information indisponible (base de données non connectée)."
    if not nom or len(_norm(nom).split()) < 2:
        return "Demande-lui son prénom ET son nom de famille."
    d = _parse_date(date_naissance)
    try:
        if d is not None:
            iso = d.isoformat()
            inscrits = _supabase.table("interim_contact_information").select(_COLS) \
                .eq("date_naissance", iso).limit(20).execute().data
            trouves = [r for r in inscrits if _proche(nom, r.get("nom"), r.get("prenom"))]
        else:
            dit = _norm(nom)
            trouves = [r for r in _tous_les_inscrits()
                       if fuzz.token_sort_ratio(dit, _norm(f"{r.get('prenom')} {r.get('nom')}")) >= _SEUIL_NOM_SEUL]
        if not trouves:
            return ("Aucun intérimaire inscrit à ce nom. Fais-le confirmer (orthographe) ; sinon, "
                    "ne donne aucun détail et propose de prévenir Samy.")
        # Doublons : la base contient la même personne inscrite 2 à 5 fois (même nom ET
        # même date de naissance — 27 cas sur 30 noms répétés au 2026-11-20). Ce n'est
        # pas un homonyme : on fusionne. On ne demande la date de naissance que s'il
        # reste plusieurs PERSONNES (dates de naissance différentes).
        personnes = {r.get("date_naissance") for r in trouves}
        if len(personnes) > 1 and d is None:
            return ("Plusieurs intérimaires différents portent ce nom : demande sa date de naissance "
                    "pour savoir de qui il s'agit, puis rappelle ce tool avec.")
        trouves.sort(key=lambda r: r.get("date_inscription") or "9999")
        fiche = dict(trouves[-1])                                   # fiche la plus récente
        fiche["date_inscription"] = trouves[0].get("date_inscription")   # 1re inscription
        iso = fiche.get("date_naissance")
        n, p = fiche.get("nom") or "", fiche.get("prenom") or ""
        DERNIER.clear(); DERNIER.update(id=fiche.get("id"), nom=n, prenom=p)
        out = [f"Inscrit : {p} {n}, depuis le {_fr(date.fromisoformat(fiche['date_inscription'])) if fiche.get('date_inscription') else 'date inconnue'}"
               + "."]   # pas de numéro de salarié : personne ne le connaît, inutile à l'accueil

        forma = _supabase.table("formation") \
            .select("nom, prenom, typo, fpi, fphi, certif, carte_pro") \
            .ilike("nom", n).limit(10).execute().data
        # Lignes de formation en double : on garde celle aux dates les plus récentes.
        lignes_f = [r for r in forma if _proche(f"{p} {n}", r.get("nom"), r.get("prenom"))]
        f = max(lignes_f, default=None,
                key=lambda r: max(str(r.get(k) or "") for k in ("fpi", "fphi", "certif", "carte_pro")))
        if f:
            etats, a_renouveler = [], []
            for lib, k in (("FPI", "fpi"), ("FPHI", "fphi"), ("certification", "certif"),
                           ("carte pro", "carte_pro")):
                txt, expire = _validite(f.get(k))
                etats.append(f"{lib} {txt}")
                if expire:
                    a_renouveler.append(lib)
            out.append("Formations (dates de fin de validité) : " + " ; ".join(etats) + ".")
            out.append("Résumé : " + (f"à renouveler : {', '.join(a_renouveler)}." if a_renouveler
                                      else "toutes les formations renseignées sont valables."))
        else:
            out.append("Aucune fiche de formation.")

        badges = _supabase.table("badges_corsur") \
            .select("nom, prenom, etat, \"dateFinAccordee\"") \
            .eq("\"dateNaissance\"", iso).limit(10).execute().data
        # Plusieurs demandes de badge : on garde celle qui finit le plus tard.
        lignes_b = [r for r in badges if _proche(f"{p} {n}", r.get("nom"), r.get("prenom"))]
        b = max(lignes_b, default=None, key=lambda r: str(r.get("dateFinAccordee") or ""))
        out.append(f"Badge aéroport : {b.get('etat') or 'état inconnu'}, {_validite(b.get('dateFinAccordee'))[0]}."
                   if b else "Aucune demande de badge aéroport.")
        out.append("(Ne lis jamais de coordonnées ; dis seulement ce qui l'aide.)")
        return " ".join(out)
    except Exception as e:
        print(f"[INTERIMAIRE] Erreur : {e}")
        return "Information indisponible (erreur de la base)."


register({
    "type": "function",
    "name": "chercher_interimaire",
    "description": ("Fiche d'un visiteur qui se dit DÉJÀ INSCRIT à l'agence : inscription, "
                    "formations, badge aéroport. Avec son prénom et son nom (la date de naissance "
                    "n'est demandée qu'en cas d'homonymes)."),
    "parameters": {
        "type": "object",
        "properties": {
            "nom": {"type": "string", "description": "Nom de famille (avec le prénom si connu)"},
            "date_naissance": {"type": "string", "description": "SEULEMENT si le tool a signalé des homonymes : date de naissance (AAAA-MM-JJ)"},
        },
        "required": ["nom"],
    },
}, _handler)
