"""État du système (4.44.0) : `todo admin status`, `GET /api/v1/system[/doctor|/config]`, page web « Système ».

Lecture seule et sans secret : files illisibles signalées sans être déplacées, adresses sans mot de passe, webhook réduit à son hôte.
"""
import dbm
import html
import json
import os

import pytest

from test_web import JETON, une, web  # noqa: F401  (fixture et utilitaires partagés)
from todo_cli import serveur

LECTURE = "jeton-de-lecture-systeme"
WEBHOOK = "https://moi:motdepasse@hooks.exemple.org/T000/B000/clef-secrete"


def statut(todo, *options, env=None):
    r = todo("admin", "status", "--format", "json", *options, env=env)
    assert r.code == 0, r.err
    return json.loads(r.out)


# ---------------------------------------------------------------- CLI
def test_etat_json(todo):
    assert todo("add", "Une").code == 0 and todo("add", "Deux").code == 0
    assert todo("project", "create", "travail").code == 0
    e = statut(todo)
    assert e["version"] and e["python"] and e["machine"] and e["stockage"]["dossier"] == str(todo.db_dir)
    assert e["stockage"]["libre"] > 0 and e["configuration"]["fichier"] == str(todo.fichier_config)
    assert e["projet"] == "default"
    projets = {p["projet"]: p for p in e["projets"]}
    assert projets["default"]["taches"] == 2 and projets["default"]["courant"] and projets["travail"]["taches"] in (0, None)
    assert projets["default"]["taille"] > 0 and projets["default"]["derniere_sequence"] == 2
    assert e["sauvegardes"]["gardees"] == 5 and e["sauvegardes"]["liste"][0]["numero"] == 1
    assert [x["type"] for x in e["journal"]["derniers"]] == ["add", "add"] and e["journal"]["actif"] is True
    assert e["journal"]["derniers"][0]["seq"] == 2 and e["journal"]["derniers"][0]["supprimee"] is False
    assert e["connecteurs"]["webhook"]["configure"] is False and e["connecteurs"]["mqtt"]["configure"] is False
    assert e["synchro"] == [] and e["rappels"]["desactives"] is False


def test_etat_texte(todo):
    r = todo("admin", "status")
    assert r.code == 0
    for titre in ("SYSTÈME", "PROJETS", "SAUVEGARDES", "JOURNAL DES CHANGEMENTS", "CONNECTEURS"):
        assert titre in r.out
    assert "non configuré" in r.out and "todo admin doctor" in r.out


def test_etat_sans_secret(todo):
    env = {"TODO_HOOKS_WEBHOOK_URL": WEBHOOK, "TODO_AMQP_ENABLED": "true", "TODO_AMQP_URL": "amqp://todo:secret@lapin/todo",
           "TODO_MQTT_HOST": "broker.local", "TODO_MQTT_PASSWORD": "mqtt-secret"}
    r = todo("admin", "status", "--format", "json", env=env)
    assert r.code == 0
    for secret in ("motdepasse", "clef-secrete", "T000", "secret@", "mqtt-secret"):
        assert secret not in r.out
    e = json.loads(r.out)
    assert e["connecteurs"]["webhook"]["adresse"] == "https://hooks.exemple.org/…"
    assert e["connecteurs"]["amqp"] == {"actif": True, "serveur": "amqp://todo:****@lapin/todo"}
    assert e["connecteurs"]["mqtt"]["serveur"] == "broker.local (port par défaut)"


def test_file_illisible_signalee_sans_etre_deplacee(todo):
    file = todo.db_dir / "webhook_queue.json"
    file.write_text("{pas du json")
    e = statut(todo, env={"TODO_HOOKS_WEBHOOK_URL": "https://h.exemple.org/x"})
    assert e["connecteurs"]["webhook"]["file"]["illisible"] is True
    assert file.read_text() == "{pas du json" and not (todo.db_dir / "webhook_queue.json.corrompu").exists()


def test_file_en_attente(todo):
    (todo.db_dir / "webhook_queue.json").write_text(json.dumps(
        {"fails": 2, "next_retry": 4102444800.0, "entries": [{"body": {}, "delivery": "a"}, {"body": {}, "delivery": "b"}]}))
    f = statut(todo)["connecteurs"]["webhook"]["file"]
    assert f["en_attente"] == 2 and f["echecs"] == 2 and f["prochain_essai"].startswith("2100-01-01")


def test_sauvegarde_illisible(todo):
    """Avec Python ≥ 3.13, `except (dbm.error, OSError)` levait TypeError : une sauvegarde illisible faisait planter `restore`."""
    assert todo("add", "Une").code == 0
    abimee = todo.db_dir / "backups" / "20990101_000000_000000"
    abimee.mkdir(parents=True)
    (abimee / "todo_db").write_text("pas une base")
    assert statut(todo)["sauvegardes"]["liste"][0]["taches"] is None
    r = todo("admin", "restore")
    assert r.code == 0 and "illisible" in r.out


def test_synchro_dans_l_etat(todo):
    (todo.db_dir / "sync_0123456789.json").write_text(json.dumps(
        {"url": "https://moi:secret@ref.exemple.org", "projet": "default", "last_seq": 42, "base": {}, "derniere": "2026-12-01T10:00:00"}))
    (s,) = statut(todo)["synchro"]
    assert s == {"url": "https://moi:****@ref.exemple.org", "projet_distant": "default", "derniere_sequence": 42,
                 "derniere": "2026-12-01T10:00:00", "illisible": False}


def test_config_show_masque_toutes_les_adresses(todo):
    r = todo("config", "show", "--format", "json", env={"TODO_HOOKS_WEBHOOK_URL": WEBHOOK})
    valeurs = {x["cle"]: x["valeur"] for x in json.loads(r.out)["reglages"]}
    assert valeurs["hooks.webhook_url"] == "https://moi:****@hooks.exemple.org/T000/B000/clef-secrete"
    assert "motdepasse" not in todo("config", "show", env={"TODO_HOOKS_WEBHOOK_URL": WEBHOOK}).out


# ---------------------------------------------------------------- API
@pytest.fixture
def api(todo, monkeypatch):
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TODO_HOOKS_WEBHOOK_URL", WEBHOOK)
    c = serveur.creer_application(token=JETON, jeton_lecture=LECTURE).test_client()

    def get(chemin, jeton=JETON):
        return c.get(serveur.PREFIXE + chemin, headers={"Authorization": f"Bearer {jeton}"})
    get.todo = todo
    return get


def test_api_systeme(api):
    assert api.todo("add", "Une").code == 0
    r = api("/system", LECTURE)                                   # lecture : autorisée au jeton de lecture
    assert r.status_code == 200
    e = r.get_json()
    assert e["projets"][0]["taches"] == 1 and e["connecteurs"]["webhook"]["adresse"] == "https://hooks.exemple.org/…"
    assert e["serveur"]["jeton_lecture"] is True and e["serveur"]["depuis_secondes"] >= 0 and e["serveur"]["pid"] == os.getpid()
    assert "motdepasse" not in r.text and "clef-secrete" not in r.text
    assert api("/system?project=travail").status_code in (404, 422)
    assert api("/system?inconnu=1").status_code == 400


def test_api_diagnostic(api):
    assert api.todo("add", "Une").code == 0
    r = api("/system/doctor", LECTURE)
    assert r.status_code == 200 and r.get_json()["ok"] is True and r.get_json()["bilan"]["erreurs"] == 0
    assert api("/system/doctor?attachments=true&all_projects=true").status_code == 200
    assert api("/system/doctor?fix=true").status_code == 400                # jamais --fix par l'API
    # une entrée illisible dans la base : le diagnostic trouve une erreur, la requête réussit quand même
    with dbm.open(str(api.todo.db_dir / "todo_db"), "w") as db:
        db[b"abime"] = b"{pas du json"
    r = api("/system/doctor")
    assert r.status_code == 200 and r.get_json()["ok"] is False and r.get_json()["bilan"]["erreurs"] >= 1


def test_api_reglages_jeton_complet_seulement(api):
    r = api("/system/config", LECTURE)
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "full_token_required"
    r = api("/system/config")
    assert r.status_code == 200
    valeurs = {x["cle"]: x["valeur"] for x in r.get_json()["reglages"]}
    assert valeurs["hooks.webhook_url"] == "https://hooks.exemple.org/…" and "motdepasse" not in r.text


# ---------------------------------------------------------------- web
def test_page_systeme(web):
    une(web, "Avant")
    page = html.unescape(web.get("/system").text)
    assert 'aria-current="page">Système</a>' in page
    for titre in ("Diagnostic", "Aucun problème", "Serveur", "Stockage", "Projets", "Sauvegardes", "Journal des changements",
                  "Connecteurs", "Réglages", "Réglages modifiés", "Tous les réglages"):
        assert titre in page, titre
    assert "création" in page and "Vérifier aussi les pièces jointes" in page
    page = html.unescape(web.get("/system?pj=1").text)
    assert "Pièces jointes vérifiées" in page


def test_page_systeme_diagnostic_en_erreur(web):
    une(web, "Pour créer la base")
    with dbm.open(str(web.todo.db_dir / "todo_db"), "w") as db:
        db[b"abime"] = b"{pas du json"
    brut = web.get("/system").text
    page = html.unescape(brut)
    assert "erreur" in page and "Aucun problème" not in page and "unreadable_entry" in page
    assert "<code>data import --update</code>" in brut              # `…` des messages du CLI : du code, le reste échappé
    assert 'href="/tasks/abime"' not in brut and "<code>abime</code>" in brut   # entrée illisible : pas de lien vers une tâche


def test_renvoyer_une_file(web):
    assert web.post("/system/queues/inconnue/flush").status_code == 404
    page = html.unescape(web.post("/system/queues/webhook/flush", follow_redirects=True).text)
    assert "File du webhook : aucun webhook configuré" in page
    assert web.todo("config", "set", "hooks.webhook_url", "http://127.0.0.1:9/x").code == 0   # lu par chaque commande
    page = html.unescape(web.post("/system/queues/webhook/flush", follow_redirects=True).text)
    assert "File du webhook : 0 envoyé(s), 0 encore en attente." in page
