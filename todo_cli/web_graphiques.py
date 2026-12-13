"""Graphiques de la page Statistiques (4.42.0) : SVG produit côté serveur, sans bibliothèque ni JavaScript.

Deux séries sur les N dernières semaines (lundi → dimanche, la semaine en cours comprise), calculées à partir des tâches de
la liste et de l'archive telles que le CLI les donne (`list --format json`, `archive list --format json`) :

- `terminees_par_semaine` : nombre de tâches terminées pendant chaque semaine (`date_terminee`) ;
- `retard_par_semaine` : nombre de tâches en retard à la fin de chaque semaine (aujourd'hui pour la semaine en cours) : avec
  une échéance passée à cette date, créées avant elle et pas encore terminées. Les tâches supprimées depuis ne comptent plus.

Le dessin suit les règles de la page : couleurs par classes CSS (pas d'attribut style, interdit par la CSP), noms
accessibles (role="img", <title>), infobulle native par point, et un tableau des valeurs à côté (gabarit stats.html).
"""
import datetime
import html

from . import web_dates

SEMAINES = 12


def _jour(valeur):
    try:
        return datetime.date.fromisoformat(str(valeur)[:10])
    except (TypeError, ValueError):
        return None


def lundis(aujourdhui, n=SEMAINES):
    """Les lundis des n dernières semaines, la plus ancienne d'abord ; la dernière est la semaine en cours."""
    lundi = aujourdhui - datetime.timedelta(days=aujourdhui.weekday())
    return [lundi - datetime.timedelta(weeks=n - 1 - i) for i in range(n)]


def terminees_par_semaine(taches, semaines):
    """Nombre de tâches terminées pendant chaque semaine (lundi inclus, lundi suivant exclu)."""
    comptes = [0] * len(semaines)
    for t in taches:
        fin = _jour(t.get("date_terminee"))
        if fin is None:
            continue
        for i, lundi in enumerate(semaines):
            if lundi <= fin < lundi + datetime.timedelta(days=7):
                comptes[i] += 1
                break
    return comptes


def retard_par_semaine(taches, semaines, aujourdhui):
    """Nombre de tâches en retard à la fin de chaque semaine (dimanche, ou aujourd'hui pour la semaine en cours)."""
    resultat = []
    for lundi in semaines:
        jour = min(lundi + datetime.timedelta(days=6), aujourdhui)
        n = 0
        for t in taches:
            echeance, creation, fin = _jour(t.get("date_echeance")), _jour(t.get("date_creation")), _jour(t.get("date_terminee"))
            if echeance is None or echeance >= jour or (creation and creation > jour):
                continue
            if fin is None or fin > jour:
                n += 1
        resultat.append(n)
    return resultat


def series(taches, aujourdhui, n=SEMAINES):
    """Tout ce que la page affiche : semaines (lundi, libellé court, libellé long), les deux séries et leurs résumés."""
    semaines = lundis(aujourdhui, n)
    terminees = terminees_par_semaine(taches, semaines)
    retard = retard_par_semaine(taches, semaines, aujourdhui)
    libelles = [web_dates.courte(l.isoformat(), aujourdhui.isoformat()) for l in semaines]
    passees = terminees[:-1]
    return {
        "semaines": [{"lundi": l.isoformat(), "court": c, "long": f"semaine du {web_dates.courte(l.isoformat(), aujourdhui.isoformat())}"}
                     for l, c in zip(semaines, libelles)],
        "terminees": terminees,
        "retard": retard,
        "moyenne_terminees": round(sum(passees) / len(passees), 1) if passees else 0,
        "retard_debut": retard[0],
    }


# ---------------------------------------------------------------------- dessin
LARGEUR, HAUTEUR = 560, 210
MARGE_G, MARGE_D, MARGE_H, MARGE_B = 34, 16, 22, 30


def _graduations(maximum):
    """0 et deux ou trois valeurs rondes jusqu'à au moins `maximum` (au moins 1, pour qu'une série nulle ait un axe)."""
    maximum = max(1, maximum)
    for pas in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if maximum / pas <= 4:
            haut = -(-maximum // pas) * pas
            return list(range(0, haut + 1, pas))
    pas = 10 ** len(str(maximum))
    return [0, pas]


def _nombre(n):
    return f"{n:,}".replace(",", " ") if isinstance(n, int) else str(n).replace(".", ",")


def _cadre(titre_id, desc_id, titre, description, valeurs, semaines):
    """Début du SVG, échelle verticale et graduations ; retourne (morceaux, y_de, x_de, largeur de bande)."""
    graduations = _graduations(max(valeurs) if valeurs else 0)
    haut = graduations[-1]
    zone_h = HAUTEUR - MARGE_H - MARGE_B
    zone_l = LARGEUR - MARGE_G - MARGE_D
    bande = zone_l / len(semaines)

    def y_de(v):
        return MARGE_H + zone_h - (v / haut) * zone_h

    def x_de(i):
        return MARGE_G + bande * i + bande / 2

    e = html.escape
    morceaux = [f'<svg class="graphique" viewBox="0 0 {LARGEUR} {HAUTEUR}" role="img" aria-labelledby="{titre_id} {desc_id}"'
                f' preserveAspectRatio="xMidYMid meet">',
                f'<title id="{titre_id}">{e(titre)}</title><desc id="{desc_id}">{e(description)}</desc>']
    for g in graduations:
        y = round(y_de(g), 1)
        morceaux.append(f'<line class="g-grille" x1="{MARGE_G}" x2="{LARGEUR - MARGE_D}" y1="{y}" y2="{y}"/>'
                        f'<text class="g-axe" x="{MARGE_G - 8}" y="{y + 4}" text-anchor="end">{_nombre(g)}</text>')
    for i, s in enumerate(semaines):
        if (len(semaines) - 1 - i) % 2 == 0:                               # une semaine sur deux, en partant de la dernière
            morceaux.append(f'<text class="g-axe" x="{round(x_de(i), 1)}" y="{HAUTEUR - 8}" text-anchor="middle">{e(s["court"])}</text>')
    return morceaux, y_de, x_de, bande


def svg_terminees(donnees):
    """Colonnes : tâches terminées par semaine ; la semaine en cours en plus clair (partielle), sa valeur écrite."""
    valeurs, semaines = donnees["terminees"], donnees["semaines"]
    titre = "Tâches terminées par semaine"
    description = (f"{_nombre(valeurs[-1])} cette semaine (en cours), {_nombre(donnees['moyenne_terminees'])} par semaine en moyenne "
                   f"sur les {len(valeurs) - 1} semaines précédentes.")
    morceaux, y_de, x_de, bande = _cadre("g-term-titre", "g-term-desc", titre, description, valeurs, semaines)
    base = y_de(0)
    largeur = min(24, bande * 0.62)
    for i, (v, s) in enumerate(zip(valeurs, semaines)):
        x = x_de(i) - largeur / 2
        en_cours = i == len(valeurs) - 1
        info = f"{s['long']}{' (en cours)' if en_cours else ''} : {v} tâche{'s' if v > 1 else ''} terminée{'s' if v > 1 else ''}"
        morceaux.append(f'<g class="g-point"><title>{html.escape(info)}</title>'
                        f'<rect class="g-cible" x="{round(x_de(i) - bande / 2, 1)}" y="{MARGE_H}" width="{round(bande, 1)}" height="{round(base - MARGE_H, 1)}"/>')
        if v:
            haut = round(y_de(v), 1)
            h = round(base - haut, 1)
            r = min(4, h)
            # data-end arrondi (4 px), base carrée
            morceaux.append(f'<path class="g-colonne{" g-en-cours" if en_cours else ""}" d="M{round(x, 1)} {round(base, 1)}V{round(haut + r, 1)}'
                            f'q0 -{r} {r} -{r}h{round(largeur - 2 * r, 1)}q{r} 0 {r} {r}V{round(base, 1)}z"/>')
        morceaux.append("</g>")
    moyenne = donnees["moyenne_terminees"]
    if moyenne:
        # repère : moyenne des semaines complètes, pointillé, nommé à son début (au-dessus des colonnes, sous les textes)
        y = round(y_de(moyenne), 1)
        morceaux.append(f'<line class="g-repere" x1="{MARGE_G}" x2="{LARGEUR - MARGE_D}" y1="{y}" y2="{y}"/>'
                        f'<text class="g-repere-texte" x="{MARGE_G + 4}" y="{round(y - 5, 1)}">moyenne {_nombre(moyenne)}</text>')
    v = valeurs[-1]
    y_texte = y_de(v)
    if moyenne and abs(y_de(v) - y_de(moyenne)) < 14:          # valeur proche de la moyenne : au-dessus des deux
        y_texte = min(y_de(v), y_de(moyenne))
    morceaux.append(f'<text class="g-valeur" x="{round(x_de(len(valeurs) - 1), 1)}" y="{round(y_texte - 6, 1)}" text-anchor="middle">{_nombre(v)}</text>')
    morceaux.append(f'<line class="g-base" x1="{MARGE_G}" x2="{LARGEUR - MARGE_D}" y1="{round(base, 1)}" y2="{round(base, 1)}"/></svg>')
    return "".join(morceaux)


def svg_retard(donnees):
    """Ligne : tâches en retard en fin de semaine, voile léger dessous, dernière valeur écrite au bout."""
    valeurs, semaines = donnees["retard"], donnees["semaines"]
    titre = "Tâches en retard en fin de semaine"
    description = (f"{_nombre(valeurs[-1])} en retard aujourd'hui, contre {_nombre(donnees['retard_debut'])} "
                   f"il y a {len(valeurs) - 1} semaines.")
    morceaux, y_de, x_de, bande = _cadre("g-ret-titre", "g-ret-desc", titre, description, valeurs, semaines)
    points = [(round(x_de(i), 1), round(y_de(v), 1)) for i, v in enumerate(valeurs)]
    base = round(y_de(0), 1)
    trace = " ".join(f"{'M' if i == 0 else 'L'}{x} {y}" for i, (x, y) in enumerate(points))
    morceaux.append(f'<path class="g-voile" d="{trace} L{points[-1][0]} {base} L{points[0][0]} {base}z"/>')
    morceaux.append(f'<path class="g-ligne" d="{trace}"/>')
    for (x, y), v, s in zip(points, valeurs, semaines):
        fin = s is semaines[-1]
        info = f"{'aujourd’hui' if fin else 'fin de la ' + s['long']} : {v} tâche{'s' if v > 1 else ''} en retard"
        morceaux.append(f'<g class="g-point"><title>{html.escape(info)}</title>'
                        f'<rect class="g-cible" x="{round(x - bande / 2, 1)}" y="{MARGE_H}" width="{round(bande, 1)}" height="{round(base - MARGE_H, 1)}"/>'
                        f'<circle class="g-marque{" g-fin" if fin else ""}" cx="{x}" cy="{y}" r="{4 if fin else 3}"/></g>')
    x, y = points[-1]
    morceaux.append(f'<text class="g-valeur" x="{x}" y="{round(y - 10, 1)}" text-anchor="middle">{_nombre(valeurs[-1])}</text>')
    morceaux.append(f'<line class="g-base" x1="{MARGE_G}" x2="{LARGEUR - MARGE_D}" y1="{base}" y2="{base}"/></svg>')
    return "".join(morceaux)
