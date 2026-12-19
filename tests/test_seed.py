"""`todo admin seed` : profils realistic et minimal, reproductibilité, cohérence des données générées."""
import json

import pytest

from outils import jour

pytest.importorskip("faker")


def _generer(todo, *args):
    r = todo("admin", "seed", *args)
    assert r.code == 0, r.texte
    return r


def _toutes(todo):
    """Liste (à faire et terminées) et archive, en JSON."""
    liste = todo("list", "--with-waiting", "--limit", "0", "--format", "json").json()
    archive = todo("archive", "list", "--format", "json").json()
    return liste, archive


def test_realistic_par_defaut_couvre_toutes_les_fonctions(todo):
    r = _generer(todo, "300", "--seed", "7", "--format", "json")
    bilan = json.loads(r.out)
    assert bilan["profile"] == "realistic" and bilan["counts"]["total"] == 300
    for cle in ("done", "archived", "overdue", "blocked", "with_dependencies", "recurring", "started", "waiting", "inbox",
                "from_mail", "worker", "with_notes", "with_steps", "with_versions",
                "doing", "paused", "cancelled", "with_estimate", "with_time", "with_remaining"):
        assert bilan["counts"][cle] > 0, cle
    assert bilan["counts"]["with_attachments"] == 0          # seulement avec --attachments
    liste, archive = _toutes(todo)
    assert len(liste) + len(archive) == 300
    assert len(archive) == bilan["counts"]["archived"]


def test_meme_graine_memes_taches(tmp_path):
    from outils import Todo
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a, b = Todo(tmp_path / "a"), Todo(tmp_path / "b")
    _generer(a, "40", "--seed", "123")
    _generer(b, "40", "--seed", "123")
    cle = lambda t: (t["id"], t["titre"], t["date_echeance"], t["tags"], t["apres"], len(t["notes"]), len(t["etapes"]))  # noqa: E731
    la, aa = _toutes(a)
    lb, ab = _toutes(b)
    assert sorted(map(str, map(cle, la))) == sorted(map(str, map(cle, lb)))
    assert [t["id"] for t in aa] == [t["id"] for t in ab]


def test_coherence_des_donnees(todo):
    _generer(todo, "400", "--seed", "99")
    liste, archive = _toutes(todo)
    toutes = {t["id"]: t for t in liste + archive}
    for t in toutes.values():
        terminee = t["statut"] == "TERMINE"
        for d in t["apres"]:
            assert d in toutes, "dépendance vers une tâche inconnue"
            assert toutes[d]["date_creation"] <= t["date_creation"], "dépendance vers une tâche plus récente"
            if terminee:
                assert toutes[d]["statut"] == "TERMINE"
        if terminee:
            assert t["date_creation"] <= t["date_terminee"]
            if t["demarree"]:
                assert t["date_creation"] <= t["demarree"] <= t["date_terminee"]
            assert t["etat"] == "cancelled" or all(e["fait"] for e in t["etapes"])
        if t["recurrence"]:
            assert t["date_echeance"] and not terminee
        if t["date_debut"] and t["date_echeance"]:
            assert t["date_debut"] <= t["date_echeance"]
        for n in t["notes"]:
            assert t["date_creation"] <= n["date"]
        if t.get("date_archivage"):
            assert t["date_terminee"] <= t["date_archivage"]
        # états (4.64.0) : accordés au statut ; transitions datées, dans l'ordre, enchaînées, terminant sur l'état
        assert t["etat"] in (("done", "cancelled") if terminee else ("todo", "doing", "paused"))
        assert bool(t["demarree"]) == (t["etat"] in ("doing", "paused")) or terminee
        tr = t["transitions"]
        assert [x["instant"] for x in tr] == sorted(x["instant"] for x in tr)
        assert all(a["vers"] == b["de"] for a, b in zip(tr, tr[1:]))
        if tr:
            assert tr[-1]["vers"] == t["etat"] and t["date_creation"] <= tr[0]["instant"]
        # temps de travail : entrées entre la création et la fermeture (ou maintenant), reste daté dans l'ordre
        fin = (t["date_terminee"] or "9999")[:10]
        assert all(t["date_creation"][:10] <= e["date"] <= fin and e["minutes"] > 0 for e in t["temps"])
        historique = t["reste_historique"]
        assert [h["instant"] for h in historique] == sorted(h["instant"] for h in historique)
        assert (t["reste"] is None) == (not historique) and (not historique or t["reste"] == historique[-1]["minutes"])
        if t["etat"] == "done" and historique:
            assert t["reste"] == 0
        if t["recurrence"] or "inbox" in t["tags"]:
            assert not t["temps"] and t["estimation"] is None
    # admin doctor ne trouve rien à redire
    r = todo("admin", "doctor")
    assert r.code == 0, r.texte


def test_les_rapports_ne_sont_plus_vides(todo):
    _generer(todo, "300", "--seed", "5")
    for rapport in ("blocked", "steps", "active"):
        r = todo("report", rapport, "--format", "json")
        assert r.code == 0 and r.json(), rapport
    # états et temps de travail (4.64.0)
    assert todo("report", "paused", "--format", "json").json()["total"] > 0
    assert todo("report", "done", "--cancelled", "--since", "90d", "--format", "json").json()["total"] > 0
    assert todo("report", "estimates", "--since", "90d", "--format", "json").json()["mesurees"] > 0
    assert todo("report", "time", "--since", "90d", "--format", "json").json()["total_minutes"] > 0
    assert todo("report", "load", "--format", "json").json()["reste_minutes"] > 0
    assert any(p["reste_minutes"] for p in todo("report", "burndown", "--format", "json").json()["points"])
    cycle = todo("report", "cycle", "--since", "90d", "--with-archive", "--format", "json").json()
    assert any(x["suspendu_minutes"] for x in cycle["taches"])
    r = todo("report", "done", "--since", jour(-90), "--format", "json")
    assert r.code == 0 and r.json()
    assert todo("inbox", "list", "--format", "json").json()


def test_boite_et_courriels(todo):
    _generer(todo, "300", "--seed", "11")
    boite = todo("inbox", "list", "--format", "json").json()
    assert boite and all("inbox" in t["tags"] for t in boite)
    assert any(t.get("source", {}).get("type") == "mail" for t in boite)


def test_historique_des_versions(todo):
    _generer(todo, "200", "--seed", "3")
    liste, _ = _toutes(todo)
    plusieurs = [t for t in liste if t["rev"] >= 2]
    assert plusieurs
    r = todo("task", "history", plusieurs[0]["id"][:8], "--format", "json")
    assert r.code == 0 and len(r.json()["versions"]) >= 2


def test_pieces_jointes_avec_option(todo):
    r = _generer(todo, "300", "--seed", "8", "--attachments", "--format", "json")
    assert json.loads(r.out)["counts"]["with_attachments"] > 0
    assert todo("attachment", "check").code == 0
    liste, _ = _toutes(todo)
    avec = [t for t in liste if t["pieces_jointes"]]
    assert avec
    p = avec[0]["pieces_jointes"][0]
    assert (todo.db_dir / "attachments" / avec[0]["id"] / p["nom"]).stat().st_size == p["taille"]


def test_minimal_comme_avant(todo):
    r = _generer(todo, "20", "--profile", "minimal")
    assert "20 tâches factices ajoutées" in r.sortie
    liste, archive = _toutes(todo)
    assert len(liste) == 20 and not archive
    assert all(t["statut"] == "A FAIRE" and not t["notes"] and not t["etapes"] and not t["apres"] for t in liste)


def test_dry_run_n_ecrit_rien(todo):
    r = _generer(todo, "50", "--dry-run")
    assert "Aperçu" in r.sortie
    assert todo("list", "--with-waiting", "--limit", "0", "--format", "json").json() == []


@pytest.mark.parametrize("nombre", ["0", "-3", "abc"])
def test_nombre_invalide(todo, nombre):
    r = todo("admin", "seed", nombre)
    assert r.code == 2
    assert "validée" not in r.texte


def test_projet_choisi_par_p(todo):
    assert todo("project", "create", "essai").code == 0
    _generer(todo, "10", "-p", "essai", "--seed", "1")
    assert todo("list", "--with-waiting", "--limit", "0", "--format", "json").json() == []
    assert len(todo("list", "--with-waiting", "--limit", "0", "-p", "essai", "--format", "json").json()) + \
        len(todo("archive", "list", "-p", "essai", "--format", "json").json()) == 10


def test_pages_web_sur_une_base_generee(todo, monkeypatch):
    pytest.importorskip("flask")
    import os

    from test_web import JETON, Navigateur
    from todo_cli import serveur
    _generer(todo, "150", "--seed", "21", "--attachments")
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("time.sleep", lambda _: None)
    nav = Navigateur(serveur.creer_application(token=JETON), todo).connecter()
    for url in ("/", "/agenda", "/inbox", "/archive", "/stats", "/views"):
        assert nav.get(url).status_code == 200, url
    liste, _ = _toutes(todo)
    riche = max(liste, key=lambda t: len(t["notes"]) + len(t["etapes"]) + len(t["apres"]) + len(t["pieces_jointes"]))
    assert nav.get(f"/tasks/{riche['id']}").status_code == 200
