"""Redis : limitation des tentatives de connexion de `todo serve` (4.57.0) — /login et jeton de l'API, par adresse IP.

L'application Flask tourne dans le processus du test : le faux redis-py (`faux_redis/`) y est importé à la place du vrai.
"""
import os
import re
import sys

import pytest

from test_redis import FAUX_REDIS, FauxRedis

JETON = "le-bon-jeton"
LECTURE = "jeton-de-lecture"


@pytest.fixture
def serveur(tmp_path):
    return FauxRedis(tmp_path / "redis.json")


@pytest.fixture
def app_redis(todo, serveur, monkeypatch):
    """Fabrique d'applications Flask branchées sur le faux redis-py ; `reglages` : variables TODO_… en plus."""
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAUX_REDIS", str(serveur.fichier))
    monkeypatch.syspath_prepend(str(FAUX_REDIS))
    for nom in [n for n in sys.modules if n == "redis" or n.startswith("redis.")]:
        monkeypatch.delitem(sys.modules, nom)
    attentes = []
    monkeypatch.setattr("time.sleep", attentes.append)

    def fabriquer(**reglages):
        valeurs = {"TODO_REDIS_ENABLED": "1", "TODO_REDIS_URL": "redis://todo:pw@redis.local:6379/0",
                   "TODO_REDIS_LOGIN_LIMIT": "3", "TODO_REDIS_LOGIN_WINDOW": "600", **reglages}
        for k, v in valeurs.items():
            if v is None:
                monkeypatch.delenv(k, raising=False)
            else:
                monkeypatch.setenv(k, v)
        from todo_cli import serveur as module
        app = module.creer_application(token=JETON, jeton_lecture=LECTURE)
        app.attentes = attentes
        return app
    return fabriquer


def api(client, jeton, chemin="/api/v1/tasks", ip="203.0.113.5", headers=None):
    return client.get(chemin, headers={"Authorization": f"Bearer {jeton}", **(headers or {})}, environ_base={"REMOTE_ADDR": ip})


def connexion(client, jeton, ip="198.51.100.9"):
    page = client.get("/login", environ_base={"REMOTE_ADDR": ip}).get_data(as_text=True)
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    return client.post("/login", data={"jeton": jeton, "csrf": csrf}, environ_base={"REMOTE_ADDR": ip})


# ---------------------------------------------------------------------------------------------- API
def test_api_bloque_apres_la_limite_meme_avec_le_bon_jeton(app_redis, serveur):
    c = app_redis().test_client()
    assert [api(c, "faux").status_code for _ in range(3)] == [401, 401, 401]
    r = api(c, JETON)
    assert r.status_code == 429 and r.headers["Retry-After"] == "600"
    assert r.get_json()["error"]["code"] == "too_many_attempts"
    etat = serveur.etat()
    assert etat["chaines"]["todo:login:203.0.113.5"] == "3" and etat["expirations"]["todo:login:203.0.113.5"] == 600


def test_api_succes_remet_le_compteur_a_zero(app_redis, serveur):
    c = app_redis().test_client()
    api(c, "faux")
    api(c, "faux")
    assert api(c, JETON).status_code == 200
    assert "todo:login:203.0.113.5" not in serveur.etat()["chaines"]
    assert [api(c, "faux").status_code for _ in range(2)] == [401, 401]            # un nouveau compte commence


def test_api_succes_sans_echec_n_ecrit_rien(app_redis, serveur):
    c = app_redis().test_client()
    for _ in range(3):
        assert api(c, JETON).status_code == 200
    assert {x[0] for x in serveur.etat()["commandes"]} == {"get"}                   # une lecture par requête, pas d'écriture


def test_api_jeton_de_lecture_n_est_pas_un_echec(app_redis, serveur):
    c = app_redis().test_client()
    for _ in range(4):
        assert c.post("/api/v1/tasks", json={"titre": "x"}, headers={"Authorization": f"Bearer {LECTURE}"},
                      environ_base={"REMOTE_ADDR": "203.0.113.5"}).status_code == 403
    assert "todo:login:203.0.113.5" not in serveur.etat()["chaines"]


def test_adresses_independantes(app_redis):
    c = app_redis().test_client()
    for _ in range(3):
        api(c, "faux", ip="203.0.113.5")
    assert api(c, JETON, ip="203.0.113.5").status_code == 429
    assert api(c, JETON, ip="203.0.113.6").status_code == 200


def test_sante_et_documentation_hors_compte(app_redis, serveur):
    c = app_redis().test_client()
    assert api(c, "faux", chemin="/api/v1/health").status_code == 200
    assert serveur.etat()["commandes"] == []


def test_fenetre_a_partir_du_premier_echec(app_redis, serveur):
    """EXPIRE … NX : les échecs suivants ne repoussent pas la fin de la fenêtre."""
    c = app_redis().test_client()
    api(c, "faux")
    api(c, "faux")
    expirations = [x for x in serveur.etat()["commandes"] if x[0] == "expire"]
    assert expirations == [["expire", "todo:login:203.0.113.5", "600", "NX"]] * 2
    assert serveur.etat()["expirations"]["todo:login:203.0.113.5"] == 600


# ---------------------------------------------------------------------------------------------- /login
def test_login_bloque_puis_message(app_redis):
    app = app_redis()
    c = app.test_client()
    assert [connexion(c, "faux").status_code for _ in range(3)] == [401, 401, 401]
    assert 1 not in app.attentes                    # compté dans Redis : plus d'attente d'une seconde qui bloque un fil
    r = connexion(c, JETON)
    assert r.status_code == 429 and r.headers["Retry-After"] == "600"
    assert "Trop d&#39;essais depuis cette adresse : réessayez dans 10 min." in r.get_data(as_text=True)


def test_login_reussi_efface_le_compteur(app_redis, serveur):
    c = app_redis().test_client()
    connexion(c, "faux")
    r = connexion(c, JETON)
    assert r.status_code == 302
    assert "todo:login:198.51.100.9" not in serveur.etat()["chaines"]


def test_login_et_api_partagent_le_compteur(app_redis):
    c = app_redis().test_client()
    connexion(c, "faux", ip="192.0.2.1")
    connexion(c, "faux", ip="192.0.2.1")
    api(c, "faux", ip="192.0.2.1")
    assert api(c, JETON, ip="192.0.2.1").status_code == 429


# ---------------------------------------------------------------------------------------------- panne, réglages, proxy
def test_redis_en_panne_pas_de_limitation(app_redis, serveur):
    serveur.regler(mode="injoignable")
    app = app_redis()
    c = app.test_client()
    assert [api(c, "faux").status_code for _ in range(5)] == [401] * 5
    assert api(c, JETON).status_code == 200
    assert len(serveur.etat()["connexions"]) == 1                     # puis plus d'essai pendant 60 s
    assert connexion(c, "faux").status_code == 401 and 1 in app.attentes     # l'ancienne attente revient


@pytest.mark.parametrize("reglages", [{"TODO_REDIS_LOGIN_LIMIT": "0"}, {"TODO_REDIS_ENABLED": None}])
def test_sans_limitation(app_redis, serveur, reglages):
    app = app_redis(**reglages)
    assert app.extensions["todo_limiteur"] is None
    c = app.test_client()
    assert [api(c, "faux").status_code for _ in range(5)] == [401] * 5
    assert serveur.etat()["commandes"] == []


def test_derriere_un_proxy(app_redis):
    """Avec [server] proxy, l'adresse vient de X-Forwarded-For ; sans, l'en-tête est ignoré (il se falsifie)."""
    c = app_redis(TODO_SERVER_PROXY="1").test_client()
    for _ in range(3):
        api(c, "faux", ip="127.0.0.1", headers={"X-Forwarded-For": "203.0.113.77"})
    assert api(c, JETON, ip="127.0.0.1", headers={"X-Forwarded-For": "203.0.113.77"}).status_code == 429
    assert api(c, JETON, ip="127.0.0.1", headers={"X-Forwarded-For": "203.0.113.78"}).status_code == 200


def test_sans_proxy_x_forwarded_for_ignore(app_redis, serveur):
    c = app_redis().test_client()
    api(c, "faux", ip="203.0.113.5", headers={"X-Forwarded-For": "1.2.3.4"})
    assert "todo:login:203.0.113.5" in serveur.etat()["chaines"]


# ---------------------------------------------------------------------------------------------- `todo redis logins`
def test_commande_logins(todo, serveur):
    serveur.regler(chaines={"todo:login:203.0.113.5": "10", "todo:login:192.0.2.1": "2"},
                   expirations={"todo:login:203.0.113.5": 412, "todo:login:192.0.2.1": 800})
    d = todo("redis", "logins", "--format", "json", env=serveur.env()).json()
    assert d["limit"] == 10 and d["window"] == 900
    assert d["addresses"] == [{"ip": "203.0.113.5", "failures": 10, "expires_in": 412, "blocked": True},
                              {"ip": "192.0.2.1", "failures": 2, "expires_in": 800, "blocked": False}]
    r = todo("redis", "logins", "--unblock", "203.0.113.5", "--format", "text", env=serveur.env())
    assert r.code == 0 and "203.0.113.5 débloquée" in r.sortie
    assert set(serveur.etat()["chaines"]) == {"todo:login:192.0.2.1"}
    todo("redis", "logins", "--unblock-all", env=serveur.env())
    assert serveur.etat()["chaines"] == {}
    assert "Aucune adresse suivie" in todo("redis", "logins", "--format", "text", env=serveur.env()).sortie
