"""Interface web : archive (liste, recherche, filtres, pagination, détail en lecture, restauration, purge confirmée)."""
import pytest

pytest.importorskip("flask")
from test_web import web  # noqa: E402,F401  (fixture `web`)


def archiver(web, *titres, **options):
    """Crée des tâches, les termine puis les archive ; retourne leurs identifiants (dans l'ordre)."""
    for titre in titres:
        web.todo("add", titre, *options.get("ajout", ()))
    par_titre = {t["titre"]: t["id"] for t in web.todo("list", "--format", "json").json()}
    ids = [par_titre[t] for t in titres]
    for i in ids:
        web.todo("done", i[:8])
    web.todo("archive", "add")
    return ids


def archive(web):
    return web.todo("archive", "list", "--format", "json").json()


def liste(web):
    return web.todo("list", "--format", "json").json()


def test_page_vide_et_lien_dans_le_menu(web):
    r = web.get("/archive")
    assert r.status_code == 200 and "Aucune tâche archivée" in r.text
    assert 'href="/archive"' in web.get("/").text


def test_page_protegee(web):
    from test_web import Navigateur
    r = Navigateur(web.c.application, web.todo).get("/archive")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_liste_des_taches_archivees(web):
    archiver(web, "Facture", "Courses")
    web.todo("add", "Encore à faire")
    page = web.get("/archive").text
    assert "Facture" in page and "Courses" in page and "Encore à faire" not in page
    assert "2 tâches" in page and "Restaurer" in page


def test_recherche_tag_et_tri(web):
    archiver(web, "Facture", ajout=("--tag", "pro"))
    archiver(web, "Courses")
    page = web.get("/archive?q=facture").text
    assert "Facture" in page and "Courses" not in page
    page = web.get("/archive?tag=pro").text
    assert "Facture" in page and "Courses" not in page
    page = web.get("/archive?sort=alpha").text
    assert page.index("Courses") < page.index("Facture")
    assert "Aucune tâche archivée pour ces critères" in web.get("/archive?q=introuvable").text


def test_anciennete_valide_ou_ignoree(web):
    archiver(web, "Facture")
    assert "Facture" in web.get("/archive?older=zzz").text                    # valeur invalide : ignorée, pas d'erreur
    assert "Aucune tâche archivée pour ces critères" in web.get("/archive?older=30d").text   # terminée à l'instant


def test_pagination(web, monkeypatch):
    monkeypatch.setenv("TODO_WEB_PAGE_SIZE", "2")
    archiver(web, "A1", "A2", "A3")
    p1 = web.get("/archive").text
    assert "Page 1 sur 2" in p1 and "Suivant" in p1
    p2 = web.get("/archive?page=2").text
    assert "Page 2 sur 2" in p2
    assert "Page 2 sur 2" in web.get("/archive?page=99").text                 # au-delà de la fin : dernière page


def test_detail_en_lecture(web):
    (ident,) = archiver(web, "Facture")
    page = web.get(f"/archive/{ident}")
    assert page.status_code == 200 and "Facture" in page.text and "archivée" in page.text
    assert "Restaurer" in page.text and "Supprimer définitivement" in page.text and "data-confirm" in page.text


def test_detail_inconnu_ou_non_archive(web):
    web.todo("add", "Vivante")
    vivante = liste(web)[0]["id"]
    assert web.get(f"/archive/{vivante}").status_code == 404                  # une tâche vivante n'est pas dans l'archive
    assert web.get("/archive/pas-un-identifiant").status_code == 404


def test_restaurer(web):
    (ident,) = archiver(web, "Facture")
    r = web.post(f"/archive/{ident}/restore", {})
    assert r.status_code == 302 and r.headers["Location"].endswith("/archive")
    assert archive(web) == [] and [t["titre"] for t in liste(web)] == ["Facture"]
    assert "remise dans la liste" in web.get("/archive").text


def test_purger(web):
    ident, autre = archiver(web, "Facture", "Courses")
    r = web.post(f"/archive/{ident}/purge", {})
    assert r.status_code == 302 and r.headers["Location"].endswith("/archive")
    assert [t["titre"] for t in archive(web)] == ["Courses"] and liste(web) == []
    assert "supprimée définitivement" in web.get("/archive").text


def test_la_purge_depuis_le_web_laisse_une_tombe_et_reste_annulable(web):
    import json
    (ident,) = archiver(web, "Facture")
    web.post(f"/archive/{ident}/purge", {})
    tombes = json.loads((web.todo.db_dir / "tombstones.json").read_text())
    assert ident in tombes                                                   # la suppression sera transmise aux autres machines
    web.todo("undo")
    assert [t["titre"] for t in archive(web)] == ["Facture"]


def test_identifiant_inconnu_message_et_retour_a_l_archive(web):
    r = web.post("/archive/00000000-0000-0000-0000-000000000000/restore", {})
    assert r.status_code == 302 and r.headers["Location"].endswith("/archive")
    assert 'alert-danger' in web.get("/archive").text                        # le refus est expliqué, pas silencieux


def test_csrf_obligatoire_et_methode(web):
    (ident,) = archiver(web, "Facture")
    r = web.c.post(f"/archive/{ident}/purge", data={})                       # sans jeton
    assert r.status_code in (400, 403)
    assert [t["titre"] for t in archive(web)] == ["Facture"]
    assert web.get(f"/archive/{ident}/purge").status_code in (404, 405)
