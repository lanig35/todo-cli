"""Aperçu de la saisie rapide (4.45.0) : `todo task parse`, `GET /api/v1/parse`, fragment web sous les champs.

La règle d'or : l'aperçu annonce exactement ce que `add` (et `inbox add`) créent. Les tests le vérifient en créant
vraiment les tâches et en comparant.
"""
import html
import json
import os
from datetime import date, timedelta

import pytest

from test_web import JETON, une, web  # noqa: F401  (fixture et utilitaires partagés)
from todo_cli import serveur

LECTURE = "jeton-de-lecture-apercu"
TEXTES = [
    "Appeler Paul demain !high #pro #urgent ~weekly",
    "Payer le loyer lundi !h #maison",
    "Réunion lundi @mardi !low !h",
    "Payer #42 loyer",
    "demain !high",
    "Juste un titre",
    "Rapport 2026-12-01 ~mensuel",
    "Revoir #Pro-Perso +3d",
]


def parse(todo, *args, env=None):
    r = todo("task", "parse", "--format", "json", *args, env=env)
    assert r.code == 0, r.err
    return json.loads(r.out)


# ---------------------------------------------------------------- CLI
def test_parse_json(todo):
    a = parse(todo, "Appeler Paul demain !high #pro ~weekly vendredi")
    assert a["titre"] == "Appeler Paul" and a["compris"] is True
    assert a["echeance_texte"] == "vendredi" and date.fromisoformat(a["echeance"]).weekday() == 4
    assert (a["priorite"], a["priorite_effective"], a["priorite_libelle"]) == ("high", "high", "haute")
    assert a["tags"] == ["pro"] and (a["recurrence"], a["recurrence_libelle"]) == ("1w", "chaque semaine")
    assert [(j["texte"], j["nature"], j.get("ignore", False)) for j in a["jetons"]] == [
        ("Appeler", "titre", False), ("Paul", "titre", False), ("demain", "echeance", True), ("!high", "priorite", False),
        ("#pro", "tag", False), ("~weekly", "recurrence", False), ("vendredi", "echeance", False)]
    assert a["avertissements"] == ["Plusieurs dates (demain, vendredi) : la dernière l'emporte."]


def test_parse_avertissements_et_defauts(todo):
    a = parse(todo, "demain !high")
    assert a["titre"] == "demain !high" and a["compris"] is False and a["priorite"] is None and a["priorite_effective"] == "medium"
    assert a["avertissements"] == ["Le titre ne serait fait que de marqueurs : le texte est gardé tel quel."]
    assert parse(todo, "Rapport 2020-01-01")["avertissements"] == ["L'échéance 2020-01-01 est déjà passée."]
    assert parse(todo, "x", env={"TODO_ADD_PRIORITY": "low"})["priorite_effective"] == "low"
    a = parse(todo, "Voir demain", env={"TODO_ADD_DATE_PREFIX": "required"})
    assert a["titre"] == "Voir demain" and a["echeance"] is None and "« @ »" in a["avertissements"][0]
    assert parse(todo, "Voir @demain", env={"TODO_ADD_DATE_PREFIX": "required"})["titre"] == "Voir"


def test_parse_options(todo):
    assert parse(todo, "--literal", "Voir demain !high")["titre"] == "Voir demain !high"
    assert parse(todo, "--inbox", "Idée #pro")["tags"] == ["inbox", "pro"]
    a = parse(todo, "--keep", "prio,due", "Voir demain !high #x")
    assert a["titre"] == "Voir demain !high" and a["tags"] == ["x"]
    r = todo("task", "parse", "--keep", "nimporte", "x")
    assert r.code == 1 and "nimporte" in r.err
    deux = parse(todo, "a demain", "b !low")
    assert isinstance(deux, list) and [x["titre"] for x in deux] == ["a", "b"]
    assert todo("task", "parse", "--format", "plain", "Voir demain !high #pro").out.split("\t")[0] == "Voir"
    texte = todo("task", "parse", "--format", "text", "Voir demain !high").out
    assert "Titre" in texte and "Échéance" in texte and "haute" in texte


def test_parse_ne_touche_pas_la_base(todo):
    assert todo("task", "parse", "Voir demain").code == 0
    assert json.loads(todo("list", "--format", "json").out) == []
    assert not (todo.db_dir / "changes.jsonl").exists()


@pytest.mark.parametrize("texte", TEXTES)
def test_l_apercu_annonce_ce_que_add_cree(todo, texte):
    a = parse(todo, texte)
    assert todo("add", texte).code == 0
    (t,) = json.loads(todo("list", "--format", "json").out)
    assert t["titre"] == a["titre"]
    assert t.get("date_echeance") == a["echeance"]
    assert t["priorite"] == a["priorite_effective"]
    assert sorted(t.get("tags") or []) == sorted(a["tags"])
    assert (t.get("recurrence") or None) == a["recurrence"]


def test_l_apercu_suit_les_options_explicites_de_add(todo):
    a = parse(todo, "--keep", "prio,tags", "Voir demain !high #x")
    assert todo("add", "Voir demain !high #x", "--prio", "low", "--tags", "y").code == 0
    (t,) = json.loads(todo("list", "--format", "json").out)
    assert t["titre"] == a["titre"] == "Voir !high #x" and t["date_echeance"] == a["echeance"]


@pytest.mark.parametrize("texte", ["Appeler Paul demain !high #pro", "Idée : article sur DBM", "demain !low"])
def test_l_apercu_annonce_ce_que_inbox_add_cree(todo, texte):
    a = parse(todo, "--inbox", texte)
    assert todo("inbox", "add", texte).code == 0
    (t,) = json.loads(todo("list", "--format", "json").out)
    assert (t["titre"], t.get("date_echeance"), t["priorite"], sorted(t["tags"])) == (
        a["titre"], a["echeance"], a["priorite_effective"], sorted(a["tags"]))


# ---------------------------------------------------------------- API
@pytest.fixture
def api(todo, monkeypatch):
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    c = serveur.creer_application(token=JETON, jeton_lecture=LECTURE).test_client()

    def get(requete, jeton=LECTURE):
        return c.get(serveur.PREFIXE + "/parse", query_string=requete, headers={"Authorization": f"Bearer {jeton}"})
    get.todo = todo
    return get


def test_api_parse(api):
    r = api({"text": "Appeler Paul demain !high #pro"})            # lecture : le jeton de lecture suffit
    assert r.status_code == 200 and r.get_json()["titre"] == "Appeler Paul" and r.get_json()["tags"] == ["pro"]
    assert r.get_json()["echeance"] == (date.today() + timedelta(days=1)).isoformat()
    assert api({"text": "Idée", "inbox": "true"}).get_json()["tags"] == ["inbox"]
    assert api({"text": "Voir demain !high", "keep": "prio"}).get_json()["titre"] == "Voir !high"
    assert api({"text": "Voir demain", "literal": "1"}).get_json()["titre"] == "Voir demain"
    assert api({"text": "-h --help"}).get_json()["titre"] == "-h --help"      # jamais pris pour une option
    assert json.loads(api.todo("list", "--format", "json").out) == []


@pytest.mark.parametrize("requete, code", [({}, "missing_parameter"), ({"text": "x", "autre": "1"}, "unknown_parameter"),
                                           ({"text": "x" * 2001}, "invalid_parameter"), ({"text": "x", "keep": "zz"}, "bad_request")])
def test_api_parse_refus(api, requete, code):
    r = api(requete)
    assert r.status_code == 400 and r.get_json()["error"]["code"] == code


# ---------------------------------------------------------------- web
def fragment(web, **params):
    r = web.get("/quick-entry/preview", query_string=params)
    assert r.status_code == 200, r.text[:300]
    return html.unescape(r.text)


def test_champs_relies_a_l_apercu(web):
    page = web.get("/").text
    assert 'data-apercu="apercu-capture" data-apercu-mode="capture"' in page and 'id="apercu-capture" aria-live="polite"' in page
    assert 'data-apercu="apercu-nouvelle" data-apercu-mode="tache"' in page and 'aria-describedby="apercu-nouvelle"' in page
    assert 'data-apercu-url="/quick-entry/preview"' in page
    assert 'data-apercu="apercu-boite" data-apercu-mode="lignes"' in web.get("/inbox").text


def test_apercu_capture(web):
    f = fragment(web, texte="Appeler Paul demain !high #pro ~weekly", mode="capture")
    assert "Compris :" in f and "« Appeler Paul »" in f
    for attendu in ("échéance demain", "priorité haute", "#inbox", "#pro", "chaque semaine"):
        assert attendu in f, attendu
    assert "Ni date, ni priorité, ni tag" in fragment(web, texte="Juste un titre", mode="capture")
    assert fragment(web, texte="   ", mode="capture").strip() == ""
    assert "rien ne sera interprété" in fragment(web, texte="Voir demain", mode="capture", litteral="1")


def test_apercu_nouvelle_tache(web):
    f = fragment(web, texte="Payer le loyer lundi !h #maison", mode="tache")
    assert "Saisie rapide non cochée" in f and "!h" in f and "Compris" not in f
    f = fragment(web, texte="Payer le loyer lundi !h #maison", mode="tache", rapide="1")
    assert "« Payer le loyer »" in f and "priorité haute" in f and "#inbox" not in f
    f = fragment(web, texte="Payer le loyer lundi !h #maison", mode="tache", rapide="1", garder="due,prio")
    assert "« Payer le loyer lundi !h »" in f and "échéance" not in f
    assert fragment(web, texte="Juste un titre", mode="tache").strip() == ""


def test_apercu_zone_de_la_boite(web):
    texte = "Appeler Paul demain !high\n  à propos du devis\n  - relire\nIdée #blog\n" + "\n".join(f"t{i}" for i in range(25))
    f = fragment(web, texte=texte, mode="lignes")
    assert "27 tâches à capturer" in f and "… et 7 de plus." in f
    assert "+ 1 étape" in f and "+ 1 ligne de description" in f and f.count("<li>") == 20
    assert "coupé" in fragment(web, texte="x" * 250 + " #a", mode="lignes")


def test_apercu_refus_et_connexion(web):
    assert web.get("/quick-entry/preview", query_string={"texte": "x", "mode": "autre"}).status_code == 400
    neuf = serveur.creer_application(token=JETON).test_client()
    assert neuf.get("/quick-entry/preview?texte=x").status_code in (302, 401)


def test_apercu_echappe_le_texte(web):
    f = web.get("/quick-entry/preview", query_string={"texte": "<script>alert(1)</script> demain", "mode": "capture"}).text
    assert "<script>" not in f and "&lt;script&gt;" in f
