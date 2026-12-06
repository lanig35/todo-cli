"""Champ `source` : l'origine d'un courriel reçu (expéditeur, adresse, date d'envoi, Message-ID), hors de la description."""
import json
from datetime import datetime, timezone

import pytest

from test_boite_courriel import courriel, seule
from test_boite_imap import imap  # noqa: F401  (fixture : faux serveur IMAP)
from test_web import web  # noqa: F401  (fixture : navigateur de test connecté)
from todo_cli import echange, sources, tui
from todo_cli.stockage import _normaliser_tache


def recue(todo, **kw):
    assert todo("inbox", "mail", entree=courriel(**kw)).code == 0
    return seule(todo)


# ---------------------------------------------------------------- création
def test_source_nom_adresse_message_id(todo):
    t = recue(todo, corps="Pour signer les papiers")
    assert t["source"] == {"type": "mail", "de": "Paul Durand", "adresse": "paul@example.org", "message_id": "<m1@example.org>"}
    assert t["description"] == "Pour signer les papiers"            # plus d'« De : » dans la description


def test_source_adresse_seule(todo):
    t = recue(todo, de="paul@example.org")
    assert t["source"]["adresse"] == "paul@example.org" and "de" not in t["source"]


def test_source_date_sans_fuseau_gardee_telle_quelle(todo):
    t = recue(todo, extra={"Date": "Sat, 05 Dec 2026 14:02:00 -0000"})
    assert t["source"]["date"] == "2026-12-05 14:02"


def test_source_date_avec_fuseau_en_heure_locale(todo):
    t = recue(todo, extra={"Date": "Sat, 05 Dec 2026 14:02:00 +0000"})
    attendu = datetime(2026, 12, 5, 14, 2, tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    assert t["source"]["date"] == attendu


def test_source_date_illisible_ignoree(todo):
    t = recue(todo, extra={"Date": "pas une date"})
    assert "date" not in t["source"]


def test_corps_vide_description_vide(todo):
    t = recue(todo, objet="Juste un objet", corps="")
    assert t["description"] == "" and t["source"]["de"] == "Paul Durand"


def test_tache_ordinaire_sans_source(todo):
    todo("add", "Ordinaire")
    assert "source" not in todo.une("Ordinaire")
    todo("inbox", "add", entree="Idée\n")
    assert "source" not in todo.une("Idée")


def test_dry_run_montre_la_source(todo):
    r = todo("inbox", "mail", "--dry-run", "--format", "json", entree=courriel("Sujet", "Corps"))
    assert r.json()["taches"][0]["source"]["adresse"] == "paul@example.org"
    assert todo("list", "--format", "json").json() == []


def test_message_deja_recu_toujours_ignore(todo):
    recue(todo)
    assert todo("inbox", "mail", entree=courriel()).code == 0
    assert len(todo("list", "--format", "json").json()) == 1


# ---------------------------------------------------------------- affichage
def test_show_affiche_la_source(todo):
    t = recue(todo, extra={"Date": "Sat, 05 Dec 2026 14:02:00 -0000"})
    sortie = todo("show", t["id"][:8]).sortie
    assert "Source" in sortie and "courriel de Paul Durand <paul@example.org>, envoyé le 2026-12-05 14:02" in sortie
    assert "Message-ID" in sortie and "<m1@example.org>" in sortie
    assert "De :" not in sortie


def test_show_sans_source_n_affiche_rien(todo):
    todo("add", "Ordinaire")
    assert "Source" not in todo("show", todo.id_de("Ordinaire")).sortie


def test_json_de_show_porte_la_source(todo):
    t = recue(todo)
    assert todo("show", t["id"][:8], "--format", "json").json()["source"]["de"] == "Paul Durand"


def test_libelle():
    assert sources.libelle({"de": "Paul", "adresse": "p@x.org", "date": "2026-12-05 14:02"}) == \
           "courriel de Paul <p@x.org>, envoyé le 2026-12-05 14:02"
    assert sources.libelle({"adresse": "p@x.org"}) == "courriel de p@x.org"
    assert sources.libelle({"de": "Paul"}) == "courriel de Paul"


def test_lignes_fiche_tui():
    t = {"id": "a" * 36, "titre": "T", "priorite": "medium", "statut": "A FAIRE", "tags": [], "description": "",
         "source": {"type": "mail", "de": "Paul", "adresse": "p@x.org"}}
    assert any("Source" in x and "Paul <p@x.org>" in x for x, _ in tui.lignes_fiche(t, 80))
    del t["source"]
    assert not any(x.startswith("Source") for x, _ in tui.lignes_fiche(t, 80))


# ---------------------------------------------------------------- normalisation
@pytest.mark.parametrize("valeur", [None, "texte", 3, [], {}, {"type": "mail"}, {"de": "  "}, {"de": 3}])
def test_normaliser_refuse_ce_qui_est_inexploitable(valeur):
    assert sources.normaliser(valeur) is None


def test_normaliser_nettoie():
    s = sources.normaliser({"de": "Paul\n  Durand", "adresse": "p@x.org", "inconnu": "x", "message_id": "m" * 900})
    assert s == {"de": "Paul Durand", "adresse": "p@x.org", "message_id": "m" * sources.MAX, "type": "mail"}


def test_tache_lue_avec_source_invalide_la_perd():
    brut = json.dumps({"titre": "T", "source": "n'importe quoi"}).encode()
    assert "source" not in _normaliser_tache(brut)
    brut = json.dumps({"titre": "T", "source": {"de": "Paul"}}).encode()
    assert _normaliser_tache(brut)["source"] == {"de": "Paul", "type": "mail"}


# ---------------------------------------------------------------- export, import, historique
def test_export_import_conservent_la_source(todo, tmp_path):
    t = recue(todo, extra={"Date": "Sat, 05 Dec 2026 14:02:00 -0000"})
    todo("add", "Ordinaire")
    document = todo("data", "export").json()
    avec = next(x for x in document["taches"] if x["id"] == t["id"])
    assert avec["source"]["adresse"] == "paul@example.org"
    assert all("source" not in x for x in document["taches"] if x["id"] != t["id"])
    fichier = tmp_path / "x.json"
    fichier.write_text(json.dumps(document), encoding="utf-8")
    todo("reset", "-y")
    assert todo("data", "import", str(fichier)).code == 0
    assert todo.une(t["titre"])["source"]["date"] == "2026-12-05 14:02"


def test_import_ignore_une_source_invalide(todo, tmp_path):
    fichier = tmp_path / "x.json"
    fichier.write_text(json.dumps({"format": "todo-cli", "version": 1, "taches": [
        {"id": "i1", "titre": "A", "source": "pas un objet"}, {"id": "i2", "titre": "B", "source": {"de": "Paul"}}]}), encoding="utf-8")
    assert todo("data", "import", str(fichier)).code == 0
    assert "source" not in todo.une("A") and todo.une("B")["source"]["de"] == "Paul"


def test_valider_import_garde_la_source():
    _, rec = echange._valider({"titre": "T", "source": {"de": "Paul", "adresse": "p@x.org"}}, False)
    assert rec["source"] == {"de": "Paul", "adresse": "p@x.org", "type": "mail"}


def test_modifier_la_tache_garde_la_source_et_l_historique_la_conserve(todo):
    t = recue(todo)
    assert todo("task", "edit", t["id"][:8], "--desc", "Nouvelle").code == 0
    assert todo("show", t["id"][:8], "--format", "json").json()["source"]["de"] == "Paul Durand"
    versions = todo("task", "history", t["id"][:8], "--format", "json").json()["versions"]
    assert len(versions) == 2
    detail = todo("task", "history", t["id"][:8], "--version", "1", "--format", "json").json()
    assert detail["tache"]["source"]["adresse"] == "paul@example.org"


def test_revert_garde_la_source(todo):
    t = recue(todo)
    todo("task", "edit", t["id"][:8], "--desc", "Autre")
    assert todo("task", "revert", t["id"][:8], "--to", "1").code == 0
    assert todo("show", t["id"][:8], "--format", "json").json()["source"]["adresse"] == "paul@example.org"


def test_terminer_et_archiver_gardent_la_source(todo):
    t = recue(todo)
    todo("done", t["id"][:8])
    todo("archive", "add")
    archive = todo("archive", "list", "--format", "json").json()
    assert archive[0]["source"]["de"] == "Paul Durand"


def test_deplacer_garde_la_source(todo):
    t = recue(todo)
    todo("project", "create", "autre")
    assert todo("task", "move", t["id"][:8], "--to", "autre").code == 0
    deplacee = todo("-p", "autre", "list", "--format", "json").json()[0]
    assert deplacee["source"]["adresse"] == "paul@example.org"


# ---------------------------------------------------------------- relève IMAP, web, synchronisation
def test_releve_imap_renseigne_la_source(todo, imap):
    imap.boite.ajouter(courriel("Appeler le plombier", "Avant midi", mid="<a@x>"))
    assert imap().code == 0
    t = todo.une("Appeler le plombier")
    assert t["description"] == "Avant midi"
    assert t["source"] == {"type": "mail", "de": "Paul Durand", "adresse": "paul@example.org", "message_id": "<a@x>"}


def test_web_fiche_affiche_la_source(web):
    assert web.todo("inbox", "mail", entree=courriel("Signer", "Les papiers")).code == 0
    t = web.todo("inbox", "list", "--format", "json").json()[0]
    page = web.get(f"/tasks/{t['id']}").text
    assert "Source" in page and "courriel de Paul Durand" in page and "paul@example.org" in page


def test_synchro_garde_la_source():
    from todo_cli import synchro
    _, rec = synchro._enregistrement({"id": "i1", "titre": "T", "source": {"de": "Paul", "adresse": "p@x.org"}})
    assert rec["source"]["adresse"] == "p@x.org"
