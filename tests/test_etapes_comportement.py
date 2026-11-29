"""Étapes : fin de tâche ([steps] on_done, auto_done, --force), récurrence, archive, déplacement, export/import, doctor, hooks, inbox."""
import dbm
import json
import stat

import pytest

from outils import Todo
from test_boite_courriel import courriel

JOURNAL = {"TODO_LOG_TARGET": "file", "TODO_LOG_LEVEL": "info"}


@pytest.fixture
def courses(todo):
    todo("add", "Courses", "--step", "Lait", "--step", "Pain")
    return todo, todo.id_de("Courses")


def statut(todo, titre="Courses"):
    return todo.une(titre)["statut"]


def faits(todo, titre="Courses", statut_=None):
    return [e["fait"] for e in todo.une(titre, statut_)["etapes"]]


# ------------------------------------------------------------------ [steps] on_done
def test_par_defaut_on_termine_et_on_previent(courses):
    todo, i = courses
    r = todo("done", i)
    assert r.code == 0 and "validée" in r.sortie and "Il restait 2 étape(s)" in r.sortie and "« Lait »" in r.sortie
    assert statut(todo) == "TERMINE" and faits(todo) == [False, False]


def test_aucun_avertissement_quand_tout_est_coche(courses):
    todo, i = courses
    todo("step", "done", i, "1", "2")
    r = todo("done", i)
    assert r.code == 0 and "Il restait" not in r.sortie and statut(todo) == "TERMINE"


def test_tache_sans_etape_inchangee(todo):
    todo("add", "Simple")
    assert "étape" not in todo("done", todo.id_de("Simple")).sortie


def test_refuse(courses):
    todo, i = courses
    r = todo("done", i, env={"TODO_STEPS_ON_DONE": "refuse", **JOURNAL})
    assert r.code == 1 and "encore 2 étape(s)" in r.texte and statut(todo) == "A FAIRE"
    assert any("open_steps" in l for l in todo.journal())
    assert todo("step", "done", i, "1", "2").code == 0
    assert todo("done", i, env={"TODO_STEPS_ON_DONE": "refuse"}).code == 0 and statut(todo) == "TERMINE"


def test_ask_sans_terminal_refuse(courses):
    todo, i = courses
    r = todo("done", i, env={"TODO_STEPS_ON_DONE": "ask"})
    assert r.code == 1 and "aucun terminal" in r.texte and statut(todo) == "A FAIRE"


def test_complete_coche_tout(courses):
    todo, i = courses
    todo("step", "done", i, "1")
    r = todo("done", i, env={"TODO_STEPS_ON_DONE": "complete"})
    assert r.code == 0 and "1 étape(s) cochée(s) en même temps" in r.sortie
    assert statut(todo) == "TERMINE" and faits(todo) == [True, True]
    assert all(e["date_fait"] for e in todo.une("Courses")["etapes"])


@pytest.mark.parametrize("regle", ["refuse", "ask", "complete"])
def test_force_passe_outre(courses, regle):
    todo, i = courses
    r = todo("done", i, "--force", env={"TODO_STEPS_ON_DONE": regle})
    assert r.code == 0 and statut(todo) == "TERMINE" and faits(todo) == [False, False]


def test_refus_dans_un_lot_n_arrete_pas_les_autres(todo):
    todo("add", "Avec", "--step", "a", "--tag", "lot")
    todo("add", "Sans", "--tag", "lot")
    r = todo("done", "--tag", "lot", "-y", env={"TODO_STEPS_ON_DONE": "refuse"})
    assert r.code == 1 and statut(todo, "Sans") == "TERMINE" and statut(todo, "Avec") == "A FAIRE"


def test_regle_inconnue_refusee(todo):
    assert todo("config", "set", "steps.on_done", "peut-etre").code != 0
    assert todo("config", "set", "steps.on_done", "refuse").code == 0


# ------------------------------------------------------------------ [steps] auto_done
def test_auto_done_desactive_par_defaut(courses):
    todo, i = courses
    todo("step", "done", i, "1", "2")
    assert statut(todo) == "A FAIRE"


def test_auto_done_termine_a_la_derniere_etape(courses):
    todo, i = courses
    env = {"TODO_STEPS_AUTO_DONE": "1"}
    r = todo("step", "done", i, "1", env=env)
    assert statut(todo) == "A FAIRE" and "terminée" not in r.sortie
    r = todo("step", "done", i, "2", env=env)
    assert r.code == 0 and "⚡" in r.sortie and "validée" in r.sortie and statut(todo) == "TERMINE"


def test_auto_done_ne_s_applique_pas_a_la_decoche_ni_au_vide(courses):
    todo, i = courses
    env = {"TODO_STEPS_AUTO_DONE": "1"}
    todo("step", "done", i, "1", env=env)
    todo("step", "undone", i, "1", env=env)
    todo("step", "remove", i, "1", "2", env=env)                # plus d'étape : la tâche n'est pas terminée pour autant
    assert statut(todo) == "A FAIRE"


def test_auto_done_json_et_undo(courses):
    todo, i = courses
    env = {"TODO_STEPS_AUTO_DONE": "1"}
    todo("step", "done", i, "1", env=env)
    r = todo("step", "done", i, "2", "--format", "json", env=env)
    assert r.code == 0 and r.json()["terminee"] is True and r.json()["progression"] == {"faits": 2, "total": 2}
    assert statut(todo) == "TERMINE"
    todo("undo")                                                # annule la fin de la tâche, pas la coche de l'étape
    assert statut(todo) == "A FAIRE" and faits(todo) == [True, True]


def test_auto_done_tache_recurrente(todo):
    todo("add", "Courses", "--step", "Lait", "--repeat", "weekly", "--due", "demain")
    i = todo.id_de("Courses")
    todo("step", "done", i, "1", env={"TODO_STEPS_AUTO_DONE": "1"})
    assert len(todo.par_titre("Courses")) == 2


# ------------------------------------------------------------------ récurrence, archive, déplacement
def test_recurrence_recopie_les_etapes_decochees(todo):
    todo("add", "Courses", "--step", "Lait", "--step", "Pain", "--repeat", "weekly", "--due", "demain")
    i = todo.id_de("Courses")
    todo("step", "done", i, "1")
    assert todo("done", i).code == 0
    (finie,), (suivante,) = todo.par_titre("Courses", "TERMINE"), todo.par_titre("Courses", "A FAIRE")
    assert [e["fait"] for e in finie["etapes"]] == [True, False]
    assert [(e["id"], e["texte"], e["fait"], e["date_fait"]) for e in suivante["etapes"]] == [
        ("s1", "Lait", False, None), ("s2", "Pain", False, None)]
    assert todo("step", "done", suivante["id"][:8], "1").code == 0


def test_recurrence_sans_etape_reste_sans_etape(todo):
    todo("add", "Simple", "--repeat", "weekly", "--due", "demain")
    todo("done", todo.id_de("Simple"))
    assert all(t["etapes"] == [] for t in todo.par_titre("Simple"))


def test_archive_et_restauration_gardent_les_etapes(courses):
    todo, i = courses
    todo("step", "done", i, "1")
    todo("done", i)
    todo("archive", "add")
    (a,) = todo("archive", "list", "--format", "json").json()
    assert [(e["texte"], e["fait"]) for e in a["etapes"]] == [("Lait", True), ("Pain", False)]
    todo("archive", "restore", a["id"][:8])
    assert faits(todo, statut_="TERMINE") == [True, False]


def test_deplacement_vers_un_autre_projet(courses):
    todo, i = courses
    todo("step", "done", i, "2")
    todo("project", "create", "autre")
    assert todo("task", "move", i, "--to", "autre").code == 0
    (t,) = todo("-p", "autre", "list", "--format", "json").json()
    assert [(e["texte"], e["fait"]) for e in t["etapes"]] == [("Lait", False), ("Pain", True)]


# ------------------------------------------------------------------ export / import
@pytest.fixture
def destination(tmp_path):
    (tmp_path / "dest").mkdir()
    return Todo(tmp_path / "dest")


def test_export_import_gardent_les_etapes(courses, destination):
    todo, i = courses
    todo("step", "done", i, "1")
    todo("add", "Sans étape")
    document = todo("data", "export").out
    assert destination("data", "import", "-", entree=document).code == 0
    assert faits(destination) == [True, False]
    e = destination.une("Courses")["etapes"]
    assert [(x["id"], x["texte"]) for x in e] == [("s1", "Lait"), ("s2", "Pain")] and e[0]["date_fait"]
    assert destination.une("Sans étape")["etapes"] == []


def test_import_met_a_jour_les_etapes(courses, destination):
    todo, i = courses
    destination("data", "import", "-", entree=todo("data", "export").out)
    todo("step", "add", i, "Œufs")
    todo("step", "done", i, "3")
    assert destination("data", "import", "--update", "-", entree=todo("data", "export").out).code == 0
    assert faits(destination) == [False, False, True]


def test_import_ancien_fichier_sans_etapes(todo):
    document = json.dumps({"format": "todo-cli", "version": 1, "taches": [{"id": "x1", "titre": "Vieille"}], "archive": []})
    assert todo("data", "import", "-", entree=document).code == 0 and todo.une("Vieille")["etapes"] == []


@pytest.mark.parametrize("etapes", ["pas une liste", [1, 2], [{"texte": f"e{n}"} for n in range(21)]])
def test_import_refuse_les_etapes_invalides(todo, etapes):
    document = json.dumps({"format": "todo-cli", "version": 1, "taches": [{"id": "x1", "titre": "T", "etapes": etapes}], "archive": []})
    r = todo("data", "import", "-", entree=document)
    assert r.code == 1 and "etapes" in r.texte and todo("list", "--format", "json").json() == []


def test_import_normalise_les_etapes(todo):
    document = json.dumps({"format": "todo-cli", "version": 1, "archive": [], "taches": [{"id": "x1", "titre": "T", "etapes": [
        {"texte": "  a  b "}, {"texte": ""}, {"texte": "c", "fait": True}]}]})
    assert todo("data", "import", "-", entree=document).code == 0
    e = todo.une("T")["etapes"]
    assert [(x["id"], x["texte"], x["fait"]) for x in e] == [("s1", "a b", False), ("s2", "c", True)]


# ------------------------------------------------------------------ doctor
def brut(todo, cle, **champs):
    todo.seed_brut(cle, json.dumps(champs).encode("utf-8"))


def constats(todo, *args):
    r = todo("admin", "doctor", "--format", "json", *args)
    return {c["code"]: c for c in r.json()["constats"]}


def test_doctor_etapes_saines(courses):
    todo, _ = courses
    assert "invalid_steps" not in constats(todo) and "too_many_steps" not in constats(todo)


def test_doctor_repare_les_etapes_abimees(todo):
    brut(todo, "aaaa1111", titre="Abîmée", statut="A FAIRE", etapes=[{"texte": "ok", "fait": True, "id": "s1"}, 42, {"texte": "  "},
                                                                      {"texte": "double", "id": "s1"}])
    c = constats(todo)
    assert c["invalid_steps"]["reparable"] is True
    todo("admin", "doctor", "--fix", "--yes")
    with dbm.open(str(todo.db_dir / "todo_db"), "r") as db:
        etapes = json.loads(db["aaaa1111"])["etapes"]
    assert [(e["texte"], e["fait"]) for e in etapes] == [("ok", True), ("double", False)] and len({e["id"] for e in etapes}) == 2
    assert "invalid_steps" not in constats(todo)


def test_doctor_etapes_pas_une_liste(todo):
    brut(todo, "aaaa1111", titre="T", statut="A FAIRE", etapes="oups")
    assert "invalid_steps" in constats(todo)
    todo("admin", "doctor", "--fix", "--yes")
    assert todo.une("T")["etapes"] == []


def test_doctor_signale_trop_d_etapes_sans_les_toucher(todo):
    brut(todo, "aaaa1111", titre="T", statut="A FAIRE", etapes=[{"texte": f"e{n}", "id": f"s{n}", "fait": False, "date_fait": None} for n in range(25)])
    c = constats(todo)
    assert c["too_many_steps"]["niveau"] == "avertissement" and c["too_many_steps"]["reparable"] is False
    todo("admin", "doctor", "--fix", "--yes")
    assert len(todo.une("T")["etapes"]) == 25


# ------------------------------------------------------------------ hooks
@pytest.fixture
def hook(todo, tmp_path):
    sortie = tmp_path / "hook.log"
    script = tmp_path / "hook.sh"
    script.write_text(f'#!/bin/sh\nprintf "%s|%s|%s\\n" "$TODO_HOOK" "$TODO_EVENT" "$TODO_TITLE" >> {sortie}\ncat > /dev/null\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    todo.script = str(script)
    todo.lignes = lambda: sortie.read_text().splitlines() if sortie.exists() else []
    return todo


def test_hooks_des_etapes(hook):
    hook("add", "Courses")
    i = hook.id_de("Courses")
    env = {"TODO_HOOKS_ON_STEP_ADD": hook.script, "TODO_HOOKS_ON_STEP_DONE": hook.script, "TODO_HOOKS_ON_STEP_UNDONE": hook.script}
    hook("step", "add", i, "Lait", env=env)
    hook("step", "done", i, "1", env=env)
    hook("step", "undone", i, "1", env=env)
    hook("step", "edit", i, "1", "Lait demi-écrémé", env=env)             # pas de hook propre : seulement on_change
    assert hook.lignes() == ["on_step_add|step_add|Courses", "on_step_done|step_done|Courses", "on_step_undone|step_undone|Courses"]


def test_on_change_voit_les_etapes(hook):
    hook("add", "Courses")
    i = hook.id_de("Courses")
    env = {"TODO_HOOKS_ON_CHANGE": hook.script}
    hook("step", "add", i, "Lait", env=env)
    hook("step", "edit", i, "1", "Lait demi-écrémé", env=env)
    hook("step", "move", i, "1", "--to", "1", env=env)                  # rien ne change : pas de hook
    assert hook.lignes() == ["on_change|step_add|Courses", "on_change|step_edit|Courses"]


def test_webhook_connait_les_evenements_des_etapes(todo):
    r = todo("add", "A", env={"TODO_HOOKS_WEBHOOK_URL": "http://127.0.0.1:9/x", "TODO_HOOKS_WEBHOOK_EVENTS": "step_add,step_done,step_undone",
                              "TODO_HOOKS_WEBHOOK_RETRY": "0"})
    assert "inconnu" not in r.texte
    assert "inconnu" in todo("add", "B", env={"TODO_HOOKS_WEBHOOK_URL": "http://127.0.0.1:9/x", "TODO_HOOKS_WEBHOOK_EVENTS": "step_oups",
                                              "TODO_HOOKS_WEBHOOK_RETRY": "0"}).texte        # le contrôle existe bien


# ------------------------------------------------------------------ inbox : puces
def description_et_etapes(todo, titre):
    t = todo.une(titre)
    return t["description"], [(e["texte"], e["fait"]) for e in t["etapes"]]


def test_capture_puces_en_etapes(todo):
    r = todo("inbox", "add", entree="Préparer le voyage\n  - Réserver le train\n  - [x] Renouveler le passeport\n  * Prévenir Paul\n"
                                    "  Penser aux horaires\nAcheter du pain\n")
    assert r.code == 0 and "2 tâche(s) ajoutée(s)" in r.sortie
    assert description_et_etapes(todo, "Préparer le voyage") == (
        "Penser aux horaires", [("Réserver le train", False), ("Renouveler le passeport", True), ("Prévenir Paul", False)])
    assert description_et_etapes(todo, "Acheter du pain") == ("", [])
    assert todo.une("Préparer le voyage")["tags"] == ["inbox"]


def test_capture_puces_titre_argument_et_description(todo):
    todo("inbox", "add", "Courses", "--desc", "- Lait\n- Pain\nsans oublier")
    assert description_et_etapes(todo, "Courses") == ("sans oublier", [("Lait", False), ("Pain", False)])


def test_capture_literal_garde_tout_dans_la_description(todo):
    todo("inbox", "add", "--literal", entree="Voyage\n  - Billets\n")
    assert description_et_etapes(todo, "Voyage") == ("- Billets", [])


def test_capture_reglage_steps_desactive(todo):
    todo("inbox", "add", entree="Voyage\n  - Billets\n", env={"TODO_INBOX_STEPS": "0"})
    assert description_et_etapes(todo, "Voyage") == ("- Billets", [])


def test_capture_puces_trop_nombreuses_ou_trop_longues(todo):
    lignes = "\n".join(f"  - e{n}" for n in range(25)) + "\n  - " + "x" * 201
    todo("inbox", "add", entree="Gros\n" + lignes)
    description, etapes = description_et_etapes(todo, "Gros")
    assert len(etapes) == 20 and etapes[0][0] == "e0" and etapes[-1][0] == "e19"
    assert description.splitlines()[:5] == [f"- e{n}" for n in range(20, 25)] and description.splitlines()[-1] == "- " + "x" * 201


def test_capture_doublons_tiennent_compte_des_etapes(todo):
    todo("inbox", "add", entree="Voyage\n  - Billets\n")
    assert "doublon" in todo("inbox", "add", entree="Voyage\n  - Billets\n").sortie
    assert todo("inbox", "add", entree="Voyage\n  - Valises\n").code == 0 and len(todo.par_titre("Voyage")) == 2


def test_capture_dry_run(todo):
    r = todo("inbox", "add", "--dry-run", "--format", "json", entree="Voyage\n  - [x] Billets\n  - Valises\n")
    assert r.json()["taches"][0]["etapes"] == [{"texte": "Billets", "fait": True}, {"texte": "Valises", "fait": False}]
    assert "+ 2 étape(s)" in todo("inbox", "add", "--dry-run", entree="Voyage\n  - a\n  - b\n").sortie
    assert todo("list", "--format", "json").json() == []


def test_courriel_puces_en_etapes(todo):
    r = todo("inbox", "mail", entree=courriel("Préparer le voyage", "Pense à tout ça :\n- Réserver le train\n- [x] Renouveler le passeport\n"
                                                                     "- Prévenir Paul\n\nMerci !"))
    assert r.code == 0
    description, etapes = description_et_etapes(todo, "Préparer le voyage")
    assert etapes == [("Réserver le train", False), ("Renouveler le passeport", True), ("Prévenir Paul", False)]
    assert description == "De : Paul Durand <paul@example.org>\n\nPense à tout ça :\n\nMerci !"


def test_courriel_signature_et_tirets_ne_sont_pas_des_etapes(todo):
    todo("inbox", "mail", entree=courriel("Sujet", "Bonjour\n-- \nPaul\n---\n-3 degrés"))
    assert description_et_etapes(todo, "Sujet")[1] == []


def test_courriel_litteral(todo):
    todo("inbox", "mail", "--literal", entree=courriel("Sujet", "- a\n- b"))
    assert description_et_etapes(todo, "Sujet")[1] == []


def test_releve_imap_puces_en_etapes(todo):
    import serveur_imap
    boite, serveur, port = serveur_imap.demarrer()
    try:
        boite.ajouter(courriel("Voyage", "- Billets\n- Valises", mid="<e1@x>"))
        env = {"TODO_INBOX_IMAP_HOST": "127.0.0.1", "TODO_INBOX_IMAP_PORT": str(port), "TODO_INBOX_IMAP_SECURITY": "none",
               "TODO_INBOX_IMAP_USER": "moi@example.org", "TODO_INBOX_IMAP_PASSWORD": "s3cret"}
        assert todo("inbox", "fetch", env=env).code == 0
    finally:
        serveur.shutdown()
        serveur.server_close()
    assert description_et_etapes(todo, "Voyage")[1] == [("Billets", False), ("Valises", False)]
