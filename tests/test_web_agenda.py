"""Agenda en un seul tableau (4.41.0) : colonnes alignées d'un jour à l'autre, un groupe (<tbody>) par jour, « En retard » en tête,
pas de colonne Échéance (le retard est écrit à côté du titre), un « tout cocher » par groupe."""
import html
import re

from outils import jour
from test_web import une, web  # noqa: F401  (fixture et utilitaires partagés)


def groupes(page):
    """[(classe du tbody, texte de l'en-tête du groupe, [titres])] dans l'ordre de la page."""
    resultat = []
    for classe, corps in re.findall(r'<tbody(?: class="([^"]*)")?>(.*?)</tbody>', page, re.S):
        entete = re.search(r'<th colspan="4" scope="rowgroup">(.*?)</th>', corps, re.S)
        texte = " ".join(re.sub(r"<[^>]+>", " ", entete.group(1)).split()) if entete else ""
        titres = [html.unescape(t) for t in re.findall(r'class="text-decoration-none[^"]*">([^<]+)</a>', corps)]
        resultat.append((classe, html.unescape(texte), titres))
    return resultat


def test_un_seul_tableau_groupe_par_jour(web):
    une(web, "Vieille", due=jour(-3))
    une(web, "Aujourd'hui", due=jour(0))
    une(web, "Demain A", due=jour(1))
    une(web, "Demain B", due=jour(1), prio="high")
    une(web, "Dans 4 jours", due=jour(4))
    une(web, "Sans date")
    page = web.get("/agenda").text
    assert page.count("<table") == 1 and page.count('<th colspan="4" scope="rowgroup">') == 4
    g = groupes(page)
    assert [x[0] for x in g] == ["groupe-retard", "groupe-aujourdhui", "", ""]
    assert g[0][1].startswith("En retard 1 tâche") and g[0][2] == ["Vieille"]
    assert "aujourd'hui" in g[1][1] and g[1][2] == ["Aujourd'hui"]
    assert "demain" in g[2][1] and "2 tâches" in g[2][1] and sorted(g[2][2]) == ["Demain A", "Demain B"]
    assert g[3][2] == ["Dans 4 jours"] and "Sans date" not in page.split("</table>")[0]
    assert re.search(r'<th colspan="4" scope="rowgroup">\s*<input[^>]*data-lot-tout[^>]*aria-label="Tout cocher : en retard"', page)


def test_pas_de_colonne_echeance_retard_dans_le_titre(web):
    une(web, "Vieille", due=jour(-3))
    page = web.get("/agenda").text
    entete = re.search(r"<thead>(.*?)</thead>", page, re.S).group(1)
    assert "Échéance" not in entete and entete.count("<th") == 4
    ligne = re.search(r"<tr>\s*<td>(?:(?!</tr>).)*Vieille(?:(?!</tr>).)*</tr>", page, re.S).group(0)
    assert ligne.count("<td") == 4                                 # tâche, priorité, tags, actions : alignées sur l'en-tête
    assert re.search(r'Vieille</a>\s*<span class="ms-1"><span class="echeance-retard', ligne)


def test_agenda_vide(web):
    une(web, "Sans date")
    page = web.get("/agenda").text
    assert "Rien de prévu sur cette période." in page and "<table" not in page and 'id="lot"' not in page


def test_liste_garde_sa_colonne_echeance(web):
    une(web, "Demain", due=jour(1))
    entete = re.search(r"<thead>(.*?)</thead>", web.get("/").text, re.S).group(1)
    assert "Échéance" in entete
