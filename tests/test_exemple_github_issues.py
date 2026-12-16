"""examples/hooks/github-issues.sh contre un vrai serveur, avec un faux `gh` (le filtre --jq passe par le vrai jq)."""
import json
import os
import shutil
import subprocess

import pytest

from outils import RACINE
from test_tui import hote  # noqa: F401  (fixture : serveur réel dans un fil)

SCRIPT = RACINE / "examples" / "hooks" / "github-issues.sh"
SECRET = "secret-github"

pytestmark = pytest.mark.skipif(not (shutil.which("jq") and shutil.which("curl") and shutil.which("flock")),
                                reason="jq, curl ou flock absent")

FAUX_GH = r"""#!/bin/sh
# Faux gh : note le chemin demandé, rend les issues de $FAUX_ISSUES passées par le filtre --jq (jq -r, comme gh).
[ "$1 $2" = "api --paginate" ] || { echo "appel inattendu : $*" >&2; exit 3; }
printf '%s\n' "$3" >> "$FAUX_LOG"
[ -n "${FAUX_ECHEC:-}" ] && { echo "HTTP 502: Bad Gateway" >&2; exit 1; }
filtre=; while [ $# -gt 0 ]; do [ "$1" = --jq ] && filtre=$2; shift; done
exec jq -r "$filtre" "$FAUX_ISSUES"
"""


def issue(numero, titre, etat="open", labels=(), maj="2026-12-15T10:00:00Z", pr=False, corps=None):
    i = {"number": numero, "title": titre, "state": etat, "html_url": f"https://github.com/o/r/issues/{numero}",
         "labels": [{"name": n} for n in labels], "updated_at": maj, "body": corps}
    if pr:
        i["pull_request"] = {"url": "…"}
    return i


@pytest.fixture
def github(hote, tmp_path, monkeypatch):  # noqa: F811
    assert hote.todo("project", "create", "dev").code == 0
    monkeypatch.setenv("TODO_INBOUND_SOURCES", "github=dev")
    monkeypatch.setenv("TODO_INBOUND_SECRET_GITHUB", SECRET)          # lu par le serveur, dans ce processus
    gh = tmp_path / "gh"
    gh.write_text(FAUX_GH)
    gh.chmod(0o755)

    class G:
        etat = tmp_path / "etat" / "o-r.since"
        log = tmp_path / "gh.log"

        def issues(self, *liste):
            (tmp_path / "issues.json").write_text(json.dumps(list(liste)))

        def lancer(self, *args, **env):
            e = {**os.environ, "GH": str(gh), "FAUX_ISSUES": str(tmp_path / "issues.json"), "FAUX_LOG": str(self.log),
                 "GITHUB_REPO": "o/r", "TODO_URL": hote.url, "GITHUB_STATE_FILE": str(self.etat), **env}
            return subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=e, timeout=120)

        def taches(self):
            return {t["titre"]: t for t in hote.todo("list", "-p", "dev", "--format", "json").json()}

        def appels(self):
            return self.log.read_text().splitlines()
    return G()


def test_premier_passage_puis_changements(github):
    github.issues(issue(1, "Le menu déborde", labels=["bug"]), issue(2, "Vieille issue", "closed"),
                  issue(3, "Une PR", pr=True))
    r = github.lancer()
    assert r.returncode == 0, r.stderr
    assert "3 issue(s)" not in r.stdout and "2 issue(s) : 1 créée(s)" in r.stdout and "1 ignorée(s)" in r.stdout
    taches = github.taches()
    assert list(taches) == ["#1 Le menu déborde"]                        # la PR écartée, l'issue fermée pas créée
    assert sorted(taches["#1 Le menu déborde"]["tags"]) == ["bug", "github"]
    assert "since=" not in github.appels()[0] and "state=all" in github.appels()[0]   # GitHub ne rend rien pour since=1970…
    reprise = github.etat.read_text().strip()
    assert reprise.endswith("Z") and reprise != "1970-01-01T00:00:00Z"

    github.issues(issue(1, "Le menu déborde", "closed", labels=["bug", "web"], maj="2026-12-15T11:00:00Z"))
    r = github.lancer()
    assert r.returncode == 0 and "1 mise(s) à jour" in r.stdout
    assert f"since={reprise}" in github.appels()[1]                      # reprend au passage précédent
    t = github.taches()["#1 Le menu déborde"]
    assert t["statut"] == "TERMINE" and "web" in t["tags"]

    assert "1 inchangée(s)" in github.lancer().stdout                    # même état renvoyé : rien


def test_full_et_dry_run(github):
    github.issues(issue(5, "Essai", corps="Le détail"))
    r = github.lancer("--dry-run", GITHUB_WITH_BODY="1")
    assert r.returncode == 0 and github.taches() == {}, r.stderr
    envoye = json.loads(r.stdout)
    assert envoye == {"id": "github:o/r#5", "title": "#5 Essai", "state": "open", "url": "https://github.com/o/r/issues/5",
                      "tags": [], "description": "Le détail", "updated": "2026-12-15T10:00:00Z"}
    assert not github.etat.exists()
    github.etat.parent.mkdir(parents=True, exist_ok=True)
    github.etat.write_text("2026-12-01T00:00:00Z\n")
    github.lancer("--full", GITHUB_QUERY="labels=bug")
    assert "since=" not in github.appels()[-1] and github.appels()[-1].count("&labels=bug") == 1


def test_mauvais_secret_ou_github_en_panne_la_reprise_n_avance_pas(github):
    github.issues(issue(1, "A"))
    r = github.lancer(TODO_INBOUND_SECRET_GITHUB="autre")
    assert r.returncode == 1 and "HTTP 401" in r.stderr and not github.etat.exists()
    r = github.lancer(FAUX_ECHEC="1")
    assert r.returncode == 1 and "502" in r.stderr and not github.etat.exists()
    r = github.lancer(TODO_URL="http://127.0.0.1:9")
    assert r.returncode == 1 and "injoignable" in r.stderr and not github.etat.exists()
    assert github.taches() == {}


def test_une_issue_refusee_ne_bloque_pas_les_autres(github):
    github.issues(issue(1, "x" * 600), issue(2, "Correcte"))
    r = github.lancer()
    assert r.returncode == 0 and "1 refusée(s)" in r.stdout and "HTTP 422" in r.stderr
    assert list(github.taches()) == ["#2 Correcte"]
    assert github.etat.exists()


def test_reglages_manquants(github):
    assert github.lancer(GITHUB_REPO="sans-barre").returncode == 2
    assert github.lancer(TODO_INBOUND_SECRET_GITHUB="").returncode == 2
    assert github.lancer(TODO_HOOK_SOURCE="Mauvais Nom").returncode == 2
    assert github.lancer("--inconnue").returncode == 2


def test_secret_par_todo_hook_secret_et_autre_source(github, monkeypatch):
    monkeypatch.setenv("TODO_INBOUND_SOURCES", "github=dev, gitea-perso=dev")
    monkeypatch.setenv("TODO_INBOUND_SECRET_GITEA_PERSO", "s2")
    github.issues(issue(1, "A"))
    r = github.lancer(TODO_HOOK_SOURCE="gitea-perso", TODO_INBOUND_SECRET_GITHUB="", TODO_INBOUND_SECRET_GITEA_PERSO="s2")
    assert r.returncode == 0 and "1 créée(s)" in r.stdout, r.stderr
    github.issues(issue(2, "B"))
    r = github.lancer(TODO_HOOK_SECRET=SECRET, TODO_INBOUND_SECRET_GITHUB="")
    assert r.returncode == 0 and "1 créée(s)" in r.stdout
