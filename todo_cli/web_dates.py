"""Dates lisibles pour l'interface web : « hier », « demain », « jeudi », « 24 déc. », « en retard de 3 j ».

La date exacte reste dans l'attribut `datetime` de la balise <time> et en infobulle (« lundi 14 décembre 2026 ») ; ces
fonctions ne servent qu'à l'affichage. Elles acceptent une date `AAAA-MM-JJ` ou un moment `AAAA-MM-JJ HH:MM[:SS]` et
rendent la chaîne d'origine telle quelle si elle ne se lit pas comme une date (jamais d'erreur dans une page).
Aucune dépendance aux paramètres régionaux du système : les noms sont en français, écrits ici.
"""
import datetime

JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
        "décembre")
MOIS_COURTS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")
SEUIL_RETARD = 60                 # jours : au-delà, « en retard depuis le 12 oct. » plutôt qu'un nombre de jours


def _date(valeur):
    """La date contenue au début de `valeur` (chaîne ISO ou date), ou None."""
    if isinstance(valeur, datetime.date):
        return valeur
    try:
        return datetime.date.fromisoformat(str(valeur)[:10])
    except (TypeError, ValueError):
        return None


def _jour(aujourdhui):
    return _date(aujourdhui) or datetime.date.today()


def _numero(d):
    return "1er" if d.day == 1 else str(d.day)


def courte(valeur, aujourdhui=None):
    """« 24 déc. », avec l'année si ce n'est pas celle d'aujourd'hui : « 3 janv. 2027 »."""
    d = _date(valeur)
    if d is None:
        return valeur or ""
    texte = f"{_numero(d)} {MOIS_COURTS[d.month - 1]}"
    return texte if d.year == _jour(aujourdhui).year else f"{texte} {d.year}"


def longue(valeur):
    """« lundi 14 décembre 2026 » (infobulles) ; avec l'heure si `valeur` en porte une : « … à 21:12 »."""
    d = _date(valeur)
    if d is None:
        return valeur or ""
    texte = f"{JOURS[d.weekday()]} {_numero(d)} {MOIS[d.month - 1]} {d.year}"
    heure = _heure(valeur)
    return f"{texte} à {heure}" if heure else texte


def relative(valeur, aujourdhui=None):
    """« aujourd'hui », « demain », « hier », le nom du jour dans la semaine qui vient (« jeudi ») ou celle qui
    s'achève (« jeudi dernier »), sinon la date courte."""
    d = _date(valeur)
    if d is None:
        return valeur or ""
    ecart = (d - _jour(aujourdhui)).days
    if ecart == 0:
        return "aujourd'hui"
    if ecart == 1:
        return "demain"
    if ecart == -1:
        return "hier"
    if 2 <= ecart <= 6:
        return JOURS[d.weekday()]
    if -6 <= ecart <= -2:
        return f"{JOURS[d.weekday()]} dernier"
    return courte(d, aujourdhui)


def retard(valeur, aujourdhui=None):
    """Complément de « en retard » : « depuis hier », « de 3 j », « depuis le 12 oct. » (au-delà de 60 jours)."""
    d = _date(valeur)
    if d is None:
        return ""
    jours = (_jour(aujourdhui) - d).days
    if jours <= 1:
        return "depuis hier"
    if jours < SEUIL_RETARD:
        return f"de {jours} j"
    return f"depuis le {courte(d, aujourdhui)}"


def _heure(valeur):
    texte = str(valeur or "")
    if len(texte) >= 16 and texte[10] in " T" and texte[13] == ":":
        return texte[11:16]
    return ""


def moment(valeur, aujourdhui=None):
    """Date et heure : « aujourd'hui à 21:12 », « hier à 08:30 », « 12 déc. à 21:12 » ; la date seule sans heure."""
    d = _date(valeur)
    if d is None:
        return valeur or ""
    heure = _heure(valeur)
    jour = relative(d, aujourdhui)
    return f"{jour} à {heure}" if heure else jour


def enregistrer(app):
    """Filtres Jinja : `date_relative`, `date_courte`, `date_longue`, `date_retard`, `moment` (aujourd'hui = date du jour
    du serveur, comme `aujourdhui` dans les gabarits)."""
    app.add_template_filter(lambda v: relative(v), "date_relative")
    app.add_template_filter(lambda v: courte(v), "date_courte")
    app.add_template_filter(longue, "date_longue")
    app.add_template_filter(lambda v: retard(v), "date_retard")
    app.add_template_filter(lambda v: moment(v), "moment")
