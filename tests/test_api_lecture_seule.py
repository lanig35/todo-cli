"""Jeton en lecture seule ([server] read_token) et origine des écritures (en-tête X-Todo-Via → historique et journal)."""
import os
import threading

import pytest
from werkzeug.serving import make_server

from test_tui import JETON, Hote, une
from todo_cli import serveur
from todo_cli.client import ErreurClient

LECTURE = "jeton-lecture"


@pytest.fixture
def lancer(todo, monkeypatch):
    serveurs = []

    def demarrer(**env):
        for k in [k for k in os.environ if k.startswith("TODO_")]:
            monkeypatch.delenv(k)
        for k, v in {**todo.env, **env}.items():
            monkeypatch.setenv(k, v)
        srv = make_server("127.0.0.1", 0, serveur.creer_application(token=JETON, jeton_lecture=LECTURE), threaded=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        serveurs.append(srv)
        return Hote(todo, f"http://127.0.0.1:{srv.server_port}")
    yield demarrer
    for srv in serveurs:
        srv.shutdown()


@pytest.fixture
def hote(lancer):
    return lancer()


def test_le_jeton_de_lecture_lit_mais_n_ecrit_pas(hote):
    t = une(hote.todo, "Appeler Paul")
    c = hote.client(LECTURE)
    assert [x["titre"] for x in c.taches()] == ["Appeler Paul"]
    assert c.tache(t["id"])[0]["titre"] == "Appeler Paul" and c.historique(t["id"])["versions"]
    for ecrire in (lambda: c.ajouter({"titre": "Non"}), lambda: c.modifier(t["id"], {"priorite": "high"}),
                   lambda: c.action(t["id"], "done"), lambda: c.supprimer(t["id"]), lambda: c.revenir(t["id"], 1),
                   lambda: c.capturer("Idée"), lambda: c.ajouter_etapes(t["id"], ["Étape"]),
                   lambda: c.pousser("default", {"tasks": [], "tombstones": {}})):
        with pytest.raises(ErreurClient) as e:
            ecrire()
        assert e.value.statut == 403 and e.value.code == "read_only_token"
    assert [x["titre"] for x in hote.todo("list", "--format", "json").json()] == ["Appeler Paul"]
    assert hote.todo("task", "show", t["id"], "--format", "json").json()["priorite"] == "medium"


def test_le_jeton_complet_ecrit_et_un_jeton_inconnu_est_refuse(hote):
    hote.client().ajouter({"titre": "Oui"})
    with pytest.raises(ErreurClient) as e:
        hote.client("autre-chose").taches()
    assert e.value.statut == 401


def test_les_deux_jetons_doivent_differer():
    with pytest.raises(RuntimeError, match="différent"):
        serveur.creer_application(token="meme", jeton_lecture="meme", web=False)


def test_origine_des_ecritures_dans_l_historique_et_le_journal(lancer):
    hote = lancer(TODO_LOG_TARGET="file")
    c = hote.client()
    c.session.headers["X-Todo-Via"] = "mcp"
    t, etag = c.ajouter({"titre": "Par l'IA"})
    c.modifier(t["id"], {"priorite": "high"}, etag=etag)
    hote.client().modifier(t["id"], {"priorite": "low"})                    # sans en-tête : pas d'origine
    versions = c.historique(t["id"])["versions"]
    assert [v.get("via") for v in versions] == ["mcp", "mcp", None]
    texte = hote.todo("task", "history", t["id"]).sortie
    assert "add (via mcp)" in texte and "edit (via mcp)" in texte
    assert c.historique(t["id"], version=2)["via"] == "mcp"
    assert any("client=mcp" in ligne for ligne in hote.todo.journal())


def test_en_tete_via_invalide(hote):
    c = hote.client()
    c.session.headers["X-Todo-Via"] = "pas valide !"
    with pytest.raises(ErreurClient) as e:
        c.taches()
    assert e.value.statut == 400 and e.value.code == "invalid_header"


def test_via_pas_herite_d_une_requete_a_l_autre(hote):
    c = hote.client()
    c.session.headers["X-Todo-Via"] = "mcp"
    c.taches()
    t, _ = hote.client().ajouter({"titre": "Sans origine"})
    assert "via" not in c.historique(t["id"])["versions"][0]


def test_config_show_masque_le_jeton_de_lecture(todo):
    todo.fichier_config.write_text("[server]\nread_token = secret-de-lecture\n", encoding="utf-8")
    assert "secret-de-lecture" not in todo("config", "show").sortie
