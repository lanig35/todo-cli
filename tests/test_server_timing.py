"""En-tête Server-Timing de `todo serve` : durée de chaque appel au CLI, seulement pour les requêtes authentifiées.

Réglage `[server] timing` (vrai par défaut). Les noms ne portent que la commande, jamais ses arguments.
"""
import re
import sys

import pytest

from outils import RACINE

pytest.importorskip("flask")
sys.path.insert(0, str(RACINE))
from todo_cli import journal, serveur  # noqa: E402
from test_web import JETON, Navigateur  # noqa: E402

P = serveur.PREFIXE
EN_TETE = {"Authorization": f"Bearer {JETON}"}

_ENTREE = re.compile(r'^(cli\d+;desc="[a-z][a-z -]*";dur=\d+\.\d|total;dur=\d+\.\d)$')


def entrees(entete):
    return [e.strip() for e in entete.split(",")]


@pytest.fixture
def app(todo, monkeypatch):
    """Fabrique d'applications sur la base temporaire de `todo` (réglages pris dans son environnement)."""
    for k in [k for k in __import__("os").environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("time.sleep", lambda _: None)
    return lambda **kw: serveur.creer_application(token=JETON, delai=30, **kw)


@pytest.mark.smoke
def test_api_un_appel_et_le_total(app, todo):
    todo("add", "Une tâche")
    r = app().test_client().get(P + "/tasks", headers=EN_TETE)
    assert r.status_code == 200
    valeurs = entrees(r.headers["Server-Timing"])
    assert all(_ENTREE.match(v) for v in valeurs), valeurs
    assert valeurs[0].startswith('cli1;desc="list";')
    assert valeurs[-1].startswith("total;")
    duree_cli = float(valeurs[0].rsplit("=", 1)[1])
    total = float(valeurs[-1].rsplit("=", 1)[1])
    assert total >= duree_cli > 0


def test_les_arguments_ne_sont_jamais_publies(app, todo):
    todo("add", "Facture confidentielle")
    c = app().test_client()
    tache = c.get(P + "/tasks", headers=EN_TETE).get_json()["tasks"][0]
    r = c.get(P + f"/tasks/{tache['id']}", headers=EN_TETE)
    assert r.status_code == 200
    entete = r.headers["Server-Timing"]
    assert 'desc="show"' in entete
    assert tache["id"][:8] not in entete and "confidentielle" not in entete.lower()


@pytest.mark.parametrize("chemin, entetes", [
    (P + "/tasks", {}),                                     # 401 : jeton manquant
    (P + "/tasks", {"Authorization": "Bearer faux"}),       # 401 : mauvais jeton
    (P + "/health", {}),                                    # public
    ("/login", {}),                                         # page publique
    ("/", {}),                                              # redirection vers /login
])
def test_rien_pour_une_requete_non_authentifiee(app, chemin, entetes):
    r = app().test_client().get(chemin, headers=entetes)
    assert "Server-Timing" not in r.headers, (chemin, r.status_code)


def test_page_web_un_appel_par_commande(app, todo):
    todo("add", "Une tâche")
    web = Navigateur(app(), todo).connecter()
    r = web.get("/")
    assert r.status_code == 200
    valeurs = entrees(r.headers["Server-Timing"])
    assert all(_ENTREE.match(v) for v in valeurs), valeurs
    noms = [re.search(r'desc="([^"]+)"', v).group(1) for v in valeurs if v.startswith("cli")]
    assert "list" in noms                         # l'ordre suit la fin des appels, simultanés depuis 4.49.0
    assert valeurs[-1].startswith("total;")


def test_jamais_sur_un_flux_sse(app, todo):
    web = Navigateur(app(), todo).connecter()
    r = web.c.get("/events", buffered=False)
    try:
        assert r.is_streamed
        assert "Server-Timing" not in r.headers
    finally:
        r.close()


def test_reglage_coupe(app, todo):
    todo("add", "Une tâche")
    application = app(timing=False)
    assert "Server-Timing" not in application.test_client().get(P + "/tasks", headers=EN_TETE).headers
    web = Navigateur(application, todo).connecter()
    assert "Server-Timing" not in web.get("/").headers


def test_reglage_lu_dans_la_configuration(app, todo, monkeypatch):
    monkeypatch.setenv("TODO_SERVER_TIMING", "false")
    assert "Server-Timing" not in app().test_client().get(P + "/tasks", headers=EN_TETE).headers


def test_journal_au_niveau_debug(app, todo, monkeypatch):
    todo("add", "Une tâche")
    notes = []
    monkeypatch.setattr(journal, "_emettre", lambda niveau, evenement, champs, trace=None: notes.append((niveau, evenement, champs)))
    application = app()
    application.test_client().get(P + "/tasks", headers=EN_TETE)
    application.test_client().get(P + "/tasks")                          # 401 : rien
    requetes = [n for n in notes if n[1] == "requete"]
    assert len(requetes) == 1
    niveau, _, champs = requetes[0]
    assert niveau == "debug"
    assert champs["methode"] == "GET" and champs["route"] == P + "/tasks" and champs["statut"] == 200
    assert champs["appels"] == 1 and champs["cli"].startswith("list:")


@pytest.mark.parametrize("mots, nom", [
    (["list"], "list"),
    (["project", "list"], "project list"),
    (["show", "1d46b062"], "show"),
    (["show", "deadbeef"], "show"),                 # identifiant sans chiffre
    (["task", "history", "--format=json"], "task history"),
    (["step", "done"], "step done"),
    (["--dry-run"], "todo"),
    ([], "todo"),
])
def test_nom_commande(mots, nom):
    assert serveur.nom_commande(mots) == nom
