"""Thème « Surligneurs » de l'interface web (4.35.0) : page en cours signalée dans le menu (`aria-current`), échéances
dites en toutes lettres (« en retard », « aujourd'hui ») et pas seulement par la couleur, classes de priorité pour
l'icône à trois barres, section en cours pour les sous-pages, listes de tâches en blocs sur téléphone (classe `liste`),
polices Atkinson Hyperlegible (servies par le serveur depuis 4.37.0)."""
import re

from outils import jour
from test_web import JETON, Navigateur, serveur, une, web  # noqa: F401  (fixture et utilitaires partagés)


def lien_courant(page):
    """Les cibles des liens du menu marqués comme page en cours."""
    return re.findall(r'href="([^"]+)" aria-current="page"', page)


def test_page_en_cours_dans_le_menu(web):
    assert lien_courant(web.get("/").text) == ["/"]
    assert lien_courant(web.get("/board").text) == ["/board"]


def test_echeance_en_retard_en_toutes_lettres(web):
    une(web, "Vieille", due=jour(-3))
    page = web.get("/").text
    # 4.36.0 : « en retard de 3 j », la date exacte dans `datetime` et en infobulle
    assert re.search(rf'class="echeance-retard[^"]*"><time datetime="{jour(-3)}" title="[^"]+">en retard <span[^>]*>de 3 j</span></time>', page)


def test_echeance_du_jour(web):
    une(web, "Pour aujourd'hui", due=jour(0))
    assert re.search(rf'<span class="echeance-jour text-warning-emphasis"><time datetime="{jour(0)}" title="[^"]+">aujourd\'hui</time></span>',
                     web.get("/").text)


def test_echeance_future_sans_marque(web):
    une(web, "Plus tard", due=jour(5))
    page = web.get("/").text
    assert f'datetime="{jour(5)}"' in page and "echeance-retard" not in page and "echeance-jour" not in page


def test_classes_de_priorite(web):
    une(web, "Haute", prio="high")
    une(web, "Basse", prio="low")
    page = web.get("/").text
    assert "prio prio-high" in page and "prio prio-low" in page


def test_polices_et_feuille_de_style(web):
    page = web.get("/").text
    assert "/static/vendor/atkinson-hyperlegible-5.3.1/fonts.css" in page
    css = web.get("/static/app.css").text
    assert "--peche-texte" in css and ":focus-visible" in css and "prefers-reduced-motion" in css


# ---------------------------------------------------------------- revue des autres pages
def test_section_en_cours_pour_les_sous_pages(web):
    t = une(web, "Détail")
    page = web.get(f"/tasks/{t['id']}").text
    assert 'href="/" aria-current="true"' in page and lien_courant(page) == []
    assert 'href="/" aria-current="true"' in web.get(f"/tasks/{t['id']}/history").text


def test_vue_en_cours_dans_le_menu(web):
    une(web, "Urgente", prio="high")
    assert web.todo("view", "save", "urgent", "list", "--prio", "high").code == 0
    page = web.get("/views/urgent").text
    assert 'dropdown-toggle active' in page
    assert re.search(r'href="/views/urgent" aria-current="page"', page)


def test_listes_de_taches_marquees_pour_le_telephone(web):
    une(web, "Une")
    assert 'class="table table-hover align-middle liste"' in web.get("/").text
    assert web.todo("inbox", "add", "Idée à trier").code == 0
    page = web.get("/inbox").text
    assert 'liste"' in page and 'data-label="Âge"' in page


def test_feuille_couvre_les_composants_des_autres_pages(web):
    css = web.get("/static/app.css").text
    for regle in (".btn-outline-danger", ".btn-success", ".card.border-danger", "progress::-webkit-progress-value",
                  ".list-group-item.active", ".dropdown-item", "td[data-label]::before",
                  "@media (pointer: coarse)", ".tableau .carte .card-body > .text-end"):
        assert regle in css, regle


# ---------------------------------------------------------------- icône d'onglet
def test_icone_declaree_dans_les_pages(web):
    page = web.get("/").text
    assert 'rel="icon" href="/static/favicon.svg" type="image/svg+xml"' in page
    assert 'rel="apple-touch-icon" href="/static/apple-touch-icon.png"' in page


def test_icones_servies(web):
    svg = web.get("/static/favicon.svg")
    assert svg.status_code == 200 and "<svg" in svg.text and "prefers-color-scheme: dark" in svg.text
    for chemin in ("/static/favicon-32.png", "/static/apple-touch-icon.png", "/favicon.ico"):
        r = web.get(chemin)
        assert r.status_code == 200 and r.data[:8] == b"\x89PNG\r\n\x1a\n", chemin


def test_icone_sans_connexion(todo, monkeypatch):
    """L'onglet de la page de connexion a aussi son icône : /favicon.ico ne redirige pas vers /login."""
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    b = Navigateur(serveur.creer_application(token=JETON), todo)
    assert b.get("/favicon.ico").status_code == 200
    assert 'href="/static/favicon.svg"' in b.get("/login").text


# ---------------------------------------------------------------- densité
def test_dates_marquees_pour_la_taille_reduite(web):
    une(web, "Plus tard", due=jour(5))
    assert re.search(rf'<time class="date" datetime="{jour(5)}" title="[^"]+">[^<]+</time>', web.get("/").text)


def test_filtres_sur_une_ligne(web):
    page = web.get("/").text
    assert '<div class="col-md"><input class="form-control" type="search" name="q"' in page
    assert 'col-12 col-md-auto' in page


# ---------------------------------------------------------------- icônes SVG (4.40.0)
def test_icones_svg_et_plus_d_emoji(web):
    import glob
    from outils import RACINE
    une(web, "Avec récurrence", repeat="weekly")
    page = web.get("/").text
    assert page.count('<symbol id="i-') >= 20                      # le jeu d'icônes, une fois par page
    assert '<use href="#i-recurrence"></use>' in page and '<use href="#i-logo"></use>' in page
    assert re.search(r'<svg class="icone" aria-hidden="true" focusable="false"><use href="#i-coche"></use></svg>', page)
    symboles = set(re.findall(r'<symbol id="i-([\w-]+)"', page))
    for gabarit in glob.glob(str(RACINE / "todo_cli" / "templates" / "*.html")):
        texte = open(gabarit, encoding="utf-8").read()
        assert not re.search(r"[\U0001F300-\U0001FAFF☀-➿⬀-⯿■-◿]", texte), gabarit   # plus d'emoji ni de pictogramme
        for nom in re.findall(r"icone\('([\w-]+)'", texte):
            assert nom in symboles, (gabarit, nom)                 # chaque icône utilisée existe
