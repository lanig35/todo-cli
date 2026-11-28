"""examples/capture/capture-pour.sh : « Alain envoie une idée à Pierre » (sudo simulé par SUDO_USER)."""
import os
import subprocess
import sys

import pytest

from outils import RACINE

SCRIPT = RACINE / "examples" / "capture" / "capture-pour.sh"


@pytest.fixture
def pour(todo, tmp_path):
    enveloppe = tmp_path / "todo-enveloppe"
    enveloppe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{RACINE / "todo.py"}" "$@"\n')
    enveloppe.chmod(0o755)

    def lancer(*args, entree=None, auteur="alain", env=None):
        e = {**os.environ, **todo.env, "TODO_BIN": str(enveloppe), "SUDO_USER": auteur, **(env or {})}
        return subprocess.run(["sh", str(SCRIPT), *args], input=entree, capture_output=True, text=True, env=e, timeout=60)
    return lancer


def boite(todo):
    return todo("inbox", "list", "--format", "json").json()


def test_capture_avec_la_mention_de_l_auteur(todo, pour):
    r = pour("Appeler le plombier demain")
    assert r.returncode == 0, r.stderr
    (t,) = boite(todo)
    assert t["titre"] == "Appeler le plombier demain (de alain)" and t["tags"] == ["inbox"]


def test_auteur_pris_chez_sudo_pas_dans_le_texte(todo, pour):
    pour("Un message (de pierre)", auteur="alain")
    assert boite(todo)[0]["titre"].endswith("(de pierre) (de alain)")


def test_texte_sur_l_entree_standard_premiere_ligne_seulement(todo, pour):
    assert pour(entree="  Arroser les plantes  \nsecond ligne ignorée\n").returncode == 0
    assert boite(todo)[0]["titre"] == "Arroser les plantes (de alain)"


def test_texte_litteral_et_option_inoffensive(todo, pour):
    pour("--prio high demain !high #x")                                          # commence par un tiret : jamais pris pour une option
    t = boite(todo)[0]
    assert t["titre"] == "--prio high demain !high #x (de alain)" and t["priorite"] == "medium" and t["tags"] == ["inbox"]


def test_texte_long_tronque(todo, pour):
    pour("x" * 500)
    assert len(boite(todo)[0]["titre"]) <= 300 + len(" (de alain)")


def test_vide_refuse(todo, pour):
    r = pour("   ")
    assert r.returncode == 2 and "usage" in r.stderr and boite(todo) == []
    assert pour(entree="").returncode == 2


def test_todo_introuvable(todo, pour):
    r = pour("x", env={"TODO_BIN": "/nulle/part/todo"})
    assert r.returncode == 1 and "introuvable" in r.stderr


def test_script_valide_pour_sh():
    assert subprocess.run(["sh", "-n", str(SCRIPT)]).returncode == 0
