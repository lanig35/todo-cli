"""Description d'un projet : `project create --description`, `project describe`, affichage dans list/current (tous formats)."""
import json
import sys

import pytest

from outils import RACINE


def projets(todo):
    return {p["projet"]: p for p in todo("project", "list", "--format", "json").json()["projets"]}


def test_sans_description_le_champ_est_vide(todo):
    assert projets(todo)["default"]["description"] == ""
    assert todo("project", "current", "--format", "json").json()["description"] == ""


def test_create_enregistre_la_description(todo):
    r = todo("project", "create", "travail", "--description", "  Le   bureau  ", "--format", "json").json()
    assert r["description"] == "Le bureau"                                    # espaces normalisés
    assert projets(todo)["travail"]["description"] == "Le bureau"
    assert (todo.db_dir / "projects" / "travail" / "projet.json").exists()


def test_describe_affiche_change_et_efface(todo):
    todo("project", "create", "x")
    assert todo("project", "describe", "x", "--format", "json").json()["description"] == ""
    assert todo("project", "describe", "x", "Courses de la semaine").code == 0
    assert todo("project", "describe", "x", "--format", "plain").sortie.strip() == "Courses de la semaine"
    assert todo("project", "describe", "x", "--clear").code == 0
    assert projets(todo)["x"]["description"] == ""
    assert not (todo.db_dir / "projects" / "x" / "projet.json").exists()


def test_le_projet_default_peut_etre_decrit(todo):
    assert todo("project", "describe", "default", "Perso").code == 0
    assert projets(todo)["default"]["description"] == "Perso"
    assert (todo.db_dir / "projet.json").exists()
    assert "default" in projets(todo)                                          # le fichier n'est pas pris pour un projet
    assert list(projets(todo)) == ["default"]


def test_formats_de_list_et_current(todo):
    todo("project", "create", "x", "-d", "Pour x")
    assert [l.split("\t")[5] for l in todo("project", "list", "--format", "plain").sortie.splitlines()] == ["", "Pour x"]
    assert "DESCRIPTION" in todo("project", "list", "--format", "table").sortie
    assert "Pour x" in todo("project", "list", "--format", "table").sortie
    assert "Pour x" in todo("project", "list", "--format", "text").sortie
    assert "Pour x" in todo("project", "current", "-p", "x", "--format", "text").sortie
    assert "Pour x" in todo("project", "current", "-p", "x", "--format", "table").sortie


def test_description_trop_longue_refusee(todo):
    r = todo("project", "create", "x", "-d", "a" * 201, "--format", "json")
    assert r.code == 1 and r.json()["erreur"] == "invalid_description"
    assert "x" not in projets(todo)                                            # rien n'est créé
    assert todo("project", "create", "y", "-d", "a" * 200).code == 0


def test_describe_projet_inconnu(todo):
    r = todo("project", "describe", "absent", "x", "--format", "json")
    assert r.code == 1 and r.json()["erreur"] == "unknown_project"


def test_la_description_suit_le_renommage_et_la_corbeille(todo):
    todo("project", "create", "a", "-d", "Mon projet")
    assert todo("project", "rename", "a", "b").code == 0
    assert projets(todo)["b"]["description"] == "Mon projet"
    assert todo("project", "delete", "b", "-y").code == 0
    assert "b" not in projets(todo)
    assert list((todo.db_dir / ".trash").glob("b-*/projet.json"))


def test_un_fichier_illisible_donne_une_description_vide(todo):
    todo("project", "create", "x", "-d", "ok")
    (todo.db_dir / "projects" / "x" / "projet.json").write_text("{pas du json")
    assert projets(todo)["x"]["description"] == ""


def test_describe_est_journalise(todo):
    todo("project", "create", "x")
    todo("project", "describe", "x", "Un texte")
    # la commande modifie le stockage : elle passe par le verrou comme les autres écritures de `project`
    assert todo("project", "describe", "x", "--format", "json").json()["description"] == "Un texte"
