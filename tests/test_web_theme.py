"""Thème « Surligneurs » de l'interface web (4.35.0) : page en cours signalée dans le menu (`aria-current`), échéances
dites en toutes lettres (« en retard », « aujourd'hui ») et pas seulement par la couleur, classes de priorité pour
l'icône à trois barres, polices Atkinson Hyperlegible servies par jsdelivr (autorisé par la CSP)."""
import re

from outils import jour
from test_web import une, web  # noqa: F401  (fixture et utilitaire partagés)


def lien_courant(page):
    """Les cibles des liens du menu marqués comme page en cours."""
    return re.findall(r'href="([^"]+)" aria-current="page"', page)


def test_page_en_cours_dans_le_menu(web):
    assert lien_courant(web.get("/").text) == ["/"]
    assert lien_courant(web.get("/board").text) == ["/board"]


def test_echeance_en_retard_en_toutes_lettres(web):
    une(web, "Vieille", due=jour(-3))
    page = web.get("/").text
    assert re.search(rf'class="echeance-retard[^"]*">{jour(-3)} <span[^>]*>en retard</span>', page)


def test_echeance_du_jour(web):
    une(web, "Pour aujourd'hui", due=jour(0))
    assert '<span class="echeance-jour text-warning-emphasis">aujourd\'hui</span>' in web.get("/").text


def test_echeance_future_sans_marque(web):
    une(web, "Plus tard", due=jour(5))
    page = web.get("/").text
    assert jour(5) in page and "echeance-retard" not in page and "echeance-jour" not in page


def test_classes_de_priorite(web):
    une(web, "Haute", prio="high")
    une(web, "Basse", prio="low")
    page = web.get("/").text
    assert "prio prio-high" in page and "prio prio-low" in page


def test_polices_et_feuille_de_style(web):
    page = web.get("/").text
    assert "cdn.jsdelivr.net/npm/@fontsource/atkinson-hyperlegible-next" in page
    css = web.get("/static/app.css").text
    assert "--peche-texte" in css and ":focus-visible" in css and "prefers-reduced-motion" in css
