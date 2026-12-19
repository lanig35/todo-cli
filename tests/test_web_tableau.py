"""Tableau (kanban) de l'interface web (4.24.0) : colonnes À faire / En cours / Suspendues (4.63.0) / Terminé, boutons de passage d'une colonne
à l'autre (formulaires, sans JavaScript), filtres, tâches masquées, réglage `[web] board_done_days`."""
import re

from outils import jour
from test_web import une, web  # noqa: F401  (fixture et utilitaire partagés)


def colonne(page, cle):
    """Le HTML d'une colonne du tableau."""
    m = re.search(rf'data-colonne="{cle}".*?</section>', page, re.S)
    assert m, page[:500]
    return m.group(0)


def titres(page, cle):
    return re.findall(r'class="fw-semibold[^"]*">([^<]+)</a>', colonne(page, cle))


def tableau(web, url="/board"):
    r = web.get(url)
    assert r.status_code == 200
    return r.text


# ---------------------------------------------------------------- affichage
def test_trois_colonnes(web):
    une(web, "A faire")
    t = une(web, "En cours")
    web.todo("task", "start", t["id"])
    t = une(web, "Finie")
    web.todo("done", t["id"])
    page = tableau(web)
    assert titres(page, "todo") == ["A faire"]
    assert titres(page, "doing") == ["En cours"]
    assert titres(page, "done") == ["Finie"]
    assert "Tableau" in page and "(7 derniers jours)" in page


def test_lien_dans_le_menu(web):
    assert 'href="/board"' in web.get("/").text


def test_ordre_de_next(web):
    une(web, "Basse", prio="low")
    une(web, "Haute", prio="high")
    une(web, "En retard", due=jour(-2), prio="low")
    assert titres(tableau(web), "todo") == ["En retard", "Haute", "Basse"]


def test_carte_details(web):
    t = une(web, "Détaillée", prio="high", due=jour(-1), tags="maison")
    web.todo("step", "add", t["id"], "Un")
    web.todo("step", "add", t["id"], "Deux")
    carte = colonne(tableau(web), "todo")
    assert "haute" in carte and jour(-1) in carte and "text-danger" in carte
    assert '<svg class="icone" aria-hidden="true" focusable="false"><use href="#i-case-cochee"></use></svg> 0/2' in carte and 'href="/board?tag=maison"' in carte


def test_masquees_absentes(web):
    une(web, "Visible")
    assert web.todo("add", "Cachée", "--wait", "+1m").code == 0
    page = tableau(web)
    assert titres(page, "todo") == ["Visible"] and "Cachée" not in page


def test_terminees_anciennes_absentes(web):
    web.todo.seed(dict(cle="tabl0001-0", titre="Vieille", statut="TERMINE", terminee=f"{jour(-10)} 10:00"),
                  dict(cle="tabl0002-0", titre="Récente", statut="TERMINE", terminee=f"{jour(-3)} 10:00"),
                  dict(cle="tabl0003-0", titre="Limite", statut="TERMINE", terminee=f"{jour(-6)} 10:00"))
    assert titres(tableau(web), "done") == ["Récente", "Limite"]


def test_reglage_jours_termines(web, monkeypatch):
    monkeypatch.setenv("TODO_WEB_BOARD_DONE_DAYS", "15")
    web.todo.seed(dict(cle="tabl0001-0", titre="Vieille", statut="TERMINE", terminee=f"{jour(-10)} 10:00"))
    page = tableau(web)
    assert titres(page, "done") == ["Vieille"] and "(15 derniers jours)" in page


def test_filtres(web):
    une(web, "Pro haute", tags="pro", prio="high")
    une(web, "Pro basse", tags="pro", prio="low")
    une(web, "Maison", tags="maison")
    assert titres(tableau(web, "/board?tag=pro"), "todo") == ["Pro haute", "Pro basse"]
    assert titres(tableau(web, "/board?tag=pro&prio=low"), "todo") == ["Pro basse"]
    assert titres(tableau(web, "/board?q=maison"), "todo") == ["Maison"]


def test_colonnes_vides(web):
    page = tableau(web)
    assert page.count("Aucune tâche.") == 4          # à faire, en cours, suspendues, terminé (4.63.0)


def test_aucun_script_en_ligne(web):
    une(web, "A")
    assert "<script>" not in tableau(web).replace(" ", "")


# ---------------------------------------------------------------- passages d'une colonne à l'autre
def bouton(page, action):
    """Action du premier formulaire de ce type sur la page."""
    m = re.search(rf'action="(/tasks/[^"]+/{action})"', page)
    assert m, action
    return m.group(1)


def test_parcours_complet(web):
    une(web, "Rapport")
    page = tableau(web)
    r = web.post(bouton(page, "start"), {"next": "/board"})
    assert r.status_code == 302 and r.headers["Location"] == "/board"
    page = tableau(web)
    assert titres(page, "doing") == ["Rapport"]
    web.post(bouton(page, "pause"), {"next": "/board"})         # 4.63.0 : « suspendre » remplace « remettre à faire » sur la carte
    page = tableau(web)
    assert titres(page, "paused") == ["Rapport"] and titres(page, "doing") == [] and web.taches()[0]["demarree"]
    web.post(bouton(page, "resume"), {"next": "/board"})
    page = tableau(web)
    assert titres(page, "doing") == ["Rapport"]
    web.post(bouton(page, "done"), {"next": "/board"})
    page = tableau(web)
    assert titres(page, "done") == ["Rapport"]
    web.post(bouton(page, "undone"), {"next": "/board"})
    assert titres(tableau(web), "todo") == ["Rapport"]        # rouverte : le cycle repart de zéro (démarrage effacé)


def test_terminer_recurrente(web):
    une(web, "Filtre", due=jour(0), repeat="1m")
    web.post(bouton(tableau(web), "done"), {"next": "/board"})
    page = tableau(web)
    assert titres(page, "done") == ["Filtre"] and titres(page, "todo") == ["Filtre"]


def test_refus_affiche_et_tache_inchangee(web):
    t = une(web, "Checklist")
    web.todo("config", "set", "steps.on_done", "refuse")
    web.todo("step", "add", t["id"], "Pas fini")
    r = web.post(bouton(tableau(web), "done"), {"next": "/board"}, follow_redirects=True)
    assert "alert-danger" in r.text
    assert titres(r.text, "todo") == ["Checklist"]


def test_retour_au_tableau_avec_filtres(web):
    une(web, "A", tags="pro")
    page = tableau(web, "/board?tag=pro")
    assert 'name="next" value="/board?tag=pro"' in page
    r = web.post(bouton(page, "start"), {"next": "/board?tag=pro"})
    assert r.headers["Location"] == "/board?tag=pro"
