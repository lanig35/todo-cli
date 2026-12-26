"""4.86.0 : `POST /api/v1/tasks/bulk` et la sélection multiple de la TUI (Espace, *, Esc, actions groupées, un seul `u`)."""
import time

import pytest

from test_tui import JETON, Terminal, hote, une  # noqa: F401  (fixture : serveur réel dans un fil)
from todo_cli.client import ErreurClient
from todo_cli.tui_modele import Etat


def _api(hote, corps):
    s = hote.client().session
    return s.post(hote.url + "/api/v1/tasks/bulk", json=corps)


def _liste(hote, *options):
    """Tâches à faire (`list` sans filtre montre aussi les terminées), par titre."""
    return {t["titre"]: t for t in hote.todo("list", "--status", "todo", "--format", "json", *options).json()}


# ---------------------------------------------------------------- API
def test_api_lot_terminer_puis_un_seul_undo(hote):
    une(hote.todo, "Avant")                                          # todo undo restaure une sauvegarde : il en faut une
    a, b = une(hote.todo, "Un"), une(hote.todo, "Deux")
    r = _api(hote, {"action": "done", "ids": [a["id"], b["id"][:8], a["id"]]})     # préfixe et doublon acceptés
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["count"], d["failed"]) == (2, 0) and {t["titre"] for t in d["tasks"]} == {"Un", "Deux"}
    assert r.headers["X-Todo-Access"] == "full"
    assert set(_liste(hote)) == {"Avant"}
    c = hote.client()
    n = c.changements("now")["last_seq"]
    c.annuler(n)                                                     # un seul undo défait les deux
    assert set(_liste(hote)) == {"Avant", "Un", "Deux"}


def test_api_lot_avec_valeurs(hote):
    a, b = une(hote.todo, "Un"), une(hote.todo, "Deux")
    ids = [a["id"], b["id"]]
    assert _api(hote, {"action": "prio", "ids": ids, "prio": "high"}).json()["count"] == 2
    assert _api(hote, {"action": "add_tag", "ids": ids, "tags": ["pro", "urgent"]}).status_code == 200
    assert _api(hote, {"action": "remove_tag", "ids": ids, "tags": "urgent"}).status_code == 200
    assert _api(hote, {"action": "postpone", "ids": ids, "to": "2031-01-02"}).status_code == 200
    taches = _liste(hote)
    assert all(t["priorite"] == "high" and t["tags"] == ["pro"] and t["date_echeance"][:10] == "2031-01-02" for t in taches.values())
    assert _api(hote, {"action": "start", "ids": ids}).json()["count"] == 2
    assert {t["etat"] for t in _liste(hote).values()} == {"doing"}


def test_api_lot_succes_partiel(hote):
    a, b = une(hote.todo, "Faite"), une(hote.todo, "À faire")
    hote.todo("done", a["id"])
    r = _api(hote, {"action": "start", "ids": [a["id"], b["id"]]})
    assert r.status_code == 200
    d = r.json()
    assert (d["count"], d["failed"]) == (1, 1) and d["errors"]
    r = _api(hote, {"action": "start", "ids": [a["id"]]})            # rien de fait : l'erreur, comme pour une seule tâche
    assert r.status_code >= 400 and "error" in r.json()


@pytest.mark.parametrize("corps, statut, code", [
    ({"action": "explose", "ids": ["abcd1234"]}, 400, "invalid_body"),
    ({"action": "done", "ids": []}, 422, "empty_id"),
    ({"action": "done", "ids": "abcd1234"}, 400, "invalid_body"),
    ({"action": "postpone", "ids": ["abcd1234"]}, 422, "invalid_combination"),
    ({"action": "prio", "ids": ["abcd1234"], "prio": "énorme"}, 400, "invalid_body"),
    ({"action": "done", "ids": ["abcd1234"], "to": "demain"}, 400, "invalid_body"),
    ({"action": "done", "ids": ["abcd1234"], "inconnu": 1}, 400, "invalid_body"),
    ({"action": "done", "ids": [f"{i:08x}" for i in range(501)]}, 422, "too_many_ids"),
])
def test_api_lot_refus(hote, corps, statut, code):
    r = _api(hote, corps)
    assert (r.status_code, r.json()["error"]["code"]) == (statut, code)


def test_api_lot_clear_trie_la_boite(hote):
    hote.todo("inbox", "add", "Idée")
    t = next(x for x in hote.todo("inbox", "list", "--format", "json").json())
    assert _api(hote, {"action": "clear", "ids": [t["id"]]}).json()["count"] == 1
    assert hote.todo("inbox", "list", "--format", "json").json() == []


# ---------------------------------------------------------------- modèle
def test_modele_cocher_tout_vider_et_filtre(hote):
    for titre in ("Un", "Deux", "Trois"):
        une(hote.todo, titre, *(("--tags", "pro") if titre != "Trois" else ()))
    e = Etat(hote.client())
    e.charger()
    e.basculer_cochee()
    assert len(e.cochees) == 1 and e.ids_cochees() == [e.taches[0]["id"]]
    e.tout_cocher()
    assert len(e.cochees) == 3
    e.tout_cocher()                                                  # déjà toutes cochées : tout décocher
    assert e.cochees == set()
    e.tout_cocher()
    assert e.definir_tag("pro") and len(e.cochees) == 2              # « Trois », caché par le filtre, n'est plus cochée
    e.vider_cochees()
    assert e.cochees == set() and not e.action_lot("done") and "Aucune tâche cochée" in e.message[1]


def test_modele_action_lot_et_u(hote):
    une(hote.todo, "Avant")
    une(hote.todo, "Un")
    une(hote.todo, "Deux")
    e = Etat(hote.client())
    e.charger()
    e.cochees = {t["id"] for t in e.taches if t["titre"] in ("Un", "Deux")}
    assert e.action_lot("done") and e.message == ("ok", "2 tâches terminées.") and e.cochees == set()
    assert [t["titre"] for t in e.taches] == ["Avant"]
    n, entree = e.preparer_annulation()
    assert e.decrire_changement(entree) == "action groupée : 2 tâches terminées"
    assert e.annuler(n) and {t["titre"] for t in e.taches} == {"Avant", "Un", "Deux"}


def test_modele_action_lot_partielle(hote):
    a, b = une(hote.todo, "Faite"), une(hote.todo, "Libre")
    hote.todo("done", a["id"])
    e = Etat(hote.client())
    e.statut = ""
    e.charger()
    e.cochees = {a["id"], b["id"]}
    assert e.action_lot("start")
    niveau, texte = e.message
    assert niveau == "info" and texte.startswith("1 tâche démarrée. 1 non modifiée")


def test_client_lot_erreur(hote):
    with pytest.raises(ErreurClient) as e:
        hote.client().lot("done", [])
    assert e.value.code == "empty_id"


# ---------------------------------------------------------------- pseudo-terminal
def test_tui_cocher_terminer_et_annuler_en_une_fois(hote):
    une(hote.todo, "Avant")
    une(hote.todo, "Premiere")
    une(hote.todo, "Seconde")
    term = Terminal({**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}, hote.url)
    try:
        assert term.attendre("3 tâche(s)")
        time.sleep(0.8)
        term.envoyer("*")                                    # tout cocher…
        assert term.attendre("3 cochées")
        term.envoyer("\x1b")                                 # … tout décocher
        assert term.attendre("Plus aucune tâche cochée.")
        term.envoyer("  ")                                   # cocher les deux premières lignes (curses ne réécrit que « 2 » et « s »)
        term.envoyer("d")
        assert term.attendre("Terminer 2 tâches cochées ?")
        term.envoyer("o")
        assert term.attendre("2 tâches terminées.")
        term.envoyer("u")
        assert term.attendre("action groupée : 2 tâches terminées")
        term.envoyer("o")
        time.sleep(1.5)
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
    assert set(_liste(hote)) == {"Avant", "Premiere", "Seconde"}     # tout est revenu, d'un seul u
