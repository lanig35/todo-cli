"""Synchronisation, scénarios de bout en bout à deux instances : partition réseau, longue absence, panne en cours d'échange,
dérive d'horloge, séquences mixtes (récurrences, archive, suppressions, notes).

La référence est un vrai serveur HTTP dans un fil, la locale est le programme lancé en sous-processus (voir test_sync_pull).
Les pannes en cours d'échange sont simulées dans le processus de test en faisant échouer le N-ième appel du client.
"""
import dbm
import json
import time

import pytest

from test_sync_pull import JETON, paire, tombes  # noqa: F401
from test_sync_push import notes_de, synchro_initiale
from todo_cli import client, config, revision, synchro

ADRESSE_MORTE = "http://127.0.0.1:1"          # rien n'écoute : connexion refusée tout de suite


def aller_retour(paire, url=None, *args):
    """Un échange complet (pull + push) ; retourne le résultat brut."""
    return paire.loc("sync", "--pull", "--push", url or paire.url, *args, env={"TODO_CLIENT_TOKEN": JETON})


def converge(paire):
    """Deux échanges complets, puis les deux machines ont exactement les mêmes tâches."""
    for _ in range(2):
        r = aller_retour(paire, None, "--format", "json")
        assert r.code == 0, r.err
    assert paire.loc.taches() == paire.ref.taches()


def titres(todo):
    return sorted(t["titre"] for t in todo.taches().values())


def archives(todo):
    return sorted(t["titre"] for t in todo("archive", "list", "--format", "json").json())


# ---------------------------------------------------------------- partition réseau
def test_une_machine_coupee_du_reseau_continue_a_travailler_et_rattrape_ensuite(paire):
    synchro_initiale(paire, "A", "B")
    r = aller_retour(paire, ADRESSE_MORTE)
    assert r.code != 0                                                  # l'échec est franc, pas un faux succès
    # pendant la coupure, chacun modifie de son côté
    paire.loc("add", "L1")
    paire.loc("task", "edit", paire.loc.une("A")["id"][:8], "--title", "A-locale")
    paire.ref("add", "R1")
    paire.ref("task", "remove", paire.ref.une("B")["id"][:8], "-y")
    assert aller_retour(paire, ADRESSE_MORTE).code != 0                 # toujours coupé : rien n'a bougé
    assert titres(paire.loc) == ["A-locale", "B", "L1"]
    converge(paire)
    assert titres(paire.loc) == ["A-locale", "L1", "R1"]


def test_une_longue_partition_avec_des_modifications_des_deux_cotes_converge_sans_perte_de_notes(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"][:8]
    for i in range(3):                                                  # plusieurs modifications de chaque côté
        paire.loc("note", "add", ident, f"locale {i}")
        paire.ref("note", "add", ident, f"distante {i}")
        paire.loc("task", "edit", ident, "--priority", "high")
        paire.ref("task", "edit", ident, "--priority", "low")
    converge(paire)
    attendues = sorted([f"locale {i}" for i in range(3)] + [f"distante {i}" for i in range(3)])
    assert notes_de(paire.loc, "A") == attendues == notes_de(paire.ref, "A")


def test_une_partition_ne_perd_pas_une_suppression_faite_pendant_la_coupure(paire):
    synchro_initiale(paire, "A", "B")
    paire.loc("task", "remove", paire.loc.une("A")["id"][:8], "-y")
    assert aller_retour(paire, ADRESSE_MORTE).code != 0
    converge(paire)
    assert titres(paire.ref) == ["B"]


# ---------------------------------------------------------------- longue absence
def test_une_machine_absente_longtemps_rattrape_meme_si_le_journal_a_ete_purge(paire):
    synchro_initiale(paire, "A", "B")
    paire.ref.env["TODO_CHANGES_MAX_ENTRIES"] = "10"                    # la référence ne garde que 10 entrées de journal
    for i in range(15):
        paire.ref("add", f"N{i}")
    paire.ref("task", "remove", paire.ref.une("B")["id"][:8], "-y")
    b = paire.bilan()
    assert b["lecture_complete"]                                        # point de reprise périmé : tout est relu
    assert titres(paire.loc) == titres(paire.ref) and "B" not in titres(paire.loc)    # la tombe a transmis la suppression


def test_la_tombe_garde_la_suppression_tant_qu_elle_n_a_pas_expire(paire):
    synchro_initiale(paire, "A")
    paire.ref("task", "remove", paire.ref.une("A")["id"][:8], "-y")
    paire.ref.env["TODO_CHANGES_MAX_ENTRIES"] = "10"
    for i in range(15):
        paire.ref("add", f"N{i}")                                       # le journal ne contient plus la suppression
    paire.bilan()
    assert "A" not in titres(paire.loc)


def test_apres_expiration_de_la_tombe_la_tache_reste_chez_la_machine_absente_et_revient_si_elle_y_est_modifiee(paire):
    """Limite connue (documentée) : une fois la tombe purgée (`[sync] tombstone_retention`), la suppression n'est plus transmise.
    La tâche reste chez la machine absente, sans être renvoyée tant qu'elle n'y est pas modifiée ; modifiée, elle est rétablie."""
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "remove", ident[:8], "-y")
    fichier = paire.ref.db_dir / "tombstones.json"
    donnees = json.loads(fichier.read_text())
    assert ident in donnees
    donnees[ident]["supprimee"] = "2020-01-01T00:00:00"                 # tombe vieille de plusieurs années
    fichier.write_text(json.dumps(donnees))
    paire.ref("add", "autre")
    paire.ref("task", "remove", paire.ref.une("autre")["id"][:8], "-y")  # la purge des tombes se fait à la prochaine suppression
    assert ident not in tombes(paire.ref)
    for _ in range(2):
        assert aller_retour(paire).code == 0
    assert titres(paire.loc) == ["A"] and titres(paire.ref) == []      # divergence silencieuse, tant que rien ne bouge
    paire.loc("task", "edit", ident[:8], "--title", "A-modifiee")
    converge(paire)
    assert titres(paire.ref) == ["A-modifiee"]                          # rétablie à la référence


# ---------------------------------------------------------------- panne en cours d'échange
@pytest.fixture
def local_en_processus(paire, monkeypatch):
    """Fait tourner la machine locale dans le processus de test (pour pouvoir faire échouer un appel précis)."""
    for k, v in paire.loc.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TODO_CLIENT_TOKEN", JETON)
    monkeypatch.setattr(config, "_dossier", str(paire.loc.db_dir))
    monkeypatch.setattr(config, "_projet", "default")
    monkeypatch.setattr(synchro, "LOT_ENVOI", 2)
    revision.reinitialiser()
    return paire


def faire_echouer(monkeypatch, numero):
    """Le `numero`-ième appel HTTP du client échoue comme une coupure réseau ; retourne le compteur d'appels."""
    appels = {"n": 0}
    reel = client.Client._appel

    def appel(self, *a, **kw):
        appels["n"] += 1
        if appels["n"] == numero:
            raise client.ErreurClient(0, "timeout", "coupure simulée")
        return reel(self, *a, **kw)

    monkeypatch.setattr(client.Client, "_appel", appel)
    return appels


def compter_appels(monkeypatch):
    appels = {"n": 0}
    reel = client.Client._appel

    def appel(self, *a, **kw):
        appels["n"] += 1
        return reel(self, *a, **kw)

    monkeypatch.setattr(client.Client, "_appel", appel)
    return appels


def preparer_echange(paire):
    synchro_initiale(paire, "A", "B")
    for i in range(5):
        paire.loc("add", f"L{i}")
    paire.ref("task", "edit", paire.ref.une("A")["id"][:8], "--title", "A-distante")
    for i in range(3):
        paire.ref("add", f"R{i}")


@pytest.mark.parametrize("numero", [1, 2, 3, 4, 5, 6, 7])
def test_une_panne_a_l_appel_n_ne_corrompt_rien_et_la_reprise_converge(local_en_processus, monkeypatch, numero):
    paire = local_en_processus
    preparer_echange(paire)
    appels = faire_echouer(monkeypatch, numero)
    for etape in (synchro.tirer, synchro.pousser):
        try:
            etape(paire.url)
        except Exception:                                               # une panne remonte en échec ou en exception
            pass
    assert appels["n"] >= numero, "l'échange a moins d'appels que le point de panne visé"
    monkeypatch.undo()
    for k, v in paire.loc.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TODO_CLIENT_TOKEN", JETON)
    for t in paire.ref.taches().values():                               # aucune tâche tronquée à la référence
        assert t["titre"] and t["rev"] >= 1
    converge(paire)
    assert len(paire.loc.taches()) == 2 + 5 + 3


# ---------------------------------------------------------------- dérive d'horloge
def avancer_horloge(todo, titre, secondes):
    """Réécrit la révision de la tâche comme si la machine avait écrit avec une horloge en avance de `secondes`."""
    ident = todo.une(titre)["id"]
    with dbm.open(str(todo.db_dir / "todo_db"), "w") as db:
        for cle in db.keys():
            t = json.loads(db[cle])
            if t.get("titre") == titre:
                ms = int(time.time() * 1000) + secondes * 1000
                t["maj"] = f"{ms:015d}.0000"
                db[cle] = json.dumps(t)
                return ident
    raise AssertionError(titre)


def test_une_machine_en_avance_l_emporte_et_le_pull_signale_la_version_gardee(paire):
    """Limite connue : la version « du futur » gagne partout. Le pull annonce qu'il a gardé la version locale, mais le push qui suit
    ne nomme pas la version perdue à la référence (elle n'est nommée que par un push seul, quand la référence a bougé sans que
    la machine locale le sache)."""
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"][:8]
    paire.loc("task", "edit", ident, "--title", "locale")
    avancer_horloge(paire.loc, "locale", 3600)                          # horloge locale en avance d'une heure
    paire.ref("task", "edit", ident, "--title", "distante")             # modification pourtant plus récente en réalité
    b = aller_retour(paire, None, "--format", "json").json()
    assert b["pull"]["conservees"] == 1                                 # annoncé, pas silencieux
    assert paire.loc.une("locale") and paire.ref.une("locale")          # la version « du futur » reste partout


def test_un_push_seul_nomme_la_version_perdue_a_la_reference_meme_avec_une_horloge_en_avance(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"][:8]
    paire.loc("task", "edit", ident, "--title", "locale")
    avancer_horloge(paire.loc, "locale", 3600)
    paire.ref("task", "edit", ident, "--title", "distante")
    r = paire.loc("sync", "--push", paire.url, env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0 and "Version de la référence écrasée" in r.out and "'distante'" in r.out


def test_une_machine_en_retard_ne_fait_pas_reculer_une_tache(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"][:8]
    paire.loc("task", "edit", ident, "--title", "locale")
    avancer_horloge(paire.loc, "locale", -3600)                         # horloge locale en retard d'une heure
    paire.ref("task", "edit", ident, "--title", "distante")
    converge(paire)
    assert paire.loc.une("distante") and paire.ref.une("distante")


def test_apres_une_ecriture_la_revision_ne_recule_jamais_meme_si_l_horloge_recule(paire):
    paire.loc("add", "A")
    avancer_horloge(paire.loc, "A", 7200)
    avant = paire.loc.une("A")["maj"]
    paire.loc("task", "edit", paire.loc.une("A")["id"][:8], "--title", "A2")
    assert paire.loc.une("A2")["maj"] > avant


# ---------------------------------------------------------------- séquences mixtes
def test_une_sequence_mixte_sur_les_deux_machines_converge(paire):
    """Ajouts, modifications, notes, suppressions, archives et récurrences des deux côtés, avec des échanges intermédiaires."""
    synchro_initiale(paire, "A", "B", "C", "D")
    paire.loc("task", "edit", paire.loc.une("A")["id"][:8], "--title", "A-locale")
    paire.ref("note", "add", paire.ref.une("B")["id"][:8], "note distante")
    paire.loc("task", "remove", paire.loc.une("C")["id"][:8], "-y")
    paire.ref("add", "Rec", "--due", "2026-01-10", "--repeat", "daily")
    aller_retour(paire)
    paire.ref("done", paire.ref.une("Rec", "A FAIRE")["id"][:8])
    paire.loc("done", paire.loc.une("Rec", "A FAIRE")["id"][:8])        # les deux terminent la même occurrence
    paire.loc("done", paire.loc.une("D")["id"][:8])
    paire.loc("archive", "add", paire.loc.une("D")["id"][:8])
    paire.ref("task", "edit", paire.ref.une("B")["id"][:8], "--priority", "high")
    converge(paire)
    assert len([t for t in paire.loc.taches().values() if t["titre"] == "Rec" and t["statut"] == "A FAIRE"]) == 1
    assert "C" not in titres(paire.loc) and "A-locale" in titres(paire.ref)
    assert archives(paire.loc) == archives(paire.ref) and "D" in archives(paire.ref)
    assert notes_de(paire.loc, "B") == ["note distante"]


def test_un_echange_sans_changement_ne_modifie_rien_apres_convergence(paire):
    synchro_initiale(paire, "A", "B")
    paire.loc("add", "L")
    paire.ref("add", "R")
    converge(paire)
    avant = paire.loc.taches()
    b = aller_retour(paire, None, "--format", "json").json()
    assert paire.loc.taches() == avant == paire.ref.taches()
    assert b["pull"]["mises_a_jour"] == 0 and b["push"]["envoyees"] == 0
