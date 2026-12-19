"""État fin d'une tâche (4.60.0) : à faire, en cours, suspendue, terminée, annulée.

Deux champs stockés :

- `statut` (inchangé) : `A FAIRE` (tâche ouverte) ou `TERMINE` (tâche fermée). C'est le contrat avec les versions
  antérieures, les scripts, l'export, la synchronisation et les connecteurs.
- `etat` (nouveau) : le détail. `todo`, `doing`, `paused` vont avec `A FAIRE` ; `done`, `cancelled` avec `TERMINE`.

Une machine pas encore à jour voit une tâche en cours ou suspendue comme « à faire » et une annulée comme
« terminée » (fermée) : la dégradation reste juste. Quand elle change le statut sans connaître `etat`, `normaliser`
remet les deux d'accord (le statut fait foi).

`transitions` garde chaque changement d'état daté ({instant, de, vers}) : il sert au délai hors suspension.
"""
from datetime import datetime

from .config import STATUT_A_FAIRE, STATUT_TERMINE
from .dates import duree_minutes, lire_instant

A_FAIRE, EN_COURS, SUSPENDUE, TERMINEE, ANNULEE = "todo", "doing", "paused", "done", "cancelled"
ETATS = (A_FAIRE, EN_COURS, SUSPENDUE, TERMINEE, ANNULEE)
OUVERTS = (A_FAIRE, EN_COURS, SUSPENDUE)
FERMES = (TERMINEE, ANNULEE)
LIMITE_TRANSITIONS = 200          # les plus anciennes sont oubliées au-delà (le délai d'une tâche aussi agitée reste approché)

LIBELLES = {A_FAIRE: "À faire", EN_COURS: "En cours", SUSPENDUE: "Suspendue", TERMINEE: "Terminée", ANNULEE: "Annulée"}
MARQUES = {A_FAIRE: " ", EN_COURS: "▶", SUSPENDUE: "⏸", TERMINEE: "✓", ANNULEE: "✗"}


def _maintenant():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def deduire(t):
    """L'état d'une tâche d'après `statut`, `etat` stocké et `demarree` (sans rien modifier)."""
    stocke = t.get('etat')
    if t.get('statut') == STATUT_TERMINE:
        return stocke if stocke in FERMES else TERMINEE
    demarree = bool(t.get('demarree'))
    if stocke in (EN_COURS, SUSPENDUE):
        return stocke if demarree else A_FAIRE          # démarrage effacé (`unstart`, `undone` d'une version ancienne)
    return EN_COURS if demarree else A_FAIRE            # `start` d'une version ancienne, ou tâche d'avant 4.60.0


def normaliser_transitions(brutes):
    propres = []
    for b in brutes if isinstance(brutes, list) else []:
        if not isinstance(b, dict) or not lire_instant(b.get('instant')):
            continue
        de, vers = b.get('de'), b.get('vers')
        if vers not in ETATS or (de is not None and de not in ETATS):
            continue
        propres.append({"instant": b['instant'][:16], "de": de, "vers": vers})
    return propres[-LIMITE_TRANSITIONS:]


def normaliser(t):
    """Complète `etat` et `transitions` d'une tâche lue (en place)."""
    t['etat'] = deduire(t)
    t["transitions"] = normaliser_transitions(t.get('transitions'))
    return t


def statut_de(etat):
    return STATUT_TERMINE if etat in FERMES else STATUT_A_FAIRE


def changer(t, vers, instant=None):
    """Passe la tâche à l'état `vers` (statut accordé) et note la transition ; ne fait rien si l'état est déjà celui-là."""
    de = t.get('etat') or deduire(t)
    if de == vers:
        return
    t['etat'] = vers
    t['statut'] = statut_de(vers)
    t.setdefault('transitions', []).append({"instant": instant or _maintenant(), "de": de, "vers": vers})
    del t['transitions'][:-LIMITE_TRANSITIONS]


def periodes_suspendues(t, fin=None):
    """Minutes passées à l'état suspendu entre le démarrage et `fin` (datetime ; défaut : fermeture, ou maintenant)."""
    debut = lire_instant(t.get('demarree'))
    if debut is None:
        return 0
    if fin is None:
        fin = lire_instant(t.get('date_terminee')) if t.get('statut') == STATUT_TERMINE else None
        fin = fin or datetime.now()
    total, depuis = 0, None
    for tr in t.get('transitions') or []:
        instant = lire_instant(tr['instant'])
        if instant is None:
            continue
        if tr['vers'] == SUSPENDUE and depuis is None:
            depuis = instant
        elif tr['vers'] != SUSPENDUE and depuis is not None:
            total += _recouvrement(depuis, instant, debut, fin)
            depuis = None
    if depuis is not None:
        total += _recouvrement(depuis, fin, debut, fin)
    return total


def _recouvrement(a, b, debut, fin):
    a, b = max(a, debut), min(b, fin)
    return duree_minutes(a, b) if b > a else 0


def delai(t, fin=None):
    """(délai hors suspension, temps suspendu) en minutes, du démarrage à `fin` (défaut : fermeture, ou maintenant).

    None si la tâche n'a jamais été démarrée. Les tâches d'avant 4.60.0 n'ont pas de transitions : délai brut.
    """
    debut = lire_instant(t.get('demarree'))
    if debut is None:
        return None
    if fin is None:
        fin = lire_instant(t.get('date_terminee')) if t.get('statut') == STATUT_TERMINE else None
        fin = fin or datetime.now()
    suspendu = periodes_suspendues(t, fin)
    return max(0, duree_minutes(debut, fin) - suspendu), suspendu


def depuis_quand(t, etat):
    """Instant (texte) de la dernière entrée dans `etat`, ou None."""
    for tr in reversed(t.get('transitions') or []):
        if tr['vers'] == etat:
            return tr['instant']
    return None


def parser_liste(texte):
    """'doing,paused' -> ('doing', 'paused') ; ValueError si une valeur est inconnue."""
    valeurs = tuple(dict.fromkeys(v.strip().lower() for v in (texte or "").split(",") if v.strip()))
    inconnues = [v for v in valeurs if v not in ETATS]
    if inconnues or not valeurs:
        raise ValueError(", ".join(inconnues) or "vide")
    return valeurs
