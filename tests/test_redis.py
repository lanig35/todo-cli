"""Redis : connecteur optionnel (`[redis]`), `todo redis ping`, `status`, `setup`, diagnostic, `admin status` et `config show`.

Le serveur est imaginé par un faux redis-py (`faux_redis/`, placé devant le vrai par PYTHONPATH) : aucun réseau. Les tests avec
un vrai Redis sont dans `test_redis_serveur.py` (`-m redis`).
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from outils import RACINE

FAUX_REDIS = Path(__file__).resolve().parent / "faux_redis"
URL = "redis://todo:s3cret@redis.local:6380/2"


class FauxRedis:
    def __init__(self, fichier):
        self.fichier = fichier
        self.fichier.write_text("{}", encoding="utf-8")

    def regler(self, **valeurs):
        etat = json.loads(self.fichier.read_text(encoding="utf-8"))
        etat.update(valeurs)
        self.fichier.write_text(json.dumps(etat), encoding="utf-8")

    def etat(self):
        etat = json.loads(self.fichier.read_text(encoding="utf-8"))
        for cle, defaut in (("connexions", []), ("commandes", []), ("streams", {}), ("chaines", {}), ("fermetures", 0)):
            etat.setdefault(cle, defaut)
        return etat

    def commandes(self):
        return [c[0] for c in self.etat()["commandes"]]

    def env(self, **autres):
        return {"PYTHONPATH": str(FAUX_REDIS), "FAUX_REDIS": str(self.fichier), "TODO_REDIS_ENABLED": "1", "TODO_REDIS_URL": URL,
                **autres}


@pytest.fixture
def serveur(tmp_path):
    return FauxRedis(tmp_path / "redis.json")


# ---------------------------------------------------------------------------------------------- activation, absence
def test_desactive_par_defaut(todo, serveur):
    for commande in (("ping",), ("status",), ("setup",)):
        r = todo("redis", *commande, env=serveur.env(TODO_REDIS_ENABLED=None))
        assert r.code == 1 and "le connecteur est désactivé" in r.err and "redis.enabled true" in r.err
    assert serveur.etat()["connexions"] == []


def test_rien_ne_change_sans_le_connecteur(todo, serveur):
    assert todo("add", "Rien", env=serveur.env(TODO_REDIS_ENABLED=None)).code == 0
    assert todo("add", "Rien non plus", env=serveur.env()).code == 0          # 4.52.0 : aucune écriture vers Redis encore
    assert todo("list", env=serveur.env(TODO_REDIS_URL="redis://injoignable.invalid")).code == 0
    assert serveur.etat()["connexions"] == []


def test_redis_py_absent(todo, serveur):
    r = todo("redis", "ping", env=serveur.env(FAUX_REDIS_ABSENT="1"))
    assert r.code == 1 and "la bibliothèque redis-py manque" in r.err and "todo-cli[redis]" in r.err


def test_redis_jamais_importe_au_demarrage(serveur):
    """Ne pas reperdre ce que la 4.50.0 a gagné : le CLI n'importe ni redis-py ni le module du connecteur."""
    code = "import sys; import todo_cli.cli; print([m for m in ('redis', 'todo_cli.redis_todo') if m in sys.modules])"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(RACINE), timeout=60,
                       env={"PYTHONPATH": str(FAUX_REDIS), "FAUX_REDIS": str(serveur.fichier), "TODO_REDIS_ENABLED": "1"})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"


# ---------------------------------------------------------------------------------------------- ping
def test_ping(todo, serveur):
    r = todo("redis", "ping", "--format", "text", env=serveur.env())
    assert r.code == 0, r.texte
    assert "Redis répond : redis.local:6380/2" in r.sortie and "utilisateur « todo »" in r.sortie and "Redis 8.0.2" in r.sortie
    assert "s3cret" not in r.texte
    (c,) = serveur.etat()["connexions"]
    assert (c["host"], c["port"], c["db"], c["username"], c["password"], c["ssl"]) == ("redis.local", 6380, 2, "todo", "s3cret", False)
    assert c["socket_timeout"] == 3 and c["socket_connect_timeout"] == 3 and c["decode_responses"] is True
    assert c["retries"] == 0                                                   # aucun nouvel essai : jamais plus de [redis] timeout
    assert serveur.commandes()[:2] == ["ping", "hello"] and serveur.etat()["fermetures"] == 1


def test_ping_json(todo, serveur):
    d = todo("redis", "ping", "--format", "json", env=serveur.env()).json()
    assert d["ok"] is True and d["server"] == "redis.local:6380/2" and d["version"] == "8.0.2" and d["supported"] is True
    assert d["username"] == "todo" and isinstance(d["latency_ms"], float) and d["error"] is None


def test_ping_version_ancienne_signalee_pas_refusee(todo, serveur):
    serveur.regler(version="7.2.4")
    r = todo("redis", "ping", "--format", "text", env=serveur.env())
    assert r.code == 0 and "Redis 7.2.4" in r.sortie and "todo attend Redis 8.0" in r.sortie
    assert todo("redis", "ping", "--format", "json", env=serveur.env()).json()["supported"] is False


@pytest.mark.parametrize("mode, attendu, code", [
    ("injoignable", "serveur injoignable (redis.local:6380/2) : connexion refusée", "redis_unreachable"),
    ("delai", "serveur injoignable (redis.local:6380/2) : délai dépassé", "redis_unreachable"),
    ("auth", "identifiants refusés par redis.local:6380/2 (utilisateur « todo »)", "redis_auth"),
    ("sans_ping", "droits insuffisants pour « todo »", "redis_no_permission"),
])
def test_ping_en_panne_donne_1(todo, serveur, mode, attendu, code):
    serveur.regler(mode=mode)
    r = todo("redis", "ping", env=serveur.env())
    assert r.code == 1 and attendu in r.err, r.texte
    d = todo("redis", "ping", "--format", "json", env=serveur.env()).json()
    assert d["ok"] is False and d["code"] == code


def test_mot_de_passe_attendu(todo, serveur):
    serveur.regler(mode="auth")
    r = todo("redis", "ping", env=serveur.env(TODO_REDIS_URL="redis://redis.local"))
    assert r.code == 1 and "demande un mot de passe" in r.err and "TODO_REDIS_PASSWORD" in r.err


def test_host_port_et_identifiants_separes(todo, serveur):
    env = serveur.env(TODO_REDIS_URL=None, TODO_REDIS_HOST="pi.local", TODO_REDIS_PORT="6390", TODO_REDIS_USERNAME="moi",
                      TODO_REDIS_PASSWORD="pw")
    assert todo("redis", "ping", env=env).code == 0
    (c,) = serveur.etat()["connexions"]
    assert (c["host"], c["port"], c["db"], c["username"], c["password"]) == ("pi.local", 6390, 0, "moi", "pw")


def test_username_et_password_l_emportent_sur_l_url(todo, serveur):
    assert todo("redis", "ping", env=serveur.env(TODO_REDIS_USERNAME="autre", TODO_REDIS_PASSWORD="nouveau")).code == 0
    (c,) = serveur.etat()["connexions"]
    assert (c["username"], c["password"]) == ("autre", "nouveau")


def test_url_tls(todo, serveur):
    assert todo("redis", "ping", env=serveur.env(TODO_REDIS_URL="rediss://redis.local")).code == 0
    (c,) = serveur.etat()["connexions"]
    assert c["ssl"] is True and c["port"] == 6379


@pytest.mark.parametrize("url", ["ftp://x", "redis://", "redis://h:port", "redis://h/zero"])
def test_url_invalide(todo, serveur, url):
    r = todo("redis", "ping", env=serveur.env(TODO_REDIS_URL=url))
    assert r.code == 1 and "[redis] url" in r.err
    assert serveur.etat()["connexions"] == []


def test_timeout_reglable(todo, serveur):
    assert todo("redis", "ping", env=serveur.env(TODO_REDIS_TIMEOUT="7")).code == 0
    (c,) = serveur.etat()["connexions"]
    assert c["socket_timeout"] == 7 and c["socket_connect_timeout"] == 7


# ---------------------------------------------------------------------------------------------- setup
def test_setup_cree_les_groupes(todo, serveur):
    todo("project", "create", "maison")
    r = todo("redis", "setup", "--format", "json", env=serveur.env())
    assert r.code == 0, r.texte
    d = r.json()
    assert [(g["key"], g["result"]) for g in d["groups"]] == [("todo:inbox:default", "created"), ("todo:inbox:maison", "created")]
    streams = serveur.etat()["streams"]
    assert set(streams) == {"todo:inbox:default", "todo:inbox:maison"}
    assert streams["todo:inbox:maison"]["groupes"]["todo"]["last"] == "0"   # les messages envoyés avant le groupe seront lus
    assert ["xgroup create", "todo:inbox:maison", "todo", "0", "MKSTREAM"] in serveur.etat()["commandes"]
    d = todo("redis", "setup", "--format", "json", env=serveur.env()).json()  # idempotent
    assert {g["result"] for g in d["groups"]} == {"existing"}


def test_setup_montre_les_regles_acl_sans_les_appliquer(todo, serveur):
    r = todo("redis", "setup", "--format", "text", env=serveur.env())
    assert r.code == 0
    assert "user todo on >MOT_DE_PASSE ~todo:* +@read +@write +@connection -@dangerous +info +acl|whoami +multi +exec" in r.sortie
    assert "user todo-listen on" in r.sortie and "user domotique on >MOT_DE_PASSE ~todo:inbox:default" in r.sortie
    assert not any(c.startswith("acl") and c != "acl whoami" for c in serveur.commandes())


def test_setup_lignes_acl_sans_commentaire(todo, serveur):
    """Un fichier ACL n'accepte que des lignes `user …` : Redis refuse de démarrer sur une ligne qui commence par # (4.52.1)."""
    r = todo("redis", "setup", "--dry-run", "--format", "text", env=serveur.env())
    lignes = r.sortie.splitlines()
    debut = next(i for i, l in enumerate(lignes) if l.startswith(" Lignes à copier dans users.acl"))
    bloc = []
    for ligne in lignes[debut + 2:]:
        if not ligne.strip():
            break
        bloc.append(ligne)
    assert bloc and all(ligne.startswith("user ") for ligne in bloc), bloc
    assert bloc[0].startswith("user admin on") and bloc[-1] == "user default off" and len(bloc) == 6
    assert not any(ligne.lstrip().startswith("#") for ligne in lignes)


def test_setup_regles_suivent_prefixe_et_utilisateur(todo, serveur):
    d = todo("redis", "setup", "--dry-run", "--format", "json",
             env=serveur.env(TODO_REDIS_PREFIX="maison:todo:", TODO_REDIS_USERNAME="appli")).json()
    regles = {a["user"]: a["rule"] for a in d["acl"]}
    assert regles["appli"].startswith("user appli on >MOT_DE_PASSE ~maison:todo:* ")
    assert "~maison:todo:inbox:* ~maison:todo:rejets ~maison:todo:listener:*" in regles["todo-listen"]
    assert d["groups"][0]["key"] == "maison:todo:inbox:default"


def test_setup_dry_run_sans_redis_py_ni_connecteur(todo, serveur):
    r = todo("redis", "setup", "--dry-run", "--format", "json", env=serveur.env(FAUX_REDIS_ABSENT="1", TODO_REDIS_ENABLED=None))
    assert r.code == 0, r.texte
    assert r.json()["groups"] == [{"project": "default", "key": "todo:inbox:default", "group": "todo", "result": "planned", "error": None}]
    assert serveur.etat()["connexions"] == []


def test_setup_refus_d_une_cle(todo, serveur):
    todo("project", "create", "maison")
    serveur.regler(interdites=["todo:inbox:maison"])
    r = todo("redis", "setup", "--format", "json", env=serveur.env())
    assert r.code == 1
    resultats = {g["key"]: g["result"] for g in r.json()["groups"]}
    assert resultats == {"todo:inbox:default": "created", "todo:inbox:maison": "refused"}


# ---------------------------------------------------------------------------------------------- status
def test_status(todo, serveur):
    todo("project", "create", "maison")
    serveur.regler(streams={"todo:inbox:default": {"entrees": [["1-0", {"task": "{}"}], ["2-0", {"task": "{}"}]],
                                                   "groupes": {"todo": {"pending": 1, "consumers": 1}}},
                            "todo:rejets": {"entrees": [["3-0", {"reason": "json"}]]}},
                   chaines={"todo:listener:status": json.dumps({"machine": "pi", "depuis": "2026-12-14T21:30"})})
    d = todo("redis", "status", "--format", "json", env=serveur.env()).json()
    assert d["server"] == "redis.local:6380/2" and d["version"] == "8.0.2" and d["username"] == "todo" and d["memory"] == "1.21M"
    assert d["streams"] == [
        {"project": "default", "key": "todo:inbox:default", "exists": True, "length": 2, "group": True, "pending": 1, "consumers": 1,
         "stats_updated": None},
        {"project": "maison", "key": "todo:inbox:maison", "exists": False, "length": 0, "group": False, "pending": None,
         "consumers": None, "stats_updated": None}]
    assert d["rejects"] == {"key": "todo:rejets", "length": 1}
    assert d["listener"] == {"machine": "pi", "depuis": "2026-12-14T21:30"}
    r = todo("redis", "status", "--format", "text", env=serveur.env())
    assert "Écouteur : présent (machine pi" in r.sortie and "absent" in r.sortie and "todo redis setup" in r.sortie


def test_status_avec_droits_reduits(todo, serveur):
    """INFO et ACL WHOAMI peuvent être refusés (catégorie @dangerous) : status affiche « ? » au lieu d'échouer."""
    serveur.regler(refuses=["info", "acl whoami"])
    r = todo("redis", "status", "--format", "json", env=serveur.env())
    assert r.code == 0, r.texte
    d = r.json()
    assert d["memory"] is None and d["username"] is None and d["listener"] is None
    assert "INFO refusé" in todo("redis", "status", "--format", "text", env=serveur.env()).sortie


def test_status_en_panne(todo, serveur):
    serveur.regler(mode="injoignable")
    r = todo("redis", "status", env=serveur.env())
    assert r.code == 1 and "serveur injoignable" in r.err


# ---------------------------------------------------------------------------------------------- configuration, diagnostic
def test_config_show_masque_les_secrets(todo, serveur):
    r = todo("config", "show", env=serveur.env(TODO_REDIS_PASSWORD="motdepasse"))
    assert "s3cret" not in r.sortie and "motdepasse" not in r.sortie
    assert "redis://todo:****@redis.local:6380/2" in r.sortie
    d = todo("config", "show", "--format", "json", env=serveur.env()).json()
    (url,) = [x["valeur"] for x in d["reglages"] if x["cle"] == "redis.url"]
    assert url == "redis://todo:****@redis.local:6380/2"
    assert todo("config", "get", "redis.url", env=serveur.env()).sortie.strip() == URL


def test_url_sans_utilisateur_masquee(todo, serveur):
    d = todo("config", "show", "--format", "json", env=serveur.env(TODO_REDIS_URL="redis://:s3cret@redis.local")).json()
    (url,) = [x["valeur"] for x in d["reglages"] if x["cle"] == "redis.url"]
    assert url == "redis://:****@redis.local"


def test_doctor(todo, serveur):
    r = todo("admin", "doctor", "--format", "json", env=serveur.env(FAUX_REDIS_ABSENT="1", TODO_REDIS_URL="ftp://x",
                                                                      TODO_REDIS_PREFIX="mal formé"))
    codes = {c["code"] for c in r.json()["constats"]}
    assert {"redis_py_missing", "invalid_redis_url", "invalid_redis_prefix"} <= codes
    r = todo("admin", "doctor", "--format", "json", env=serveur.env(TODO_REDIS_ENABLED=None, FAUX_REDIS_ABSENT="1"))
    assert not any(c["code"].startswith("redis") or "redis" in c["code"] for c in r.json()["constats"])
    assert serveur.etat()["connexions"] == []                                 # le diagnostic ne se connecte pas


def test_admin_status_sans_connexion(todo, serveur):
    d = todo("admin", "status", "--format", "json", env=serveur.env()).json()
    assert d["connecteurs"]["redis"] == {"actif": True, "serveur": "redis.local:6380/2"}
    d = todo("admin", "status", "--format", "json", env=serveur.env(TODO_REDIS_ENABLED=None)).json()
    assert d["connecteurs"]["redis"] == {"actif": False, "serveur": ""}
    assert "Redis" in todo("admin", "status", "--format", "text", env=serveur.env()).sortie
    assert serveur.etat()["connexions"] == []
