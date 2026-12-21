"""Métriques Prometheus de `todo serve` (4.75.0) : module `metriques` et route `GET /api/v1/metrics`.

Le format est vérifié par un petit analyseur écrit ici (pas de bibliothèque Prometheus dans les tests).
"""
import math
import os
import re
import threading

import pytest

from todo_cli import metriques
from todo_cli import serveur as module_serveur
from test_redis_connexions import LECTURE as LECTURE_REDIS, app_redis, connexion, serveur  # noqa: F401  (fixtures)

JETON = "jeton-complet-des-tests"
LECTURE = "jeton-de-lecture-des-tests"
P = "/api/v1"

_LIGNE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(.*)\})? (\S+)$')
_ETIQUETTE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"(?:,|$)')


def analyser(texte):
    """{nom de métrique: {"type", "aide", "series": [(étiquettes (dict), valeur)]}} ; échoue sur toute ligne mal formée."""
    assert texte.endswith("\n")
    familles, courante = {}, None
    for ligne in texte.splitlines():
        if ligne.startswith("# HELP "):
            nom, _, aide = ligne[7:].partition(" ")
            courante = familles.setdefault(nom, {"type": None, "aide": aide, "series": []})
            continue
        if ligne.startswith("# TYPE "):
            nom, _, genre = ligne[7:].partition(" ")
            assert nom in familles and genre in ("counter", "gauge", "histogram"), ligne
            familles[nom]["type"] = genre
            continue
        m = _LIGNE.match(ligne)
        assert m, f"ligne mal formée : {ligne!r}"
        nom, _, brut, valeur = m.groups()
        etiquettes = {}
        if brut:
            trouvees = _ETIQUETTE.findall(brut)
            assert ",".join(f'{k}="{v}"' for k, v in trouvees) == brut, f"étiquettes mal formées : {brut!r}"
            etiquettes = {k: v.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\") for k, v in trouvees}
        base = re.sub(r"_(bucket|sum|count)$", "", nom) if nom not in familles else nom
        assert courante is not None and base in familles, f"série sans # HELP : {nom}"
        familles[base]["series"].append((nom, etiquettes, float(valeur)))
    for nom, f in familles.items():
        assert f["type"], f"{nom} sans # TYPE"
        if f["type"] == "histogram":
            verifier_histogramme(nom, f["series"])
    return familles


def verifier_histogramme(nom, series):
    groupes = {}
    for n, e, v in series:
        cle = tuple(sorted((k, x) for k, x in e.items() if k != "le"))
        groupes.setdefault(cle, {"seaux": [], "sum": None, "count": None})
        if n.endswith("_bucket"):
            groupes[cle]["seaux"].append((math.inf if e["le"] == "+Inf" else float(e["le"]), v))
        else:
            groupes[cle][n.rsplit("_", 1)[1]] = v
    for g in groupes.values():
        seuils = [s for s, _ in g["seaux"]]
        valeurs = [v for _, v in g["seaux"]]
        assert seuils == sorted(seuils) and seuils[-1] == math.inf, nom
        assert valeurs == sorted(valeurs), f"{nom} : seaux non cumulés"
        assert valeurs[-1] == g["count"] and g["sum"] is not None, nom


def valeur(familles, nom, **etiquettes):
    famille = familles.get(nom) or familles[re.sub(r"_(bucket|sum|count)$", "", nom)]
    total = [v for n, e, v in famille["series"] if n == nom and all(e.get(k) == x for k, x in etiquettes.items())]
    return sum(total) if total else None


# ---------------------------------------------------------------- module `metriques`
def test_compteur_jauge_et_echappement():
    r = metriques.Registre()
    c = r.compteur("essai_total", 'Aide avec \\ et\nretour', ("chemin",))
    c.inc('a"b\\c\nd')
    c.inc('a"b\\c\nd', n=2)
    j = r.jauge("essai_jauge", "Une jauge")
    j.set(3)
    j.dec(n=1)
    texte = r.rendre()
    assert "# HELP essai_total Aide avec \\\\ et\\nretour" in texte
    assert 'essai_total{chemin="a\\"b\\\\c\\nd"} 3' in texte
    familles = analyser(texte)
    assert familles["essai_total"]["series"] == [("essai_total", {"chemin": 'a"b\\c\nd'}, 3.0)]
    assert valeur(familles, "essai_jauge") == 2


def test_histogramme_cumule():
    r = metriques.Registre()
    h = r.histogramme("essai_duree_seconds", "Durées", ("route",), seuils=(0.1, 1))
    for v in (0.05, 0.5, 0.5, 3):
        h.observe(v, "/x")
    lignes = r.rendre().splitlines()
    assert 'essai_duree_seconds_bucket{route="/x",le="0.1"} 1' in lignes
    assert 'essai_duree_seconds_bucket{route="/x",le="1.0"} 3' in lignes
    assert 'essai_duree_seconds_bucket{route="/x",le="+Inf"} 4' in lignes
    assert 'essai_duree_seconds_sum{route="/x"} 4.05' in lignes and 'essai_duree_seconds_count{route="/x"} 4' in lignes
    analyser("\n".join(lignes) + "\n")


def test_refus_des_erreurs_de_programmation():
    r = metriques.Registre()
    c = r.compteur("x_total", "x", ("a",))
    with pytest.raises(ValueError):
        c.inc()                                           # étiquette manquante
    with pytest.raises(ValueError):
        c.inc("v", n=-1)                                  # un compteur ne baisse pas
    with pytest.raises(ValueError):
        r.compteur("x_total", "doublon")
    with pytest.raises(ValueError):
        r.histogramme("h", "h", ("le",))


def test_jauge_calculee_en_panne_omise():
    r = metriques.Registre()
    r.jauge("en_panne", "x", fonction=lambda: 1 / 0)
    r.jauge("absente", "x", fonction=lambda: None)
    r.jauge("presente", "x", fonction=lambda: 7)
    texte = r.rendre()
    assert "en_panne" not in texte and "absente" not in texte and "presente 7" in texte


def test_compteur_sur_entre_fils():
    c = metriques.Registre().compteur("fils_total", "x")
    fils = [threading.Thread(target=lambda: [c.inc() for _ in range(1000)]) for _ in range(8)]
    for f in fils:
        f.start()
    for f in fils:
        f.join()
    assert c.valeur() == 8000


# ---------------------------------------------------------------- route /api/v1/metrics
@pytest.fixture
def client(todo, monkeypatch):
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)

    def fabriquer(**reglages):
        for k, v in reglages.items():
            monkeypatch.setenv(k, v)
        return module_serveur.creer_application(token=JETON, jeton_lecture=LECTURE, delai=30).test_client()
    return fabriquer


def lire(c, jeton=LECTURE):
    r = c.get(P + "/metrics", headers={"Authorization": f"Bearer {jeton}"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.headers["Content-Type"] == "text/plain; version=0.0.4; charset=utf-8" and r.headers["Cache-Control"] == "no-store"
    return analyser(r.get_data(as_text=True))


def test_jeton_obligatoire(client):
    c = client()
    assert c.get(P + "/metrics").status_code == 401
    assert c.get(P + "/metrics", headers={"Authorization": "Bearer faux"}).status_code == 401
    lire(c, JETON)                                        # jeton complet aussi
    f = lire(c)
    assert valeur(f, "todo_auth_failures_total", reason="unauthorized") == 2


def test_desactivees(client):
    c = client(TODO_METRICS_ENABLED="0")
    r = c.get(P + "/metrics", headers={"Authorization": f"Bearer {LECTURE}"})
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "not_found"


def test_version_demarrage_et_requetes_en_cours(client):
    from todo_cli import __version__
    f = lire(client())
    (info,) = f["todo_build_info"]["series"]
    assert info[1]["version"] == __version__ and info[2] == 1
    assert valeur(f, "todo_process_start_time_seconds") > 1.7e9
    assert valeur(f, "todo_http_requests_in_flight") == 1             # la lecture des métriques elle-même
    assert valeur(f, "todo_login_blocked_total") == 0
    assert "todo_login_blocked_addresses" not in f                    # pas de Redis : jauge omise


def test_requetes_par_modele_de_route(client):
    c = client()
    h = {"Authorization": f"Bearer {JETON}"}
    r = c.post(P + "/tasks", json={"titre": "Acheter du pain"}, headers=h)
    ident = r.get_json()["tasks"][0]["id"]
    assert c.get(P + f"/tasks/{ident}", headers=h).status_code == 200
    assert c.get(P + "/tasks/deadbeef", headers=h).status_code == 404
    texte = c.get(P + "/metrics", headers={"Authorization": f"Bearer {LECTURE}"}).get_data(as_text=True)
    assert ident not in texte and "deadbeef" not in texte and "pain" not in texte    # ni identifiant ni titre
    f = analyser(texte)
    assert valeur(f, "todo_http_requests_total", method="POST", route="/api/v1/tasks", status="201") == 1
    assert valeur(f, "todo_http_requests_total", route="/api/v1/tasks/<id_>", status="200") == 1
    assert valeur(f, "todo_http_requests_total", route="/api/v1/tasks/<id_>", status="404") == 1
    assert valeur(f, "todo_http_request_duration_seconds_count", method="POST", route="/api/v1/tasks") == 1
    assert valeur(f, "todo_cli_duration_seconds_count", command="add", mode="write") == 1
    assert valeur(f, "todo_cli_duration_seconds_count", command="show", mode="read") == 2
    assert valeur(f, "todo_cli_failures_total", reason="unknown_id") == 1
    assert valeur(f, "todo_write_lock_wait_seconds_count") == 1


def test_jeton_de_lecture_qui_ecrit(client):
    c = client()
    assert c.post(P + "/tasks", json={"titre": "x"}, headers={"Authorization": f"Bearer {LECTURE}"}).status_code == 403
    assert valeur(lire(c), "todo_auth_failures_total", reason="read_only_token") == 1


def test_flux_ouverts_et_refuses(client):
    c = client(TODO_SERVER_CHANGES_MAX_STREAMS="1")
    h = {"Authorization": f"Bearer {JETON}"}
    premier = c.get(P + "/changes?feed=eventsource", headers=h)          # flux SSE ouvert tant qu'il n'est pas fermé
    assert premier.status_code == 200
    assert c.get(P + "/changes?feed=eventsource", headers=h).status_code == 503
    f = lire(c)
    assert valeur(f, "todo_changes_feeds_open", kind="eventsource") == 1
    assert valeur(f, "todo_changes_feeds_rejected_total", kind="eventsource") == 1
    premier.close()
    assert valeur(lire(c), "todo_changes_feeds_open", kind="eventsource") == 0


def test_webhook_entrant_source_inconnue_sans_son_nom(client):
    c = client()
    assert c.post(P + "/hooks/nom-envoye-par-un-inconnu", json={}).status_code == 404
    texte = c.get(P + "/metrics", headers={"Authorization": f"Bearer {LECTURE}"}).get_data(as_text=True)
    assert "nom-envoye-par-un-inconnu" not in texte
    assert valeur(analyser(texte), "todo_webhook_in_total", source="(inconnue)", result="unknown_source") == 1


def test_verrou_d_ecriture_mesure_l_attente():
    contexte = threading.local()
    attentes = []
    v = metriques.VerrouEcriture(contexte, attentes.append)
    with v:
        assert contexte.en_ecriture and v.locked()
    assert not contexte.en_ecriture and not v.locked() and len(attentes) == 1 and attentes[0] >= 0


# ---------------------------------------------------------------- avec Redis : connexions bloquées
def test_blocages_comptes_api_et_web(app_redis, serveur):  # noqa: F811
    app = app_redis()
    c = app.test_client()
    for _ in range(3):                                    # login_limit = 3
        c.get(P + "/tasks", headers={"Authorization": "Bearer faux"}, environ_base={"REMOTE_ADDR": "203.0.113.5"})
    assert c.get(P + "/tasks", headers={"Authorization": "Bearer faux"},
                 environ_base={"REMOTE_ADDR": "203.0.113.5"}).status_code == 429
    for _ in range(3):
        connexion(c, "mauvais", ip="198.51.100.9")
    f = lire(c, LECTURE_REDIS)
    assert valeur(f, "todo_login_blocked_total") == 2
    assert valeur(f, "todo_auth_failures_total", reason="unauthorized") == 3
    assert valeur(f, "todo_auth_failures_total", reason="too_many_attempts") == 1
    assert valeur(f, "todo_auth_failures_total", reason="web_login") == 3
    assert valeur(f, "todo_login_blocked_addresses") == 2
