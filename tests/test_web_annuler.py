"""Interface web : « Annuler » au lieu de confirmer (4.36.0).

Une action annulable (terminer, démarrer, reporter, supprimer, modifier, étapes, capture…) affiche un message avec un
bouton « Annuler » (POST /undo, qui lance `todo undo`) ; une fois annulée, « Rétablir » la refait. L'annulation n'a lieu que
si la dernière modification du projet est toujours celle de ce navigateur (numéro du journal des changements), sinon
elle est refusée : `todo undo` reviendrait sur la modification de quelqu'un d'autre.
"""
import html
import os
import re

from test_web import JETON, Navigateur, serveur, une, web  # noqa: F401  (fixture et utilitaires partagés)

SEQ = re.compile(r'<form method="post" action="/undo" class="message-action">.*?name="seq" value="(\d*)"', re.S)
BOUTON = re.compile(r'<form method="post" action="/undo" class="message-action">.*?<button[^>]*>(Annuler|Rétablir)</button>', re.S)


def bouton(page):
    m = BOUTON.search(page)
    return m.group(1) if m else None


def annuler(web, page, **kw):
    """Clique sur le bouton du message de `page` (avec son numéro d'offre)."""
    m = SEQ.search(page)
    return web.post("/undo", {"next": "/", "seq": m.group(1) if m else ""}, follow_redirects=True, **kw).text


def statut(web, id_):
    return [t for t in web.todo("list", "--format", "json").json() + web.todo("list", "--status", "done", "--format", "json").json()
            if t["id"] == id_][0]["statut"]


def test_terminer_puis_annuler_puis_retablir(web):
    t = une(web, "À finir")
    page = web.post(f"/tasks/{t['id']}/done", {"next": "/"}, follow_redirects=True).text
    assert "Tâche terminée." in page and bouton(page) == "Annuler"
    assert statut(web, t["id"]) != "A FAIRE"

    page = annuler(web, page)
    assert "Action annulée." in page and bouton(page) == "Rétablir"
    assert statut(web, t["id"]) == "A FAIRE"

    page = annuler(web, page)
    assert "Action rétablie." in page and bouton(page) == "Annuler"
    assert statut(web, t["id"]) != "A FAIRE"


def test_supprimer_sans_confirmation_et_annuler(web):
    t = une(web, "À jeter")
    fiche = web.get(f"/tasks/{t['id']}").text
    assert "data-confirm=\"Supprimer" not in fiche
    page = web.post(f"/tasks/{t['id']}/delete", follow_redirects=True).text
    assert "Tâche supprimée." in page and bouton(page) == "Annuler"
    assert not [x for x in web.taches() if x["id"] == t["id"]]
    annuler(web, page)
    assert [x for x in web.taches() if x["id"] == t["id"]]


def test_refus_si_autre_modification_depuis(web):
    a = une(web, "Par le web")
    page = web.post(f"/tasks/{a['id']}/done", follow_redirects=True).text
    assert web.todo("add", "Par la CLI").code == 0                  # autre interface, entre-temps
    page = annuler(web, page)
    assert "Impossible d'annuler" in html.unescape(page) and bouton(page) is None
    assert statut(web, a["id"]) != "A FAIRE"                       # rien n'a été annulé
    assert [t for t in web.taches() if t["titre"] == "Par la CLI"]


def test_rien_a_annuler(web):
    page = web.post("/undo", follow_redirects=True).text
    assert "Plus rien à annuler ici." in page


def test_double_clic_n_annule_qu_une_fois(web):
    t = une(web, "Une fois")
    page = web.post(f"/tasks/{t['id']}/start", follow_redirects=True).text
    assert "Action annulée." in annuler(web, page)
    # le même formulaire renvoyé (double clic, autre onglet) ne rétablit pas : son numéro d'offre est périmé
    assert "Plus rien à annuler ici." in annuler(web, page)
    assert not [x for x in web.taches() if x["id"] == t["id"]][0].get("demarree")


def test_etape_et_capture_annulables(web):
    t = une(web, "Avec étapes")
    page = web.post(f"/tasks/{t['id']}/steps", {"etapes": "Un\nDeux"}, follow_redirects=True).text
    assert bouton(page) == "Annuler"
    page = web.post("/inbox", {"texte": "Idée"}, follow_redirects=True).text
    assert "ajoutée à la boîte" in page and bouton(page) == "Annuler"
    annuler(web, page)
    assert not [x for x in web.taches() if x["titre"] == "Idée"]


def test_deplacement_non_annulable(web):
    t = une(web, "Ailleurs")
    assert web.todo("project", "create", "autre").code == 0
    page = web.post(f"/tasks/{t['id']}/move", {"to": "autre"}, follow_redirects=True).text
    assert "Tâche déplacée." in page and bouton(page) is None


def test_erreur_reste_affichee(web):
    page = web.post("/tasks/00000000/done", follow_redirects=True).text
    assert re.search(r'class="message alert alert-danger[^"]*"\s+role="alert" data-duree="0"', page)


def test_sans_journal_des_changements_les_confirmations_restent(todo, monkeypatch):
    todo.config("[changes]\nenabled = false\n")
    monkeypatch.setattr("todo_cli.reglages._cache", None)          # le serveur relit le fichier, comme à son démarrage
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    b = Navigateur(serveur.creer_application(token=JETON), todo).connecter()
    assert todo("add", "Sans journal").code == 0
    t = [x for x in b.taches() if x["titre"] == "Sans journal"][0]
    assert 'data-confirm="Supprimer' in b.get(f"/tasks/{t['id']}").text
    page = b.post(f"/tasks/{t['id']}/done", follow_redirects=True).text
    assert "Tâche terminée." in page and bouton(page) is None


def test_script_actions_sans_rechargement(web):
    js = web.get("/static/app.js").text
    assert "DOMContentLoaded" in js                 # le flux d'événements démarre une fois la page lue (corrigé en 4.36.0)
    assert "window.fetch(" in js and "X-Requested-With" in js and "envoiClassique" in js
    assert 'id="messages" aria-live="polite"' in web.get("/").text
