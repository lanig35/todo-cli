"""Interface web (4.63.0) : états (suspendre, reprendre, annuler), tableau à quatre colonnes, temps de travail dans la fiche,
liste, agenda, statistiques et archive."""
import re

from test_web import _etag, une, web  # noqa: F401  (fixture et utilitaires partagés)


def fiche(web, t):
    r = web.get(f"/tasks/{t['id']}")
    assert r.status_code == 200
    return r.text


def etat(web, titre):
    return [t for t in web.taches() if t["titre"] == titre][0]["etat"]


# ---------------------------------------------------------------- états
def test_boutons_de_la_fiche_selon_l_etat(web):
    t = une(web, "Rapport")
    page = fiche(web, t)
    assert f'/tasks/{t["id"]}/start"' in page and f'/tasks/{t["id"]}/pause"' not in page and f'/tasks/{t["id"]}/cancel"' in page
    web.todo("task", "start", t["id"])
    page = fiche(web, t)
    assert f'/tasks/{t["id"]}/pause"' in page and f'/tasks/{t["id"]}/unstart"' in page and "en cours" in page
    web.todo("task", "pause", t["id"])
    page = fiche(web, t)
    assert f'/tasks/{t["id"]}/resume"' in page and "suspendue" in page


def test_suspendre_reprendre_annuler_par_formulaire(web):
    t = une(web, "Rapport")
    web.todo("task", "start", t["id"])
    r = web.post(f"/tasks/{t['id']}/pause", {"next": f"/tasks/{t['id']}", "note": "attente client"}, follow_redirects=True)
    assert "Tâche suspendue" in r.text and etat(web, "Rapport") == "paused"
    web.post(f"/tasks/{t['id']}/resume", {"next": f"/tasks/{t['id']}"})
    assert etat(web, "Rapport") == "doing"
    r = web.post(f"/tasks/{t['id']}/cancel", {"next": f"/tasks/{t['id']}", "note": "plus utile"}, follow_redirects=True)
    assert "Tâche annulée" in r.text and etat(web, "Rapport") == "cancelled"
    tache = [x for x in web.taches() if x["titre"] == "Rapport"][0]
    assert tache["notes"][-1]["texte"] == "plus utile"
    assert "Annulée" in fiche(web, t)


def test_actions_groupees_d_etat(web):
    a, b = une(web, "A"), une(web, "B")
    web.todo("task", "start", a["id"], b["id"])
    r = web.post("/tasks/bulk", {"action": "pause", "ids": [a["id"], b["id"]], "next": "/"}, follow_redirects=True)
    assert "2 tâches suspendues" in r.text
    web.post("/tasks/bulk", {"action": "cancel", "ids": [a["id"]], "next": "/"})
    assert etat(web, "A") == "cancelled" and etat(web, "B") == "paused"


def test_tableau_quatre_colonnes_et_annulees_absentes(web):
    a, b, c = une(web, "En cours"), une(web, "Suspendue"), une(web, "Annulée")
    web.todo("task", "start", a["id"], b["id"])
    web.todo("task", "pause", b["id"])
    web.todo("task", "cancel", c["id"])
    page = web.get("/board").text
    for cle, titre in (("doing", "En cours"), ("paused", "Suspendue")):
        bloc = re.search(rf'data-colonne="{cle}".*?</section>', page, re.S).group(0)
        assert titre in bloc
    assert "Annulée" not in re.search(r'data-colonne="done".*?</section>', page, re.S).group(0)


def test_liste_filtre_et_badges(web):
    a, b = une(web, "Suspendue"), une(web, "Annulée")
    web.todo("task", "start", a["id"])
    web.todo("task", "pause", a["id"])
    web.todo("task", "cancel", b["id"])
    page = web.get("/?status=paused").text
    assert "Suspendue" in page and "Annulée</a>" not in page and "suspendue</span>" in page
    page = web.get("/?status=cancelled").text
    assert "Annulée</a>" in page and "annulée</span>" in page


# ---------------------------------------------------------------- temps de travail
def test_estimation_par_le_formulaire_de_modification(web):
    t = une(web, "Rapport")
    web.post(f"/tasks/{t['id']}/edit", {"titre": "Rapport", "priorite": "medium", "estimation": "1h30", "etag": _etag(web, t)})
    assert web.taches()[0]["estimation"] == 90
    assert 'value="1h30"' in fiche(web, t)
    web.post(f"/tasks/{t['id']}/edit", {"titre": "Rapport", "priorite": "medium", "estimation": "", "etag": _etag(web, t)})
    assert web.taches()[0]["estimation"] is None


def test_noter_du_temps_et_le_reste(web):
    t = une(web, "Rapport", estimate="2h")
    r = web.post(f"/tasks/{t['id']}/time", {"duree": "45m", "note": "plan", "date": "hier", "next": f"/tasks/{t['id']}"},
                 follow_redirects=True)
    assert "Temps noté" in r.text
    web.post(f"/tasks/{t['id']}/time", {"duree": "2h", "reste": "30m", "etag": _etag(web, t)})
    tache = web.taches()[0]
    assert tache["passe_minutes"] == 165 and tache["reste"] == 30
    page = fiche(web, t)
    assert 'id="temps"' in page and "2h45" in page and "+45m" in page and "plan" in page
    web.post(f"/tasks/{t['id']}/remaining", {"reste": "15m", "etag": _etag(web, t)})
    assert web.taches()[0]["reste"] == 15
    web.post(f"/tasks/{t['id']}/time/1/remove", {"etag": _etag(web, t)})
    assert web.taches()[0]["passe_minutes"] == 120


def test_temps_invalide_affiche_une_erreur(web):
    t = une(web, "Rapport")
    r = web.post(f"/tasks/{t['id']}/time", {"duree": "90", "next": f"/tasks/{t['id']}"}, follow_redirects=True)
    assert "alert-danger" in r.text and "durée non reconnue" in r.text
    r = web.post(f"/tasks/{t['id']}/time", {"duree": "", "next": f"/tasks/{t['id']}"}, follow_redirects=True)
    assert "Indiquez le temps passé" in r.text
    assert web.taches()[0]["passe_minutes"] == 0


def test_badges_de_temps_liste_tableau_agenda_stats(web):
    t = une(web, "Rapport", estimate="1h", due="today")
    web.todo("task", "log", t["id"], "1h30")
    web.todo("task", "remaining", t["id"], "45m")
    assert "1h30/1h" in web.get("/").text and "border-danger" in web.get("/").text
    assert "1h30/1h" in web.get("/board").text
    assert "45m à faire" in web.get("/agenda").text
    stats = web.get("/stats").text
    assert "Temps passé sur 7 jours" in stats and "En dépassement" in stats


def test_archive_marque_les_annulees(web):
    t = une(web, "Abandonnée")
    web.todo("task", "cancel", t["id"])
    web.todo("archive", "add")
    page = web.get("/archive").text
    assert "Abandonnée" in page and "annulée</span>" in page
