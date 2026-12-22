"""Pile de supervision (4.79.0) : fichiers d'examples/grafana/ cohérents entre eux, avec todo et avec docs/grafana.md.

Les outils eux-mêmes (promtool, loki -verify-config, alloy fmt) vérifient les configurations à l'installation, sur le Pi ;
ici, on vérifie ce qui casserait sans bruit : un port, un chemin, un jeton en clair, un service oublié."""
import re
import subprocess

import pytest

from outils import RACINE

yaml = pytest.importorskip("yaml")

GRAFANA = RACINE / "examples" / "grafana"
PI3 = GRAFANA / "pi-supervision"
PI4 = GRAFANA / "pi-todo"
DOCKER = GRAFANA / "docker"


def charger(chemin):
    return yaml.safe_load(chemin.read_text(encoding="utf-8").replace("@DONNEES@", "/donnees"))


def test_scripts_shell_valides():
    for script in (PI3 / "installer.sh", PI3 / "configurer-courriel.sh", PI4 / "installer-alloy.sh", DOCKER / "preparer.sh"):
        assert subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode == 0, script
        assert script.stat().st_mode & 0o111, f"{script} doit être exécutable"
        assert "set -euo pipefail" in script.read_text(encoding="utf-8")


def test_prometheus():
    conf = charger(PI3 / "prometheus.yml")
    jobs = {j["job_name"]: j for j in conf["scrape_configs"]}
    assert set(jobs) == {"prometheus", "node", "loki", "grafana"}         # RabbitMQ reste commenté (greffon à activer)
    assert all(t.startswith("127.0.0.1:") for j in jobs.values() for s in j["static_configs"] for t in s["targets"])
    service = (PI3 / "prometheus.service").read_text(encoding="utf-8")
    for option in ("--web.enable-remote-write-receiver", "--storage.tsdb.retention.time=15d", "--storage.tsdb.path=@DONNEES@/prometheus"):
        assert option in service
    compose = charger(DOCKER / "compose.yaml")
    assert "--web.enable-remote-write-receiver" in compose["services"]["prometheus"]["command"]


def test_version_de_prometheus_identique_partout():
    script = (PI3 / "installer.sh").read_text(encoding="utf-8")
    version = re.search(r'^PROMETHEUS_VERSION="([\d.]+)"', script, re.M).group(1)
    assert re.search(r'^PROMETHEUS_SHA256="[0-9a-f]{64}"', script, re.M)
    assert charger(DOCKER / "compose.yaml")["services"]["prometheus"]["image"] == f"prom/prometheus:v{version}"
    assert f"Prometheus {version}" in (RACINE / "docs" / "grafana.md").read_text(encoding="utf-8")


def test_loki():
    conf = charger(PI3 / "loki.yaml")
    assert conf["limits_config"]["retention_period"] == "168h"
    assert conf["compactor"]["retention_enabled"] is True
    assert conf["server"]["http_listen_port"] == 3100 and conf["auth_enabled"] is False
    assert conf["analytics"]["reporting_enabled"] is False


def test_sources_grafana():
    sources = {s["uid"]: s for s in charger(PI3 / "grafana-datasources.yaml")["datasources"]}
    assert sources["prometheus"]["url"] == "http://127.0.0.1:9090" and sources["prometheus"]["isDefault"]
    assert sources["loki"]["url"] == "http://127.0.0.1:3100"
    assert sources["prometheus"]["jsonData"]["timeInterval"] == charger(PI3 / "prometheus.yml")["global"]["scrape_interval"]


def test_alloy():
    texte = (PI4 / "config.alloy").read_text(encoding="utf-8")
    assert texte.count("{") == texte.count("}") and texte.count("[") == texte.count("]")
    assert '__address__ = "127.0.0.1:8765"' in texte and 'metrics_path    = "/api/v1/metrics"' in texte
    assert 'filename  = "/etc/alloy/todo-read-token"' in texte and "is_secret = true" in texte
    assert ':9090/api/v1/write"' in texte and ':3100/loki/api/v1/push"' in texte
    assert texte.count('sys.env("SUPERVISION")') == 2                     # l'adresse du Pi 3 en un seul endroit
    assert "192.168.1.27" not in re.sub(r"^//.*$", "", texte, flags=re.M)   # hors commentaires
    assert not re.search(r"credentials\s*=\s*\"", texte)                    # jamais de jeton en clair
    script = (PI4 / "installer-alloy.sh").read_text(encoding="utf-8")
    assert 'SUPERVISION="${SUPERVISION:-192.168.1.27}"' in script and "read -r -s" in script


def test_port_de_todo_serve():
    """L'adresse que lit Alloy est celle de `todo serve` par défaut."""
    from todo_cli import reglages
    assert reglages.obtenir("server", "port") == 8765


def test_compose():
    services = charger(DOCKER / "compose.yaml")["services"]
    assert set(services) == {"prometheus", "loki", "grafana", "alloy"}
    assert all(s["network_mode"] == "host" for s in services.values())
    assert "../pi-todo/config.alloy:/etc/alloy/config.alloy:ro" in services["alloy"]["volumes"]
    assert (DOCKER / ".gitignore").read_text(encoding="utf-8").strip() == "genere/"


def test_guide_cite_les_fichiers():
    guide = (RACINE / "docs" / "grafana.md").read_text(encoding="utf-8")
    for nom in ("installer.sh", "installer-alloy.sh", "config.alloy", "preparer.sh", "compose.yaml", "192.168.1.27"):
        assert nom in guide


# ---------------------------------------------------------------- tableaux de bord (4.80.0)
import importlib.util  # noqa: E402
import json  # noqa: E402

TABLEAUX = GRAFANA / "dashboards"
EXTERNES = re.compile(r"^(up|node_|rabbitmq_|redis_)")                 # séries des autres exportateurs


def generateur():
    spec = importlib.util.spec_from_file_location("generer_tableaux", GRAFANA / "generer_tableaux.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def catalogue():
    """Toutes les métriques que todo expose : registre de `todo serve`, écouteurs, métier, état de la lecture métier."""
    from todo_cli import metriques, metriques_metier
    serveur = metriques.MetriquesServeur("x", 0, adresses_bloquees=lambda: 0)
    noms = set(serveur.registre._metriques)
    noms |= {f[0] for f in metriques.FAMILLES_CONNECTEURS} | {f[0] for f in metriques_metier.FAMILLES}
    noms |= {"todo_business_metrics_up", "todo_business_metrics_duration_seconds"}
    histogrammes = {n for n, m in serveur.registre._metriques.items() if isinstance(m, metriques.Histogramme)}
    return noms | {f"{h}_{s}" for h in histogrammes for s in ("bucket", "sum", "count")}


def cibles_de(tableau):
    for panneau in tableau["panels"]:
        for c in panneau.get("targets", []):
            yield panneau, c


def test_tableaux_a_jour():
    construits = generateur().construire()
    presents = {p.name: p.read_text(encoding="utf-8") for p in TABLEAUX.glob("*.json")}
    assert set(presents) == {f"todo-{n}.json" for n in construits}
    for nom, texte in construits.items():
        assert presents[f"todo-{nom}.json"] == texte, f"todo-{nom}.json pas à jour : python3 examples/grafana/generer_tableaux.py"


def test_metriques_citees_existent():
    connues = catalogue()
    for fichier in TABLEAUX.glob("*.json"):
        for panneau, c in cibles_de(json.loads(fichier.read_text(encoding="utf-8"))):
            if c["datasource"]["uid"] != "prometheus":
                continue
            for nom in re.findall(r"\b(todo_[a-z0-9_]+)", c["expr"]):
                assert nom in connues, f"{fichier.name} « {panneau['title']} » : {nom} n'existe pas dans todo"
            for nom in re.findall(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\{", c["expr"]):
                assert nom.startswith("todo_") or EXTERNES.match(nom), f"{fichier.name} : série inconnue {nom}"


def test_structure_des_tableaux():
    uids = set()
    for fichier in TABLEAUX.glob("*.json"):
        t = json.loads(fichier.read_text(encoding="utf-8"))
        assert t["uid"] not in uids and t["uid"].startswith("todo-") and t["title"].startswith("todo — ")
        uids.add(t["uid"])
        assert t["editable"] is False and "todo" in t["tags"]
        variables = {v["name"] for v in t["templating"]["list"]}
        assert "instance" in variables
        ids = [p["id"] for p in t["panels"]]
        assert len(ids) == len(set(ids))
        for p in t["panels"]:
            g = p["gridPos"]
            assert 0 <= g["x"] and g["x"] + g["w"] <= 24, (fichier.name, p["title"])
        for _panneau, c in cibles_de(t):
            assert c["datasource"]["uid"] in {"prometheus", "loki"}
            expr = c["expr"]
            assert expr.count("(") == expr.count(")") and expr.count("{") == expr.count("}"), (fichier.name, expr)
            for v in re.findall(r"\$([a-z_]+)", expr):
                assert v in variables or v.startswith("__"), f"{fichier.name} : variable ${v} absente"
            if c["datasource"]["uid"] == "prometheus" and "todo_" in expr and "todo_build_info" not in expr:
                assert 'job="todo"' in expr or "{job=" in expr, (fichier.name, expr)
    assert uids == {"todo-service", "todo-projets", "todo-connecteurs", "todo-ia", "todo-exploitation"}


def test_ia_a_ses_quatre_prix():
    t = json.loads((TABLEAUX / "todo-ia.json").read_text(encoding="utf-8"))
    prix = {v["name"] for v in t["templating"]["list"] if v["type"] == "textbox"}
    assert prix == {"prix_entree", "prix_sortie", "prix_cache_ecriture", "prix_cache_lecture"}


def test_tableaux_provisionnes():
    fournisseur = charger(PI3 / "grafana-dashboards.yaml")["providers"][0]
    assert fournisseur["options"]["path"] == "/etc/grafana/dashboards/todo" and fournisseur["allowUiUpdates"] is False
    assert "/etc/grafana/dashboards/todo/" in (PI3 / "installer.sh").read_text(encoding="utf-8")
    assert "../dashboards:/etc/grafana/dashboards/todo:ro" in charger(DOCKER / "compose.yaml")["services"]["grafana"]["volumes"]


# ---------------------------------------------------------------- alertes (4.81.0)
ALERTES = GRAFANA / "alertes"


def generateur_alertes():
    spec = importlib.util.spec_from_file_location("generer_alertes", GRAFANA / "generer_alertes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def regles():
    return json.loads((ALERTES / "todo-regles.json").read_text(encoding="utf-8"))["groups"][0]["rules"]


def test_regles_a_jour():
    assert (ALERTES / "todo-regles.json").read_text(encoding="utf-8") == generateur_alertes().construire(), \
        "todo-regles.json pas à jour : python3 examples/grafana/generer_alertes.py"


def test_regles():
    connues = catalogue()
    uids = [r["uid"] for r in regles()]
    assert len(uids) == len(set(uids)) == 15
    for r in regles():
        assert r["labels"]["severity"] in {"critique", "avertissement", "info"}, r["uid"]
        assert r["noDataState"] == "OK" and r["execErrState"] == "Error" and r["condition"] == "C"
        requete, seuil = r["data"]
        assert requete["datasourceUid"] == "prometheus" and requete["model"]["instant"] is True
        assert seuil["datasourceUid"] == "__expr__" and seuil["model"]["expression"] == "A"
        expr = requete["model"]["expr"]
        assert expr.count("(") == expr.count(")") and expr.count("{") == expr.count("}"), r["uid"]
        assert "$" not in expr                                              # Grafana remplacerait une variable
        for nom in re.findall(r"\b(todo_[a-z0-9_]+)", expr):
            assert nom in connues, f"{r['uid']} : {nom} n'existe pas dans todo"
        for nom in re.findall(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\{", expr):
            assert nom.startswith("todo_") or EXTERNES.match(nom), f"{r['uid']} : série inconnue {nom}"
        texte = json.dumps(r["annotations"], ensure_ascii=False)
        assert "{{ $labels" not in texte                                   # échappé en $$labels


def test_courriel():
    conf = charger(ALERTES / "todo-courriel.yaml")
    point = conf["contactPoints"][0]["receivers"][0]
    assert point["type"] == "email" and point["settings"]["addresses"] == "${TODO_ALERTES_DEST}"
    politique = conf["policies"][0]
    assert politique["receiver"] == point["uid"] == conf["contactPoints"][0]["name"]
    graves = {r["object_matchers"][0][2]: r["repeat_interval"] for r in politique["routes"]}
    assert graves == {"critique": "1h", "info": "24h"} and politique["repeat_interval"] == "4h"
    script = (PI3 / "configurer-courriel.sh").read_text(encoding="utf-8")
    assert "read -r -s" in script and "GF_SMTP_PASSWORD=\\$__file{/etc/grafana/smtp-password}" in script
    assert "TODO_ALERTES_DEST=" in script and "alerting/todo-courriel.yaml" in script
    installeur = (PI3 / "installer.sh").read_text(encoding="utf-8")
    assert "alerting/todo-regles.json" in installeur and "todo-courriel.yaml" not in installeur.split("[[ -f")[0]
    assert subprocess.run(["bash", "-n", str(PI3 / "configurer-courriel.sh")]).returncode == 0
