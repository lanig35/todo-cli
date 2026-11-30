"""Journal des changements (changes.jsonl) et sa lecture : `todo changes`, `GET /changes`."""
import json
import subprocess
import sys
import threading

import pytest

from outils import RACINE
from test_tui import JETON, hote  # noqa: F401
from todo_cli.client import ErreurClient


def journal(todo, projet=None):
    d = todo.db_dir / "projects" / projet if projet else todo.db_dir
    f = d / "changes.jsonl"
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def types(todo, **kw):
    return [(e["type"], e.get("deleted", False)) for e in journal(todo, **kw)]


def flux(todo, *args):
    r = todo("changes", "--format", "json", *args)
    assert r.code == 0, r.err
    return r.json()


# ---------------------------------------------------------------- écriture
def test_chaque_modification_est_journalisee_avec_une_sequence_croissante(todo):
    assert todo("add", "A").code == 0
    t = todo.une("A")
    assert todo("task", "done", t["id"]).code == 0
    assert todo("task", "undone", t["id"]).code == 0
    assert todo("task", "edit", t["id"], "--title", "A2").code == 0
    assert todo("task", "remove", t["id"], "-y").code == 0
    e = journal(todo)
    assert [x["seq"] for x in e] == [1, 2, 3, 4, 5]
    assert [x["type"] for x in e] == ["add", "done", "undone", "edit", "remove"]
    assert {x["id"] for x in e} == {t["id"]} and [x.get("deleted") for x in e] == [None] * 4 + [True]


def test_les_lectures_ne_journalisent_rien(todo):
    todo("add", "A")
    avant = journal(todo)
    for c in (("list",), ("task", "show", todo.une("A")["id"]), ("agenda",), ("changes",), ("report", "stats")):
        todo(*c)
    assert journal(todo) == avant


def test_le_journal_ne_contient_jamais_le_contenu(todo):
    assert todo("add", "Titre secret", "--desc", "description secrète").code == 0
    assert "secret" not in (todo.db_dir / "changes.jsonl").read_text(encoding="utf-8")


def test_desactivable(todo, monkeypatch):
    todo.env["TODO_CHANGES_ENABLED"] = "0"
    assert todo("add", "A").code == 0
    assert journal(todo) == []


def test_deplacement_vers_un_autre_projet(todo):
    assert todo("project", "create", "perso").code == 0
    todo("add", "A")
    t = todo.une("A")
    assert todo("task", "move", t["id"], "--to", "perso").code == 0
    assert types(todo) == [("add", False), ("move", True)]
    assert types(todo, projet="perso") == [("move", False)]


def test_les_projets_ont_chacun_leur_sequence(todo):
    todo("project", "create", "perso")
    todo("add", "A")
    todo("add", "B", "-p", "perso")
    todo("add", "C", "-p", "perso")
    assert [e["seq"] for e in journal(todo)] == [1] and [e["seq"] for e in journal(todo, projet="perso")] == [1, 2]


# ---------------------------------------------------------------- opérations globales
def test_undo_donne_une_entree_par_tache_touchee(todo):
    todo("add", "A")
    todo("add", "B")
    t = todo.une("A")
    todo("task", "remove", t["id"], "-y")
    assert todo("undo").code == 0
    derniere = journal(todo)[-1]
    assert derniere["type"] == "undo" and derniere["id"] == t["id"] and not derniere.get("deleted")
    assert len(journal(todo)) == 4                        # add, add, remove, undo : une seule tâche touchée par l'undo


def test_import_ne_journalise_que_les_taches_ajoutees(todo, tmp_path):
    todo("add", "Existante")
    todo.seed({"cle": "k1", "titre": "Importee"})
    fichier = tmp_path / "x.json"
    assert todo("data", "export", fichier).code == 0
    todo("admin", "reset", entree="y\n")
    n = len(journal(todo))
    assert todo("data", "import", fichier).code == 0
    nouvelles = journal(todo)[n:]
    assert nouvelles and all(e["type"] == "import" and "id" in e and not e.get("deleted") for e in nouvelles)


def test_archivage_marque_les_taches_sorties(todo):
    todo("add", "A")
    t = todo.une("A")
    todo("task", "done", t["id"])
    assert todo("archive", "add").code == 0
    derniere = journal(todo)[-1]
    assert derniere == {**derniere, "type": "archive", "id": t["id"], "deleted": True}


def test_reset_marque_les_suppressions(todo):
    todo("add", "A")
    todo("add", "B")
    todo("admin", "reset", entree="y\n")
    fin = journal(todo)[2:]
    assert len(fin) == 2 and all(e["type"] == "reset" and e["deleted"] for e in fin)


def test_trop_de_differences_donnent_un_resync(todo, monkeypatch):
    from todo_cli import changements, config
    monkeypatch.setattr(changements, "MAX_DIFFERENCES", 2)
    monkeypatch.setenv("TODO_DB_DIR", str(todo.db_dir))
    monkeypatch.setenv("TODO_CONFIG", str(todo.fichier_config))
    config.definir_dossier(str(todo.db_dir))
    try:
        changements._ecrire_differences("import", {f"k{i}": b"a" for i in range(5)}, {})
    finally:
        config.definir_dossier(None)
    assert journal(todo) == [{**journal(todo)[0], "type": "resync", "command": "import"}] and "id" not in journal(todo)[0]


# ---------------------------------------------------------------- séquence, purge, concurrence
def test_la_sequence_continue_apres_purge(todo):
    todo.env["TODO_CHANGES_MAX_ENTRIES"] = "10"
    todo.env["TODO_CHANGES_RETENTION"] = "0"
    for i in range(14):
        assert todo("add", f"T{i}").code == 0
    e = journal(todo)
    assert e[-1]["seq"] == 14 and e[0]["seq"] > 1 and len(e) <= 12
    assert [x["seq"] for x in e] == list(range(e[0]["seq"], 15))
    assert todo("add", "suite").code == 0
    assert journal(todo)[-1]["seq"] == 15


def test_ecritures_concurrentes_sans_doublon_ni_trou(todo):
    procs = [subprocess.Popen([sys.executable, str(RACINE / "todo.py"), "add", f"C{i}"], env=todo.env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(8)]
    assert [p.wait(30) for p in procs] == [0] * 8
    assert [e["seq"] for e in journal(todo)] == list(range(1, 9))


def test_ligne_illisible_ignoree(todo):
    todo("add", "A")
    with open(todo.db_dir / "changes.jsonl", "a", encoding="utf-8") as f:
        f.write('{"seq": 2, "id"')                       # écriture coupée net, sans fin de ligne
    assert todo("add", "B").code == 0
    assert [e["seq"] for e in flux(todo)["results"]] == [1, 2]            # `seq` 2 : la ligne cassée absorbe le début de la suivante
    assert flux(todo)["last_seq"] == 2


# ---------------------------------------------------------------- lecture (CLI)
def test_changes_since_limit_last_seq(todo):
    for t in "ABCDE":
        todo("add", t)
    r = flux(todo, "--since", "1", "--limit", "2")
    assert [e["seq"] for e in r["results"]] == [2, 3] and r["last_seq"] == 3
    r = flux(todo, "--since", "3")
    assert [e["seq"] for e in r["results"]] == [4, 5] and r["last_seq"] == 5
    assert flux(todo, "--since", "5") == {"results": [], "last_seq": 5}
    assert flux(todo, "--since", "now") == {"results": [], "last_seq": 5}


def test_changes_include_docs_et_tache_disparue(todo):
    todo("add", "A")
    todo("add", "B")
    a = todo.une("A")
    todo("task", "remove", a["id"], "-y")
    r = flux(todo, "--include-docs")
    par_seq = {e["seq"]: e for e in r["results"]}
    assert "task" not in par_seq[1] and par_seq[3]["deleted"] and "task" not in par_seq[3]    # A n'existe plus
    assert par_seq[2]["task"]["titre"] == "B"


def test_changes_filtres(todo):
    todo("add", "A", "--tag", "x", "--prio", "high")
    todo("add", "B", "--tag", "y")
    c = todo.une("B")
    todo("task", "remove", c["id"], "-y")
    assert [e["seq"] for e in flux(todo, "--tag", "x")["results"]] == [1, 2, 3]    # B n'existe plus : ses entrées passent (superset sûr)
    todo("add", "C", "--tag", "y")
    r = flux(todo, "--prio", "high")
    assert [e["seq"] for e in r["results"]] == [1, 2, 3] and r["last_seq"] == 4       # C (4) existe, hors filtre : écartée, mais examinée
    assert [e["seq"] for e in flux(todo, "--status", "done")["results"]] == [2, 3]


def test_changes_since_invalide(todo):
    todo("add", "A")
    assert todo("changes", "--since", "abc").code == 2
    r = todo("changes", "--since", "9")
    assert r.code == 1 and "plus conservé" in r.err


def test_changes_since_trop_ancien_apres_purge(todo):
    todo.env["TODO_CHANGES_MAX_ENTRIES"] = "10"
    todo.env["TODO_CHANGES_RETENTION"] = "0"
    for i in range(14):
        todo("add", f"T{i}")
    premiere = journal(todo)[0]["seq"]
    assert todo("changes", "--since", "0").code == 1
    assert todo("changes", "--since", str(premiere - 1)).code == 0


def test_changes_texte(todo):
    todo("add", "A")
    r = todo("changes")
    assert r.code == 0 and "add" in r.out and "last_seq = 1" in r.out


# ---------------------------------------------------------------- API
def test_api_changes(hote):
    todo = hote.todo
    todo("add", "A")
    todo("add", "B")
    c = hote.client()
    r = c.changements(0)
    assert [e["seq"] for e in r["results"]] == [1, 2] and r["last_seq"] == 2
    r = c.changements(1, include_docs="true", limit=1)
    assert r["results"][0]["task"]["titre"] == "B" and r["last_seq"] == 2
    assert c.changements("now") == {"results": [], "last_seq": 2}


def test_api_changes_410_et_erreurs(hote):
    hote.todo("add", "A")
    c = hote.client()
    with pytest.raises(ErreurClient) as e:
        c.changements(50)
    assert e.value.statut == 410
    with pytest.raises(ErreurClient) as e:
        c.changements("abc")
    assert e.value.statut == 400
    with pytest.raises(ErreurClient) as e:
        c._appel("GET", "/changes", None, {"inconnu": 1})
    assert e.value.statut == 400


def test_api_changes_par_projet(hote):
    hote.todo("project", "create", "perso")
    hote.todo("add", "A")
    hote.todo("add", "P", "-p", "perso")
    assert len(hote.client().changements(0)["results"]) == 1
    assert len(hote.client().changements(0, projet="perso")["results"]) == 1
