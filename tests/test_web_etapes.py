"""Interface web : checklist d'une tâche (cases à cocher, texte, ordre, ajout, progression), sans JavaScript."""
import html
import re

import pytest

from test_web import web, une, _etag  # noqa: F401  (fixture : navigateur de test connecté)


def _etapes(web, t):
    return [(e["texte"], e["fait"]) for e in web.todo("show", t["id"], "--format", "json").json()["etapes"]]


def _avec_etapes(web, titre="Voyage", *textes):
    t = une(web, titre)
    for texte in textes:
        assert web.todo("step", "add", t["id"], texte).code == 0
    return t


def test_creation_avec_etapes(web):
    r = web.post("/tasks", {"titre": "Déménager", "etapes": "Cartons\n\n- Camion\n* [ ] Clés  \n"})
    assert r.status_code == 302
    t = web.taches()[0]
    assert _etapes(web, t) == [("Cartons", False), ("Camion", False), ("Clés", False)]


def test_creation_etapes_invalides(web):
    web.post("/tasks", {"titre": "Trop", "etapes": "\n".join(f"e{i}" for i in range(21))})
    assert web.taches() == []                                    # 21 étapes : rien n'est créé
    assert "20" in web.get("/").text


def test_detail_affiche_la_checklist_et_la_progression(web):
    t = _avec_etapes(web, "Voyage", "Billets", "Valises")
    web.todo("step", "done", t["id"], "1")
    page = web.get(f"/tasks/{t['id']}").text
    assert 'id="etapes"' in page and "Billets" in page and "Valises" in page
    assert re.search(r'<progress[^>]*value="1" max="2"', page) and "1/2" in page
    assert "Aucune étape" not in page


def test_detail_sans_etape(web):
    t = une(web, "Seul")
    page = web.get(f"/tasks/{t['id']}").text
    assert "Aucune étape." in page and "<progress" not in page


def test_liste_montre_la_progression(web):
    t = _avec_etapes(web, "Voyage", "a", "b", "c")
    une(web, "Sans")
    web.todo("step", "done", t["id"], "1", "2")
    page = web.get("/").text
    # 4.40.0 : icône SVG à la place de ☑
    assert '<svg class="icone" aria-hidden="true" focusable="false"><use href="#i-case-cochee"></use></svg> 2/3' in page
    assert page.count('title="Étapes cochées"') == 1               # la tâche sans étape n'a pas de badge


def test_cocher_et_decocher(web):
    t = _avec_etapes(web, "T", "a", "b")
    web.post(f"/tasks/{t['id']}/steps/2/done", {"etag": _etag(web, t)})
    assert _etapes(web, t) == [("a", False), ("b", True)]
    assert "Étape cochée" in web.get(f"/tasks/{t['id']}").text
    web.post(f"/tasks/{t['id']}/steps/2/undone", {"etag": _etag(web, t)})
    assert _etapes(web, t) == [("a", False), ("b", False)]


def test_cocher_deux_fois_ne_fait_rien(web):
    t = _avec_etapes(web, "T", "a")
    web.post(f"/tasks/{t['id']}/steps/1/done")
    web.post(f"/tasks/{t['id']}/steps/1/done")
    assert "Rien à faire" in web.get(f"/tasks/{t['id']}").text


def test_modifier_texte_deplacer_supprimer(web):
    t = _avec_etapes(web, "T", "a", "b", "c")
    web.post(f"/tasks/{t['id']}/steps/1/edit", {"texte": "a bis"})
    web.post(f"/tasks/{t['id']}/steps/3/move", {"to": "1"})
    assert [x for x, _ in _etapes(web, t)] == ["c", "a bis", "b"]
    web.post(f"/tasks/{t['id']}/steps/2/remove")
    assert [x for x, _ in _etapes(web, t)] == ["c", "b"]


def test_modifier_texte_vide_ou_position_invalide(web):
    t = _avec_etapes(web, "T", "a", "b")
    web.post(f"/tasks/{t['id']}/steps/1/edit", {"texte": "  "})
    web.post(f"/tasks/{t['id']}/steps/1/move", {"to": "x"})
    web.post(f"/tasks/{t['id']}/steps/1/move", {"to": "9"})
    assert [x for x, _ in _etapes(web, t)] == ["a", "b"]
    assert "position" in html.unescape(web.get(f"/tasks/{t['id']}").text).lower()      # message de la dernière tentative (9 : hors limites)


def test_ajouter_plusieurs_etapes(web):
    t = _avec_etapes(web, "T", "a")
    r = web.post(f"/tasks/{t['id']}/steps", {"etapes": "b\n- c\n\n", "etag": _etag(web, t)})
    assert r.status_code == 302 and r.headers["Location"].endswith("#etapes")
    assert [x for x, _ in _etapes(web, t)] == ["a", "b", "c"]
    web.post(f"/tasks/{t['id']}/steps", {"etapes": "   "})
    assert len(_etapes(web, t)) == 3


def test_limite_de_20_etapes(web):
    t = une(web, "T")
    web.post(f"/tasks/{t['id']}/steps", {"etapes": "\n".join(f"e{i}" for i in range(20))})
    assert len(_etapes(web, t)) == 20
    page = web.get(f"/tasks/{t['id']}").text
    assert "Limite atteinte" in page and 'name="etapes"' not in page
    web.post(f"/tasks/{t['id']}/steps", {"etapes": "de trop"})
    assert len(_etapes(web, t)) == 20


def test_conflit_etag_sur_une_etape(web):
    t = _avec_etapes(web, "T", "a")
    ancien = _etag(web, t)
    web.todo("task", "edit", t["id"], "--title", "Changée ailleurs")
    web.post(f"/tasks/{t['id']}/steps/1/done", {"etag": ancien})
    assert _etapes(web, t) == [("a", False)]
    assert "modifiée depuis" in web.get(f"/tasks/{t['id']}").text


def test_auto_done_annonce_la_fin_de_la_tache(web):
    web.todo("config", "set", "steps.auto_done", "true")
    t = _avec_etapes(web, "T", "a", "b")
    web.post(f"/tasks/{t['id']}/steps/1/done")
    web.post(f"/tasks/{t['id']}/steps/2/done")
    assert web.taches("--status", "done")[0]["id"] == t["id"]
    assert "la tâche est terminée" in web.get(f"/tasks/{t['id']}").text


def test_terminer_refuse_avec_etapes_ouvertes(web):
    web.todo("config", "set", "steps.on_done", "refuse")
    t = _avec_etapes(web, "T", "a")
    web.post(f"/tasks/{t['id']}/done")
    assert web.taches("--status", "todo")[0]["id"] == t["id"]
    assert "étape" in html.unescape(web.get(f"/tasks/{t['id']}").text).lower()


def test_etapes_actions_invalides(web):
    t = _avec_etapes(web, "T", "a")
    assert web.post(f"/tasks/{t['id']}/steps/1/explose").status_code == 404
    assert web.post("/tasks/zzzz/steps/1/done").status_code == 404
    assert web.post(f"/tasks/{t['id']}/steps/x/done").status_code == 404
    assert web.post(f"/tasks/{t['id']}/steps/1/done", csrf=False).status_code == 400


def test_etapes_echappees_et_sans_script_ni_style_en_ligne(web):
    t = _avec_etapes(web, "T", "<b>gras</b> & <script>x()</script>")
    page = web.get(f"/tasks/{t['id']}").text
    assert "<b>gras</b>" not in page and "&lt;b&gt;gras" in page
    assert not re.search(r"<script(?![^>]*\bsrc=)", page)
    assert not re.search(r"\sstyle=|\son[a-z]+=", page)
