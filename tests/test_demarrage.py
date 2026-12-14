"""Démarrage du CLI (4.50.0) : analyseur construit pour la seule commande visée, modules coûteux importés à la demande.

Sur un Raspberry Pi 4, un appel coûtait ~560 ms, dont ~150 ms pour construire tout l'arbre argparse et ~220 ms d'imports.
"""
import argparse
import subprocess
import sys

import pytest

from outils import RACINE

sys.path.insert(0, str(RACINE))
from todo_cli import cli  # noqa: E402


def sous_parseur(parser, *noms):
    """Sous-parseur atteint par `noms` (groupe, verbe) dans un parseur argparse."""
    for nom in noms:
        action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        parser = action.choices[nom]
    return parser


def signature_options(parser):
    """Ce qui définit une feuille : ses options (noms, valeurs par défaut, choix), ses positionnels et ses défauts."""
    actions = sorted((tuple(a.option_strings), a.dest, repr(a.default), repr(a.choices), repr(a.nargs))
                     for a in parser._actions)
    return actions, sorted(parser._defaults.items(), key=lambda kv: kv[0])


def toutes_les_feuilles():
    for groupe, _, verbes in cli._GROUPES:
        for verbe, *_ in verbes:
            yield (groupe, verbe)
    for nom in cli._RACCOURCIS:
        yield (nom,)
    yield ("config",)


def test_aucun_nom_a_la_fois_groupe_et_raccourci():
    groupes = {g for g, _, _ in cli._GROUPES}
    assert not groupes & set(cli._RACCOURCIS) and "config" not in groupes


@pytest.mark.smoke
@pytest.mark.parametrize("chemin", list(toutes_les_feuilles()), ids=" ".join)
def test_branche_identique_a_l_arbre_complet(chemin):
    complet = sous_parseur(cli._construire(), *chemin)
    partiel = sous_parseur(cli._construire(list(chemin)), *chemin)
    assert signature_options(partiel) == signature_options(complet)
    assert partiel.format_help() == complet.format_help()


@pytest.mark.parametrize("mots, attendu", [
    (["list"], ("", "list")),
    (["config", "show"], ("", "config")),
    (["task", "edit", "abc"], ("task", "edit")),
    (["task"], ("task", None)),
    (["task", "frobnique"], ("task", None)),
    (["inconnue"], None),
    ([], None),
])
def test_branche(mots, attendu):
    assert cli._branche(mots) == attendu


def test_branche_seule_construite():
    parser = cli._construire(["task", "edit"])
    groupes = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices
    assert list(groupes) == ["task"]
    groupe = sous_parseur(parser, "task")
    verbes = next(a for a in groupe._actions if isinstance(a, argparse._SubParsersAction)).choices
    assert list(verbes) == ["edit"]


def test_commande_inconnue_cite_toutes_les_commandes(todo):
    r = subprocess.run([sys.executable, str(RACINE / "todo.py"), "frobnique"], capture_output=True, text=True, env=todo.env, timeout=60)
    assert r.returncode == 2
    assert "invalid choice" in r.stderr or "choix invalide" in r.stderr
    for nom in ("task", "inbox", "report", "list", "config"):
        assert nom in r.stderr


def test_verbe_inconnu_cite_les_verbes_du_groupe(todo):
    r = subprocess.run([sys.executable, str(RACINE / "todo.py"), "task", "frobnique"], capture_output=True, text=True, env=todo.env, timeout=60)
    assert r.returncode == 2
    for verbe in ("add", "edit", "remove", "history"):
        assert verbe in r.stderr


def test_aide_d_un_groupe_complete(todo):
    r = subprocess.run([sys.executable, str(RACINE / "todo.py"), "task", "--help"], capture_output=True, text=True, env=todo.env, timeout=60)
    assert r.returncode == 0
    for verbe in ("add", "edit", "remove", "history", "revert"):
        assert verbe in r.stdout


def test_aide_generale_complete(todo):
    r = subprocess.run([sys.executable, str(RACINE / "todo.py"), "--help"], capture_output=True, text=True, env=todo.env, timeout=60)
    assert r.returncode == 0
    for nom in ("task", "inbox", "report", "admin", "config", "list"):
        assert nom in r.stdout


def test_options_globales_avant_la_commande(todo):
    todo("add", "Avec options devant")
    r = subprocess.run([sys.executable, str(RACINE / "todo.py"), "--no-color", "--log-level", "off", "list", "--format", "json"],
                       capture_output=True, text=True, env=todo.env, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "Avec options devant" in r.stdout


_COUTEUX = ("urllib.request", "urllib.parse", "http.client", "ssl", "socket", "email.parser", "statistics")


def test_modules_couteux_non_charges_au_demarrage():
    code = f"import sys; import todo_cli.cli; print(sorted(m for m in {_COUTEUX!r} if m in sys.modules))"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(RACINE), timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"
