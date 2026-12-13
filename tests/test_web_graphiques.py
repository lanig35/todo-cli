"""Statistiques : graphiques SVG dessinés côté serveur (4.42.0), et choix d'affichage [web] theme / density (4.42.0)."""
import datetime
import os
import re

import pytest

from outils import jour
from test_web import JETON, Navigateur, serveur, une, web  # noqa: F401  (fixture et utilitaires partagés)
from todo_cli import web_graphiques as wg

AUJ = datetime.date(2026, 12, 13)          # un dimanche ; semaine en cours : lundi 7 décembre


def t(creation, echeance=None, terminee=None):
    return {"date_creation": f"{creation} 09:00", "date_echeance": echeance, "date_terminee": f"{terminee} 17:00" if terminee else None}


# ---------------------------------------------------------------- calcul des séries
def test_lundis():
    semaines = wg.lundis(AUJ, 3)
    assert semaines == [datetime.date(2026, 11, 23), datetime.date(2026, 11, 30), datetime.date(2026, 12, 7)]
    assert wg.lundis(datetime.date(2026, 12, 7), 1) == [datetime.date(2026, 12, 7)]      # un lundi est sa propre semaine


def test_terminees_par_semaine():
    semaines = wg.lundis(AUJ, 3)
    taches = [t("2026-11-01", terminee="2026-11-23"), t("2026-11-01", terminee="2026-11-29"),   # lundi et dimanche : même semaine
              t("2026-11-01", terminee="2026-12-07"), t("2026-11-01", terminee="2026-11-22"),   # la 4ᵉ est avant la période
              t("2026-11-01")]
    assert wg.terminees_par_semaine(taches, semaines) == [2, 0, 1]


def test_retard_par_semaine():
    semaines = wg.lundis(AUJ, 3)            # fins : 29 nov., 6 déc., aujourd'hui 13 déc.
    taches = [
        t("2026-11-01", echeance="2026-11-20"),                                  # en retard tout du long
        t("2026-11-01", echeance="2026-12-01", terminee="2026-12-03"),           # échéance passée le 6 ? non, terminée le 3
        t("2026-11-01", echeance="2026-12-01", terminee="2026-12-10"),           # en retard le 6, plus le 13
        t("2026-12-08", echeance="2026-12-09"),                                  # créée après le 6 : seulement le 13
        t("2026-11-01", echeance="2026-12-13"),                                  # due aujourd'hui : pas en retard
        t("2026-11-01"),                                                         # sans échéance
    ]
    assert wg.retard_par_semaine(taches, semaines, AUJ) == [1, 2, 2]


def test_series_et_resume():
    d = wg.series([t("2026-11-01", terminee="2026-12-01"), t("2026-11-01", terminee="2026-12-08")], AUJ, n=4)
    assert [s["lundi"] for s in d["semaines"]] == ["2026-11-16", "2026-11-23", "2026-11-30", "2026-12-07"]
    assert d["terminees"] == [0, 0, 1, 1] and d["moyenne_terminees"] == 0.3     # 1 sur les 3 semaines complètes
    assert d["semaines"][-1]["long"] == "semaine du 7 déc."


@pytest.mark.parametrize("maximum, attendu", [(0, [0, 1]), (3, [0, 1, 2, 3]), (7, [0, 2, 4, 6, 8]), (15, [0, 5, 10, 15]), (180, [0, 50, 100, 150, 200])])
def test_graduations(maximum, attendu):
    assert wg._graduations(maximum) == attendu


# ---------------------------------------------------------------- dessin
def test_svg_accessible_et_sans_style():
    d = wg.series([t("2026-11-01", echeance="2026-11-20"), t("2026-11-01", terminee="2026-12-01"),
                   t("2026-11-01", terminee="2026-12-08")], AUJ)
    for svg, titre in ((wg.svg_terminees(d), "Tâches terminées par semaine"), (wg.svg_retard(d), "Tâches en retard en fin de semaine")):
        assert svg.startswith('<svg class="graphique"') and svg.endswith("</svg>")
        assert re.search(r'role="img" aria-labelledby="g-\w+-titre g-\w+-desc"', svg) and f">{titre}</title>" in svg
        assert " style=" not in svg and "<script" not in svg
        assert svg.count('<g class="g-point"><title>') == wg.SEMAINES              # une infobulle par semaine
    assert "g-en-cours" in wg.svg_terminees(d) and "g-repere" in wg.svg_terminees(d)
    assert 'class="g-marque g-fin"' in wg.svg_retard(d)


def test_svg_sans_aucune_donnee():
    d = wg.series([], AUJ)
    assert d["terminees"] == [0] * wg.SEMAINES and "g-colonne" not in wg.svg_terminees(d) and "g-repere" not in wg.svg_terminees(d)
    assert "g-ligne" in wg.svg_retard(d)                                           # une ligne à zéro, pas d'erreur


# ---------------------------------------------------------------- page
def test_page_stats_montre_les_graphiques(web):
    une(web, "Vieille", due=jour(-5))
    t2 = une(web, "Finie")
    assert web.todo("done", t2["id"]).code == 0
    page = web.get("/stats").text
    assert page.count('<figure class="card') == 2 and page.count("<svg class=\"graphique\"") == 2
    assert "Retard qui s’accumule" in page and "1 tâche en retard aujourd’hui" in page
    assert page.count("Voir les données") == 2 and page.count('<th scope="col">Semaine</th>') == 2
    assert "Total" in page and "Avancement" in page                              # les chiffres restent


# ---------------------------------------------------------------- choix d'affichage
def navigateur(todo, monkeypatch, config):
    todo.config(config)
    monkeypatch.setattr("todo_cli.reglages._cache", None)                       # le serveur relit le fichier, comme à son démarrage
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    return Navigateur(serveur.creer_application(token=JETON), todo).connecter()


def test_affichage_par_defaut(web):
    page = web.get("/").text
    assert '<html lang="fr" data-theme="auto" data-bs-theme="light">' in page and 'class="bg-body-tertiary densite-compact"' in page


def test_affichage_configure(todo, monkeypatch):
    b = navigateur(todo, monkeypatch, "[web]\ntheme = dark\ndensity = comfortable\n")
    page = b.get("/").text
    assert 'data-theme="dark" data-bs-theme="dark"' in page and "densite-comfortable" in page
    assert 'data-theme="dark"' in b.get("/login").text                         # la page de connexion aussi


def test_affichage_valeur_inconnue(todo, monkeypatch):
    b = navigateur(todo, monkeypatch, "[web]\ntheme = violet\n")
    assert 'data-theme="auto"' in b.get("/").text                               # valeur refusée : le défaut


def test_feuille_et_script_connaissent_les_choix(web):
    css, js = web.get("/static/app.css").text, web.get("/static/app.js").text
    assert "body.densite-comfortable" in css and ".graphique-retard" in css
    assert 'getAttribute("data-theme")' in js
