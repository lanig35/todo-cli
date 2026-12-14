"""examples/perf/mesurer_web.py : mesure les pages d'un vrai serveur, enregistre une référence et s'y compare."""
import json
import os
import subprocess
import sys

import pytest

from outils import RACINE
from test_tui import JETON, hote  # noqa: F401  (fixture : serveur réel dans un fil)

pytest.importorskip("requests")
SCRIPT = str(RACINE / "examples" / "perf" / "mesurer_web.py")


def lancer(hote, *args, jeton=JETON):
    env = {**os.environ, "TODO_SERVER_TOKEN": jeton}
    return subprocess.run([sys.executable, SCRIPT, "--url", hote.url, "--repetitions", "1", *args],
                          capture_output=True, text=True, env=env, timeout=120)


def test_mesure_enregistre_puis_compare(hote, tmp_path):
    hote.todo("add", "Une tâche")
    reference = tmp_path / "avant.json"
    r = lancer(hote, "--pages", "/", "/stats", "--enregistrer", str(reference))
    assert r.returncode == 0, r.stderr
    resultats = json.loads(reference.read_text())["pages"]
    assert [p["page"] for p in resultats] == ["/", "/stats"]
    stats = resultats[1]
    assert stats["appels"] == 3 and {d["commande"] for d in stats["detail"]} == {"report stats", "list", "archive list"}
    assert stats["mediane_ms"] > 0
    r = lancer(hote, "--pages", "/stats", "--comparer", str(reference))
    assert r.returncode == 0, r.stderr
    assert "avant" in r.stdout and "%" in r.stdout


def test_jeton_refuse(hote):
    r = lancer(hote, "--pages", "/", jeton="mauvais")
    assert r.returncode != 0 and "jeton invalide" in r.stderr
