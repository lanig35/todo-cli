"""Interface web : fiche complète d'une tâche et vues enregistrées (4.43.0).

- Pièces jointes : joindre un fichier (téléversement, limite `[attachments] max_size` et non `[server] max_body`),
  le télécharger (toujours en pièce jointe, jamais affiché sous l'origine du site), le retirer ; `undo` couvre les deux.
- Dépendances : « À faire après » (`task edit --after`), « Elle bloque », filtres « Bloquées » et « Prêtes » de la liste.
- Vues : enregistrer les filtres de la liste (`view save`), renommer, supprimer, depuis la page « Gérer les vues ».
"""
import html
import io

from test_web import une, web  # noqa: F401  (fixture et utilitaires partagés)
from test_web_annuler import annuler, bouton


def montre(web, id_):
    return web.todo("show", id_, "--format", "json").json()


def joindre(web, id_, contenu=b"bonjour", nom="note.txt", **champs):
    data = {"fichier": (io.BytesIO(contenu), nom), **champs}
    return web.post(f"/tasks/{id_}/attachments", data, content_type="multipart/form-data", follow_redirects=True)


# ---------------------------------------------------------------- pièces jointes
def test_joindre_telecharger_retirer(web):
    t = une(web, "Avec pièce")
    page = html.unescape(web.get(f"/tasks/{t['id']}").text)
    assert 'enctype="multipart/form-data"' in page and "Mo au plus" in page

    r = joindre(web, t["id"], b"<script>alert(1)</script>", "page piégée.html", commentaire="à lire")
    page = html.unescape(r.text)
    assert r.status_code == 200 and "Pièce jointe ajoutée." in page and bouton(page) == "Annuler"
    assert "page piégée.html" in page and "à lire" in page and "25 o" in page
    pieces = montre(web, t["id"])["pieces_jointes"]
    assert [p["nom"] for p in pieces] == ["page piégée.html"] and pieces[0]["commentaire"] == "à lire"

    r = web.get(f"/tasks/{t['id']}/attachments/1")
    assert r.status_code == 200 and r.data == b"<script>alert(1)</script>"
    assert r.headers["Content-Type"] == "application/octet-stream"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Content-Disposition"].startswith('attachment; filename="page pige.html"')
    assert "filename*=UTF-8''page%20pi%C3%A9g%C3%A9e.html" in r.headers["Content-Disposition"]
    assert web.get(f"/tasks/{t['id']}/attachments/2").status_code == 404

    page = html.unescape(web.post(f"/tasks/{t['id']}/attachments/1/remove", follow_redirects=True).text)
    assert "Pièce jointe retirée." in page and not montre(web, t["id"]).get("pieces_jointes")
    annuler(web, page)                                  # le fichier revient de la corbeille
    assert [p["nom"] for p in montre(web, t["id"])["pieces_jointes"]] == ["page piégée.html"]
    assert web.get(f"/tasks/{t['id']}/attachments/1").data == b"<script>alert(1)</script>"


def test_televersement_depasse_max_body_mais_pas_max_size(web, monkeypatch):
    t = une(web, "Gros fichier")
    gros = b"x" * 200_000                               # > [server] max_body (64 Ko)
    r = joindre(web, t["id"], gros, "gros.bin")
    assert r.status_code == 200 and "Pièce jointe ajoutée." in html.unescape(r.text)
    assert web.get(f"/tasks/{t['id']}/attachments/1").data == gros
    # ailleurs, la limite du serveur s'applique toujours
    assert web.post("/tasks/add", {"titre": "y" * 200_000}).status_code == 413


def test_televersement_trop_gros(web, monkeypatch):
    monkeypatch.setenv("TODO_ATTACHMENTS_MAX_SIZE", "1")
    monkeypatch.setattr("todo_cli.reglages._cache", None)
    t = une(web, "Trop gros")
    r = joindre(web, t["id"], b"x" * (2 * 1024 * 1024), "trop.bin")
    assert r.status_code == 413
    assert not montre(web, t["id"]).get("pieces_jointes")


def test_joindre_sans_fichier(web):
    t = une(web, "Vide")
    r = web.post(f"/tasks/{t['id']}/attachments", {"commentaire": "x"}, follow_redirects=True)
    assert "Choisissez un fichier." in html.unescape(r.text)


# ---------------------------------------------------------------- dépendances
def test_ajouter_et_retirer_une_dependance(web):
    a, b, c = (une(web, n) for n in ("Acheter", "Bricoler", "Cuisiner"))
    page = html.unescape(web.get(f"/tasks/{b['id']}").text)
    assert "Cette tâche n'attend aucune autre tâche." in page
    assert f'<option value="{a["id"]}">Acheter</option>' in page and f'<option value="{b["id"]}">' not in page

    page = html.unescape(web.post(f"/tasks/{b['id']}/after", {"geste": "add", "cible": a["id"]}, follow_redirects=True).text)
    assert "Dépendances modifiées." in page and bouton(page) == "Annuler"
    web.post(f"/tasks/{b['id']}/after", {"geste": "add", "cible": c["id"][:8]})
    assert montre(web, b["id"])["apres"] == [a["id"], c["id"]]
    page = html.unescape(web.get(f"/tasks/{b['id']}").text)
    assert "en attente" in page and "Retirer la dépendance Acheter" in page
    assert "Elle bloque" in html.unescape(web.get(f"/tasks/{a['id']}").text)

    web.post(f"/tasks/{b['id']}/after", {"geste": "remove", "cible": a["id"]})
    assert montre(web, b["id"])["apres"] == [c["id"]]
    page = html.unescape(web.post(f"/tasks/{b['id']}/after", {"geste": "remove", "cible": c["id"]}, follow_redirects=True).text)
    assert not montre(web, b["id"]).get("apres")
    annuler(web, page)
    assert montre(web, b["id"])["apres"] == [c["id"]]


def test_dependance_rien_a_faire(web):
    a, b = une(web, "Un"), une(web, "Deux")
    r = web.post(f"/tasks/{b['id']}/after", {"geste": "remove", "cible": a["id"]}, follow_redirects=True)
    assert "Rien à faire" in html.unescape(r.text)
    r = web.post(f"/tasks/{b['id']}/after", {"geste": "add", "cible": ""}, follow_redirects=True)
    assert "Choisissez une tâche." in html.unescape(r.text)


def test_filtres_bloquees_et_pretes(web):
    a, b = une(web, "Fondations"), une(web, "Toiture")
    web.todo("task", "edit", b["id"], "--after", a["id"], "-y")
    bloquees = html.unescape(web.get("/?status=blocked").text)
    assert "Toiture" in bloquees and "Fondations" not in bloquees
    pretes = html.unescape(web.get("/?status=ready").text)
    assert "Fondations" in pretes and "Toiture" not in pretes
    assert '<option value="blocked" selected>' in bloquees


# ---------------------------------------------------------------- vues
def vues(web):
    return {v["vue"]: v["args"] for v in web.todo("view", "list", "--format", "json").json()["vues"]}


def test_enregistrer_les_filtres_comme_vue(web):
    une(web, "Urgent pro", prio="high", tag="pro")
    une(web, "Autre")
    page = html.unescape(web.get("/?prio=high&tag=pro&sort=due").text)
    assert "Enregistrer ces filtres comme vue" in page
    assert '<input type="hidden" name="prio" value="high">' in page

    r = web.post("/views", {"nom": "urgent-pro", "status": "todo", "prio": "high", "tag": "pro", "sort": "due", "q": ""},
                 follow_redirects=True)
    page = html.unescape(r.text)
    assert "Vue « urgent-pro » enregistrée." in page and "Urgent pro" in page and "Autre" not in page
    assert vues(web)["urgent-pro"] == ["list", "--status=todo", "--tag=pro", "--prio=high", "--sort=due"]

    # même nom : refusé sans « Remplacer », accepté avec
    page = html.unescape(web.post("/views", {"nom": "urgent-pro", "status": "blocked"}, follow_redirects=True).text)
    assert "Remplacer" in page and vues(web)["urgent-pro"][-1] == "--sort=due"
    web.post("/views", {"nom": "urgent-pro", "status": "blocked", "remplacer": "1"})
    assert vues(web)["urgent-pro"] == ["list", "--status=todo", "--blocked"]


def test_nom_de_vue_invalide(web):
    page = html.unescape(web.post("/views", {"nom": "a b/c"}, follow_redirects=True).text)
    assert "lettres, chiffres" in page and not vues(web)


def test_renommer_et_supprimer_une_vue(web):
    web.todo("view", "save", "ancienne", "list", "--prio", "high")
    page = html.unescape(web.get("/views").text)
    assert "todo list --prio high" in page and "Gérer les vues…" in page

    page = html.unescape(web.post("/views/ancienne/rename", {"nouveau": "nouvelle"}, follow_redirects=True).text)
    assert "renommée en « nouvelle »" in page and list(vues(web)) == ["nouvelle"]
    page = html.unescape(web.post("/views/inconnue/rename", {"nouveau": "x"}, follow_redirects=True).text)
    assert "alert-danger" in page or "danger" in page

    page = html.unescape(web.post("/views/nouvelle/delete", follow_redirects=True).text)
    assert "Vue « nouvelle » supprimée." in page and not vues(web)
    assert "Aucune vue enregistrée" in page
