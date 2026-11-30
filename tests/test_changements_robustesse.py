"""Journal des changements : robustesse (concurrence, panne du journal, gunicorn réel avec flux ouverts)."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time

import pytest

from outils import RACINE
from test_changements import journal


def _todo(todo, *args):
    return subprocess.Popen([sys.executable, str(RACINE / "todo.py"), *map(str, args)], env=todo._env(None),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=todo.dossier)


# ---------------------------------------------------------------- concurrence
def test_ecritures_concurrentes_de_plusieurs_projets_et_commandes(todo):
    todo("project", "create", "perso")
    base = [_todo(todo, "add", f"D{i}") for i in range(10)] + [_todo(todo, "add", f"P{i}", "-p", "perso") for i in range(10)]
    assert [p.wait(60) for p in base] == [0] * 20
    ids = [t["id"] for t in todo("list", "--format", "json").json()]
    mixtes = [_todo(todo, "task", "done", i) for i in ids[:5]] + [_todo(todo, "add", f"M{i}") for i in range(5)]
    assert [p.wait(60) for p in mixtes] == [0] * 10
    e = journal(todo)
    assert [x["seq"] for x in e] == list(range(1, 21))                                    # ni doublon ni trou
    assert sorted(x["type"] for x in e).count("done") == 5
    assert [x["seq"] for x in journal(todo, projet="perso")] == list(range(1, 11))


def test_chaque_tache_creee_est_dans_le_journal(todo):
    procs = [_todo(todo, "add", f"T{i}") for i in range(12)]
    assert [p.wait(60) for p in procs] == [0] * 12
    ids = {t["id"] for t in todo("list", "--format", "json").json()}
    assert {x["id"] for x in journal(todo) if x["type"] == "add"} == ids and len(ids) == 12


# ---------------------------------------------------------------- panne du journal
def test_une_panne_du_journal_ne_fait_pas_echouer_la_commande(todo):
    (todo.db_dir / "changes.jsonl").mkdir()                          # impossible à ouvrir comme fichier
    r = todo("add", "Quand même")
    assert r.code == 0 and todo.une("Quand même")["titre"] == "Quand même"


def test_journal_en_lecture_seule_ne_bloque_pas(todo):
    todo("add", "A")
    f = todo.db_dir / "changes.jsonl"
    os.chmod(f, 0o400)
    try:
        if os.access(f, os.W_OK):
            pytest.skip("exécuté avec des droits qui ignorent les permissions (root)")
        assert todo("add", "B").code == 0
    finally:
        os.chmod(f, 0o600)


def test_restore_et_undo_ne_reecrivent_pas_l_historique(todo):
    todo("add", "A")
    avant = journal(todo)
    todo("add", "B")
    todo("undo")
    apres = journal(todo)
    assert apres[:len(avant)] == avant and [x["seq"] for x in apres] == [1, 2, 3]     # le journal n'est pas annulé : il enregistre l'annulation
    assert apres[-1]["type"] == "undo" and apres[-1]["deleted"] is True


def test_changes_sur_un_projet_sans_journal(todo):
    todo("project", "create", "vide")
    r = todo("changes", "--project", "vide", "--format", "json")
    assert r.code == 0 and r.json() == {"results": [], "last_seq": 0}


# ---------------------------------------------------------------- gunicorn réel
def _port_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def gunicorn(todo):
    pytest.importorskip("gunicorn")
    pytest.importorskip("requests")
    port, jeton = _port_libre(), "jeton-de-test-gunicorn"
    env = {**todo._env(None), "TODO_SERVER_TOKEN": jeton, "TODO_SERVER_CHANGES_MAX_STREAMS": "2", "TODO_SERVER_CHANGES_HEARTBEAT": "1",
           "PYTHONPATH": str(RACINE)}
    p = subprocess.Popen([sys.executable, "-m", "gunicorn", "--workers", "1", "--threads", "8", "--timeout", "30", "--bind", f"127.0.0.1:{port}",
                          "todo_cli.serveur:creer_application()"], env=env, cwd=RACINE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import requests
    url = f"http://127.0.0.1:{port}/api/v1"
    for _ in range(100):
        try:
            if requests.get(url + "/health", timeout=1).ok:
                break
        except requests.RequestException:
            time.sleep(0.1)
    else:
        p.kill()
        pytest.fail("gunicorn n'a pas démarré")
    yield url, {"Authorization": f"Bearer {jeton}"}
    p.terminate()
    p.wait(10)


def test_gunicorn_flux_ouverts_et_requetes_ordinaires(todo, gunicorn):
    import requests
    url, h = gunicorn
    todo("add", "Avant")
    flux = requests.get(url + "/changes", params={"feed": "eventsource"}, headers=h, stream=True, timeout=(5, 20))
    try:
        lignes = flux.iter_lines(decode_unicode=True)
        assert flux.status_code == 200 and next(lignes) == "retry: 3000"
        t0 = time.monotonic()
        assert requests.get(url + "/tasks", headers=h, timeout=10).json()["total"] == 1        # une requête ordinaire passe malgré le flux ouvert
        assert time.monotonic() - t0 < 5
        assert requests.post(url + "/tasks", headers=h, json={"titre": "Via l'API"}, timeout=15).status_code == 201
        evenement = []
        for ligne in lignes:
            if ligne == ": keepalive":
                continue
            evenement.append(ligne)
            if ligne == "" and any(x.startswith("data:") for x in evenement):
                break
        data = json.loads(next(x for x in evenement if x.startswith("data:"))[5:])
        assert data["seq"] == 2 and data["type"] == "add"
    finally:
        flux.close()


def test_gunicorn_maintien_et_limite_de_flux(todo, gunicorn):
    import requests
    url, h = gunicorn
    ouverts = [requests.get(url + "/changes", params={"feed": "eventsource"}, headers=h, stream=True, timeout=(5, 20)) for _ in range(2)]
    try:
        assert [o.status_code for o in ouverts] == [200, 200]
        refus = requests.get(url + "/changes", params={"feed": "eventsource"}, headers=h, timeout=10)
        assert refus.status_code == 503 and refus.json()["error"]["code"] == "too_many_feeds"
        vus = []
        for ligne in ouverts[0].iter_lines(decode_unicode=True):                               # un `: keepalive` arrive (battement réglé à 1 s)
            vus.append(ligne)
            if ": keepalive" in vus:
                break
        assert ": keepalive" in vus
    finally:
        for o in ouverts:
            o.close()
