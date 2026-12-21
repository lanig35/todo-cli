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
    for script in (PI3 / "installer.sh", PI4 / "installer-alloy.sh", DOCKER / "preparer.sh"):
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
