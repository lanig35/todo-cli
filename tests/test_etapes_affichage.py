"""Étapes : progression dans list / next / agenda / show, colonne `steps`, JSON et filtre `--steps`."""
import json
import re

import pytest


@pytest.fixture
def garni(todo):
    """Trois tâches : une checklist à moitié cochée, une checklist terminée, une sans étape."""
    todo("add", "Courses", "--step", "Lait", "--step", "Pain", "--step", "Œufs", "--due", "demain")
    todo("add", "Voyage", "--step", "Billets")
    todo("add", "Sans étape")
    todo("step", "done", todo.id_de("Courses"), "1")
    todo("step", "done", todo.id_de("Voyage"), "1")
    return todo


def titres(r):
    return sorted(ligne.split("\t")[5] for ligne in r.sortie.splitlines())


# ------------------------------------------------------------------ list
def test_list_texte_montre_la_progression(garni):
    s = garni("list", "--format", "text").sortie
    assert "Courses [1/3]" in s and "Voyage [1/1]" in s
    assert not re.search(r"Sans étape \[\d+/", s)                    # rien à côté d'une tâche sans étape


def test_list_json_a_etapes_et_progression(garni):
    par_titre = {t["titre"]: t for t in garni("list", "--format", "json").json()}
    assert par_titre["Courses"]["progression"] == {"faits": 1, "total": 3}
    assert [e["fait"] for e in par_titre["Courses"]["etapes"]] == [True, False, False]
    assert par_titre["Sans étape"]["progression"] == {"faits": 0, "total": 0} and par_titre["Sans étape"]["etapes"] == []


def test_progression_n_est_pas_ecrite_dans_la_base(garni):
    import dbm
    with dbm.open(str(garni.db_dir / "todo_db"), "r") as db:
        assert all("progression" not in json.loads(db[k]) for k in db.keys())


def test_colonne_steps(garni):
    r = garni("list", "--columns", "title,steps", "--format", "plain")
    assert {l.split("\t")[1:] and tuple(l.split("\t")[1:]) for l in r.sortie.splitlines()} == {
        ("Courses", "1/3"), ("Voyage", "1/1"), ("Sans étape", "")}
    t = garni("list", "--columns", "title,steps", "--format", "table").sortie
    assert "ÉTAPES" in t and "1/3" in t
    assert garni("list", "--columns", "title,etapes").code != 0            # nom inconnu : le nom de la colonne est `steps`


def test_colonnes_par_defaut_inchangees(garni):
    assert "ÉTAPES" not in garni("list", "--format", "table").sortie


# ------------------------------------------------------------------ filtre --steps
@pytest.mark.parametrize("valeur,attendu", [("open", ["Courses"]), ("done", ["Voyage"]), ("none", ["Sans étape"])])
def test_filtre_steps(garni, valeur, attendu):
    assert titres(garni("list", "--steps", valeur, "--format", "plain")) == attendu


def test_filtre_steps_valeur_inconnue(garni):
    assert garni("list", "--steps", "peut-etre").code == 2


def test_filtre_steps_se_combine(garni):
    assert titres(garni("list", "--steps", "open", "--due-after", "aujourd'hui", "--format", "plain")) == ["Courses"]
    assert garni("list", "--steps", "open", "--tag", "absent", "--format", "plain").sortie == ""


def test_filtre_steps_sur_les_actions_en_lot(garni):
    r = garni("done", "--steps", "done", "--yes")
    assert r.code == 0
    assert [t["titre"] for t in garni("list", "--status", "done", "--format", "json").json()] == ["Voyage"]


def test_filtre_steps_sur_l_archive(garni):
    garni("done", "--steps", "done", "--yes")
    garni("archive", "add")
    def archive(valeur):
        return [t["titre"] for t in garni("archive", "list", "--steps", valeur, "--format", "json").json()] if \
            garni("archive", "list", "--steps", valeur, "--format", "plain").sortie.strip() else []
    assert archive("done") == ["Voyage"] and archive("none") == [] and archive("open") == []


# ------------------------------------------------------------------ show
def test_show_texte(garni):
    s = garni("show", garni.id_de("Courses"), "--format", "text").sortie
    assert "Étapes (1/3)" in s and "1. ☑ Lait" in s and "2. ☐ Pain" in s and "3. ☐ Œufs" in s
    assert "Étapes" not in garni("show", garni.id_de("Sans étape"), "--format", "text").sortie


def test_show_plain_et_table(garni):
    i = garni.id_de("Courses")
    lignes = [l for l in garni("show", i, "--format", "plain").sortie.splitlines() if l.startswith("etape\t")]
    assert lignes == ["etape\tx\tLait", "etape\t-\tPain", "etape\t-\tŒufs"]
    assert "Étape 2" in garni("show", i, "--format", "table").sortie


def test_show_json(garni):
    t = garni("show", garni.id_de("Courses"), "--format", "json").json()
    assert t["progression"] == {"faits": 1, "total": 3} and len(t["etapes"]) == 3


# ------------------------------------------------------------------ next, agenda
def test_next_montre_la_progression(garni):
    assert "Courses [1/3]" in garni("next", "-n", "3", "--format", "text").sortie
    j = garni("next", "-n", "3", "--format", "json").json()
    assert {t["titre"]: t["progression"]["total"] for t in j} == {"Courses": 3, "Voyage": 1, "Sans étape": 0}


def test_agenda_montre_la_progression(garni):
    assert "Courses [1/3]" in garni("agenda", "--format", "text").sortie
    j = garni("agenda", "--format", "json").json()
    (c,) = [t for jour in j["jours"] for t in jour["taches"] if t["titre"] == "Courses"]
    assert c["progression"] == {"faits": 1, "total": 3}


def test_progression_suit_les_modifications(garni):
    i = garni.id_de("Courses")
    garni("step", "done", i, "2", "3")
    assert "Courses [3/3]" in garni("list", "--format", "text").sortie
    garni("step", "remove", i, "1", "2", "3")
    assert not re.search(r"Courses \[\d+/", garni("list", "--format", "text").sortie)
