"""Texte enrichi (4.87.0) : Markdown léger des descriptions, notes et étapes, rendu sûr ; éditeur et aperçu du web."""
import re

import pytest

from todo_cli import texte_riche as tr
from test_web import une, web  # noqa: F401  (fixture et utilitaires partagés)


# ---------------------------------------------------------------- analyse et rendu
@pytest.mark.parametrize("texte, attendu", [
    ("**gras**", "<p><strong>gras</strong></p>"),
    ("*ital* et _ital_", "<p><em>ital</em> et <em>ital</em></p>"),
    ("`a*b*c`", "<p><code>a*b*c</code></p>"),
    ("2*3*4 et nom_de_variable", "<p>2*3*4 et nom_de_variable</p>"),
    (r"\*pas ital\*", "<p>*pas ital*</p>"),
    ("a\nb", "<p>a<br>\nb</p>"),
    ("a\n\nb", "<p>a</p>\n<p>b</p>"),
    ("- un\n* deux\n+ trois", "<ul><li>un</li><li>deux</li><li>trois</li></ul>"),
    ("3. c\n4) d", '<ol start="3"><li>c</li><li>d</li></ol>'),
    ("", ""),
])
def test_rendu(texte, attendu):
    assert tr.en_html(texte) == attendu


def test_liens_et_adresses_nues():
    html = tr.en_html("Voir [la doc](https://x.org/a?b=1&c=2), https://ex.com/p). Ou www.site.fr.")
    assert '<a href="https://x.org/a?b=1&amp;c=2" rel="noopener noreferrer nofollow" target="_blank">la doc</a>' in html
    assert '>https://ex.com/p</a>). ' in html                      # ponctuation et parenthèse fermante laissées dehors
    assert 'href="https://www.site.fr"' in html and ">www.site.fr</a>." in html
    assert tr.liens("[a](https://a.fr) https://a.fr https://b.fr") == [("a", "https://a.fr"), ("https://b.fr", "https://b.fr")]
    # parenthèses équilibrées gardées (Wikipédia)
    assert tr.liens("(https://fr.wikipedia.org/wiki/Python_(langage))") == [("https://fr.wikipedia.org/wiki/Python_(langage)",) * 2]


@pytest.mark.parametrize("texte", [
    "<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "[x](javascript:alert(1))", "[x](JavaScript:alert)",
    '[x](https://a.fr" onmouseover="alert(1))', "**<b>gras</b>**", "`<i>`",
])
def test_rendu_sur(texte):
    html = tr.en_html(texte)
    assert not re.search(r"<(script|img|b|i)\b", html) and "javascript:" not in html.lower().replace("[x](javascript:", "")
    assert all(a.startswith(("http://", "https://", "mailto:")) for a in re.findall(r'href="([^"]*)"', html))
    assert "onmouseover=" not in html or '"' not in html.split("onmouseover=")[0][-1:]


def test_mailto_seulement_dans_un_lien():
    assert tr.liens("[écrire](mailto:a@b.fr)") == [("écrire", "mailto:a@b.fr")]
    assert tr.liens("mailto:a@b.fr") == []


def test_style_dans_un_lien_et_lien_dans_un_style():
    assert tr.en_html("[**gras**](https://a.fr)") == '<p><a href="https://a.fr" rel="noopener noreferrer nofollow" target="_blank"><strong>gras</strong></a></p>'
    assert '<a href="https://a.fr" rel="noopener noreferrer nofollow" target="_blank"><strong>https://a.fr</strong></a>' in tr.en_html("**https://a.fr**")


def test_ligne_et_brut():
    assert tr.en_html_ligne("**a**\n- b") == "<strong>a</strong> - b"
    assert tr.brut("x **y**\n- [z](https://z.fr)\n- w\n\nfin") == "x y\n\n• z\n• w\n\nfin"


# ---------------------------------------------------------------- web
def test_detail_rend_description_notes_etapes(web):
    t = une(web, "Riche", desc="Lire **ceci** : https://exemple.fr/doc\n- un\n- deux")
    web.todo("note", "add", t["id"], "voir [le ticket](https://suivi.fr/42)\n- point A")
    web.todo("step", "add", t["id"], "Relire https://exemple.fr/etape")
    page = web.get(f"/tasks/{t['id']}").text
    assert "<strong>ceci</strong>" in page and '<a href="https://exemple.fr/doc"' in page and "<li>deux</li>" in page
    assert '<a href="https://suivi.fr/42" rel="noopener noreferrer nofollow" target="_blank">le ticket</a>' in page
    assert "<li>point A</li>" in page
    assert 'href="https://exemple.fr/etape"' in page and "lien-etape" in page
    # l'éditeur : barre, aperçu, champ marqué data-md ; la note se saisit dans une zone de plusieurs lignes
    assert 'data-format="gras"' in page and 'data-onglet="apercu"' in page
    assert re.search(r'<textarea[^>]*name="note"[^>]*data-raccourci="n"', page)
    assert re.search(r'<textarea[^>]*id="e-desc"[^>]*data-md', page)


def test_note_multiligne_par_le_web(web):
    t = une(web, "Notes")
    web.post(f"/tasks/{t['id']}/note", {"note": "ligne 1\r\n- a\r\n- b"})
    assert [n["texte"] for n in web.taches()[0]["notes"]] == ["ligne 1\n- a\n- b"]


def test_note_modifier_et_supprimer_par_le_web(web):
    t = une(web, "Notes")
    web.todo("note", "add", t["id"], "première")
    web.todo("note", "add", t["id"], "seconde")
    r = web.post(f"/tasks/{t['id']}/notes/1/edit", {"note": "**corrigée**"})
    assert r.status_code in (200, 302, 303)
    notes = web.taches()[0]["notes"]
    assert [n["texte"] for n in notes] == ["**corrigée**", "seconde"] and notes[0].get("modifiee")
    web.post(f"/tasks/{t['id']}/notes/1/edit", {"note": "  "})            # vide : refusé, rien ne change
    assert web.taches()[0]["notes"][0]["texte"] == "**corrigée**"
    web.post(f"/tasks/{t['id']}/notes/2/delete")
    assert [n["texte"] for n in web.taches()[0]["notes"]] == ["**corrigée**"]
    assert web.post(f"/tasks/{t['id']}/notes/1/autre").status_code == 404
    page = web.get(f"/tasks/{t['id']}").text
    assert "<strong>corrigée</strong>" in page and "modifiée" in page


def test_note_modifier_annulable(web):
    t = une(web, "Notes")
    web.todo("note", "add", t["id"], "avant")
    page = web.post(f"/tasks/{t['id']}/notes/1/edit", {"note": "après"}, follow_redirects=True).text
    assert "Note modifiée." in page and "Annuler" in page


def test_apercu_texte(web):
    r = web.post("/text/preview", {"texte": "**a** <script>x</script>\n- https://b.fr"})
    assert r.status_code == 200 and r.headers["Content-Type"].startswith("text/html")
    assert "<strong>a</strong> &lt;script&gt;" in r.text and '<li><a href="https://b.fr"' in r.text
    assert "Rien à afficher" in web.post("/text/preview", {"texte": "  "}).text
    assert web.post("/text/preview", {"texte": "x"}, csrf=False).status_code == 400     # jeton CSRF exigé


def test_note_du_temps_passe(web):
    t = une(web, "Temps")
    assert web.todo("task", "log", t["id"], "10m", "--note", "lu https://t.fr/x").code == 0
    assert '<a href="https://t.fr/x"' in web.get(f"/tasks/{t['id']}").text
