"""`todo sync --follow` (suivi continu) et la ligne « dernière synchronisation » du rappel."""
import json
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta

import pytest

from outils import SCRIPT
from test_sync_pull import JETON, paire  # noqa: F401
from todo_cli import synchro


def lance(paire, *args, env=None):
    return subprocess.Popen([sys.executable, "-B", str(SCRIPT), *map(str, args)], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=paire.loc._env({"TODO_CLIENT_TOKEN": JETON, **(env or {})}), cwd=paire.loc.dossier)


def attendre(condition, delai=20):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if condition():
            return True
        time.sleep(0.4)
    return False


def arreter(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
    return proc.communicate(timeout=20)


@pytest.fixture
def suivi(paire):
    """Un `sync --follow` en arrière-plan, à qui on laisse le temps de se connecter ; arrêté à la fin du test."""
    procs = []

    def demarrer(*args, **kw):
        p = lance(paire, "sync", "--follow", paire.url, *args, **kw)
        procs.append(p)
        time.sleep(3)
        assert p.poll() is None, p.communicate()
        return p
    yield demarrer
    for p in procs:
        if p.poll() is None:
            p.kill()
        p.communicate()


# ---------------------------------------------------------------- suivi réel (sous-processus)
def test_le_suivi_recoit_un_changement_de_la_reference(paire, suivi):
    p = suivi("--pull")
    paire.ref("add", "distante")
    assert attendre(lambda: paire.loc.par_titre("distante"))
    sortie, erreur = arreter(p)
    assert p.returncode == 0 and "1 ajoutée(s)" in sortie, (sortie, erreur)


def test_le_suivi_envoie_un_changement_local(paire, suivi):
    p = suivi("--push")
    paire.loc("add", "locale")
    assert attendre(lambda: paire.ref.par_titre("locale"))
    sortie, _ = arreter(p)
    assert p.returncode == 0 and "créée(s)" in sortie


def test_le_suivi_va_dans_les_deux_sens_par_defaut(paire, suivi):
    p = suivi()
    paire.ref("add", "r1")
    paire.loc("add", "l1")
    assert attendre(lambda: paire.loc.par_titre("r1") and paire.ref.par_titre("l1"))
    arreter(p)
    assert paire.ref.taches() == paire.loc.taches()


def test_une_modification_distante_puis_locale_de_la_meme_tache_converge(paire, suivi):
    paire.ref("add", "T")
    paire.bilan()
    p = suivi()
    ident = paire.ref.une("T")["id"]
    paire.ref("task", "edit", ident[:8], "--title", "T2")
    assert attendre(lambda: paire.loc.par_titre("T2"))
    paire.loc("task", "edit", ident[:8], "--title", "T3")
    assert attendre(lambda: paire.ref.par_titre("T3"))
    arreter(p)
    assert paire.ref.taches() == paire.loc.taches()


def test_sigterm_arrete_proprement_avec_le_code_0(paire, suivi):
    p = suivi()
    t0 = time.monotonic()
    arreter(p)
    assert p.returncode == 0 and time.monotonic() - t0 < 10


def test_duration_arrete_le_suivi(paire):
    p = lance(paire, "sync", "--follow", paire.url, "--duration", "4")
    sortie, erreur = p.communicate(timeout=30)
    assert p.returncode == 0, erreur


def test_sortie_json_un_objet_par_synchronisation_utile(paire, suivi):
    p = suivi("--pull", "--format", "json")
    paire.ref("add", "j")
    assert attendre(lambda: paire.loc.par_titre("j"))
    sortie, _ = arreter(p)
    lignes = [json.loads(l) for l in sortie.splitlines() if l.strip()]
    assert lignes and lignes[-1]["pull"]["ajoutees"] == 1 and "heure" in lignes[-1]


def test_une_adresse_injoignable_arrete_tout_des_le_premier_essai(paire):
    r = subprocess.run([sys.executable, "-B", str(SCRIPT), "sync", "--follow", "http://127.0.0.1:1"], text=True, capture_output=True,
                       env=paire.loc._env({"TODO_CLIENT_TOKEN": JETON}), cwd=paire.loc.dossier, timeout=60)
    assert r.returncode == 1 and "impossible" in r.stderr


def test_follow_refuse_dry_run_et_full_et_interval_sans_follow(paire):
    env = {"TODO_CLIENT_TOKEN": JETON}
    assert paire.loc("sync", "--follow", paire.url, "--dry-run", env=env).code == 2
    assert paire.loc("sync", "--follow", paire.url, "--full", env=env).code == 2
    r = paire.loc("sync", "--pull", paire.url, "--interval", "5", env=env)
    assert r.code == 2 and "--follow" in r.err


# ---------------------------------------------------------------- boucle (en processus, avec une référence simulée)
class Faux:
    """Client factice : un flux qui ne produit rien jusqu'à l'arrêt."""
    def suivre_changements(self, depuis, projet, arret=None, **_):
        arret.wait()
        return
        yield


@pytest.fixture
def boucle(paire, monkeypatch):
    appels = {"tirer": 0, "pousser": 0, "resultats": []}
    vide = {"ajoutees": 0, "mises_a_jour": 0, "supprimees": 0, "fusionnees": 0, "ecrasees": [], "invalides": []}

    def tirer(*a, **k):
        appels["tirer"] += 1
        ok = appels["resultats"].pop(0) if appels["resultats"] else True
        return ok, ({**vide} if ok else None)

    def pousser(*a, **k):
        appels["pousser"] += 1
        return True, {**vide}
    monkeypatch.setattr(synchro, "_client", lambda url: (Faux(), "http://x"))
    monkeypatch.setattr(synchro, "tirer", tirer)
    monkeypatch.setattr(synchro, "pousser", pousser)
    monkeypatch.setattr(synchro, "PAS_LOCAL", 0.2)
    return appels


def test_le_controle_periodique_synchronise_meme_sans_evenement(boucle):
    assert synchro.suivre("http://x", "default", False, ("pull", "push"), intervalle=1, duree=4)
    assert boucle["tirer"] >= 3 and boucle["pousser"] >= 3


def test_sans_intervalle_rien_ne_se_declenche_sans_evenement(boucle):
    assert synchro.suivre("http://x", "default", False, ("pull", "push"), intervalle=0, duree=2)
    assert boucle["tirer"] == 1


def test_une_panne_apres_le_premier_succes_est_rattrapee(boucle, monkeypatch, capsys):
    monkeypatch.setattr(synchro, "ATTENTE_MAX", 1)
    boucle["resultats"][:] = [True, False, True, True, True, True]
    assert synchro.suivre("http://x", "default", False, ("pull",), intervalle=1, duree=6)
    sortie = capsys.readouterr().out
    assert boucle["tirer"] >= 4 and "Synchronisation rétablie" in sortie


def test_un_premier_echec_est_fatal(boucle):
    boucle["resultats"][:] = [False]
    assert synchro.suivre("http://x", "default", False, ("pull",), intervalle=1, duree=3) is False
    assert boucle["tirer"] == 1


# ---------------------------------------------------------------- rappel : dernière synchronisation
def vieillir_etat(todo, jours):
    for f in todo.db_dir.glob("sync_*.json"):
        d = json.loads(f.read_text())
        d["derniere"] = (datetime.now() - timedelta(days=jours)).strftime("%Y-%m-%dT%H:%M:%S")
        f.write_text(json.dumps(d))


def test_le_rappel_ne_dit_rien_d_un_projet_jamais_synchronise(todo):
    assert todo("reminder", "check", "--format", "json").json()["synchronisation"] is None
    todo("add", "en retard", "--due", "2000-01-01")
    assert "synchronisation" not in todo("reminder", "check").out


def test_le_rappel_indique_la_derniere_synchronisation_discretement(paire):
    paire.ref("add", "A")
    paire.bilan()
    paire.loc("add", "en retard", "--due", "2000-01-01")
    out = paire.loc("reminder", "check").out
    assert "Dernière synchronisation il y a" in out and "⚠️  Dernière" not in out and paire.url in out
    d = paire.loc("reminder", "check", "--format", "json").json()["synchronisation"]
    assert d["ancienne"] is False and d["liens"][0]["url"] == paire.url and d["heures"] < 1


def test_le_rappel_alerte_seul_quand_la_synchronisation_est_ancienne(paire):
    paire.ref("add", "A")
    paire.bilan()
    vieillir_etat(paire.loc, 3)
    out = paire.loc("reminder", "check").out
    assert "⚠️  Dernière synchronisation il y a 3 j" in out and "todo sync" in out
    assert paire.loc("reminder", "check", "--format", "json").json()["synchronisation"]["ancienne"] is True


def test_stale_after_zero_supprime_l_alerte(paire):
    paire.ref("add", "A")
    paire.bilan()
    vieillir_etat(paire.loc, 30)
    assert paire.loc("reminder", "check", env={"TODO_SYNC_STALE_AFTER": "0"}).out.strip() == ""


def test_un_pull_ou_un_push_rafraichit_la_date(paire):
    paire.ref("add", "A")
    paire.bilan()
    vieillir_etat(paire.loc, 3)
    paire.bilan()
    assert paire.loc("reminder", "check").out.strip() == ""
