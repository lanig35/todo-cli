#!/usr/bin/env bash
# Installe la pile de supervision de todo-cli sur le Pi de supervision (Raspberry Pi 3 Model B+, Raspberry Pi OS 64 bits
# Lite) : Prometheus (archive officielle, somme SHA-256 vérifiée), Loki et Grafana (dépôt APT de Grafana),
# prometheus-node-exporter (Debian). Services systemd, sans Docker. Voir docs/grafana.md.
#
#   sudo DONNEES=/mnt/supervision ./installer.sh      # données sur la clé ou le SSD USB (ext4), conseillé
#   sudo ./installer.sh                               # données dans /var/lib/supervision (carte SD)
#
# Peut être relancé : il ne change que ce qui diffère, et garde une copie (.avant-AAAAMMJJHHMMSS) d'un fichier remplacé.
set -euo pipefail

PROMETHEUS_VERSION="3.13.5"   # LTS, maintenue jusqu'au 2027-07-31
PROMETHEUS_SHA256="e705357ffa5b3189e98bf145d044364d75dd994470c706a07731292932b2ee0f"   # prometheus-3.13.5.linux-arm64.tar.gz
DONNEES="${DONNEES:-/var/lib/supervision}"
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HORODATAGE="$(date +%Y%m%d%H%M%S)"

etape() { printf '\n\033[1m▶ %s\033[0m\n' "$*"; }
erreur() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || erreur "à lancer avec sudo"
# dpkg, pas uname : un système 32 bits peut tourner sur un noyau 64 bits (uname -m = aarch64, paquets armhf).
[[ "$(dpkg --print-architecture)" == "arm64" ]] \
    || erreur "système 64 bits attendu (dpkg --print-architecture = $(dpkg --print-architecture)) : Raspberry Pi OS 64 bits Lite"
[[ "$DONNEES" == /* ]] || erreur "DONNEES doit être un chemin absolu"

# Copie un modèle vers sa destination (@DONNEES@ remplacé) ; garde l'ancienne version si elle diffère.
poser() {
    local modele="$1" destination="$2" mode="${3:-0644}" temporaire
    temporaire="$(mktemp)"
    sed "s|@DONNEES@|$DONNEES|g" "$modele" > "$temporaire"
    if [[ -f "$destination" ]] && cmp -s "$temporaire" "$destination"; then
        rm -f "$temporaire"
        return
    fi
    [[ -f "$destination" ]] && cp -p "$destination" "$destination.avant-$HORODATAGE"
    install -D -m "$mode" "$temporaire" "$destination"
    rm -f "$temporaire"
    echo "  écrit : $destination"
}

etape "Dossier des données : $DONNEES"
mkdir -p "$DONNEES"
type_fs="$(findmnt -n -o FSTYPE --target "$DONNEES" || true)"
case "$type_fs" in
    vfat|exfat|ntfs|fuseblk) erreur "$DONNEES est sur $type_fs : formatez le support en ext4 (droits et liens nécessaires)" ;;
esac
echo "  système de fichiers : ${type_fs:-inconnu}"

etape "Paquets Debian (node exporter, outils)"
apt-get update -q
apt-get install -y -q curl gpg prometheus-node-exporter

etape "Dépôt APT de Grafana (Loki, Grafana)"
install -d -m 0755 /etc/apt/keyrings
if [[ ! -s /etc/apt/keyrings/grafana.gpg ]]; then
    curl -fsSL https://apt.grafana.com/gpg.key | gpg --dearmor -o /etc/apt/keyrings/grafana.gpg
fi
echo "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main" > /etc/apt/sources.list.d/grafana.list
apt-get update -q
apt-get install -y -q grafana loki

etape "Prometheus $PROMETHEUS_VERSION (archive officielle)"
if [[ "$(/usr/local/bin/prometheus --version 2>/dev/null | head -1)" != *"version $PROMETHEUS_VERSION "* ]]; then
    travail="$(mktemp -d)"
    archive="prometheus-$PROMETHEUS_VERSION.linux-arm64.tar.gz"
    curl -fsSL -o "$travail/$archive" \
        "https://github.com/prometheus/prometheus/releases/download/v$PROMETHEUS_VERSION/$archive"
    echo "$PROMETHEUS_SHA256  $travail/$archive" | sha256sum -c --quiet || erreur "somme SHA-256 de $archive incorrecte"
    tar xzf "$travail/$archive" -C "$travail"
    install -m 0755 "$travail/prometheus-$PROMETHEUS_VERSION.linux-arm64/prometheus" /usr/local/bin/prometheus
    install -m 0755 "$travail/prometheus-$PROMETHEUS_VERSION.linux-arm64/promtool" /usr/local/bin/promtool
    rm -rf "$travail"
fi
/usr/local/bin/prometheus --version | head -1
id prometheus >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin prometheus

etape "Dossiers et droits"
install -d -o prometheus -g prometheus -m 0750 "$DONNEES/prometheus"
install -d -o loki -g loki -m 0750 "$DONNEES/loki"
install -d -o grafana -g grafana -m 0750 "$DONNEES/grafana"
install -d -m 0755 /etc/prometheus/rules

etape "Configuration"
poser "$ICI/prometheus.yml" /etc/prometheus/prometheus.yml
poser "$ICI/prometheus.service" /etc/systemd/system/prometheus.service
poser "$ICI/loki.yaml" /etc/loki/config.yml
poser "$ICI/grafana-datasources.yaml" /etc/grafana/provisioning/datasources/todo.yaml 0640
chgrp grafana /etc/grafana/provisioning/datasources/todo.yaml
poser "$ICI/grafana-dashboards.yaml" /etc/grafana/provisioning/dashboards/todo.yaml 0640
chgrp grafana /etc/grafana/provisioning/dashboards/todo.yaml
install -d -m 0755 /etc/grafana/dashboards/todo
for tableau in "$ICI"/../dashboards/*.json; do
    poser "$tableau" "/etc/grafana/dashboards/todo/$(basename "$tableau")"
done
# Règles d'alerte (dossier todo) ; le courriel est réglé à part par configurer-courriel.sh.
poser "$ICI/../alertes/todo-regles.json" /etc/grafana/provisioning/alerting/todo-regles.json 0640
chgrp grafana /etc/grafana/provisioning/alerting/todo-regles.json
if ! grep -q "^# todo-cli : début" /etc/default/grafana-server 2>/dev/null; then
    { echo "# todo-cli : début"; sed "s|@DONNEES@|$DONNEES|g" "$ICI/grafana-server.env" | grep -v '^#'; echo "# todo-cli : fin"; } \
        >> /etc/default/grafana-server
    echo "  complété : /etc/default/grafana-server"
fi
/usr/local/bin/promtool check config /etc/prometheus/prometheus.yml >/dev/null
loki -config.file=/etc/loki/config.yml -verify-config >/dev/null 2>&1 || erreur "configuration de Loki refusée (loki -verify-config)"

etape "Services"
systemctl daemon-reload
systemctl enable --now prometheus-node-exporter prometheus loki grafana-server
systemctl restart prometheus loki grafana-server

etape "Vérification (jusqu'à 2 minutes : le Pi 3 démarre lentement)"
for essai in $(seq 1 24); do
    if curl -fsS -o /dev/null http://127.0.0.1:9090/-/ready && curl -fsS -o /dev/null http://127.0.0.1:3100/ready \
        && curl -fsS -o /dev/null http://127.0.0.1:3000/api/health; then
        echo "  Prometheus, Loki et Grafana répondent."
        echo
        echo "Grafana : http://$(hostname -I | awk '{print $1}'):3000 (admin / admin, mot de passe à changer à la première connexion)."
        echo "Tableaux de bord : menu Dashboards → dossier « todo » ; alertes : menu Alerting."
        [[ -f /etc/grafana/provisioning/alerting/todo-courriel.yaml ]] \
            || echo "Courriel des alertes pas encore réglé : sudo ./configurer-courriel.sh (docs/grafana.md, section 3)."
        echo "Ensuite, sur le Pi 4 de todo serve : examples/grafana/pi-todo/installer-alloy.sh (docs/grafana.md, section 5)."
        exit 0
    fi
    sleep 5
done
erreur "un service ne répond pas : journalctl -u prometheus -u loki -u grafana-server -n 50"
