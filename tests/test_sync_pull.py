"""`todo sync --pull` : une machine locale lit une machine de référence (`todo serve`) et applique ce qui est plus récent.

Deux instances réelles : la référence est servie par un vrai serveur HTTP (Werkzeug dans un fil), la locale est le programme
lancé en sous-processus avec sa propre base.
"""
import json
import os
import threading

import pytest

from outils import Todo, sans_revision
from todo_cli import revision, synchro

pytest.importorskip("flask")
pytest.importorskip("requests")
from werkzeug.serving import make_server  # noqa: E402

from todo_cli import serveur  # noqa: E402
from todo_cli.client import Client  # noqa: E402

JETON = "jeton-sync"


class Paire:
    def __init__(self, ref, loc, url):
        self.ref, self.loc, self.url = ref, loc, url

    def client(self):
        return Client(self.url, JETON, delai=30)

    def pull(self, *args, **kw):
        env = {"TODO_CLIENT_TOKEN": JETON, **kw.pop("env", {})}
        return self.loc("sync", "--pull", self.url, *args, env=env, **kw)

    def bilan(self, *args, **kw):
        r = self.pull("--format", "json", *args, **kw)
        assert r.code == 0, r.err
        return r.json()

    def etat(self):
        return sorted(self.loc.db_dir.glob("sync_*.json"))


@pytest.fixture
def paire(todo, tmp_path, monkeypatch):
    todo.env["TODO_SYNC_MACHINE"] = "reference"
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    srv = make_server("127.0.0.1", 0, serveur.creer_application(token=JETON), threaded=True)
    fil = threading.Thread(target=srv.serve_forever, daemon=True)
    fil.start()
    dossier = tmp_path / "locale"
    dossier.mkdir()
    loc = Todo(dossier)
    loc.env["TODO_SYNC_MACHINE"] = "portable"
    yield Paire(todo, loc, f"http://127.0.0.1:{srv.server_port}")
    srv.shutdown()
    fil.join(5)


def par_id(todo):
    return todo.taches()


def tombes(todo):
    f = todo.db_dir / "tombstones.json"
    return json.loads(f.read_text()) if f.exists() else {}


# ---------------------------------------------------------------- première lecture
def test_la_premiere_lecture_copie_les_taches_avec_leurs_revisions(paire):
    paire.ref("add", "A", "--tag", "pro")
    paire.ref("add", "B", "--due", "demain")
    b = paire.bilan()
    assert b["lecture_complete"] and b["ajoutees"] == 2 and b["mises_a_jour"] == 0
    assert paire.loc.taches() == paire.ref.taches()               # mêmes ids, mêmes contenus, mêmes rev/origine/maj
    assert paire.loc.une("A")["origine"] == "reference"


def test_le_pull_ne_modifie_pas_la_reference(paire):
    paire.ref("add", "A")
    avant = paire.ref.taches()
    paire.bilan()
    paire.loc("add", "locale seulement")
    paire.bilan("--full")
    assert paire.ref.taches() == avant


def test_les_etapes_les_notes_et_la_recurrence_voyagent(paire):
    paire.ref("add", "A", "--repeat", "weekly", "--due", "demain")
    ident = paire.ref.une("A")["id"][:8]
    paire.ref("step", "add", ident, "première étape")
    paire.ref("note", "add", ident, "une note")
    paire.bilan()
    assert sans_revision(paire.loc.une("A")) == sans_revision(paire.ref.une("A"))


def test_les_metadonnees_des_pieces_jointes_voyagent_sans_le_lien():
    brute = {"id": "x", "titre": "T", "pieces_jointes": [{"nom": "a.txt", "date": "d", "taille": 3, "sha256": "h", "lien": "/chez/moi/a.txt"}]}
    cle, rec = synchro._enregistrement(brute)
    assert cle == "x" and rec["pieces_jointes"] == [{"nom": "a.txt", "date": "d", "taille": 3, "sha256": "h"}]


def test_une_entree_distante_invalide_est_signalee_sans_arreter_le_reste(paire):
    brute = {"id": "x", "titre": "   "}
    cle, raison = synchro._enregistrement(brute)
    assert cle is None and "titre" in raison


# ---------------------------------------------------------------- lectures suivantes
def test_la_lecture_suivante_reprend_au_point_de_reprise(paire):
    paire.ref("add", "A")
    paire.bilan()
    assert len(paire.etat()) == 1
    paire.ref("add", "B")
    b = paire.bilan()
    assert not b["lecture_complete"] and b["ajoutees"] == 1 and b["mises_a_jour"] == 0
    assert set(paire.loc.taches()) == set(paire.ref.taches())


def test_sans_nouveaute_rien_ne_change(paire):
    paire.ref("add", "A")
    paire.bilan()
    avant = paire.loc.taches()
    b = paire.bilan()
    assert (b["ajoutees"], b["mises_a_jour"], b["supprimees"]) == (0, 0, 0) and paire.loc.taches() == avant


def test_une_modification_distante_est_appliquee(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "edit", ident[:8], "--title", "A2")
    b = paire.bilan()
    assert b["mises_a_jour"] == 1 and paire.loc.une("A2")["rev"] == 2


def test_un_point_de_reprise_perime_declenche_une_lecture_complete(paire):
    paire.ref("add", "A")
    paire.bilan()
    fichier = paire.etat()[0]
    etat = json.loads(fichier.read_text())
    etat["last_seq"] = 99999                        # la référence n'a jamais écrit autant
    fichier.write_text(json.dumps(etat))
    b = paire.bilan()
    assert b["lecture_complete"] and b["identiques"] == 1


def test_un_etat_abime_declenche_une_lecture_complete(paire):
    paire.ref("add", "A")
    paire.bilan()
    paire.etat()[0].write_text("{pas du json")
    assert paire.bilan()["lecture_complete"]


def test_full_relit_tout(paire):
    paire.ref("add", "A")
    paire.bilan()
    b = paire.bilan("--full")
    assert b["lecture_complete"] and b["identiques"] == 1 and b["ajoutees"] == 0


def test_un_resync_distant_force_la_relecture_complete(paire):
    paire.ref("add", "A")
    paire.bilan()
    export = paire.ref("data", "export", "-").json()
    paire.ref("data", "import", "-", "--replace", "-y", entree=json.dumps(export))     # écrit des entrées de journal en lot
    paire.ref("task", "edit", paire.ref.une("A")["id"][:8], "--title", "A2")
    assert paire.bilan()["mises_a_jour"] == 1 and paire.loc.une("A2")


# ---------------------------------------------------------------- conflits : la plus récente gagne
def test_la_version_locale_plus_recente_est_gardee(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    b = paire.bilan("--full")
    assert b["conservees"] == 1 and b["mises_a_jour"] == 0 and b["ecrasees"] == []
    assert paire.loc.une("locale")["origine"] == "portable"


def test_la_version_distante_plus_recente_ecrase_la_locale_et_le_rapport_le_dit(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    paire.ref("task", "edit", ident[:8], "--title", "distante")
    r = paire.pull()
    assert r.code == 0 and "Version locale écrasée" in r.out and "'locale'" in r.out
    b = paire.bilan("--full")
    assert b["ecrasees"] == [] and paire.loc.une("distante")["origine"] == "reference"


def test_le_rapport_json_decrit_l_ecrasement(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    paire.ref("task", "edit", ident[:8], "--title", "distante")
    b = paire.bilan()
    assert [(e["id"], e["titre"]) for e in b["ecrasees"]] == [(ident, "locale")]
    assert (b["ecrasees"][0]["version_locale"], b["ecrasees"][0]["version_distante"]) == (2, 2)     # deux éditions parallèles de la révision 1


def test_ecraser_une_version_venue_de_la_reference_n_est_pas_un_ecrasement_local(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "edit", ident[:8], "--title", "A2")
    assert paire.bilan()["ecrasees"] == []


# ---------------------------------------------------------------- suppressions
def test_une_suppression_distante_supprime_la_tache_locale_et_adopte_la_tombe(paire):
    paire.ref("add", "A")
    paire.ref("add", "B")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "remove", ident[:8], "-y")
    b = paire.bilan()
    assert b["supprimees"] == 1 and ident not in paire.loc.taches() and ident in tombes(paire.loc)
    assert paire.loc.une("B")


def test_une_suppression_distante_est_vue_aussi_en_lecture_complete(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "remove", ident[:8], "-y")
    b = paire.bilan("--full")
    assert b["supprimees"] == 1 and ident not in paire.loc.taches()


def test_une_tache_modifiee_ici_apres_sa_suppression_distante_est_gardee(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "remove", ident[:8], "-y")
    paire.loc("task", "edit", ident[:8], "--title", "revenue")
    b = paire.bilan()
    assert b["supprimees"] == 0 and paire.loc.une("revenue") and ident not in tombes(paire.loc)


def test_une_suppression_locale_n_est_pas_defaite_par_la_reference(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "remove", ident[:8], "-y")
    b = paire.bilan("--full")
    assert b["ajoutees"] == 0 and ident not in paire.loc.taches() and ident in tombes(paire.loc)


def test_une_tache_reecrite_a_la_reference_apres_une_suppression_locale_revient(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "remove", ident[:8], "-y")
    paire.ref("task", "edit", ident[:8], "--title", "A2")
    b = paire.bilan()
    assert b["ajoutees"] == 1 and paire.loc.une("A2") and ident not in tombes(paire.loc)


def test_une_suppression_supprime_aussi_la_version_archivee_ici(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "done", ident[:8])
    paire.loc("archive", "add")
    paire.ref("task", "remove", ident[:8], "-y")
    b = paire.bilan()
    assert b["supprimees"] == 1 and paire.loc("archive", "list", "--format", "json").json() == []


def test_une_version_distante_plus_recente_sort_la_tache_de_l_archive(paire):
    paire.ref("add", "A")
    paire.bilan()
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "done", ident[:8])
    paire.loc("archive", "add")
    paire.ref("task", "edit", ident[:8], "--title", "A2")
    b = paire.bilan()
    assert b["mises_a_jour"] == 1 and paire.loc.une("A2")["id"] == ident
    assert paire.loc("archive", "list", "--format", "json").json() == []


# ---------------------------------------------------------------- simulation, erreurs, effets de bord
def test_dry_run_ne_modifie_rien_et_ne_garde_pas_de_point_de_reprise(paire):
    paire.ref("add", "A")
    b = paire.bilan("--dry-run")
    assert b["simulation"] and b["ajoutees"] == 1
    assert paire.loc.taches() == {} and paire.etat() == []


def test_un_pull_est_annulable_par_undo(paire):
    paire.loc("add", "avant")
    paire.ref("add", "A")
    paire.bilan()
    assert paire.loc("undo").code == 0
    assert [t["titre"] for t in paire.loc.taches().values()] == ["avant"]


def test_les_taches_tirees_apparaissent_dans_le_journal_des_changements_local(paire):
    paire.ref("add", "A")
    paire.ref("add", "B")
    paire.bilan()
    r = paire.loc("changes", "--format", "json")
    assert sorted(e["id"] for e in r.json()["results"]) == sorted(paire.ref.taches())


def test_reference_injoignable(paire):
    r = paire.loc("sync", "--pull", "http://127.0.0.1:9", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 1 and "impossible" in r.err and paire.etat() == []


def test_jeton_refuse(paire):
    r = paire.loc("sync", "--pull", paire.url, env={"TODO_CLIENT_TOKEN": "faux"})
    assert r.code == 1 and "unauthorized" in r.err


def test_sans_jeton(paire):
    r = paire.loc("sync", "--pull", paire.url)
    assert r.code == 1 and "jeton" in r.err


def test_pull_sans_url_utilise_le_reglage_client(paire):
    paire.ref("add", "A")
    r = paire.loc("sync", "--pull", env={"TODO_CLIENT_TOKEN": JETON, "TODO_CLIENT_URL": paire.url})
    assert r.code == 0 and paire.loc.une("A")


def test_sans_sens_la_commande_refuse(paire):
    r = paire.loc("sync")
    assert r.code == 2 and "--pull" in r.err


def test_projet_distant_different(paire):
    paire.ref("project", "create", "travail")
    paire.ref("add", "T", "-p", "travail")
    paire.ref("add", "D")
    b = paire.bilan("--remote-project", "travail")
    assert b["projet"] == "travail" and [t["titre"] for t in paire.loc.taches().values()] == ["T"]


def test_chaque_projet_a_son_point_de_reprise(paire):
    paire.ref("project", "create", "travail")
    paire.ref("add", "T", "-p", "travail")
    paire.bilan()
    paire.bilan("--remote-project", "travail")
    assert len(paire.etat()) == 2


def test_le_verrou_local_n_est_pas_tenu_pendant_la_lecture_du_reseau(paire):
    paire.ref("add", "A")
    assert paire.pull().code == 0
    assert paire.loc("add", "B").code == 0


# ---------------------------------------------------------------- lecture distante par tranches
def test_lecture_complete_par_tranches(paire, monkeypatch):
    for i in range(5):
        paire.ref("add", f"T{i}")
    monkeypatch.setattr(synchro, "TRANCHE", 2)
    taches, tombes_d, dernier, complet = synchro.lire_distant(paire.client(), "default", None)
    assert complet and len(taches) == 5 and tombes_d == {} and dernier == 5


def test_lecture_du_journal_par_tranches(paire, monkeypatch):
    for i in range(5):
        paire.ref("add", f"T{i}")
    monkeypatch.setattr(synchro, "LIMITE_JOURNAL", 2)
    taches, _, dernier, complet = synchro.lire_distant(paire.client(), "default", 0)
    assert not complet and len(taches) == 5 and dernier == 5


# ---------------------------------------------------------------- API des tombes
def test_l_api_expose_les_tombes(paire):
    paire.ref("add", "A")
    ident = paire.ref.une("A")["id"]
    assert paire.client().tombes() == {}
    paire.ref("task", "remove", ident[:8], "-y")
    t = paire.client().tombes()
    assert set(t) == {ident} and set(t[ident]) == {"rev", "origine", "maj", "supprimee"} and t[ident]["origine"] == "reference"


def test_l_api_des_tombes_demande_le_jeton(paire):
    import requests
    assert requests.get(paire.url + "/api/v1/tombstones").status_code == 401


# ---------------------------------------------------------------- adresse du serveur
@pytest.mark.parametrize("adresse", ["127.0.0.1:8765", "localhost:8765", "todo.example.org", "ftp://hote", "http://"])
def test_une_adresse_sans_http_est_refusee_clairement(paire, adresse):
    r = paire.loc("sync", "--pull", adresse, env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 1 and "http://" in r.err and "InvalidSchema" not in r.err and paire.loc.taches() == {}


def test_le_client_refuse_une_adresse_sans_schema():
    with pytest.raises(ValueError, match="http://"):
        Client("127.0.0.1:8765", JETON)
    Client("http://127.0.0.1:8765", JETON)
    Client("https://todo.example.org/", JETON)


# ---------------------------------------------------------------- historique local
def test_pull_enregistre_les_versions_recues_dans_l_historique_local(paire):
    paire.ref("add", "Partagee")
    paire.bilan()
    identifiant = paire.loc.id_de("Partagee")
    v = paire.loc("task", "history", identifiant, "--format", "json").json()["versions"]
    assert [x["n"] for x in v] == [1]                                        # reçue : version initiale locale
    paire.ref("task", "edit", paire.ref.id_de("Partagee"), "--desc", "Texte distant")
    paire.bilan()
    v = paire.loc("task", "history", identifiant, "--format", "json").json()["versions"]
    assert [x["n"] for x in v] == [1, 2] and v[1]["champs"] == ["description"]
    assert paire.loc("task", "history", identifiant, "--version", "2", "--format", "json").json()["tache"]["description"] == "Texte distant"


def test_une_suppression_recue_supprime_l_historique_local(paire):
    paire.ref("add", "Ephemere")
    paire.bilan()
    identifiant = paire.loc.id_de("Ephemere")
    paire.ref("task", "remove", paire.ref.id_de("Ephemere"))
    paire.bilan()
    assert paire.loc("task", "history", identifiant).code == 1               # la tâche n'existe plus
    import glob
    import dbm
    if glob.glob(str(paire.loc.db_dir / "todo_history*")):
        with dbm.open(str(paire.loc.db_dir / "todo_history"), "r") as base:
            assert identifiant.encode() not in list(base.keys())
