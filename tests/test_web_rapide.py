"""Interface web plus rapide (4.49.0) : lectures en parallèle, cache de navigation lié au journal, appels redondants supprimés.

On compte les appels au CLI grâce à l'en-tête Server-Timing (4.48.0).
"""
import re
import sys

import pytest

from outils import RACINE

pytest.importorskip("flask")
sys.path.insert(0, str(RACINE))
from todo_cli import serveur, web  # noqa: E402
from test_web import JETON, Navigateur  # noqa: E402


def commandes(reponse):
    """Commandes lancées pour cette réponse, dans l'ordre de leur fin."""
    return re.findall(r'cli\d+;desc="([^"]+)"', reponse.headers.get("Server-Timing", ""))


@pytest.fixture
def nav(todo, monkeypatch):
    """Navigateur connecté ; `nav.app(**env)` en recrée un avec d'autres variables d'environnement."""
    for k in [k for k in __import__("os").environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("time.sleep", lambda _: None)
    todo("add", "Première tâche")
    return Navigateur(serveur.creer_application(token=JETON), todo).connecter()


def chauffer(nav):
    """Deux visites : la première remplit le cache, la seconde y range la boîte (son dossier est alors connu)."""
    nav.get("/")
    nav.get("/")


@pytest.mark.smoke
def test_page_suivante_sans_appel_de_navigation(nav):
    chauffer(nav)
    assert commandes(nav.get("/")) == ["list"]
    assert commandes(nav.get("/agenda")) == ["agenda"]


def test_ecriture_faite_ailleurs_vue_aussitot(nav):
    """Le cache suit le journal : une capture faite au terminal se voit dans le compteur de la boîte, sans attendre 10 s."""
    chauffer(nav)
    nav.todo("inbox", "add", "Idée capturée au terminal")
    r = nav.get("/")
    assert "inbox list" in commandes(r) and "project list" in commandes(r)     # compteur de la boîte, compteurs des projets
    assert commandes(nav.get("/")) == ["list"]                                 # puis de nouveau rien


def test_journal_desactive_repli_sur_les_fichiers(nav, monkeypatch):
    monkeypatch.setenv("TODO_CHANGES_ENABLED", "false")
    nav = Navigateur(serveur.creer_application(token=JETON), nav.todo).connecter()
    chauffer(nav)
    assert commandes(nav.get("/")) == ["list"]
    nav.todo("inbox", "add", "Idée capturée au terminal")
    assert "inbox list" in commandes(nav.get("/"))


def test_signature(tmp_path, monkeypatch):
    monkeypatch.setenv("TODO_DB_DIR", str(tmp_path))
    monkeypatch.setenv("TODO_CHANGES_ENABLED", "false")
    from todo_cli import reglages
    reglages._cache = None
    vide = web.signature(str(tmp_path))
    (tmp_path / "todo_db").write_bytes(b"x")
    (tmp_path / "todo.lock").write_bytes(b"")                                  # hors base : ignoré
    plein = web.signature(str(tmp_path))
    assert vide != plein and plein[0] == "stat" and [n for n, *_ in plein[1]] == ["todo_db"]
    reglages._cache = None


def test_action_un_seul_appel(nav):
    """`last_seq` (garde de l'annulation) est lu dans changes.jsonl : l'action ne lance que sa commande."""
    chauffer(nav)
    tache = nav.taches()[0]
    r = nav.post("/tasks/bulk", {"action": "done", "ids": tache["id"]})
    assert r.status_code == 302
    assert commandes(r) == ["done"]
    page = nav.get("/")                                                        # l'annulation reste offerte
    assert "Annuler" in page.text


def test_annuler_apres_action(nav):
    chauffer(nav)
    tache = nav.taches()[0]
    nav.post("/tasks/bulk", {"action": "done", "ids": tache["id"]})
    page = nav.get("/").text
    seq = re.search(r'name="seq" value="(\d+)"', page)
    assert seq, "le message doit offrir « Annuler »"
    r = nav.post("/undo", {"seq": seq.group(1)})
    assert r.status_code == 302
    assert nav.taches()[0]["statut"] == "A FAIRE"


@pytest.mark.parametrize("page, attendues", [
    ("/stats", {"report stats", "list", "archive list"}),
    ("/system", {"admin status", "admin doctor", "config show"}),
    ("/board", {"list"}),
])
def test_lectures_d_une_page_toutes_comptees(nav, page, attendues):
    """Les lectures faites dans le pool sont comptées dans Server-Timing comme celles du fil de la requête."""
    chauffer(nav)
    r = nav.get(page)
    assert r.status_code == 200
    assert set(commandes(r)) == attendues


def test_fiche_deux_lectures(nav):
    chauffer(nav)
    tache = nav.taches()[0]
    r = nav.get(f"/tasks/{tache['id'][:8]}")
    assert r.status_code == 200 and tache["titre"] in r.text
    assert sorted(commandes(r)) == ["list", "show"]


def test_erreur_d_une_lecture_parallele(nav):
    """Une tâche inconnue : l'erreur de `show` est relevée une fois les deux lectures finies (404, pas de fil abandonné)."""
    chauffer(nav)
    assert nav.get("/tasks/deadbeef").status_code == 404


def test_vue_enregistree_aussitot_dans_le_menu(nav):
    chauffer(nav)
    r = nav.post("/views", {"nom": "urgentes", "prio": "high"})
    assert r.status_code in (302, 303)
    assert "urgentes" in nav.get("/").text


# ---------------------------------------------------------------------------------------------- 4.51.0 : indices disque
@pytest.fixture
def horloge(monkeypatch):
    """Avance l'horloge du cache du menu (time.monotonic) sans attendre."""
    import time
    vrai, decalage = time.monotonic, [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: vrai() + decalage[0])
    return decalage


def test_pas_de_relecture_du_menu_avec_le_temps(nav, horloge):
    chauffer(nav)
    horloge[0] += 60                                                           # bien au-delà des 10 s d'avant 4.51.0
    assert commandes(nav.get("/")) == ["list"]


def test_filet_de_securite(nav, horloge):
    chauffer(nav)
    horloge[0] += web.DUREE_SECURITE + 1
    assert {"project list", "view list"} <= set(commandes(nav.get("/")))


def test_vue_enregistree_au_terminal_vue_aussitot(nav):
    chauffer(nav)
    nav.todo("view", "save", "au-terminal", "list", "--prio", "high")
    r = nav.get("/")
    assert "view list" in commandes(r) and "au-terminal" in r.text


def test_projet_cree_au_terminal_vu_aussitot(nav):
    chauffer(nav)
    nav.todo("project", "create", "jardin")
    r = nav.get("/")
    assert "project list" in commandes(r) and "jardin" in r.text


@pytest.mark.parametrize("page, commande", [("/inbox", "inbox list"), ("/views", "view list"), ("/projects", "project list")])
def test_page_qui_lit_ce_que_le_menu_affiche(nav, horloge, page, commande):
    """La lecture de la page remplit le menu : jamais deux fois la même commande, même quand le menu est à relire."""
    chauffer(nav)
    nav.todo("inbox", "add", "Une idée")                                      # périme compteur et projets
    nav.todo("view", "save", "nouvelle", "list")                              # périme les vues
    horloge[0] += web.DUREE_SECURITE + 1
    noms = commandes(nav.get(page))
    assert noms.count(commande) == 1, noms
