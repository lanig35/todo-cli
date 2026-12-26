"""Table des raccourcis de la TUI (4.82.0) : une seule source pour les touches, la barre du bas et l'aide.

Ces tests tournent sans terminal : ils vérifient la table elle-même, sa cohérence avec `tui.Ecran` et le README, et les fonctions
pures de mise en page (barre, aide, fenêtres de défilement).
"""
import pathlib
import re

import pytest

pytest.importorskip("curses")

from todo_cli import tui, tui_raccourcis  # noqa: E402

ECRANS = tui_raccourcis.ECRANS
README = (pathlib.Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")


def actives(ecran):
    return [r for r in ECRANS[ecran] if r.action]


@pytest.mark.parametrize("ecran", sorted(ECRANS))
def test_chaque_action_existe_dans_l_ecran(ecran):
    for r in actives(ecran):
        assert callable(getattr(tui.Ecran, "a_" + r.action, None)), f"{ecran} : {r.touches} → a_{r.action} absente de tui.Ecran"


def test_chaque_methode_d_action_sert():
    utilisees = {r.action for ecran in ECRANS for r in actives(ecran)}
    methodes = {nom[2:] for nom in dir(tui.Ecran) if nom.startswith("a_")}
    assert methodes - utilisees == set(), "méthodes a_… sans touche dans tui_raccourcis"


@pytest.mark.parametrize("ecran", sorted(ECRANS))
def test_une_touche_une_seule_action_par_ecran(ecran):
    vues = {}
    for r in actives(ecran):
        for touche in r.touches:
            assert touche not in vues, f"{ecran} : « {touche} » sert à {vues[touche]} et à {r.action}"
            vues[touche] = r.action


@pytest.mark.parametrize("ecran", sorted(ECRANS))
def test_chaque_ecran_a_une_aide_ou_s_en_ferme(ecran):
    actions = {r.action for r in actives(ecran)}
    assert ("aide" in actions) != (ecran == "aide")
    assert "fermer_page" in actions or ecran not in ("aide", "journal")      # aide et journal se referment (pile d'écrans)


def test_noms_des_touches_speciales_connus():
    """Une touche spéciale de la table doit être un nom que `tui.nom_touche` sait produire."""
    for ecran in ECRANS:
        for r in actives(ecran):
            for touche in r.touches:
                assert len(touche) == 1 or touche in tui_raccourcis.NOMS_SPECIAUX, (ecran, touche)


def test_nom_touche():
    curses = pytest.importorskip("curses")
    assert tui.nom_touche("j") == "j"
    assert tui.nom_touche("\n") == tui.nom_touche("\r") == tui.nom_touche(curses.KEY_ENTER) == "Entrée"
    assert tui.nom_touche("\x1b") == "Esc" and tui.nom_touche(" ") == "Espace"
    assert tui.nom_touche(curses.KEY_DOWN) == "↓" and tui.nom_touche(curses.KEY_NPAGE) == "PgDn"
    assert tui.nom_touche(curses.KEY_F1) == ""                  # touche inconnue : aucune action


def test_trouver():
    assert tui_raccourcis.trouver("liste", "G").action == "fin"
    assert tui_raccourcis.trouver("liste", "t").action == "filtrer_tag"
    assert tui_raccourcis.trouver("fiche", "t").action == "modifier_tags"      # même touche, autre écran
    assert tui_raccourcis.trouver("historique", "R").action == "restaurer"
    assert tui_raccourcis.trouver("liste", "« n sur N tâches »") is None        # ligne d'explication : jamais exécutée
    assert tui_raccourcis.trouver("liste", "Z") is None


@pytest.mark.parametrize("ecran", sorted(ECRANS))
@pytest.mark.parametrize("n", [30, 50, 78, 98, 200])
def test_barre_tient_dans_la_largeur(ecran, n):
    texte = tui_raccourcis.barre(ecran, n)
    assert len(texte) <= n
    complete = tui_raccourcis.SEPARATEUR.join(r.barre for r in ECRANS[ecran] if r.barre)
    if len(complete) > n:
        assert texte.endswith("? aide"), texte                 # tronquée : l'aide est toujours annoncée


def test_barre_essentiels_d_abord():
    etroite = tui_raccourcis.barre("liste", 78)
    for morceau in ("j/k naviguer", "Entrée fiche", "a ajouter", "d terminer"):
        assert morceau in etroite
    assert "Esc retour" in tui_raccourcis.barre("fiche", 60)


@pytest.mark.parametrize("ecran", sorted(ECRANS))
def test_aide_cite_chaque_touche(ecran):
    texte = "\n".join(x for x, _ in tui.lignes_aide(ecran, 100))
    for r in ECRANS[ecran]:
        assert " ".join(r.touches) in texte, r
        assert r.libelle.split()[0] in texte, r


def test_aide_sur_terminal_etroit():
    for ecran in ECRANS:
        for texte, _ in tui.lignes_aide(ecran, 40):
            assert tui.largeur(texte) <= 40, texte


def _section_tui_du_readme():
    debut = README.index("### Interface texte (TUI)")
    return README[debut:README.index("\n### ", debut + 10)]


@pytest.mark.parametrize("ecran", ["liste", "fiche", "historique"])
def test_readme_cite_chaque_touche(ecran):
    """Le tableau du README doit citer chaque touche (entre accents graves) : la table est la référence."""
    tableau = "\n".join(x for x in _section_tui_du_readme().splitlines() if x.startswith("|"))
    citees = set(re.findall(r"`([^`]+)`", tableau))
    citees |= {mot for c in list(citees) for mot in c.split()}
    for r in actives(ecran):
        for touche in r.touches:
            if touche in ("←", "→", "l", "h", "Q"):              # variantes secondaires, citées dans l'aide de la TUI
                continue
            assert touche in citees, f"README : touche « {touche} » ({ecran}, {r.action}) absente de la section TUI"


# ---------------------------------------------------------------------- fenêtres de défilement
@pytest.mark.parametrize("visibles", [3, 4, 10, 27])
def test_fenetre_garde_la_selection_visible(visibles):
    for total in (0, 1, visibles - 1, visibles, visibles + 1, 3 * visibles + 5):
        for sel in range(max(total, 1)):
            haut, place, dessus, dessous = tui.fenetre(total, sel, visibles)
            lignes = place + (1 if dessus else 0) + (1 if dessous else 0)
            assert lignes <= visibles, (total, sel, visibles)
            assert dessus == haut and dessus + place + dessous == total
            if total:
                assert haut <= sel < haut + place, (total, sel, visibles, haut, place)


def test_fenetre_sans_indicateur_quand_tout_tient():
    assert tui.fenetre(5, 2, 10) == (0, 5, 0, 0)
    assert tui.fenetre(10, 9, 10) == (0, 10, 0, 0)
    haut, place, dessus, dessous = tui.fenetre(40, 0, 27)
    assert (haut, dessus) == (0, 0) and place == 26 and dessous == 14     # en haut : seul l'indicateur du bas
    haut, place, dessus, dessous = tui.fenetre(40, 39, 27)
    assert dessous == 0 and place == 26 and dessus == 14                   # en bas : seul celui du haut


@pytest.mark.parametrize("visibles", [3, 5, 27])
def test_fenetre_lignes(visibles):
    for total in (0, 2, visibles, visibles + 1, 4 * visibles):
        for defil in range(0, total + 5):
            d, place, dessus, dessous = tui.fenetre_lignes(total, defil, visibles)
            assert place + (1 if dessus else 0) + (1 if dessous else 0) <= visibles
            assert dessus == d and d + place + dessous == total
    d, place, dessus, dessous = tui.fenetre_lignes(100, 10 ** 9, 20)       # « G » : la fin du texte est visible
    assert dessous == 0 and d + place == 100
