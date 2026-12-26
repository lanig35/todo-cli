"""TUI (4.65.0) : états (s, z, C), filtres par état, temps de travail (T, R, =) et affichage (liste, fiche, agenda, stats)."""
import pytest

from test_tui import hote, une  # noqa: F401  (fixture et utilitaire partagés)

pytest.importorskip("flask")
pytest.importorskip("requests")

from todo_cli import tui  # noqa: E402
from todo_cli.tui_modele import Etat  # noqa: E402


def courante(e, titre):
    return next(t for t in e.taches if t["titre"] == titre)


# ---------------------------------------------------------------- modèle
def test_annuler_avec_motif_et_rouvrir(hote):  # noqa: F811
    une(hote.todo, "Rapport")
    e = Etat(hote.client())
    e.charger()
    assert e.annuler_tache("plus utile") and e.message == ("ok", "Tâche annulée")
    t = hote.todo("list", "--status", "done", "--format", "json").json()[0]
    assert t["etat"] == "cancelled" and t["notes"][-1]["texte"] == "plus utile"
    e.statut = "cancelled"
    e.charger()
    assert [x["titre"] for x in e.taches] == ["Rapport"]
    assert not e.basculer_demarrage() and "fermée" in e.message[1]
    assert e.basculer_termine() and e.message[1] == "Tâche rouverte"


def test_filtres_en_cours_et_suspendues(hote):  # noqa: F811
    a, b = une(hote.todo, "A"), une(hote.todo, "B")
    une(hote.todo, "C")
    hote.todo("task", "start", a["id"], b["id"])
    hote.todo("task", "pause", b["id"])
    e = Etat(hote.client())
    e.cycler_statut()
    assert e.statut == "doing" and [t["titre"] for t in e.taches] == ["A"] and "en cours" in e.libelle_filtres()
    e.cycler_statut()
    assert e.statut == "paused" and [t["titre"] for t in e.taches] == ["B"]


def test_noter_du_temps_et_le_reste_depuis_la_fiche(hote):  # noqa: F811
    t = une(hote.todo, "Rapport", "--estimate", "2h")
    e = Etat(hote.client())
    e.charger()
    assert e.ouvrir_fiche(t["id"])
    assert e.noter_temps("45m", "plan", "1h") and e.message == ("ok", "Temps noté.")
    assert e.fiche["passe_minutes"] == 45 and e.fiche["reste"] == 60 and e.fiche["temps"][0]["note"] == "plan"
    assert e.noter_temps("1h30") and e.fiche["passe_minutes"] == 135 and e.fiche["reste"] == 60      # reste inchangé
    assert e.saisir_reste("0m") and e.fiche["reste"] == 0
    assert not e.noter_temps("90") and e.message[0] == "erreur"
    assert e.estimer("3h") and e.fiche["estimation"] == 180
    assert e.estimer("") and e.fiche["estimation"] is None


def test_temps_sur_la_selection_de_la_liste(hote):  # noqa: F811
    une(hote.todo, "Rapport")
    e = Etat(hote.client())
    e.charger()
    assert e.noter_temps("30m") and courante(e, "Rapport")["passe_minutes"] == 30


# ---------------------------------------------------------------- mise en page
def test_ligne_marques_et_temps():
    base = {"id": "a" * 36, "titre": "T", "priorite": "medium", "statut": "A FAIRE", "tags": []}
    assert tui.ligne_tache({**base, "etat": "paused", "demarree": "x"}, 100, "2026-06-01")[0][0].startswith("⏸")
    assert tui.ligne_tache({**base, "statut": "TERMINE", "etat": "cancelled"}, 100, "2026-06-01")[0][0].startswith("✗")
    segs = tui.ligne_tache({**base, "estimation": 60, "passe_minutes": 90}, 100, "2026-06-01")
    assert (" ⏱1h30/1h", "rouge") in segs
    segs = tui.ligne_tache({**base, "passe_minutes": 45}, 100, "2026-06-01")
    assert (" ⏱45m", "dim") in segs


def test_fiche_agenda_stats():
    t = {"id": "i" * 36, "titre": "Titre", "description": "", "priorite": "high", "statut": "A FAIRE", "etat": "paused",
         "date_creation": "2026-11-25 10:00", "demarree": "2026-11-25 11:00", "tags": [], "notes": [], "pieces_jointes": [],
         "transitions": [{"instant": "2026-11-25 11:00", "de": "todo", "vers": "doing"},
                         {"instant": "2026-11-26 09:00", "de": "doing", "vers": "paused"}],
         "estimation": 60, "passe_minutes": 90, "reste": 15, "temps": [{"date": "2026-11-25", "minutes": 90, "note": "plan"}]}
    texte = "\n".join(x for x, _ in tui.lignes_fiche(t, 80))
    for attendu in ("suspendue depuis 2026-11-26 09:00", "estimé 1h · passé 1h30 · reste 15m · dépassement 30m",
                    "Temps passé (1 entrée)", "plan"):
        assert attendu in texte, attendu
    assert "Annulée" in "\n".join(x for x, _ in tui.lignes_fiche({**t, "statut": "TERMINE", "etat": "cancelled",
                                                                   "date_terminee": "2026-11-27 10:00"}, 80))
    ag = {"debut": "2026-11-25", "fin": "2026-11-27", "en_retard": [],
          "jours": [{"date": "2026-11-26", "reste_minutes": 90,
                     "taches": [{"titre": "Demain", "priorite": "medium", "statut": "A FAIRE", "etat": "doing", "reste": 90}]}]}
    texte = "\n".join(x for x, _ in tui.lignes_agenda(ag, 80))
    assert "1h30 à faire" in texte and "▶ M Demain" in texte and "[reste 1h30]" in texte
    st = "\n".join(x for x, _ in tui.lignes_stats({"total": 4, "suspendues": 1, "reste_total": 90, "depassements": 2}, 60))
    assert "Suspendues" in st and "1h30" in st and "En dépassement" in st


def test_aide_liste_les_nouvelles_touches():
    aide = "\n".join(x for x, _ in tui.lignes_aide("liste", 100) + tui.lignes_aide("fiche", 100))
    for touche in ("  z ", "  C ", "  T ", "  R ", "  = "):
        assert touche in aide, touche
