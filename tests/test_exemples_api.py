"""examples/api/ : les trois exemples d'API REST tournent contre un vrai serveur."""
import os
import shutil
import subprocess
import sys

import pytest

from outils import RACINE
from test_tui import JETON, hote  # noqa: F401  (fixture : serveur réel dans un fil)

DOSSIER = RACINE / "examples" / "api"


def lancer(hote, *cmd, entree=None, env=None):
    e = {**os.environ, "TODO_SERVER_TOKEN": JETON, "TODO_CLIENT_URL": hote.url, "API": hote.url + "/api/v1", **(env or {})}
    return subprocess.run(cmd, input=entree, capture_output=True, text=True, env=e, timeout=90)


def boite(hote):
    return hote.todo("inbox", "list", "--format", "json").json()


@pytest.mark.skipif(not shutil.which("curl"), reason="curl absent")
def test_visite_curl(hote):
    r = lancer(hote, "sh", str(DOSSIER / "inbox-curl.sh"))
    assert r.returncode == 0, r.stderr
    assert "HTTP 200" in r.stdout and "HTTP 201" in r.stdout          # doublon ignoré, puis créé avec "doublons"
    titres = [t["titre"] for t in boite(hote)]
    assert "Réunion #3 !urgent demain" in titres and "Acheter du pain" in titres
    assert len(titres) == 5                                             # 6 captures (dont le doublon voulu), une triée



def test_capturer_arguments_et_entree_standard(hote):
    script = str(DOSSIER / "inbox_capturer.py")
    r = lancer(hote, sys.executable, script, "Appeler Paul demain !high")
    assert r.returncode == 0, r.stderr
    r = lancer(hote, sys.executable, script, entree="Arroser les plantes\nRelire le devis\n")
    assert r.returncode == 0 and r.stdout.count("📥") == 2
    assert sorted(t["titre"] for t in boite(hote)) == ["Appeler Paul", "Arroser les plantes", "Relire le devis"]
    again = lancer(hote, sys.executable, script, "Arroser les plantes")
    assert again.returncode == 0 and "Déjà dans la boîte" in again.stdout
    assert lancer(hote, sys.executable, script, "--doublons", "Arroser les plantes").stdout.count("📥") == 1


def test_capturer_litteral_et_erreurs(hote):
    script = str(DOSSIER / "inbox_capturer.py")
    lancer(hote, sys.executable, script, "--litteral", "Réunion #3 !urgent")
    assert boite(hote)[0]["titre"] == "Réunion #3 !urgent"
    assert lancer(hote, sys.executable, script, "   ").returncode == 2
    assert lancer(hote, sys.executable, script, "x", env={"TODO_SERVER_TOKEN": "mauvais"}).returncode == 1
    r = lancer(hote, sys.executable, script, "x", env={"TODO_CLIENT_URL": "http://127.0.0.1:9"})
    assert r.returncode == 1 and "injoignable" in r.stderr


def test_client_python_visite(hote):
    r = lancer(hote, sys.executable, str(DOSSIER / "client_python.py"))
    assert r.returncode == 0, r.stderr
    assert "refusé comme prévu : HTTP 412 precondition_failed (conflit : True)" in r.stdout
    assert "progression : {'faits': 1, 'total': 4}" in r.stdout
    assert hote.todo("list", "--format", "json").json() == []           # le ménage final ne laisse rien
