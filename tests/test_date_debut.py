"""Date de début (`--wait`, champ `date_debut`, 4.22.0) : une tâche à faire reste masquée de `list`, `next`, des rappels et de
l'agenda jusqu'à cette date ; `list --waiting` / `--with-waiting` la montrent. CLI, récurrences, lots, échange, doctor, API et web."""
import html
import json
import os
import re
import sys

import pytest

from outils import RACINE, jour


def titres(r):
    return [t["titre"] for t in r.json()]


def ajouter(todo, titre, *options):
    r = todo("add", titre, "--literal", *options)
    assert r.code == 0, r.texte
    return r


def ident(todo, titre):
    return [t for t in todo("list", "--with-waiting", "--format", "json").json() if t["titre"] == titre][0]["id"]


# ---------------------------------------------------------------- saisie
def test_add_wait_masque_la_tache(todo):
    r = ajouter(todo, "Passeport", "--wait", "+6m")
    assert "Masquée jusqu'au" in r.texte
    ajouter(todo, "Visible")
    assert titres(todo("list", "--format", "json")) == ["Visible"]
    assert titres(todo("list", "--waiting", "--format", "json")) == ["Passeport"]
    assert sorted(titres(todo("list", "--with-waiting", "--format", "json"))) == ["Passeport", "Visible"]


def test_date_normalisee_et_exposee(todo):
    ajouter(todo, "A", "--wait", "+3d")
    t = todo("list", "--waiting", "--format", "json").json()[0]
    assert t["date_debut"] == jour(3)
    assert todo("list", "--format", "json").json() == []
    assert ["debut", jour(3)] in [l.split("\t") for l in todo("show", t["id"], "--format", "plain").out.splitlines()]
    assert "Début" in todo("show", t["id"]).texte and "masquée jusque-là" in todo("show", t["id"]).texte


def test_sans_date_de_debut_le_champ_est_null(todo):
    ajouter(todo, "A")
    assert todo("list", "--format", "json").json()[0]["date_debut"] is None


@pytest.mark.parametrize("debut", [jour(0), jour(-3)])
def test_date_atteinte_ou_passee_tache_visible(todo, debut):
    ajouter(todo, "A", "--wait", debut)
    assert titres(todo("list", "--format", "json")) == ["A"]
    assert todo("list", "--waiting", "--format", "json").json() == []


def test_date_invalide_refusee(todo):
    r = todo("add", "A", "--wait", "bientôt")
    assert r.code == 1 and "Date de début non reconnue" in r.texte
    assert todo("list", "--with-waiting", "--format", "json").json() == []


def test_debut_apres_echeance_refuse(todo):
    r = todo("add", "A", "--wait", "+5d", "--due", "+2d")
    assert r.code == 1 and "postérieure à l'échéance" in r.texte
    assert todo("list", "--with-waiting", "--format", "json").json() == []


def test_debut_egal_echeance_accepte(todo):
    ajouter(todo, "A", "--wait", "+2d", "--due", "+2d")
    assert titres(todo("list", "--waiting", "--format", "json")) == ["A"]


# ---------------------------------------------------------------- modification
def test_edit_wait_pose_puis_retire(todo):
    ajouter(todo, "A")
    id_ = ident(todo, "A")
    r = todo("task", "edit", id_, "--wait", "+1w")
    assert r.code == 0 and "date de début" in r.texte
    assert todo("list", "--format", "json").json() == []
    assert todo("task", "edit", id_, "--wait", "none").code == 0
    assert todo("list", "--format", "json").json()[0]["date_debut"] is None


def test_edit_echeance_avant_debut_refusee(todo):
    ajouter(todo, "A", "--wait", "+10d", "--due", "+20d")
    id_ = ident(todo, "A")
    r = todo("task", "edit", id_, "--due", "+5d")
    assert r.code == 1 and "postérieure à l'échéance" in r.texte
    assert todo("list", "--waiting", "--format", "json").json()[0]["date_echeance"] == jour(20)


def test_edit_autre_champ_ne_verifie_pas_les_dates(todo):
    todo.seed(dict(cle="aaaa0001", titre="Incohérente", echeance=jour(2), debut=jour(5)))     # reçue telle quelle (synchro…)
    assert todo("task", "edit", "aaaa0001", "--title", "Renommée").code == 0


def test_postpone_avant_debut_refuse(todo):
    ajouter(todo, "A", "--wait", "+10d", "--due", "+20d")
    r = todo("task", "postpone", ident(todo, "A"), "--to", jour(3))
    assert r.code == 1 and "postérieure à l'échéance" in r.texte


def test_edit_wait_date_invalide(todo):
    ajouter(todo, "A")
    r = todo("task", "edit", ident(todo, "A"), "--wait", "jamais")
    assert r.code == 1 and "Date de début non reconnue" in r.texte


# ---------------------------------------------------------------- affichage
def test_list_texte_signale_les_masquees(todo):
    ajouter(todo, "Visible")
    ajouter(todo, "Cachée", "--wait", "+1m")
    r = todo("list")
    assert "Cachée" not in r.texte and "1 tâche(s) masquée(s)" in r.texte and "--waiting" in r.texte
    r = todo("list", "--waiting")
    assert "Cachée" in r.texte and "💤 dès le " in r.texte and "masquée(s)" not in r.texte


def test_list_vide_signale_les_masquees(todo):
    ajouter(todo, "Cachée", "--wait", "+1m")
    r = todo("list")
    assert "Aucune tâche" in r.texte and "1 tâche(s) masquée(s)" in r.texte


def test_colonne_wait(todo):
    ajouter(todo, "A", "--wait", "+2d")
    lignes = todo("list", "--waiting", "--format", "plain", "--columns", "id,wait,title").out.splitlines()
    assert lignes[0].split("\t")[1:] == [jour(2), "A"]


def test_terminee_jamais_masquee(todo):
    todo.seed(dict(cle="aaaa0001", titre="Finie", statut="TERMINE", terminee="2026-01-02 10:00", debut=jour(30)))
    assert titres(todo("list", "--status", "done", "--format", "json")) == ["Finie"]


def test_next_ignore_les_masquees(todo):
    todo.seed(dict(cle="aaaa0001", titre="Urgente cachée", priorite="high", echeance=jour(10), debut=jour(5)),
              dict(cle="aaaa0002", titre="Ordinaire", priorite="low"))
    assert [t["titre"] for t in todo("next", "--format", "json").json()] == ["Ordinaire"]


def test_rappel_et_agenda_ignorent_les_masquees(todo):
    todo.seed(dict(cle="aaaa0001", titre="Bientôt cachée", echeance=jour(3), debut=jour(2)),
              dict(cle="aaaa0002", titre="Bientôt visible", echeance=jour(3)))
    r = todo("reminder", "check", "--soon", "7")
    assert "Bientôt visible" in r.texte and "Bientôt cachée" not in r.texte
    r = todo("agenda")
    assert "Bientôt visible" in r.texte and "Bientôt cachée" not in r.texte


# ---------------------------------------------------------------- récurrences
def test_recurrence_garde_l_ecart(todo):
    todo.seed(dict(cle="aaaa0001", titre="Filtre", echeance=jour(1), debut=jour(-6), recurrence="1m"))
    assert todo("done", "aaaa0001").code == 0
    suivante = todo("list", "--with-waiting", "--status", "todo", "--format", "json").json()[0]
    from datetime import date
    echeance = date.fromisoformat(suivante["date_echeance"])
    assert date.fromisoformat(suivante["date_debut"]) == echeance.fromordinal(echeance.toordinal() - 7)
    assert todo("list", "--status", "todo", "--format", "json").json() == []      # la suivante est masquée jusqu'à son début


def test_recurrence_sans_debut(todo):
    todo.seed(dict(cle="aaaa0001", titre="Filtre", echeance=jour(1), recurrence="1w"))
    todo("done", "aaaa0001")
    assert todo("list", "--status", "todo", "--format", "json").json()[0]["date_debut"] is None


# ---------------------------------------------------------------- actions en lot
def test_lot_all_epargne_les_masquees(todo):
    ajouter(todo, "Visible")
    ajouter(todo, "Cachée", "--wait", "+1m")
    assert todo("done", "--all", "-y").code == 0
    restantes = todo("list", "--with-waiting", "--status", "todo", "--format", "json").json()
    assert [t["titre"] for t in restantes] == ["Cachée"]


def test_lot_waiting_et_with_waiting(todo):
    ajouter(todo, "Visible")
    ajouter(todo, "Cachée", "--wait", "+1m")
    assert todo("task", "edit", "--waiting", "--add-tag", "plus-tard", "-y").code == 0
    toutes = {t["titre"]: t for t in todo("list", "--with-waiting", "--format", "json").json()}
    assert toutes["Cachée"]["tags"] == ["plus-tard"] and toutes["Visible"]["tags"] == []
    assert todo("done", "--all", "--with-waiting", "-y").code == 0
    assert todo("list", "--with-waiting", "--status", "todo", "--format", "json").json() == []


def test_waiting_et_with_waiting_exclusifs(todo):
    assert todo("list", "--waiting", "--with-waiting").code == 2


# ---------------------------------------------------------------- échange et diagnostic
def test_export_import(todo, tmp_path):
    ajouter(todo, "A", "--wait", "+2w")
    fichier = tmp_path / "export.json"
    fichier.write_text(todo("data", "export").out, encoding="utf-8")
    assert json.loads(fichier.read_text())["taches"][0]["date_debut"] == jour(14)
    from outils import Todo
    (tmp_path / "autre").mkdir()
    autre = Todo(tmp_path / "autre")
    assert autre("data", "import", str(fichier)).code == 0
    assert autre("list", "--waiting", "--format", "json").json()[0]["date_debut"] == jour(14)


def test_import_date_invalide_refusee(todo, tmp_path):
    fichier = tmp_path / "import.json"
    fichier.write_text(json.dumps({"format": "todo-cli", "version": 1, "taches": [{"titre": "A", "date_debut": "demain"}]}),
                       encoding="utf-8")
    r = todo("data", "import", str(fichier))
    assert "date de début invalide" in r.texte


def test_doctor_signale_debut_apres_echeance(todo):
    todo.seed(dict(cle="aaaa0001", titre="Incohérente", echeance=jour(2), debut=jour(5)))
    r = todo("admin", "doctor")
    assert "postérieure à l'échéance" in r.texte


# ---------------------------------------------------------------- API et web
@pytest.fixture
def app(todo, monkeypatch):
    pytest.importorskip("flask")
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    sys.path.insert(0, str(RACINE))
    from todo_cli import serveur
    return serveur


def test_api(app, todo):
    c = app.creer_application(token="jeton", delai=30).test_client()
    h = {"Authorization": "Bearer jeton"}
    P = app.PREFIXE
    r = c.post(P + "/tasks", json={"titre": "Passeport", "date_debut": "+6m", "date_echeance": "+7m"}, headers=h)
    assert r.status_code == 201, r.get_json()
    t = r.get_json()["tasks"][0]
    assert t["date_debut"] is not None
    def liste(params=""):
        return [x["titre"] for x in c.get(P + "/tasks" + params, headers=h).get_json()["tasks"]]
    assert liste() == []
    assert liste("?waiting=1") == ["Passeport"] and liste("?with_waiting=true") == ["Passeport"]
    etag = c.get(P + f"/tasks/{t['id']}", headers=h).headers["ETag"]
    r = c.patch(P + f"/tasks/{t['id']}", json={"date_debut": None}, headers={**h, "If-Match": etag})
    assert r.status_code == 200, r.get_json()
    assert liste() == ["Passeport"]
    r = c.post(P + "/tasks", json={"titre": "Incohérente", "date_debut": "+5d", "date_echeance": "+1d"}, headers=h)
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "wait_after_due"


def test_web(app, todo, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    c = app.creer_application(token="jeton-web").test_client()

    def csrf(url="/"):
        return re.search(r'name="csrf" value="([^"]+)"', c.get(url).text).group(1)
    assert c.post("/login", data={"jeton": "jeton-web", "csrf": csrf("/login")}).status_code == 302
    c.post("/tasks", data={"titre": "Cachée", "date_debut": "+1m", "csrf": csrf()})
    c.post("/tasks", data={"titre": "Visible", "csrf": csrf()})
    assert "Cachée" not in c.get("/").text
    page = c.get("/?status=waiting").text
    assert "Cachée" in page and "Visible" not in page and '<use href="#i-masquee">' in page   # 💤 avant 4.40.0
    id_ = ident(todo, "Cachée")
    fiche = c.get(f"/tasks/{id_}").text
    assert "Masquée jusqu&#39;au" in fiche or "Masquée jusqu'au" in fiche
    etag = html.unescape(re.search(r'name="etag" value="([^"]+)"', fiche).group(1))
    c.post(f"/tasks/{id_}/edit", data={"titre": "Cachée", "priorite": "medium", "date_debut": "", "etag": etag, "csrf": csrf()})
    assert "Cachée" in c.get("/").text
