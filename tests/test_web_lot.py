"""Interface web : actions groupées sur les tâches cochées (4.38.0).

Une case par tâche (rattachée au formulaire `lot` par l'attribut `form`), une barre d'actions ; une seule commande du CLI
par envoi, donc une seule sauvegarde et un seul « Annuler » pour tout le lot (sauf le déplacement vers un autre projet).
"""
import html
import re

from outils import jour
from test_web import une, web  # noqa: F401  (fixture et utilitaires partagés)
from test_web_annuler import annuler, bouton


def lot(web, action, ids, **champs):
    data = {"action": action, "ids": list(ids), "next": "/", **champs}
    return html.unescape(web.post("/tasks/bulk", data, follow_redirects=True).text)


def par_id(web, statut=None):
    args = ["list", "--format", "json"] + (["--status", statut] if statut else [])
    return {t["id"]: t for t in web.todo(*args).json()}


def trois(web, **opts):
    return [une(web, titre, **opts)["id"] for titre in ("Un", "Deux", "Trois")]


def test_cases_et_barre_dans_les_listes(web):
    trois(web, due=jour(0))
    assert web.todo("view", "save", "toutes", "list").code == 0
    for page in ("/", "/agenda", "/views/toutes"):
        texte = web.get(page).text
        assert '<form id="lot" method="post" action="/tasks/bulk"' in texte, page
        assert len(re.findall(r'<input type="checkbox" class="form-check-input lot-case" name="ids" value="[^"]+" form="lot"', texte)) == 3, page
        assert "data-lot-tout hidden" in texte, page          # « tout cocher » n'apparaît qu'avec JavaScript


def test_pas_de_barre_sans_tache(web):
    assert 'id="lot"' not in web.get("/").text


def test_terminer_un_lot_puis_annuler_d_un_coup(web):
    ids = trois(web)
    page = lot(web, "done", ids)
    assert "3 tâches terminées." in page and bouton(page) == "Annuler"
    assert {par_id(web)[i]["statut"] for i in ids} == {"TERMINE"}
    page = annuler(web, page)
    assert "Action annulée." in page
    assert {par_id(web)[i]["statut"] for i in ids} == {"A FAIRE"}  # un seul « undo » pour les trois


def test_reporter_priorite_tags(web):
    ids = trois(web)
    assert "3 tâches reportées." in lot(web, "postpone", ids[:3], date=jour(4))
    assert {par_id(web)[i]["date_echeance"] for i in ids} == {jour(4)}
    assert "2 tâches modifiées." in lot(web, "prio", ids[:2], prio="high")
    assert [par_id(web)[i]["priorite"] for i in ids] == ["high", "high", "medium"]
    lot(web, "add_tag", ids, tag="pro, urgent")
    assert all({"pro", "urgent"} <= set(par_id(web)[i]["tags"]) for i in ids)
    assert "1 tâche modifiée." in lot(web, "remove_tag", ids[:1], tag="urgent")
    assert par_id(web)[ids[0]]["tags"] == ["pro"]


def test_champ_manquant(web):
    ids = trois(web)
    assert "Indiquez la nouvelle date." in lot(web, "postpone", ids)
    assert "Choisissez une priorité." in lot(web, "prio", ids, prio="urgente")
    assert "Indiquez le tag." in lot(web, "add_tag", ids, tag=" , ")
    assert "Choisissez le projet." in lot(web, "move", ids)
    assert all(par_id(web)[i]["priorite"] == "medium" and not par_id(web)[i]["tags"] for i in ids)


def test_supprimer_et_annuler(web):
    ids = trois(web)
    page = lot(web, "remove", ids[:2])
    assert "2 tâches supprimées." in page and set(par_id(web)) == {ids[2]}
    annuler(web, page)
    assert set(ids) <= par_id(web).keys()


def test_demarrer_et_rouvrir(web):
    ids = trois(web)
    assert "3 tâches démarrées." in lot(web, "start", ids)
    assert all(par_id(web)[i]["demarree"] for i in ids)
    lot(web, "done", ids)
    assert "3 tâches rouvertes." in lot(web, "undone", ids)


def test_deplacer_sans_annulation(web):
    ids = trois(web)
    assert web.todo("project", "create", "autre").code == 0
    page = lot(web, "move", ids[:2], projet="autre")
    assert "2 tâches déplacées." in page and bouton(page) is None
    assert set(par_id(web)) == {ids[2]}
    assert len(web.todo("list", "-p", "autre", "--format", "json").json()) == 2
    assert 'value="autre"' in web.get("/").text                    # proposé dans « Vers le projet »


def test_boite_triees_en_lot(web):
    for texte in ("Idée un", "Idée deux"):
        assert web.todo("inbox", "add", texte).code == 0
    boite = web.get("/inbox").text
    assert 'value="clear"><svg class="icone" aria-hidden="true" focusable="false"><use href="#i-coche"></use></svg> Triées</button>' in boite
    ids = re.findall(r'name="ids" value="([^"]+)" form="lot"', boite)
    assert len(ids) == 2
    page = lot(web, "clear", ids)
    assert "2 tâches marquées comme triées." in page and bouton(page) == "Annuler"
    assert "Rien à trier" in web.get("/inbox").text


def test_validation(web):
    ids = trois(web)
    assert "Cochez au moins une tâche." in lot(web, "done", [])
    assert "Choisissez une action" in lot(web, "", ids)
    assert "Action inconnue." in lot(web, "archive", ids)
    assert "Trop de tâches cochées (501)" in lot(web, "done", [f"x{i}" for i in range(501)])
    r = web.post("/tasks/bulk", {"action": "done", "ids": ["../etc"]})
    assert r.status_code == 404
    assert len(par_id(web)) == 3                                  # rien n'a changé


def test_doublons_ignores(web):
    ids = trois(web)
    assert "1 tâche terminée." in lot(web, "done", [ids[0], ids[0]])
