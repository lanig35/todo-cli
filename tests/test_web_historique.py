"""Interface web : page d'historique d'une tâche (versions, comparaison, restauration)."""
import html
import re

import pytest

from test_web import web, une, _etag  # noqa: F401  (fixture : navigateur de test connecté)


def _modifiee(web, titre="Doc", *descriptions):
    t = une(web, titre)
    for d in descriptions:
        assert web.todo("task", "edit", t["id"], "--desc", d).code == 0
    return t


def _description(web, t):
    return web.todo("show", t["id"], "--format", "json").json()["description"]


def test_fiche_renvoie_vers_l_historique(web):
    t = une(web, "Fiche")
    assert f"/tasks/{t['id']}/history" in web.get(f"/tasks/{t['id']}").text


def test_page_liste_les_versions(web):
    t = _modifiee(web, "Doc", "Premier", "Second")
    page = web.get(f"/tasks/{t['id']}/history").text
    assert "v1" in page and "v2" in page and "v3" in page and "actuelle" in page
    assert "description" in page
    assert "Choisissez une version" in page


def test_page_sans_historique(web):
    t = une(web, "Neuve")
    assert web.get(f"/tasks/{t['id']}/history").status_code == 200


def test_comparaison_et_bouton_restaurer(web):
    t = _modifiee(web, "Doc", "Premier", "Second")
    page = web.get(f"/tasks/{t['id']}/history?version=2").text
    assert "Premier" in page and "Second" in page and "Restaurer cette version" in page
    # restauration annulable par le message qui la confirme (4.36.0) : plus de boîte de confirmation
    assert 'name="to" value="2"' in page and "data-confirm" not in page


def test_comparaison_avec_l_etat_actuel(web):
    t = _modifiee(web, "Doc", "Un")
    page = web.get(f"/tasks/{t['id']}/history?version=2").text
    assert "C'est l'état actuel" in html.unescape(page) or "état actuel" in page
    assert "Restaurer cette version" not in page


def test_version_inconnue(web):
    t = _modifiee(web, "Doc", "Un")
    r = web.get(f"/tasks/{t['id']}/history?version=99")
    assert r.status_code in (200, 302)
    assert "Restaurer cette version" not in web.get(f"/tasks/{t['id']}/history?version=abc").text


def test_restaurer_une_version(web):
    t = _modifiee(web, "Doc", "Premier", "Second")
    r = web.post(f"/tasks/{t['id']}/revert", {"to": "2", "etag": _etag(web, t)})
    assert r.status_code == 302
    assert _description(web, t) == "Premier"
    assert web.todo("task", "history", t["id"], "--format", "json").json()["versions"][-1]["commande"] == "revert"


def test_restaurer_refuse_si_la_tache_a_change(web):
    t = _modifiee(web, "Doc", "Premier", "Second")
    etag = _etag(web, t)
    web.todo("task", "edit", t["id"], "--desc", "Ailleurs")
    web.post(f"/tasks/{t['id']}/revert", {"to": "2", "etag": etag})
    assert _description(web, t) == "Ailleurs"


def test_restaurer_numero_invalide(web):
    t = _modifiee(web, "Doc", "Premier")
    web.post(f"/tasks/{t['id']}/revert", {"to": "x", "etag": _etag(web, t)})
    assert _description(web, t) == "Premier"


def test_restaurer_exige_le_jeton_csrf(web):
    t = _modifiee(web, "Doc", "Premier", "Second")
    r = web.post(f"/tasks/{t['id']}/revert", {"to": "2"}, csrf=False)
    assert r.status_code in (400, 403)
    assert _description(web, t) == "Second"
