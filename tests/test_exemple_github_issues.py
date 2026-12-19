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
case $3 in */fields*) donnees=$FAUX_CHAMPS ;; */items*) donnees=$FAUX_ELEMENTS ;; *) donnees=$FAUX_ISSUES ;; esac
filtre=; while [ $# -gt 0 ]; do [ "$1" = --jq ] && filtre=$2; shift; done
exec jq -r "$filtre" "$donnees"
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

        def tableau(self, *elements, champs=None):
            """Réponses de l'API REST des projets (format de la documentation GitHub)."""
            champs = champs if champs is not None else [
                {"id": 101, "name": "Title", "data_type": "title"},
                {"id": 456, "name": "Status", "data_type": "single_select",
                 "options": [{"id": "o1", "name": {"raw": n, "html": n}} for n in ("Backlog", "In progress", "Done")]}]
            (tmp_path / "champs.json").write_text(json.dumps(champs))
            (tmp_path / "elements.json").write_text(json.dumps(list(elements)))

        def lancer(self, *args, **env):
            e = {**os.environ, "GH": str(gh), "FAUX_ISSUES": str(tmp_path / "issues.json"), "FAUX_LOG": str(self.log),
                 "FAUX_CHAMPS": str(tmp_path / "champs.json"), "FAUX_ELEMENTS": str(tmp_path / "elements.json"),
                 "GITHUB_REPO": "o/r", "TODO_URL": hote.url, "GITHUB_STATE_FILE": str(self.etat), **env}
            return subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=e, timeout=120)

        def taches(self):
            return {t["titre"]: t for t in hote.todo("list", "-p", "dev", "--format", "json").json()}

        def fermees(self):
            return hote.todo("list", "-p", "dev", "--status", "done", "--format", "json").json()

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


# ---------------------------------------------------------------- mode tableau (GITHUB_PROJECT, 4.58.0)
def element(contenu, colonne=None, maj="2026-12-18T10:00:00Z", type_="Issue", depot="o/r", archive=None):
    contenu = {**contenu, "repository_url": f"https://api.github.com/repos/{depot}"}
    champs = [] if colonne is None else [
        {"id": 456, "name": "Status", "data_type": "single_select",
         "value": {"id": "x", "name": {"raw": colonne, "html": colonne}, "color": "BLUE"}}]
    return {"id": 9, "node_id": "PVTI_x", "content_type": type_, "content": contenu, "fields": champs,
            "created_at": maj, "updated_at": maj, "archived_at": archive}


def test_tableau_colonnes(github):
    github.tableau(
        element(issue(1, "En cours", maj="2026-12-15T10:00:00Z"), "In progress", maj="2026-12-18T09:00:00Z"),
        element(issue(2, "Au backlog"), "Backlog"),
        element(issue(3, "Sans colonne")),
        element(issue(4, "Autre dépôt"), "In progress", depot="o/autre"),
        element(issue(5, "Brouillon"), "In progress", type_="DraftIssue"),
        element(issue(6, "Archivé"), "In progress", archive="2026-12-01T00:00:00Z"))
    r = github.lancer("--dry-run", GITHUB_PROJECT="3")
    assert r.returncode == 0, r.stderr
    envois = {e["id"]: e for e in map(json.loads, r.stdout.splitlines())}
    assert set(envois) == {"github:o/r#1", "github:o/r#2", "github:o/r#3"}
    assert envois["github:o/r#1"]["started"] is True
    assert envois["github:o/r#1"]["updated"] == "2026-12-18T09:00:00Z"         # la colonne a bougé après l'issue
    assert envois["github:o/r#2"]["started"] is False
    assert "started" not in envois["github:o/r#3"]
    appels = github.appels()
    assert appels[0] == "users/o/projectsV2/3/fields?per_page=100"
    assert appels[1] == "users/o/projectsV2/3/items?per_page=100&fields=456"


def test_tableau_de_bout_en_bout(github):
    i = issue(1, "Le menu déborde")
    github.tableau(element(i, "Backlog"))
    assert "1 créée(s)" in github.lancer(GITHUB_PROJECT="3").stdout
    assert not github.taches()["#1 Le menu déborde"].get("demarree")
    github.tableau(element(i, "In progress", maj="2026-12-18T11:00:00Z"))
    assert "1 mise(s) à jour" in github.lancer(GITHUB_PROJECT="3").stdout
    assert github.taches()["#1 Le menu déborde"].get("demarree")
    assert "1 inchangée(s)" in github.lancer(GITHUB_PROJECT="3").stdout        # tout relu, rien de neuf
    github.tableau(element(i, "Done", maj="2026-12-18T12:00:00Z"))
    github.lancer(GITHUB_PROJECT="3")
    t = github.taches()["#1 Le menu déborde"]
    assert not t.get("demarree") and t["statut"] == "A FAIRE"                  # arrêtée, pas terminée (issue ouverte)


def test_tableau_colonnes_choisies_et_organisation(github):
    github.tableau(element(issue(1, "A"), "Doing"), element(issue(2, "B"), "In progress"),
                   champs=[{"id": 77, "name": "Étape", "data_type": "single_select"}])
    r = github.lancer("--dry-run", GITHUB_PROJECT="12", GITHUB_PROJECT_KIND="orgs", GITHUB_PROJECT_OWNER="acme",
                      GITHUB_STATUS_FIELD="Étape", GITHUB_STARTED_STATUSES="doing, Review")
    assert r.returncode == 0, r.stderr
    assert github.appels()[0].startswith("orgs/acme/projectsV2/12/fields")
    assert "fields=77" in github.appels()[1]
    envois = [json.loads(ligne) for ligne in r.stdout.splitlines()]
    assert [e.get("started") for e in envois] == [None, None]                  # pas de champ « Étape » dans les éléments


def test_tableau_champ_renomme(github):
    i = issue(1, "A")
    el = element(i, "Doing")
    el["fields"][0]["name"] = "Étape"
    github.tableau(el, champs=[{"id": 456, "name": "Étape", "data_type": "single_select"}])
    r = github.lancer("--dry-run", GITHUB_PROJECT="3", GITHUB_STATUS_FIELD="Étape", GITHUB_STARTED_STATUSES="doing")
    assert json.loads(r.stdout)["started"] is True


def test_tableau_erreurs(github):
    github.tableau(champs=[{"id": 1, "name": "Title"}, {"id": 2, "name": "Priority"}])
    r = github.lancer(GITHUB_PROJECT="3")
    assert r.returncode == 2 and "Title,Priority" in r.stderr
    assert github.lancer(GITHUB_PROJECT="trois").returncode == 2
    assert github.lancer(GITHUB_PROJECT="3", GITHUB_PROJECT_KIND="equipe").returncode == 2
    r = github.lancer(GITHUB_PROJECT="3", FAUX_ECHEC="1")
    assert r.returncode == 1 and "read:project" in r.stderr


# ---------------------------------------------------------------- fermée « not planned » : annulée (4.66.0)
def test_fermee_not_planned_annule_la_tache(github):
    def fermee(numero, raison, maj):
        return {**issue(numero, f"Issue {numero}", "closed", maj=maj), "state_reason": raison}
    github.issues(issue(1, "Issue 1"), issue(2, "Issue 2"), issue(3, "Issue 3"))
    assert github.lancer().returncode == 0
    github.issues(fermee(1, "not_planned", "2026-12-15T11:00:00Z"), fermee(2, "completed", "2026-12-15T11:00:00Z"),
                  fermee(3, "duplicate", "2026-12-15T11:00:00Z"))
    r = github.lancer("--dry-run")
    assert [json.loads(x)["state"] for x in r.stdout.splitlines()] == ["cancelled", "closed", "cancelled"]
    assert github.lancer().returncode == 0
    etats = {titre: t["etat"] for titre, t in github.taches().items()}
    etats.update({t["titre"]: t["etat"] for t in github.fermees()})
    assert etats == {"#1 Issue 1": "cancelled", "#2 Issue 2": "done", "#3 Issue 3": "cancelled"}


def test_raisons_d_annulation_reglables(github):
    github.issues({**issue(1, "Issue 1", "closed"), "state_reason": "not_planned"})
    r = github.lancer("--dry-run", GITHUB_CANCELLED_REASONS="")
    assert json.loads(r.stdout)["state"] == "closed"                     # vide : toujours terminer (comme avant 4.66.0)
    r = github.lancer("--dry-run", GITHUB_CANCELLED_REASONS="duplicate")
    assert json.loads(r.stdout)["state"] == "closed"
    r = github.lancer("--dry-run", GITHUB_CANCELLED_REASONS="not planned")
    assert r.returncode == 2 and "GITHUB_CANCELLED_REASONS" in r.stderr + r.stdout
