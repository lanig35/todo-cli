"""Journal des changements : long polling (`GET /changes?feed=longpoll`) et `todo changes --follow`."""
import json
import subprocess
import sys
import threading
import time

import pytest

from outils import RACINE
from test_tui import JETON, hote  # noqa: F401
from todo_cli.client import ErreurClient


def en_fil(fonction, *a, **kw):
    """Lance `fonction` dans un fil ; retourne (fil, boîte) où boîte['r'] ou boîte['e'] recevra le résultat."""
    boite = {}

    def cible():
        try:
            boite["r"] = fonction(*a, **kw)
        except Exception as e:                       # noqa: BLE001
            boite["e"] = e
        boite["t"] = time.monotonic()
    fil = threading.Thread(target=cible, daemon=True)
    fil.start()
    return fil, boite


# ---------------------------------------------------------------- long polling
def test_longpoll_repond_tout_de_suite_si_des_changements_existent(hote):
    hote.todo("add", "A")
    debut = time.monotonic()
    r = hote.client().attendre_changements(0, timeout=20)
    assert [e["seq"] for e in r["results"]] == [1] and time.monotonic() - debut < 5


def test_longpoll_se_reveille_a_l_arrivee_d_un_changement(hote):
    hote.todo("add", "A")
    c = hote.client()
    dernier = c.changements("now")["last_seq"]
    debut = time.monotonic()
    fil, boite = en_fil(c.attendre_changements, dernier, timeout=20)
    time.sleep(1.0)
    assert fil.is_alive()                           # rien de nouveau : la requête attend
    assert hote.todo("add", "B").code == 0
    fil.join(10)
    assert "e" not in boite, boite.get("e")
    assert [e["seq"] for e in boite["r"]["results"]] == [dernier + 1] and boite["r"]["last_seq"] == dernier + 1
    assert boite["t"] - debut < 8                    # bien avant le délai de 20 s


def test_longpoll_expire_avec_une_liste_vide(hote):
    hote.todo("add", "A")
    c = hote.client()
    debut = time.monotonic()
    r = c.attendre_changements("now", timeout=1)
    assert r == {"results": [], "last_seq": 1} and 0.9 <= time.monotonic() - debut < 6


def test_longpoll_plafonne_par_changes_max_wait(hote, monkeypatch):
    monkeypatch.setenv("TODO_SERVER_CHANGES_MAX_WAIT", "1")
    hote.todo("add", "A")
    debut = time.monotonic()
    assert hote.client().attendre_changements("now", timeout=30)["results"] == []
    assert time.monotonic() - debut < 8


def test_longpoll_avec_filtre_continue_d_attendre_et_avance_last_seq(hote):
    hote.todo("add", "A", "--tag", "x")
    c = hote.client()
    fil, boite = en_fil(c.attendre_changements, 1, timeout=20, tag="x")
    time.sleep(0.8)
    hote.todo("add", "B", "--tag", "y")             # écartée par le filtre : l'attente continue
    time.sleep(1.2)
    assert fil.is_alive()
    hote.todo("add", "C", "--tag", "x")
    fil.join(10)
    assert [e["seq"] for e in boite["r"]["results"]] == [3] and boite["r"]["last_seq"] == 3


def test_longpoll_trop_de_flux(hote, monkeypatch):
    monkeypatch.setenv("TODO_SERVER_CHANGES_MAX_FEEDS", "1")
    hote.todo("add", "A")
    c = hote.client()
    fil, _ = en_fil(c.attendre_changements, 1, timeout=3)
    time.sleep(1.0)
    with pytest.raises(ErreurClient) as e:
        c.attendre_changements(1, timeout=3)
    assert e.value.statut == 503 and e.value.code == "too_many_feeds"
    fil.join(10)
    assert c.attendre_changements(1, timeout=1)["results"] == []          # le compteur est redescendu


def test_longpoll_erreurs(hote):
    hote.todo("add", "A")
    c = hote.client()
    for params in ({"feed": "sse"}, {"feed": "longpoll", "timeout": "abc"}, {"timeout": "5"}):
        with pytest.raises(ErreurClient) as e:
            c._appel("GET", "/changes", None, {"since": 0, **params})
        assert e.value.statut == 400, params
    with pytest.raises(ErreurClient) as e:
        c.attendre_changements(99, timeout=1)
    assert e.value.statut == 410


def test_longpoll_projet_non_courant(hote):
    hote.todo("project", "create", "perso")
    c = hote.client()
    fil, boite = en_fil(c.attendre_changements, 0, projet="perso", timeout=20)
    time.sleep(1.0)
    hote.todo("add", "Ailleurs")                      # autre projet : ne réveille pas
    time.sleep(1.0)
    assert fil.is_alive()
    hote.todo("add", "Ici", "-p", "perso")
    fil.join(10)
    assert len(boite["r"]["results"]) == 1


# ---------------------------------------------------------------- --follow
def suivre(todo, *args):
    return subprocess.Popen([sys.executable, str(RACINE / "todo.py"), "changes", "--follow", *args], env=todo._env(None),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_follow_affiche_les_nouveaux_changements(todo):
    todo("add", "Avant")
    p = suivre(todo, "--duration", "6", "--format", "json")
    time.sleep(1.5)
    todo("add", "Pendant 1")
    todo("add", "Pendant 2")
    sortie, _ = p.communicate(timeout=20)
    lignes = [json.loads(l) for l in sortie.splitlines()]
    assert [e["seq"] for e in lignes] == [2, 3] and all(e["type"] == "add" for e in lignes)    # l'ancien (1) n'est pas rejoué


def test_follow_since_rejoue_puis_suit(todo):
    todo("add", "A")
    todo("add", "B")
    p = suivre(todo, "--since", "0", "--duration", "3")
    sortie, _ = p.communicate(timeout=20)
    assert "     1 " in sortie and "     2 " in sortie


def test_follow_include_docs_et_texte(todo):
    p = suivre(todo, "--duration", "5", "--include-docs")
    time.sleep(1.5)
    todo("add", "Titre visible")
    sortie, _ = p.communicate(timeout=20)
    assert "Titre visible" in sortie and "add" in sortie


def test_follow_since_perime(todo):
    todo("add", "A")
    r = todo("changes", "--follow", "--since", "50", "--duration", "2")
    assert r.code == 1 and "plus conservé" in r.err


# ---------------------------------------------------------------- SSE
def _flux(hote, **params):
    """Connexion SSE brute : (réponse, itérateur de lignes)."""
    import requests
    r = requests.get(hote.url + "/api/v1/changes", params={"feed": "eventsource", **params}, stream=True, timeout=(5, 20),
                     headers={"Authorization": f"Bearer {JETON}"})
    return r, r.iter_lines(decode_unicode=True)


def _evenement(lignes):
    """Prochain événement `change` : (id, données) ; ignore les commentaires et `retry`."""
    ident, evt, data = None, "message", []
    for ligne in lignes:
        if ligne == "":
            if data:
                return ident, evt, json.loads("\n".join(data))
            ident, evt, data = None, "message", []
        elif ligne.startswith("id:"):
            ident = ligne[3:].strip()
        elif ligne.startswith("event:"):
            evt = ligne[6:].strip()
        elif ligne.startswith("data:"):
            data.append(ligne[5:].lstrip())
    return None


def test_sse_en_tetes_et_evenements(hote):
    hote.todo("add", "A")
    r, lignes = _flux(hote)
    try:
        assert r.status_code == 200 and r.headers["Content-Type"].startswith("text/event-stream")
        assert r.headers["Cache-Control"] == "no-cache" and r.headers["X-Accel-Buffering"] == "no"
        time.sleep(0.8)
        hote.todo("add", "B")
        ident, evt, e = _evenement(lignes)
        assert (ident, evt, e["seq"], e["type"]) == ("2", "change", 2, "add")
    finally:
        r.close()


def test_sse_last_event_id_rejoue_la_suite(hote):
    for t in "ABC":
        hote.todo("add", t)
    import requests
    r = requests.get(hote.url + "/api/v1/changes", params={"feed": "eventsource"}, stream=True, timeout=(5, 20),
                     headers={"Authorization": f"Bearer {JETON}", "Last-Event-ID": "1"})
    try:
        lignes = r.iter_lines(decode_unicode=True)
        assert [_evenement(lignes)[2]["seq"], _evenement(lignes)[2]["seq"]] == [2, 3]
    finally:
        r.close()


def test_sse_filtre_et_include_docs(hote):
    r, lignes = _flux(hote, tag="x", include_docs="true")
    try:
        time.sleep(0.8)
        hote.todo("add", "Ignorée", "--tag", "y")
        hote.todo("add", "Gardée", "--tag", "x")
        _, _, e = _evenement(lignes)
        assert e["seq"] == 2 and e["task"]["titre"] == "Gardée"
    finally:
        r.close()


def test_sse_maintien_de_connexion(hote, monkeypatch):
    monkeypatch.setenv("TODO_SERVER_CHANGES_HEARTBEAT", "1")
    r, lignes = _flux(hote)
    try:
        vus = []
        for ligne in lignes:
            vus.append(ligne)
            if ": keepalive" in vus:
                break
        assert ": keepalive" in vus and "retry: 3000" in vus
    finally:
        r.close()


def test_sse_erreurs_http(hote):
    hote.todo("add", "A")
    r, _ = _flux(hote, since="99")
    assert r.status_code == 410
    r.close()
    r, _ = _flux(hote, since="abc")
    assert r.status_code == 400
    r.close()
    import requests
    assert requests.get(hote.url + "/api/v1/changes", params={"feed": "eventsource"}, timeout=5).status_code == 401


def test_sse_trop_de_flux_et_compteur_libere(hote, monkeypatch):
    monkeypatch.setenv("TODO_SERVER_CHANGES_MAX_STREAMS", "1")
    r1, _ = _flux(hote)
    time.sleep(0.5)
    r2, _ = _flux(hote)
    assert r2.status_code == 503
    r2.close()
    r1.close()
    time.sleep(2.5)                                   # le serveur s'aperçoit de la fermeture au prochain maintien/écriture
    hote.todo("add", "réveil")
    time.sleep(1.5)
    r3, _ = _flux(hote)
    try:
        assert r3.status_code == 200
    finally:
        r3.close()


def test_client_suivre_changements_et_reconnexion(hote):
    hote.todo("add", "A")
    c = hote.client()
    vus = []
    flux = c.suivre_changements("now")
    fil, boite = en_fil(lambda: [vus.append(e["seq"]) or e for _, e in zip(range(3), flux)])
    time.sleep(1.0)
    for t in "BCD":
        hote.todo("add", t)
    fil.join(15)
    flux.close()
    assert "e" not in boite, boite.get("e")
    assert vus == [2, 3, 4]


def test_client_suivre_changements_erreur_410(hote):
    hote.todo("add", "A")
    with pytest.raises(ErreurClient) as e:
        next(hote.client().suivre_changements(50))
    assert e.value.statut == 410


# ---------------------------------------------------------------- TUI : mise à jour en direct
def test_tui_se_met_a_jour_quand_un_autre_client_modifie(hote):
    from test_tui import Terminal
    hote.todo("add", "Premiere")
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("Premiere") and term.attendre("1 tâche(s)")
        time.sleep(3.0)                                    # le flux est ouvert (et l’écho de notre propre chargement est passé)
        hote.todo("add", "Venue d'ailleurs")
        assert term.attendre("Venue d'ailleurs", 15)          # (le compteur de l'en-tête ne change que d'un chiffre : curses ne le réécrit pas en entier)
        assert term.attendre("modifiée ailleurs")
        term.envoyer("q")
    finally:
        term.fermer()
