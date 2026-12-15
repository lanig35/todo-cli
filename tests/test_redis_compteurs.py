"""Redis : compteurs de chaque projet dans <préfixe>stats:<projet> (4.54.0).

Après une écriture, les compteurs partent par un petit client RESP écrit à la main (`envoyer_direct`, sans redis-py) : ces
tests le font parler à un faux serveur RESP (un fil, sur un port local). `todo redis resync` et `todo redis listen` gardent
redis-py : ils parlent au faux redis-py de `test_redis.py`.
"""
import json
import socket
import subprocess
import sys
import threading
from datetime import date, timedelta

import pytest

from outils import RACINE
from test_redis import FAUX_REDIS, FauxRedis

CHAMPS = {"a_faire", "en_retard", "aujourdhui", "en_cours", "a_trier", "masquees", "terminees_aujourdhui", "prochaine_id",
          "prochaine_titre", "prochaine_echeance", "active", "projet", "maj"}


class ServeurResp:
    """Faux Redis par TCP : AUTH, SELECT, MULTI / EXEC, DEL, HSET ; garde les hashes et les commandes reçues."""

    def __init__(self, mot_de_passe=None, refuser=()):
        self.mot_de_passe, self.refuser = mot_de_passe, set(refuser)
        self.commandes, self.hashes, self.connexions = [], {}, 0
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._boucle, daemon=True).start()

    def _boucle(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.connexions += 1
            threading.Thread(target=self._client, args=(c,), daemon=True).start()

    def _client(self, c):
        try:
            self._dialoguer(c)
        except OSError:                      # le client a fermé la connexion
            pass

    def _dialoguer(self, c):
        f = c.makefile("rb")
        authentifie, file = self.mot_de_passe is None, None
        while True:
            ligne = f.readline()
            if not ligne:
                return
            mots = []
            for _ in range(int(ligne[1:])):
                n = int(f.readline()[1:])
                mots.append(f.read(n + 2)[:-2].decode())
            self.commandes.append(mots)
            nom = mots[0].upper()
            if nom == "AUTH":
                authentifie = mots[-1] == self.mot_de_passe
                c.sendall(b"+OK\r\n" if authentifie else b"-WRONGPASS invalid username-password pair\r\n")
            elif not authentifie:
                c.sendall(b"-NOAUTH Authentication required.\r\n")
            elif nom.lower() in self.refuser:
                c.sendall(f"-NOPERM this user has no permissions to run the '{nom.lower()}' command\r\n".encode())
            elif nom == "MULTI":
                file = []
                c.sendall(b"+OK\r\n")
            elif nom == "EXEC":
                resultats = [self._jouer(m) for m in file or []]
                file = None
                c.sendall(b"*%d\r\n" % len(resultats) + b"".join(b":%d\r\n" % r for r in resultats))
            elif file is not None:
                file.append(mots)
                c.sendall(b"+QUEUED\r\n")
            else:
                c.sendall(b":%d\r\n" % self._jouer(mots))

    def _jouer(self, mots):
        nom = mots[0].upper()
        if nom == "DEL":
            return sum(1 for cle in mots[1:] if self.hashes.pop(cle, None) is not None)
        if nom == "HSET":
            self.hashes.setdefault(mots[1], {}).update(dict(zip(mots[2::2], mots[3::2])))
            return len(mots[2::2])
        return 0

    def fermer(self):
        self.sock.close()


@pytest.fixture
def resp():
    serveur = ServeurResp()
    yield serveur
    serveur.fermer()


def env_resp(resp, **autres):
    return {"TODO_REDIS_ENABLED": "1", "TODO_REDIS_STATS": "1", "TODO_REDIS_URL": f"redis://127.0.0.1:{resp.port}", **autres}


# ---------------------------------------------------------------------------------------------- après chaque écriture
def test_compteurs_apres_une_ecriture(todo, resp):
    hier = (date.today() - timedelta(days=1)).isoformat()
    assert todo("add", "En retard", "--due", hier, env=env_resp(resp)).code == 0
    todo("add", "Aujourd'hui", "--due", date.today().isoformat(), env=env_resp(resp))
    todo("inbox", "add", "À trier", env=env_resp(resp))
    h = resp.hashes["todo:stats:default"]
    assert set(h) == CHAMPS
    assert (h["a_faire"], h["en_retard"], h["aujourdhui"], h["a_trier"], h["projet"]) == ("3", "1", "1", "1", "default")
    assert h["prochaine_titre"] == "En retard" and h["prochaine_echeance"] == hier and h["active"] == ""
    # une transaction par écriture : DEL puis HSET, entre MULTI et EXEC
    assert [m[0] for m in resp.commandes[-4:]] == ["MULTI", "DEL", "HSET", "EXEC"]


def test_memes_chiffres_que_mqtt(todo, resp):
    """Même calcul que l'état retenu sur MQTT (`mqtt_etat.calculer_etat`)."""
    todo("add", "A", "--due", (date.today() - timedelta(days=3)).isoformat(), env=env_resp(resp))
    ident = todo("add", "B", "--format", "json", env=env_resp(resp)).json()["tasks"][0]["id"]
    todo("task", "start", ident, env=env_resp(resp))
    code = ("import json, sys; sys.path.insert(0, '.'); from todo_cli import mqtt_etat; "
            "e = mqtt_etat.calculer_etat(mqtt_etat._taches('default')); print(json.dumps({k: e[k] for k in mqtt_etat.COMPTEURS}))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(RACINE),
                       env={**todo.env, "PYTHONPATH": str(RACINE)}, timeout=60)
    attendu = json.loads(r.stdout)
    h = resp.hashes["todo:stats:default"]
    assert {k: int(h[k]) for k in attendu} == attendu
    assert json.loads(h["active"])["titre"] == "B"


def test_move_met_a_jour_les_deux_projets(todo, resp):
    todo("project", "create", "maison")
    ident = todo("add", "Voyageuse", "--format", "json", env=env_resp(resp)).json()["tasks"][0]["id"]
    todo("task", "move", ident, "--to", "maison", env=env_resp(resp))
    assert resp.hashes["todo:stats:default"]["a_faire"] == "0"
    assert resp.hashes["todo:stats:maison"]["a_faire"] == "1"


def test_projet_renomme_puis_supprime(todo, resp):
    todo("project", "create", "maison")
    todo("-p", "maison", "add", "X", env=env_resp(resp))
    todo("project", "rename", "maison", "jardin", env=env_resp(resp))
    assert "todo:stats:maison" not in resp.hashes and resp.hashes["todo:stats:jardin"]["a_faire"] == "1"
    todo("project", "delete", "jardin", "--yes", "--force", env=env_resp(resp))
    assert "todo:stats:jardin" not in resp.hashes


def test_rien_sans_le_reglage_ni_pour_une_lecture(todo, resp):
    todo("add", "A", env=env_resp(resp, TODO_REDIS_STATS=None))
    todo("add", "B", env=env_resp(resp, TODO_REDIS_ENABLED=None))
    todo("list", env=env_resp(resp))
    assert resp.connexions == 0


def test_prefixe_et_mot_de_passe(todo, resp):
    resp.mot_de_passe = "pw"
    todo("add", "A", env=env_resp(resp, TODO_REDIS_URL=f"redis://todo:pw@127.0.0.1:{resp.port}/3", TODO_REDIS_PREFIX="maison:"))
    assert resp.commandes[0] == ["AUTH", "todo", "pw"] and resp.commandes[1] == ["SELECT", "3"]
    assert "maison:stats:default" in resp.hashes


def test_redis_py_n_est_pas_importe_apres_une_ecriture(todo, resp):
    """Importer redis-py coûte ≈ 140 ms (≈ 0,5 s sur le Pi) : les compteurs partent sans lui."""
    env = env_resp(resp, PYTHONPATH=str(FAUX_REDIS), FAUX_REDIS_ABSENT="1")      # redis-py « absent » : rien ne doit changer
    r = todo("add", "Sans redis-py", env=env)
    assert r.code == 0 and "Redis" not in r.err
    assert resp.hashes["todo:stats:default"]["a_faire"] == "1"


# ---------------------------------------------------------------------------------------------- panne : avertir, puis pause
def test_panne_avertit_puis_pause(todo, tmp_path):
    env = {"TODO_REDIS_ENABLED": "1", "TODO_REDIS_STATS": "1", "TODO_REDIS_URL": "redis://127.0.0.1:1"}
    r = todo("add", "Malgré la panne", env=env)
    assert r.code == 0 and "compteurs non mis à jour" in r.err and "connexion refusée" in r.err
    r = todo("add", "Pendant la pause", env=env)
    assert r.code == 0 and "Redis" not in r.err                                  # pas de nouvel essai pendant 60 s
    assert {t["titre"] for t in todo("list", "--format", "json").json()} >= {"Malgré la panne", "Pendant la pause"}


@pytest.mark.parametrize("reglage, attendu", [
    ({"mot_de_passe": "pw"}, "NOAUTH"),
    ({"refuser": ["multi"]}, "NOPERM"),
])
def test_refus_avertit_sans_echec(todo, reglage, attendu):
    serveur = ServeurResp(**reglage)
    try:
        r = todo("add", "A", env=env_resp(serveur))
        assert r.code == 0 and attendu in r.err
    finally:
        serveur.fermer()


def test_mauvais_mot_de_passe(todo, resp):
    resp.mot_de_passe = "pw"
    r = todo("add", "A", env=env_resp(resp, TODO_REDIS_PASSWORD="faux"))
    assert r.code == 0 and "WRONGPASS" in r.err


# ---------------------------------------------------------------------------------------------- resync (redis-py)
def test_resync_recalcule_et_retire_les_projets_disparus(todo, tmp_path):
    serveur = FauxRedis(tmp_path / "redis.json")
    todo("project", "create", "maison")
    todo("add", "A")
    serveur.regler(hashes={"todo:stats:fantome": {"a_faire": "9"}, "todo:stats:default": {"a_faire": "42", "vieux": "x"}})
    r = todo("redis", "resync", "--format", "json", env=serveur.env(TODO_REDIS_STATS="1"))
    assert r.code == 0, r.texte
    d = r.json()
    assert set(d["projects"]) == {"default", "maison"} and d["removed"] == ["todo:stats:fantome"]
    h = serveur.etat()["hashes"]
    assert set(h) == {"todo:stats:default", "todo:stats:maison"}
    assert h["todo:stats:default"]["a_faire"] == "1" and "vieux" not in h["todo:stats:default"]
    assert ["multi"] in serveur.etat()["commandes"] and ["exec"] in serveur.etat()["commandes"]


def test_resync_leve_la_pause(todo, tmp_path):
    todo("add", "A", env={"TODO_REDIS_ENABLED": "1", "TODO_REDIS_STATS": "1", "TODO_REDIS_URL": "redis://127.0.0.1:1"})
    serveur = FauxRedis(tmp_path / "redis.json")
    assert todo("redis", "resync", env=serveur.env(TODO_REDIS_STATS="1")).code == 0
    d = todo("redis", "status", "--format", "json", env=serveur.env(TODO_REDIS_STATS="1")).json()
    assert d["stats_paused"] is None


def test_resync_desactive(todo, tmp_path):
    serveur = FauxRedis(tmp_path / "redis.json")
    r = todo("redis", "resync", env=serveur.env())
    assert r.code == 1 and "redis.stats true" in r.err


def test_status_montre_les_compteurs(todo, tmp_path):
    serveur = FauxRedis(tmp_path / "redis.json")
    todo("redis", "resync", env=serveur.env(TODO_REDIS_STATS="1"))
    d = todo("redis", "status", "--format", "json", env=serveur.env(TODO_REDIS_STATS="1")).json()
    assert d["stats"] is True and d["streams"][0]["stats_updated"]
    assert "Compteurs (maj)" in todo("redis", "status", "--format", "text", env=serveur.env(TODO_REDIS_STATS="1")).sortie


# ---------------------------------------------------------------------------------------------- l'écouteur rattrape
def test_listen_recalcule_les_compteurs(todo, tmp_path):
    serveur = FauxRedis(tmp_path / "redis.json")
    todo("add", "Écrite pendant une panne")                        # compteurs jamais envoyés
    r = todo("redis", "listen", "--seconds", "1", "--format", "json",
             env=serveur.env(TODO_REDIS_STATS="1", TODO_REDIS_LISTENER_USERNAME="todo-listen", TODO_REDIS_LISTENER_PASSWORD="pw"))
    assert r.code == 0, r.texte
    assert serveur.etat()["hashes"]["todo:stats:default"]["a_faire"] == "1"
    # le recalcul a pris le compte de l'écouteur
    assert any(c["username"] == "todo-listen" and c["password"] == "pw" for c in serveur.etat()["connexions"])


def test_listen_sans_compteurs_ne_les_touche_pas(todo, tmp_path):
    serveur = FauxRedis(tmp_path / "redis.json")
    todo("add", "A")
    todo("redis", "listen", "--seconds", "1", env=serveur.env())
    assert serveur.etat()["hashes"] == {}


# ---------------------------------------------------------------------------------------------- règles ACL
def test_regles_acl(todo, tmp_path):
    serveur = FauxRedis(tmp_path / "redis.json")
    regles = {a["user"]: a["rule"] for a in todo("redis", "setup", "--dry-run", "--format", "json", env=serveur.env()).json()["acl"]}
    assert regles["todo"].endswith("+info +acl|whoami +multi +exec")
    assert "~todo:stats:*" in regles["todo-listen"] and "+hset +multi +exec +scan" in regles["todo-listen"]
    assert regles["lecteur"] == "user lecteur on >MOT_DE_PASSE ~todo:stats:* +@read +@connection -@dangerous"
