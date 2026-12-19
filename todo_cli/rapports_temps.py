"""Rapports du suivi du temps (4.61.0) : feuille de temps, estimé ou passé, charge restante, burn-down.

Fonctions `construire_*` pures (testables) ; `rapport_*` lisent la base et écrivent dans le format demandé. Modèle : temps.py.
"""
from datetime import timedelta

from . import couleurs, etapes, etats, temps
from .config import PRIORITES, STATUT_A_FAIRE
from .dates import _parse_date
from .rapports import _en_json, _jour, _pied, _sortie, _titre
from .agenda import _libelle_jour, _ligne_tache
from .stockage import _lire_archive, _lire_taches

_BARRE = 24                      # largeur des barres en texte
_BLOCS = " ▁▂▃▄▅▆▇█"


def _barre(valeur, maximum):
    n = round(valeur * _BARRE / maximum) if maximum else 0
    return f"{couleurs.CLR_TODO}{'█' * n}{couleurs.CLR_RESET}{couleurs.CLR_DIM}{'░' * (_BARRE - n)}{couleurs.CLR_RESET}"


def _lundi(jour):
    return jour - timedelta(days=jour.weekday())


def _groupes(t, par):
    if par == "tag":
        return t['tags'] or ["(sans tag)"]
    if par == "prio":
        return [t['priorite']]
    return ["tout"]


# ---------------------------------------------------------------------------------------------- feuille de temps
def construire_feuille(taches, depuis, jusqu_a, par="day"):
    """Temps passé (journal `task log`) entre deux dates incluses, regroupé par jour, semaine (lundi), tag ou tâche."""
    groupes = {}
    for t in taches:
        for e in t.get('temps') or []:
            jour = _parse_date(e['date'])
            if jour is None or not (depuis <= jour <= jusqu_a):
                continue
            if par == "day":
                noms = [jour.isoformat()]
            elif par == "week":
                noms = [_lundi(jour).isoformat()]
            elif par == "tag":
                noms = t['tags'] or ["(sans tag)"]
            else:
                noms = [t['id']]
            for nom in noms:
                g = groupes.setdefault(nom, {"nom": nom, "minutes": 0, "taches": {}})
                g["minutes"] += e['minutes']
                d = g["taches"].setdefault(t['id'], {"id": t['id'], "titre": t['titre'], "minutes": 0})
                d["minutes"] += e['minutes']
    for g in groupes.values():
        g["taches"] = sorted(g["taches"].values(), key=lambda d: (-d["minutes"], d["titre"]))
        if par == "task":
            g["titre"] = g["taches"][0]["titre"]
    if par in ("day", "week"):
        ordre = sorted(groupes)
    else:
        ordre = sorted(groupes, key=lambda n: (-groupes[n]["minutes"], n))
    total = sum(e['minutes'] for t in taches for e in t.get('temps') or []
                if (j := _parse_date(e['date'])) is not None and depuis <= j <= jusqu_a)
    return {"depuis": depuis.isoformat(), "jusqu_a": jusqu_a.isoformat(), "par": par, "unite": "minutes",
            "total_minutes": total, "groupes": [groupes[n] for n in ordre]}


def rapport_feuille(depuis, jusqu_a, par="day", avec_archive=False, fmt="text", pager=True, aujourdhui=None):
    taches = _lire_taches() + (_lire_archive() if avec_archive else [])
    f = construire_feuille(taches, depuis, jusqu_a, par)
    if fmt == "json":
        _en_json(f)
        return
    libelles = {"day": "par jour", "week": "par semaine", "tag": "par tag", "task": "par tâche"}
    texte = [_titre(f"⏱️  TEMPS PASSÉ : {_libelle_jour(depuis, aujourdhui or jusqu_a)} → {_libelle_jour(jusqu_a, aujourdhui or jusqu_a)}"),
             f"  {couleurs.CLR_DIM}{libelles[par]}{couleurs.CLR_RESET}"]
    maximum = max((g["minutes"] for g in f["groupes"]), default=0)
    for g in f["groupes"]:
        nom = g.get("titre") or (f"semaine du {g['nom']}" if par == "week" else g["nom"])
        texte.append(f"\n  {couleurs.CLR_BOLD}{nom:<28.28}{couleurs.CLR_RESET} {_barre(g['minutes'], maximum)} {temps.lisible(g['minutes']):>7}")
        if par != "task":
            for d in g["taches"][:5]:
                texte.append(f"      {couleurs.CLR_DIM}{temps.lisible(d['minutes']):>6}  {d['titre']}{couleurs.CLR_RESET}")
            if len(g["taches"]) > 5:
                texte.append(f"      {couleurs.CLR_DIM}… et {len(g['taches']) - 5} autre(s){couleurs.CLR_RESET}")
    if not f["groupes"]:
        texte.append(f"\n  {couleurs.CLR_DIM}Aucun temps noté sur cette période (`todo task log ID 45m`).{couleurs.CLR_RESET}")
    texte += _pied(f"{temps.lisible(f['total_minutes'])} au total", "saisi par `task log`")
    rangees = [[g["nom"], str(g["minutes"]), g.get("titre") or ""] for g in f["groupes"]]
    _sortie(fmt, ("GROUPE", "MINUTES", "TITRE"), rangees, "Aucun temps noté sur cette période.", texte, pager)


# ---------------------------------------------------------------------------------------------- estimé ou passé
def construire_estimations(taches, depuis, jusqu_a, par=None):
    """Tâches terminées entre deux dates incluses qui ont une estimation et du temps passé : écart et rapport passé / estimé.

    Les terminées sans estimation ou sans temps noté sont comptées à part (`non_mesurees`)."""
    import statistics
    mesurees, non_mesurees = [], 0
    for t in taches:
        jour = _jour(t.get('date_terminee'))
        if t['etat'] != etats.TERMINEE or jour is None or not (depuis <= jour <= jusqu_a):
            continue
        passe = temps.passe(t)
        if not t.get('estimation') or not passe:
            non_mesurees += 1
            continue
        mesurees.append({**etapes.avec_progression(t), "estimation": t['estimation'], "passe_minutes": passe,
                         "ecart_minutes": passe - t['estimation'], "rapport": round(passe / t['estimation'], 2)})
    mesurees.sort(key=lambda m: (m['date_terminee'], m['id']))
    series = {}
    for m in mesurees:
        for nom in _groupes(m, par):
            series.setdefault(nom, []).append(m)
    if par == "prio":
        ordre = [p for p in reversed(PRIORITES) if p in series]
    else:
        ordre = sorted(series, key=lambda n: (-len(series[n]), n))
    groupes = []
    for nom in ordre:
        ms = series[nom]
        estime, passe = sum(m['estimation'] for m in ms), sum(m['passe_minutes'] for m in ms)
        groupes.append({"nom": nom, "nombre": len(ms), "estime_minutes": estime, "passe_minutes": passe,
                        "rapport": round(passe / estime, 2), "rapport_median": round(statistics.median(m['rapport'] for m in ms), 2),
                        "sous_estimees": sum(1 for m in ms if m['rapport'] > 1)})
    return {"depuis": depuis.isoformat(), "jusqu_a": jusqu_a.isoformat(), "par": par, "unite": "minutes",
            "mesurees": len(mesurees), "non_mesurees": non_mesurees, "groupes": groupes, "taches": mesurees}


def _libelle_rapport(r):
    if r > 1.05:
        return f"{couleurs.CLR_DEL}×{r:.2f} (sous-estimé){couleurs.CLR_RESET}"
    if r < 0.95:
        return f"{couleurs.CLR_DONE}×{r:.2f} (sur-estimé){couleurs.CLR_RESET}"
    return f"×{r:.2f} (juste)"


def rapport_estimations(depuis, jusqu_a, par=None, avec_archive=False, fmt="text", pager=True, aujourdhui=None):
    e = construire_estimations(_lire_taches() + (_lire_archive() if avec_archive else []), depuis, jusqu_a, par)
    if fmt == "json":
        _en_json(e)
        return
    texte = [_titre(f"🎯 ESTIMÉ OU PASSÉ : {_libelle_jour(depuis, aujourdhui or jusqu_a)} → {_libelle_jour(jusqu_a, aujourdhui or jusqu_a)}")]
    for g in e["groupes"]:
        entete = "" if g["nom"] == "tout" else f"{couleurs.CLR_BOLD}{g['nom']}{couleurs.CLR_RESET}  "
        texte.append(f"\n  {entete}{couleurs.CLR_DIM}({g['nombre']} tâche(s), {g['sous_estimees']} sous-estimée(s)){couleurs.CLR_RESET}\n"
                     f"    estimé {temps.lisible(g['estime_minutes'])} · passé {temps.lisible(g['passe_minutes'])} · "
                     f"{_libelle_rapport(g['rapport'])} · médiane ×{g['rapport_median']:.2f}")
    if e["taches"]:
        texte.append(f"\n  {couleurs.CLR_BOLD}Tâches{couleurs.CLR_RESET}")
        for m in e["taches"]:
            signe = "+" if m['ecart_minutes'] > 0 else "−" if m['ecart_minutes'] < 0 else "±"
            texte.append(_ligne_tache(m) + f" {couleurs.CLR_DIM}estimé {temps.lisible(m['estimation'])}, passé "
                         f"{temps.lisible(m['passe_minutes'])} ({signe}{temps.lisible(abs(m['ecart_minutes']))}){couleurs.CLR_RESET}")
    if not e["groupes"]:
        texte.append(f"\n  {couleurs.CLR_DIM}Aucune tâche terminée avec une estimation et du temps noté sur cette période.{couleurs.CLR_RESET}")
    morceaux = [f"{e['mesurees']} tâche(s) mesurée(s)"]
    if e["non_mesurees"]:
        morceaux.append(f"{e['non_mesurees']} terminée(s) sans estimation ou sans temps noté")
    texte += _pied(*morceaux, "rapport = passé / estimé")
    rangees = [[g["nom"], str(g["nombre"]), str(g["estime_minutes"]), str(g["passe_minutes"]), f"{g['rapport']:.2f}",
                f"{g['rapport_median']:.2f}"] for g in e["groupes"]]
    _sortie(fmt, ("GROUPE", "NOMBRE", "ESTIMÉ (MIN)", "PASSÉ (MIN)", "RAPPORT", "MÉDIANE"), rangees,
            "Aucune tâche terminée avec une estimation et du temps noté sur cette période.", texte, pager)


# ---------------------------------------------------------------------------------------------- charge restante
def construire_charge(taches, aujourdhui):
    """Reste à faire des tâches ouvertes, par semaine d'échéance (en retard, semaines, sans échéance), et dépassements."""
    ouvertes = [t for t in taches if t['statut'] == STATUT_A_FAIRE]
    semaines, en_retard, sans_echeance, sans_reste = {}, [], [], 0
    for t in ouvertes:
        if t.get('reste') is None:
            sans_reste += 1
            continue
        if not t['reste']:
            continue
        echeance = _parse_date(t['date_echeance'])
        if echeance is None:
            sans_echeance.append(t)
        elif echeance < aujourdhui:
            en_retard.append(t)
        else:
            semaines.setdefault(_lundi(echeance).isoformat(), []).append(t)

    def bloc(nom, ts):
        ts = sorted(ts, key=lambda t: (t['date_echeance'] or "9999-12-31", -t['reste'], t['id']))
        return {"nom": nom, "reste_minutes": sum(t['reste'] for t in ts), "taches": [etapes.avec_progression(t) for t in ts]}

    groupes = ([bloc("en_retard", en_retard)] if en_retard else []) + [bloc(s, semaines[s]) for s in sorted(semaines)]
    if sans_echeance:
        groupes.append(bloc("sans_echeance", sans_echeance))
    depassements = sorted((dict(etapes.avec_progression(t), depassement_minutes=temps.depassement(t)) for t in ouvertes if temps.depassement(t)),
                          key=lambda t: (-t['depassement_minutes'], t['id']))
    return {"date": aujourdhui.isoformat(), "unite": "minutes", "reste_minutes": sum(g["reste_minutes"] for g in groupes),
            "sans_reste": sans_reste, "groupes": groupes, "depassements": depassements}


def rapport_charge(fmt="text", pager=True, aujourdhui=None):
    from datetime import datetime
    aujourdhui = aujourdhui or datetime.now().date()
    c = construire_charge(_lire_taches(), aujourdhui)
    if fmt == "json":
        _en_json(c)
        return
    texte = [_titre("🧮 CHARGE RESTANTE (reste à faire des tâches ouvertes)")]
    maximum = max((g["reste_minutes"] for g in c["groupes"]), default=0)
    for g in c["groupes"]:
        if g["nom"] == "en_retard":
            nom = f"{couleurs.CLR_DEL}En retard{couleurs.CLR_RESET}"
        elif g["nom"] == "sans_echeance":
            nom = "Sans échéance"
        else:
            nom = f"Semaine du {_libelle_jour(_parse_date(g['nom']), aujourdhui)}"
        texte.append(f"\n  {couleurs.CLR_BOLD}{nom}{couleurs.CLR_RESET}  {_barre(g['reste_minutes'], maximum)} {temps.lisible(g['reste_minutes'])}")
        for t in g["taches"][:8]:
            texte.append(_ligne_tache(t) + f" {couleurs.CLR_DIM}[reste {temps.lisible(t['reste'])}]{couleurs.CLR_RESET}")
        if len(g["taches"]) > 8:
            texte.append(f"    {couleurs.CLR_DIM}… et {len(g['taches']) - 8} autre(s){couleurs.CLR_RESET}")
    if not c["groupes"]:
        texte.append(f"  {couleurs.CLR_DIM}Aucun reste à faire saisi (`todo task remaining ID 2h`).{couleurs.CLR_RESET}")
    if c["depassements"]:
        texte.append(_titre("⚠️  DÉPASSEMENTS (temps passé au-delà de l'estimation)"))
        for t in c["depassements"]:
            texte.append(_ligne_tache(t) + f" {couleurs.CLR_DEL}[+{temps.lisible(t['depassement_minutes'])} sur "
                         f"{temps.lisible(t['estimation'])}]{couleurs.CLR_RESET}")
    morceaux = [f"{temps.lisible(c['reste_minutes'])} restant(s)"]
    if c["sans_reste"]:
        morceaux.append(f"{c['sans_reste']} tâche(s) ouverte(s) sans reste saisi")
    texte += _pied(*morceaux)
    rangees = [[g["nom"], t['id'], str(t['reste']), t['date_echeance'] or "", t['titre']] for g in c["groupes"] for t in g["taches"]]
    rangees += [["depassement", t['id'], str(t['depassement_minutes']), t['date_echeance'] or "", t['titre']] for t in c["depassements"]]
    _sortie(fmt, ("GROUPE", "ID", "MINUTES", "ÉCHÉANCE", "TITRE"), rangees, "Aucun reste à faire saisi.", texte, pager)


# ---------------------------------------------------------------------------------------------- burn-down
def construire_burndown(taches, depuis, jusqu_a, tags=None, par="day"):
    """Reste à faire total à la fin de chaque jour (ou de chaque semaine, le dimanche) entre deux dates incluses.

    Une tâche compte dès sa première saisie du reste (`task remaining`), pour 0 une fois fermée. `tags` : toutes ces étiquettes.
    """
    retenues = [t for t in taches if t.get('reste_historique') and (not tags or all(x in t['tags'] for x in tags))]
    jours = []
    jour = depuis
    while jour <= jusqu_a:
        if par == "day" or jour.weekday() == 6 or jour == jusqu_a:
            jours.append(jour)
        jour += timedelta(days=1)
    points = []
    for j in jours:
        valeurs = [v for t in retenues if (v := temps.reste_au(t, j)) is not None]
        points.append({"date": j.isoformat(), "reste_minutes": sum(valeurs), "taches": len(valeurs)})
    debut = points[0]["reste_minutes"] if points else 0
    fin = points[-1]["reste_minutes"] if points else 0
    return {"depuis": depuis.isoformat(), "jusqu_a": jusqu_a.isoformat(), "par": par, "tags": list(tags or []),
            "unite": "minutes", "taches": len(retenues), "debut_minutes": debut, "fin_minutes": fin, "points": points}


def rapport_burndown(depuis, jusqu_a, tags=None, par="day", fmt="text", pager=True, aujourdhui=None):
    b = construire_burndown(_lire_taches() + _lire_archive(), depuis, jusqu_a, tags, par)
    if fmt == "json":
        _en_json(b)
        return
    filtre = f" #{'+#'.join(tags)}" if tags else ""
    texte = [_titre(f"📉 BURN-DOWN{filtre} : {_libelle_jour(depuis, aujourdhui or jusqu_a)} → {_libelle_jour(jusqu_a, aujourdhui or jusqu_a)}")]
    maximum = max((p["reste_minutes"] for p in b["points"]), default=0)
    if maximum:
        courbe = "".join(_BLOCS[round(p["reste_minutes"] * 8 / maximum)] for p in b["points"])
        texte.append(f"  {couleurs.CLR_TODO}{courbe}{couleurs.CLR_RESET}  {couleurs.CLR_DIM}(max {temps.lisible(maximum)}){couleurs.CLR_RESET}\n")
        premiers_vides = next((i for i, p in enumerate(b["points"]) if p["taches"]), len(b["points"]))
        for p in b["points"][premiers_vides:]:        # en texte, les jours d'avant la première saisie sont omis
            texte.append(f"  {p['date']}  {_barre(p['reste_minutes'], maximum)} {temps.lisible(p['reste_minutes']):>7} "
                         f"{couleurs.CLR_DIM}({p['taches']} tâche(s)){couleurs.CLR_RESET}")
    else:
        texte.append(f"  {couleurs.CLR_DIM}Aucun reste à faire saisi sur cette période (`todo task remaining ID 2h`).{couleurs.CLR_RESET}")
    ecart = b["debut_minutes"] - b["fin_minutes"]
    texte += _pied(f"{b['taches']} tâche(s) suivie(s)", f"début {temps.lisible(b['debut_minutes'])}", f"fin {temps.lisible(b['fin_minutes'])}",
                   f"{'brûlé' if ecart >= 0 else 'ajouté'} {temps.lisible(abs(ecart))}")
    rangees = [[p["date"], str(p["reste_minutes"]), str(p["taches"])] for p in b["points"]]
    _sortie(fmt, ("DATE", "RESTE (MIN)", "TÂCHES"), rangees, "Aucun reste à faire saisi sur cette période.", texte, pager)
