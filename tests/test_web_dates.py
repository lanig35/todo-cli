"""Dates lisibles de l'interface web (todo_cli/web_dates.py, 4.36.0)."""
import pytest

from todo_cli import web_dates as wd

AUJ = "2026-12-13"          # un dimanche


@pytest.mark.parametrize("valeur, attendu", [
    ("2026-12-13", "aujourd'hui"),
    ("2026-12-14", "demain"),
    ("2026-12-12", "hier"),
    ("2026-12-15", "mardi"),
    ("2026-12-19", "samedi"),
    ("2026-12-20", "20 déc."),            # 7 jours : plus dans la semaine qui vient
    ("2026-12-10", "jeudi dernier"),
    ("2026-12-06", "6 déc."),
    ("2027-01-01", "1er janv. 2027"),
    ("2026-12-14 09:30", "demain"),
])
def test_relative(valeur, attendu):
    assert wd.relative(valeur, AUJ) == attendu


@pytest.mark.parametrize("valeur, attendu", [
    ("2026-12-12", "depuis hier"),
    ("2026-12-10", "de 3 j"),
    ("2026-10-15", "de 59 j"),
    ("2026-10-14", "depuis le 14 oct."),
    ("2025-11-02", "depuis le 2 nov. 2025"),
])
def test_retard(valeur, attendu):
    assert wd.retard(valeur, AUJ) == attendu


def test_longue_et_moment():
    assert wd.longue("2026-12-14") == "lundi 14 décembre 2026"
    assert wd.longue("2026-12-01 08:05") == "mardi 1er décembre 2026 à 08:05"
    assert wd.moment("2026-12-13 21:12", AUJ) == "aujourd'hui à 21:12"
    assert wd.moment("2026-12-12 08:30:59", AUJ) == "hier à 08:30"
    assert wd.moment("2026-11-30 10:00", AUJ) == "30 nov. à 10:00"
    assert wd.moment("2026-12-12", AUJ) == "hier"


@pytest.mark.parametrize("valeur", ["", None, "bientôt", "2026-13-40"])
def test_valeur_illisible_rendue_telle_quelle(valeur):
    assert wd.relative(valeur, AUJ) == (valeur or "")
    assert wd.longue(valeur) == (valeur or "")
    assert wd.moment(valeur, AUJ) == (valeur or "")
    assert wd.retard(valeur, AUJ) == ""
