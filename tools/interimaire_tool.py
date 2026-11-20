"""
chercher_interimaire — fiche d'un intérimaire DÉJÀ INSCRIT (lecture seule).

Vérification d'identité par la DATE DE NAISSANCE : la recherche filtre d'abord
sur la date exacte, puis compare le nom de façon tolérante (rapidfuzz — les noms
sont souvent mal transcrits). Sans date de naissance correcte, rien n'est
renvoyé : donner un nom ne suffit pas à obtenir la fiche de quelqu'un.

Croise trois tables Supabase :
  - interim_contact_information : inscription (date, numéro de salarié) ;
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


def _handler(nom: str = "", date_naissance: str = "", **_):
    if _supabase is None:
        return "Information indisponible (base de données non connectée)."
    d = _parse_date(date_naissance)
    if not nom or len(_norm(nom)) < 2:
        return "Demande d'abord son nom de famille."
    if d is None:
        return "Demande sa date de naissance complète (jour, mois, année) pour vérifier son identité."
    iso = d.isoformat()
    try:
        inscrits = _supabase.table("interim_contact_information") \
            .select("id, nom, prenom, date_inscription, numero_salarie") \
            .eq("date_naissance", iso).limit(20).execute().data
        fiche = next((r for r in inscrits if _proche(nom, r.get("nom"), r.get("prenom"))), None)
        if not fiche:
            return ("Aucun intérimaire inscrit ne correspond à ce nom et cette date de naissance. "
                    "Ne donne aucun détail ; propose de prévenir Samy.")
        n, p = fiche.get("nom") or "", fiche.get("prenom") or ""
        DERNIER.clear(); DERNIER.update(id=fiche.get("id"), nom=n, prenom=p)
        out = [f"Inscrit : {p} {n}, depuis le {_fr(date.fromisoformat(fiche['date_inscription'])) if fiche.get('date_inscription') else 'date inconnue'}"
               + (f", numéro de salarié {fiche['numero_salarie']}" if fiche.get("numero_salarie") else "") + "."]

        forma = _supabase.table("formation") \
            .select("nom, prenom, typo, fpi, fphi, certif, carte_pro") \
            .ilike("nom", n).limit(10).execute().data
        f = next((r for r in forma if _proche(f"{p} {n}", r.get("nom"), r.get("prenom"))), None)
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
        b = next((r for r in badges if _proche(f"{p} {n}", r.get("nom"), r.get("prenom"))), None)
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
                    "formations, badge aéroport. Exige son nom ET sa date de naissance "
                    "(vérification d'identité)."),
    "parameters": {
        "type": "object",
        "properties": {
            "nom": {"type": "string", "description": "Nom de famille (avec le prénom si connu)"},
            "date_naissance": {"type": "string", "description": "Date de naissance dite par le visiteur, format AAAA-MM-JJ de préférence"},
        },
        "required": ["nom", "date_naissance"],
    },
}, _handler)
