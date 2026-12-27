"""TUI (4.88.0) : Markdown léger dans la fiche (gras, italique, code, liens soulignés), liens cliquables OSC 8, touche o."""
import base64
import time

import pytest

pytest.importorskip("curses")

from test_tui import JETON, Terminal, hote, une  # noqa: F401, E402  (fixture : serveur réel dans un fil)
from todo_cli import texte_riche, tui  # noqa: E402

FICHE = {
    "id": "a1b2c3d4", "titre": "Réunion", "priorite": "medium", "statut": "todo", "tags": [],
    "description": "Voir **le wiki** : https://wiki.exemple.fr/r\n\n- budget *2027*\n- `salle B`",
    "etapes": [{"texte": "Relire [le budget](https://doc.exemple.fr/b)", "fait": False}],
    "notes": [{"date": "2026-12-27 10:00", "action": "note", "texte": "OK\n- https://wiki.exemple.fr/r\n- https://n.fr"}],
    "temps": [{"date": "2026-12-27", "minutes": 30, "note": "lu https://t.fr"}],
}


def _lignes(section):
    return [x for x in tui.elements_fiche(FICHE, 60) if x[3] == section and x[2]]


def test_description_mise_en_forme_sans_syntaxe():
    textes = [str(t) for t, *_ in _lignes(3)]
    assert textes == ["  Voir le wiki : https://wiki.exemple.fr/r", "", "  • budget 2027", "  • salle B"]
    premiere = _lignes(3)[0][0]
    assert isinstance(premiere, tui.LigneRiche)
    assert [(p.texte, sorted(p.styles), p.url) for p in premiere.morceaux if p.styles or p.url] == [
        ("le wiki", ["gras"], None), ("https://wiki.exemple.fr/r", [], "https://wiki.exemple.fr/r")]
    code = _lignes(3)[3][0].morceaux
    assert ("salle B", frozenset({texte_riche.CODE})) in [(p.texte, p.styles) for p in code]


def test_notes_etapes_temps():
    notes = [str(t) for t, *_ in _lignes(4)][1:]
    assert notes == ["    OK", "", "    • https://wiki.exemple.fr/r", "    • https://n.fr"]
    etape = _lignes(2)[0][0]
    assert str(etape).endswith("Relire le budget") and any(p.url == "https://doc.exemple.fr/b" for p in etape.morceaux)
    temps = _lignes(6)[0][0]
    assert str(temps).endswith("lu https://t.fr") and temps.morceaux[-1].url == "https://t.fr"
    assert tui.lignes_fiche(FICHE, 60)                   # le contrat (texte, style) tient toujours


def test_ligne_trop_longue_coupee_avec_styles():
    ligne = tui.riche_tronque("  ", texte_riche.morceaux_ligne("**un texte très long** https://exemple.fr/x"), 12)
    assert str(ligne) == "  un texte …" and tui.largeur(str(ligne)) == 12
    assert ligne.morceaux[1].styles == {texte_riche.GRAS}


def test_envelopper_coupe_aux_espaces_et_aligne_les_listes():
    lignes = ["".join(p.texte for p in l) for l in texte_riche.envelopper("- un élément assez long pour deux lignes\n2. b", 20, "  ")]
    assert lignes == ["  • un élément assez", "    long pour deux", "    lignes", "", "  2. b"]
    assert all(len(x) <= 20 for x in lignes)
    assert texte_riche.envelopper("", 20) == [[]]
    mot = texte_riche.envelopper("https://exemple.fr/" + "x" * 40, 20)
    assert all(len("".join(p.texte for p in l)) <= 20 for l in mot) and all(p.url for l in mot for p in l)


def test_liens_fiche_ceux_de_la_ligne_choisie_d_abord():
    tous = tui.liens_fiche(FICHE)
    assert [u for _, u, _ in tous] == ["https://wiki.exemple.fr/r", "https://doc.exemple.fr/b", "https://n.fr", "https://t.fr"]
    assert [p for *_, p in tous] == ["description", "étape 1", "note 1", "temps 1"]
    assert [u for _, u, _ in tui.liens_fiche(FICHE, ("note", 1))][:2] == ["https://wiki.exemple.fr/r", "https://n.fr"]
    assert tui.liens_fiche({"titre": "x"}) == []


def test_lien_avec_caractere_de_controle_refuse():
    assert texte_riche.liens("https://a.fr/\x1b]8;;x") == [] or all(u.isprintable() for _, u in texte_riche.liens("https://a.fr/\x1b]8;;x"))
    assert texte_riche.lien_sur("https://a.fr/\x1b") is None


@pytest.mark.parametrize("terme, tmux, reglage, attendu", [
    ("xterm-256color", "", "auto", True), ("linux", "", "auto", False), ("dumb", "", "auto", False),
    ("screen-256color", "", "auto", False), ("screen-256color", "/tmp/tmux", "auto", True), ("tmux-256color", "", "auto", True),
    ("linux", "", "on", True), ("xterm", "", "off", False),
])
def test_hyperliens_actifs(monkeypatch, terme, tmux, reglage, attendu):
    monkeypatch.setenv("TERM", terme)
    monkeypatch.setenv("TMUX", tmux)
    monkeypatch.setattr(tui.reglages, "obtenir", lambda section, cle: reglage)
    assert tui.hyperliens_actifs() is attendu


def _fiche_terminal(hote, env_extra):
    t = une(hote.todo, "Lire la doc", "--desc", "Voir **le guide** : https://exemple.fr/guide")
    hote.todo("note", "add", t["id"], "Aussi [la FAQ](https://exemple.fr/faq)")
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON, "DISPLAY": "", "WAYLAND_DISPLAY": "", **env_extra}
    term = Terminal(env, hote.url)
    assert term.attendre("Lire la doc")
    time.sleep(0.8)
    term.envoyer("\r")
    assert term.attendre("o liens") or term.attendre("1-6 section")
    return term


def test_tui_liens_cliquables_et_touche_o(hote):
    term = _fiche_terminal(hote, {})
    try:
        assert term.attendre("\x1b]8;;https://exemple.fr/guide\x1b\\")          # OSC 8 autour de l'adresse de la description
        assert term.attendre("\x1b]8;;https://exemple.fr/faq\x1b\\la FAQ")       # et autour du texte du lien de la note
        assert term.attendre("le guide")                                          # la syntaxe a disparu
        assert b"**le guide**" not in term.sortie
        term.envoyer("o")                                                         # deux liens : un menu
        assert term.attendre("Liens de la fiche")
        term.envoyer("j\r")                                                       # le second : la FAQ
        assert term.attendre("Adresse copiée (si le terminal le permet) : https://exemple.fr/faq")
        assert ("\x1b]52;c;" + base64.b64encode(b"https://exemple.fr/faq").decode()).encode() in term.sortie
        term.envoyer("\x1bq")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()


def test_tui_sans_hyperliens(hote):
    term = _fiche_terminal(hote, {"TODO_TUI_HYPERLINKS": "off"})
    try:
        assert term.attendre("le guide") and term.attendre("https://exemple.fr/guide")
        time.sleep(0.5)
        assert b"\x1b]8;;" not in term.sortie
        term.envoyer("\x1bq")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
