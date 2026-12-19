"""Suivi du temps de travail (4.61.0) : estimation, reste à faire (avec son historique), temps passé saisi à la main.

Champs d'une tâche (absents des tâches d'avant 4.61.0, complétés à la lecture) :

- `estimation` : minutes (entier > 0) ou None. Fixée à la création (`add --estimate`) ou plus tard (`task edit --estimate`).
- `reste` : minutes (entier ≥ 0) ou None tant qu'il n'a jamais été saisi (`task remaining`) : il n'est **pas** calculé.
- `reste_historique` : chaque valeur saisie du reste, datée ({instant, minutes}) ; sert au burn-down.
- `temps` : le journal du temps passé ({date, minutes, note?, cree}), saisi par `task log`. Sans lien avec start / pause /
  done, qui donnent le délai (voir etats.py). Temps passé = somme des entrées.

Durées en minutes et en heures seulement (`45m`, `2h`, `1h30`), stockées en minutes.
"""
import re
from datetime import datetime

from .dates import _parse_date, lire_instant

LIMITE_ENTREES = 500                  # entrées du journal et valeurs du reste gardées par tâche (les plus anciennes partent)
MAXIMUM_MINUTES = 1000 * 60           # 1000 h : au-delà, sans doute une faute de frappe
_DUREE = re.compile(r"^(?:(?P<h>\d+)\s*h\s*(?P<hm>\d+)?\s*(?:m|min)?|(?P<m>\d+)\s*(?:m|min))$")
MSG_FORMAT_DUREE = "45m, 2h, 1h30 (minutes et heures)"


def parser_duree(texte, zero=False):
    """'1h30' -> 90 ; ValueError si le texte n'est pas une durée (ou vaut 0 sans `zero`)."""
    m = _DUREE.match((texte or "").strip().lower())
    if not m:
        raise ValueError(f"durée non reconnue : {texte!r} ({MSG_FORMAT_DUREE})")
    if m.group("m") is not None:
        minutes = int(m.group("m"))
    else:
        minutes = int(m.group("h")) * 60 + int(m.group("hm") or 0)
        if m.group("hm") is not None and int(m.group("hm")) >= 60:
            raise ValueError(f"durée non reconnue : {texte!r} (minutes de 0 à 59 après les heures)")
    if minutes > MAXIMUM_MINUTES:
        raise ValueError(f"durée trop longue : {texte!r} (1000 h au plus)")
    if minutes == 0 and not zero:
        raise ValueError(f"durée nulle : {texte!r}")
    return minutes


def lisible(minutes):
    """90 -> '1h30', 120 -> '2h', 45 -> '45m', 0 -> '0m', None -> ''."""
    if minutes is None:
        return ""
    h, m = divmod(int(minutes), 60)
    if not h:
        return f"{m}m"
    return f"{h}h{m:02d}" if m else f"{h}h"


def _entier(v, minimum):
    return v if isinstance(v, int) and not isinstance(v, bool) and minimum <= v <= MAXIMUM_MINUTES else None


def normaliser(t):
    """Complète et nettoie les champs du temps d'une tâche lue (en place)."""
    t['estimation'] = _entier(t.get('estimation'), 1)
    t['reste'] = _entier(t.get('reste'), 0)
    historique = []
    for h in t.get('reste_historique') if isinstance(t.get('reste_historique'), list) else []:
        if isinstance(h, dict) and lire_instant(h.get('instant')) and _entier(h.get('minutes'), 0) is not None:
            historique.append({"instant": h['instant'][:16], "minutes": h['minutes']})
    historique.sort(key=lambda h: h['instant'])
    t['reste_historique'] = historique[-LIMITE_ENTREES:]
    journal = []
    for e in t.get('temps') if isinstance(t.get('temps'), list) else []:
        if not isinstance(e, dict) or not _parse_date(e.get('date')) or _entier(e.get('minutes'), 1) is None:
            continue
        entree = {"date": e['date'][:10], "minutes": e['minutes'], "cree": str(e.get('cree') or e['date'][:10])}
        if isinstance(e.get('note'), str) and e['note'].strip():
            entree["note"] = e['note'].strip()
        journal.append(entree)
    journal.sort(key=lambda e: (e['date'], e['cree']))
    t['temps'] = journal[-LIMITE_ENTREES:]
    return t


def passe(t, depuis=None, jusqu_a=None):
    """Temps passé (minutes), sur toute la vie de la tâche ou entre deux dates incluses."""
    total = 0
    for e in t.get('temps') or []:
        jour = _parse_date(e['date'])
        if (depuis is None or jour >= depuis) and (jusqu_a is None or jour <= jusqu_a):
            total += e['minutes']
    return total


def noter_reste(t, minutes, instant=None):
    """Saisit le reste à faire (et l'ajoute à l'historique)."""
    t['reste'] = minutes
    t.setdefault('reste_historique', []).append({"instant": instant or datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                 "minutes": minutes})
    t['reste_historique'].sort(key=lambda h: h['instant'])
    del t['reste_historique'][:-LIMITE_ENTREES]


def ajouter_temps(t, minutes, jour, note=None):
    entree = {"date": jour, "minutes": minutes, "cree": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    if note:
        entree["note"] = note
    t.setdefault('temps', []).append(entree)
    t['temps'].sort(key=lambda e: (e['date'], e['cree']))
    del t['temps'][:-LIMITE_ENTREES]
    return entree


def reste_au(t, jour):
    """Reste à faire (minutes) à la fin de `jour` pour le burn-down : la dernière valeur saisie ce jour-là ou avant ;
    0 si la tâche était fermée ; None si aucune valeur n'avait encore été saisie (la tâche ne compte pas)."""
    if t.get('statut') == "TERMINE":
        fin = _parse_date((t.get('date_terminee') or "")[:10])
        if fin is not None and fin <= jour:
            return 0
    cle = jour.isoformat() + " 23:59"
    valeur = None
    for h in t.get('reste_historique') or []:
        if h['instant'] <= cle:
            valeur = h['minutes']
        else:
            break
    return valeur


def depassement(t):
    """Minutes de temps passé au-delà de l'estimation (> 0), ou 0."""
    if not t.get('estimation'):
        return 0
    return max(0, passe(t) - t['estimation'])


def cle_entree(e):
    return (e.get("date", ""), e.get("minutes"), e.get("note", ""), e.get("cree", ""))


def fusionner(gagnante, autre):
    """Union du journal du temps et de l'historique du reste de deux versions d'une tâche (synchronisation) :
    `(champs à écrire, nombre d'entrées ajoutées)`. Le reste courant devient la dernière valeur de l'historique fusionné."""
    vues = {cle_entree(e) for e in gagnante.get('temps') or []}
    temps_en_plus = [e for e in autre.get('temps') or [] if cle_entree(e) not in vues]
    vus = {(h['instant'], h['minutes']) for h in gagnante.get('reste_historique') or []}
    reste_en_plus = [h for h in autre.get('reste_historique') or [] if (h['instant'], h['minutes']) not in vus]
    champs = {}
    if temps_en_plus:
        champs['temps'] = sorted([*(gagnante.get('temps') or []), *temps_en_plus], key=lambda e: (e['date'], e.get('cree', "")))
    if reste_en_plus:
        historique = sorted([*(gagnante.get('reste_historique') or []), *reste_en_plus], key=lambda h: h['instant'])
        champs['reste_historique'] = historique
        champs['reste'] = historique[-1]['minutes']
    return champs, len(temps_en_plus) + len(reste_en_plus)
