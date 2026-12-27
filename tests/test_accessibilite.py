"""Accessibilité de l'interface web (4.39.0) : axe-core dans un vrai navigateur, et les raccourcis clavier.

Ces tests lancent `todo serve` (l'application Flask, dans un fil) et le pilotent avec Playwright (Chromium). Ils sont
ignorés si Playwright ou axe-core manquent :

    pip install playwright && python -m playwright install chromium
    npm pack axe-core && tar xzf axe-core-*.tgz          # puis TODO_TEST_AXE=$PWD/package/axe.min.js
    TODO_TEST_AXE=… python -m pytest -m accessibilite

Règles vérifiées : WCAG 2.0, 2.1 et 2.2, niveaux A et AA (contrastes, libellés, rôles, noms des liens et boutons,
structure des titres et des tableaux…), sur chaque page, en thème clair et sombre, plus les états ouverts à la main
(barre des actions groupées, « Plus d'actions », message après une action, aide des raccourcis).
"""
import os
import threading

import pytest

from outils import jour

sync_api = pytest.importorskip("playwright.sync_api")
pytest.importorskip("flask")
from werkzeug.serving import make_server  # noqa: E402

from todo_cli import serveur  # noqa: E402

AXE = os.environ.get("TODO_TEST_AXE", "")
JETON = "jeton-accessibilite"
REGLES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]

pytestmark = [
    pytest.mark.accessibilite,
    pytest.mark.skipif(not os.path.isfile(AXE), reason="TODO_TEST_AXE : chemin de axe.min.js (npm pack axe-core)"),
]


@pytest.fixture
def site(todo, monkeypatch, request, tmp_path_factory):
    """Une base garnie (retard, aujourd'hui, étapes, notes, boîte, archive, deux projets) et le serveur web lancé.
    Paramètre facultatif (indirect) : le texte du fichier de configuration, par exemple les choix d'affichage [web]."""
    config = getattr(request, "param", "")
    if config:
        todo.config(config)
        monkeypatch.setattr("todo_cli.reglages._cache", None)
    for k in [k for k in os.environ if k.startswith("TODO_") and k != "TODO_TEST_AXE"]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    for args in (["Renouveler l'assurance", "--prio", "high", "--due", jour(-3), "--tags", "admin,maison"],
                 ["Préparer la revue", "--prio", "high", "--due", jour(0), "--tags", "pro", "--step", "Tickets", "--step", "Démo"],
                 ["Appeler le plombier", "--due", jour(2), "--tags", "maison"],
                 ["Relire la PR", "--prio", "low", "--due", jour(9), "--tags", "pro,dev"],
                 ["Sauvegarde", "--due", jour(1), "--repeat", "weekly"],
                 ["Ranger le garage", "--prio", "low"]):
        assert todo("add", *args).code == 0, args
    ids = {t["titre"]: t["id"] for t in todo("list", "--format", "json").json()}
    assert todo("task", "start", ids["Préparer la revue"]).code == 0
    assert todo("note", "add", ids["Préparer la revue"], "Démo de 10 minutes").code == 0
    assert todo("done", ids["Ranger le garage"]).code == 0
    assert todo("archive", "add").code == 0
    assert todo("inbox", "add", "Idée à trier").code == 0
    assert todo("project", "create", "travail").code == 0
    # fiche complète (4.43.0) : une dépendance, une pièce jointe, une vue enregistrée
    assert todo("task", "edit", ids["Préparer la revue"], "--after", ids["Relire la PR"], "-y").code == 0
    piece = tmp_path_factory.mktemp("pj") / "ordre du jour.txt"
    piece.write_text("1. Démo\n")
    assert todo("attachment", "add", ids["Préparer la revue"], str(piece), "--comment", "à imprimer").code == 0
    assert todo("view", "save", "urgent", "list", "--prio", "high").code == 0

    app = serveur.creer_application(token=JETON)
    http = make_server("127.0.0.1", 0, app, threaded=True)
    fil = threading.Thread(target=http.serve_forever, daemon=True)
    fil.start()
    yield {"url": f"http://127.0.0.1:{http.server_port}", "ids": ids}
    http.shutdown()


@pytest.fixture
def navigateur():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def ouvrir(navigateur, site, theme="light"):
    # bypass_csp : seulement pour injecter axe-core dans la page (la CSP du site interdit les scripts en ligne)
    page = navigateur.new_context(viewport={"width": 1280, "height": 800}, color_scheme=theme, bypass_csp=True).new_page()
    erreurs = []
    page.on("pageerror", lambda e: erreurs.append(str(e)))
    page.erreurs = erreurs
    page.goto(site["url"] + "/login")
    page.fill("input[name=jeton]", JETON)
    page.keyboard.press("Enter")
    page.wait_for_url(site["url"] + "/")
    return page


def violations(page, contexte):
    page.add_script_tag(path=AXE)
    resultat = page.evaluate("regles => axe.run(document, {runOnly: {type: 'tag', values: regles}})", REGLES)
    return [f"{contexte} : {v['id']} ({v['impact']}) {v['help']} → {[n['target'] for n in v['nodes'][:3]]}"
            for v in resultat["violations"]]


PAGES = ["/", "/board", "/agenda", "/agenda?days=30", "/inbox", "/stats", "/archive", "/projects", "/sync", "/views/inexistante",
         "/views", "/views/urgent", "/?status=blocked", "/system"]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_pages_sans_violation(navigateur, site, theme):
    page = ouvrir(navigateur, site, theme)
    trouvees = []
    for chemin in PAGES + [f"/tasks/{site['ids']['Préparer la revue']}", f"/tasks/{site['ids']['Préparer la revue']}/history"]:
        page.goto(site["url"] + chemin)
        trouvees += violations(page, f"{theme} {chemin}")
    assert not trouvees, "\n".join(trouvees)
    assert not page.erreurs


@pytest.mark.parametrize("site", ["[web]\ntheme = dark\ndensity = comfortable\n"], indirect=True)
def test_affichage_confortable_sombre_sans_violation(navigateur, site):
    """[web] theme = dark l'emporte sur le navigateur (clair ici) ; density = comfortable ; mêmes règles axe-core."""
    page = ouvrir(navigateur, site, "light")
    assert page.evaluate("document.documentElement.dataset.bsTheme") == "dark"
    trouvees = []
    for chemin in ("/", "/agenda", "/stats", "/board", f"/tasks/{site['ids']['Préparer la revue']}"):
        page.goto(site["url"] + chemin)
        trouvees += violations(page, f"confortable sombre {chemin}")
    assert not trouvees, "\n".join(trouvees)


def test_page_de_connexion(navigateur, site):
    page = navigateur.new_context(bypass_csp=True).new_page()
    page.goto(site["url"] + "/login")
    assert not violations(page, "/login")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_etats_ouverts_sans_violation(navigateur, site, theme):
    page = ouvrir(navigateur, site, theme)
    page.locator("input.lot-case").first.check()
    page.click(".lot-plus > summary")
    trouvees = violations(page, f"{theme} barre des actions groupées")
    page.locator("table.liste tbody tr").first.locator("button[aria-label='Terminer']").click()
    page.wait_for_selector("#messages .btn-annuler")
    trouvees += violations(page, f"{theme} message avec Annuler")
    page.keyboard.press("?")
    page.wait_for_selector("#aide-clavier[open]")
    trouvees += violations(page, f"{theme} aide des raccourcis")
    page.keyboard.press("Escape")
    page.click(".enregistrer-vue > summary")
    page.wait_for_selector(".enregistrer-vue[open] #v-nom")
    trouvees += violations(page, f"{theme} enregistrer la vue")
    # aperçu de la saisie rapide (4.45.0) : pastilles sous le champ de capture, puis la zone de la boîte (liste)
    page.fill("input[aria-label='Capture rapide']", "Appeler Paul demain !high #pro ~weekly 2020-01-01")
    page.wait_for_selector("#apercu-capture .apercu-avertissement")
    trouvees += violations(page, f"{theme} aperçu de la capture")
    page.goto(site["url"] + "/inbox")
    page.fill("#c-texte", "Appeler Paul demain !high\n  - relire\nIdée #blog\ndemain !low")
    page.wait_for_selector("#apercu-boite ol")
    trouvees += violations(page, f"{theme} aperçu de la boîte")
    assert not trouvees, "\n".join(trouvees)


# ---------------------------------------------------------------- raccourcis clavier
def lignes(page):
    return page.locator("table.liste tbody tr")


def courante(page):
    """Rang de la ligne qui a le focus, ou -1."""
    return page.evaluate("() => [...document.querySelectorAll('table.liste tbody tr')].findIndex(l => l.contains(document.activeElement))")


def test_naviguer_cocher_terminer(navigateur, site):
    page = ouvrir(navigateur, site)
    n = lignes(page).count()
    page.keyboard.press("j")
    assert courante(page) == 0
    page.keyboard.press("j")
    page.keyboard.press("j")
    page.keyboard.press("k")
    assert courante(page) == 1
    page.keyboard.press(" ")                                     # Espace : cocher la ligne courante
    assert lignes(page).nth(1).locator("input.lot-case").is_checked()
    assert page.is_visible("#lot")
    page.keyboard.press(" ")
    assert not page.is_visible("#lot")
    titre = lignes(page).nth(1).locator("a").first.inner_text()
    page.keyboard.press("d")                                     # terminer la ligne courante
    page.wait_for_selector("#messages .btn-annuler")
    assert lignes(page).count() == n - 1 and titre not in page.inner_text("table.liste")
    assert courante(page) == 1                                   # le focus reste au même rang
    assert not page.erreurs


def test_raccourcis_globaux(navigateur, site):
    page = ouvrir(navigateur, site)
    page.keyboard.press("/")
    assert page.evaluate("document.activeElement.name") == "q"
    page.keyboard.press("Escape")                                # sortir du champ rend les raccourcis
    page.keyboard.press("i")
    assert page.evaluate("document.activeElement.name") == "texte"
    page.keyboard.press("Escape")
    page.keyboard.press("g")
    page.wait_for_url("**/agenda")
    page.keyboard.press("b")
    page.wait_for_url("**/board")
    page.keyboard.press("Shift+I")
    page.wait_for_url("**/inbox")
    page.keyboard.press("Escape")                                # la boîte met le focus dans sa zone de capture
    page.keyboard.press("j")
    page.keyboard.press("v")                                     # « c'est trié »
    page.wait_for_selector("#messages .message-texte:has-text('triée')")


def test_raccourcis_sur_la_fiche(navigateur, site):
    page = ouvrir(navigateur, site)
    page.goto(site["url"] + f"/tasks/{site['ids']['Appeler le plombier']}")
    page.keyboard.press("s")
    page.wait_for_selector("#messages .message-texte:has-text('démarrée')")
    page.keyboard.press("e")
    assert page.evaluate("document.activeElement.name") == "titre"
    page.keyboard.press("Escape")
    page.keyboard.press("x")
    page.wait_for_selector("#messages .message-texte:has-text('supprimée')")
    page.wait_for_url(site["url"] + "/")


def test_aide_et_desactivation(navigateur, site):
    page = ouvrir(navigateur, site)
    assert page.is_visible("#ouvrir-aide-clavier")
    assert page.locator("[data-raccourci='g']").first.get_attribute("aria-keyshortcuts") == "g"
    page.keyboard.press("?")
    page.wait_for_selector("#aide-clavier[open]")
    page.uncheck("#raccourcis-actifs")
    page.keyboard.press("Escape")
    page.keyboard.press("g")
    page.wait_for_timeout(300)
    assert page.url == site["url"] + "/"                         # désactivés : rien ne se passe
    page.reload()
    page.keyboard.press("g")
    page.wait_for_timeout(300)
    assert page.url == site["url"] + "/"                         # le choix est gardé (localStorage)
    page.click("#ouvrir-aide-clavier")                           # « ? » est aussi coupé : on rouvre par le bouton
    page.check("#raccourcis-actifs")
    page.keyboard.press("Escape")
    page.keyboard.press("g")
    page.wait_for_url("**/agenda")


def test_saisie_non_interceptee(navigateur, site):
    page = ouvrir(navigateur, site)
    page.click("input[name=q]")
    page.keyboard.type("jdsg/?")
    assert page.input_value("input[name=q]") == "jdsg/?" and page.url == site["url"] + "/"


def test_editeur_texte_enrichi(navigateur, site):
    """4.87.0 : barre de mise en forme, Ctrl+B / Ctrl+K, liste, Ctrl+Z, aperçu rendu par le serveur, Ctrl+Entrée envoie."""
    page = ouvrir(navigateur, site)
    page.goto(site["url"] + "/tasks/" + site["ids"]["Préparer la revue"])
    zone = page.locator("#nouvelle-note")
    editeur = page.locator(".editeur", has=zone)
    assert editeur.locator(".editeur-barre").is_visible()
    zone.fill("mot important\nun\ndeux")
    zone.evaluate("e => e.setSelectionRange(4, 13)")
    editeur.locator("[data-format=gras]").click()
    assert zone.input_value() == "mot **important**\nun\ndeux"
    page.keyboard.press("Control+b")                                     # deuxième fois : les marques partent
    assert zone.input_value() == "mot important\nun\ndeux"
    zone.evaluate("e => e.setSelectionRange(e.value.indexOf('un'), e.value.length)")
    editeur.locator("[data-format=puces]").click()
    assert zone.input_value() == "mot important\n- un\n- deux"
    page.keyboard.press("Control+z")
    assert zone.input_value() == "mot important\nun\ndeux"
    zone.evaluate("e => e.setSelectionRange(e.value.length, e.value.length)")
    page.keyboard.press("Control+k")
    page.keyboard.type("https://exemple.fr")
    assert zone.input_value().endswith("[texte](https://exemple.fr)")
    editeur.locator("[data-onglet=apercu]").click()
    apercu = editeur.locator(".editeur-apercu")
    apercu.locator("a[href='https://exemple.fr']").wait_for()
    assert zone.is_hidden() and editeur.locator("[data-format=gras]").is_disabled()
    editeur.locator("[data-onglet=ecrire]").click()
    page.keyboard.press("Control+Enter")
    page.locator(".note.texte-riche a[href='https://exemple.fr']").wait_for()
    assert not page.erreurs
