"""Rappel par courriel (4.23.0) : `reminder check --summary` (objet du courriel) et le script examples/cron/rappel-courriel.sh,
qui passe par la commande `mail` (ici une fausse commande) et n'envoie rien quand il n'y a rien à signaler."""
import os
import shutil
import subprocess
import sys

import pytest

from outils import RACINE, jour

SCRIPT = RACINE / "examples" / "cron" / "rappel-courriel.sh"


@pytest.fixture
def garni(todo):
    todo.seed(
        dict(cle="cour0001-0", titre="En retard", priorite="high", echeance=jour(-2)),
        dict(cle="cour0002-0", titre="Du jour", echeance=jour(0)),
        dict(cle="cour0003-0", titre="Bientôt", echeance=jour(2)),
        dict(cle="cour0004-0", titre="Masquée", echeance=jour(3), debut=jour(2)),
    )
    return todo


# ---------------------------------------------------------------- --summary
def test_summary(garni):
    r = garni("reminder", "check", "--summary")
    assert r.code == 0 and r.out == "⚠ 1 en retard · 1 aujourd'hui\n"


def test_summary_avec_soon(garni):
    assert garni("reminder", "check", "--summary", "--soon", "7").out.strip() == "⚠ 1 en retard · 1 aujourd'hui · 1 à venir"


def test_summary_vide_sans_rien_a_signaler(todo):
    todo.seed(dict(cle="cour0001-0", titre="Plus tard", echeance=jour(10)))
    r = todo("reminder", "check", "--summary")
    assert r.code == 0 and r.out == ""


def test_summary_muet_si_rappels_coupes(garni):
    garni("reminder", "disable")
    assert garni("reminder", "check", "--summary").out == ""


def test_summary_ne_touche_pas_au_statut(garni):
    garni("reminder", "check", "--summary")
    assert not (garni.db_dir / "remind_status").exists()


@pytest.mark.parametrize("options", [["--write-status"], ["--once-a-day"], ["--format", "json"], ["--format", "plain"]])
def test_summary_combinaisons_refusees(garni, options):
    r = garni("reminder", "check", "--summary", *options)
    assert r.code != 0


# ---------------------------------------------------------------- script
pytestmark_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="sh requis")


@pytest.fixture
def commande(tmp_path):
    exe = tmp_path / "todo-test"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{RACINE / "todo.py"}" "$@"\n')
    exe.chmod(0o755)
    return exe


@pytest.fixture
def faux_mail(tmp_path):
    """Une commande `mail` qui écrit ses arguments et le message reçu dans un fichier."""
    dossier = tmp_path / "bin"
    dossier.mkdir()
    sortie = tmp_path / "courriel.txt"
    mail = dossier / "mail"
    mail.write_text(f'#!/bin/sh\n{{ for a in "$@"; do echo "ARG: $a"; done; cat; }} > "{sortie}"\n')
    mail.chmod(0o755)
    return dossier, sortie


def lancer(todo, commande, chemin, **variables):
    env = {**os.environ, **todo.env, "TODO_BIN": str(commande), "PATH": chemin, **variables}
    return subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)


@pytestmark_sh
def test_script_passe_par_mail(garni, commande, faux_mail):
    dossier, sortie = faux_mail
    r = lancer(garni, commande, f"{dossier}:{os.environ['PATH']}", RAPPEL_DEST="moi@example.org", RAPPEL_SOON="7")
    assert r.returncode == 0, r.stderr
    courriel = sortie.read_text(encoding="utf-8")
    assert "ARG: -s\nARG: todo : ⚠ 1 en retard · 1 aujourd'hui · 1 à venir\nARG: moi@example.org\n" in courriel
    assert "En retard" in courriel and "Du jour" in courriel and "Bientôt" in courriel
    assert "Masquée" not in courriel and "\x1b[" not in courriel


@pytestmark_sh
def test_script_rien_a_signaler_aucun_courriel(todo, commande, faux_mail):
    todo.seed(dict(cle="cour0001-0", titre="Plus tard", echeance=jour(10)))
    dossier, sortie = faux_mail
    r = lancer(todo, commande, f"{dossier}:{os.environ['PATH']}")
    assert r.returncode == 0, r.stderr
    assert not sortie.exists() and r.stdout == ""


@pytestmark_sh
def test_script_sujet_et_projet(garni, commande, faux_mail):
    assert garni("project", "create", "pro").code == 0
    garni("-p", "pro", "add", "Projet pro", "--due", jour(-1))
    dossier, sortie = faux_mail
    r = lancer(garni, commande, f"{dossier}:{os.environ['PATH']}", RAPPEL_SUJET="Raspberry", RAPPEL_PROJET="pro")
    assert r.returncode == 0, r.stderr
    courriel = sortie.read_text(encoding="utf-8")
    assert "ARG: Raspberry : ⚠ 1 en retard" in courriel and "Projet pro" in courriel and "Du jour" not in courriel


@pytestmark_sh
def test_script_couvre_tous_les_projets(garni, commande, faux_mail):
    assert garni("project", "create", "pro").code == 0
    garni("-p", "pro", "add", "Projet pro", "--due", jour(-1))
    garni("project", "use", "pro")                 # même avec un autre projet courant
    dossier, sortie = faux_mail
    r = lancer(garni, commande, f"{dossier}:{os.environ['PATH']}")
    assert r.returncode == 0, r.stderr
    courriel = sortie.read_text(encoding="utf-8")
    assert "ARG: todo : ⚠ 2 en retard · 1 aujourd'hui" in courriel
    assert "Projet pro" in courriel and "[pro]" in courriel and "En retard" in courriel and "[default]" in courriel


@pytestmark_sh
def test_script_sans_mail_ecrit_sur_la_sortie(garni, commande, tmp_path):
    (tmp_path / "vide").mkdir()
    r = lancer(garni, commande, f"{tmp_path / 'vide'}:/usr/bin:/bin")
    if shutil.which("mail", path="/usr/bin:/bin"):
        pytest.skip("une commande mail est installée sur cette machine")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("todo : ⚠ 1 en retard · 1 aujourd'hui\n\n") and "En retard" in r.stdout


@pytestmark_sh
def test_script_echec_de_mail_rend_un_code_non_nul(garni, commande, tmp_path):
    dossier = tmp_path / "bin"
    dossier.mkdir()
    (dossier / "mail").write_text("#!/bin/sh\ncat >/dev/null\necho 'msmtp: authentication failed' >&2\nexit 75\n")
    (dossier / "mail").chmod(0o755)
    r = lancer(garni, commande, f"{dossier}:{os.environ['PATH']}")
    assert r.returncode == 75 and "authentication failed" in r.stderr
