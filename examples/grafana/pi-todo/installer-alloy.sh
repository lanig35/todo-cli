#!/usr/bin/env bash
# Installe Grafana Alloy sur la machine de `todo serve` (Raspberry Pi 4) : collecte locale des métriques de todo et de la
# machine, journal vers Loki, le tout poussé au Pi de supervision. Voir docs/grafana.md, section 5.
#
#   sudo SUPERVISION=192.168.1.27 TODO_JETON=/chemin/du/fichier ./installer-alloy.sh
#
# SUPERVISION : adresse du Pi de supervision (192.168.1.27 par défaut).
# TODO_JETON  : fichier qui contient le jeton de lecture de todo ([server] read_token) ; sans lui, le script demande
#               le jeton (saisie masquée). Le jeton n'apparaît jamais sur la ligne de commande.
set -euo pipefail

SUPERVISION="${SUPERVISION:-192.168.1.27}"
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HORODATAGE="$(date +%Y%m%d%H%M%S)"

etape() { printf '\n\033[1m▶ %s\033[0m\n' "$*"; }
erreur() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || erreur "à lancer avec sudo"

etape "Dépôt APT de Grafana et paquet alloy"
apt-get update -q
apt-get install -y -q curl gpg
install -d -m 0755 /etc/apt/keyrings
if [[ ! -s /etc/apt/keyrings/grafana.gpg ]]; then
    curl -fsSL https://apt.grafana.com/gpg.key | gpg --dearmor -o /etc/apt/keyrings/grafana.gpg
fi
echo "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main" > /etc/apt/sources.list.d/grafana.list
apt-get update -q
apt-get install -y -q alloy

etape "Jeton de lecture de todo"
if [[ -n "${TODO_JETON:-}" ]]; then
    [[ -s "$TODO_JETON" ]] || erreur "fichier $TODO_JETON vide ou absent"
    install -m 0600 -o alloy -g alloy "$TODO_JETON" /etc/alloy/todo-read-token
elif [[ ! -s /etc/alloy/todo-read-token ]]; then
    read -r -s -p "Jeton de lecture de todo ([server] read_token) : " jeton
    echo
    [[ -n "$jeton" ]] || erreur "jeton vide"
    ( umask 077; printf '%s' "$jeton" > /etc/alloy/todo-read-token )
    chown alloy:alloy /etc/alloy/todo-read-token
    unset jeton
fi
echo "  /etc/alloy/todo-read-token (600, alloy)"

etape "Configuration"
if [[ -f /etc/alloy/config.alloy ]] && ! cmp -s "$ICI/config.alloy" /etc/alloy/config.alloy; then
    cp -p /etc/alloy/config.alloy "/etc/alloy/config.alloy.avant-$HORODATAGE"
fi
install -m 0644 "$ICI/config.alloy" /etc/alloy/config.alloy
# /etc/default/alloy (fourni par le paquet) : adresse du Pi de supervision, et interface limitée à la machine.
sed -i '/^SUPERVISION=/d' /etc/default/alloy
echo "SUPERVISION=$SUPERVISION" >> /etc/default/alloy
if grep -q '^CUSTOM_ARGS=' /etc/default/alloy; then
    sed -i 's|^CUSTOM_ARGS=.*|CUSTOM_ARGS="--server.http.listen-addr=127.0.0.1:12345"|' /etc/default/alloy
else
    echo 'CUSTOM_ARGS="--server.http.listen-addr=127.0.0.1:12345"' >> /etc/default/alloy
fi
# Lire le journal système : groupe systemd-journal (ou adm sur les anciennes versions).
usermod -a -G systemd-journal alloy 2>/dev/null || usermod -a -G adm alloy
alloy fmt /etc/alloy/config.alloy >/dev/null || erreur "configuration d'Alloy refusée (alloy fmt)"

etape "Service"
systemctl enable alloy
systemctl restart alloy

etape "Vérification"
sleep 5
curl -fsS -o /dev/null "http://$SUPERVISION:9090/-/ready" || erreur "Prometheus de $SUPERVISION injoignable (installer.sh lancé sur le Pi 3 ?)"
curl -fsS -o /dev/null "http://$SUPERVISION:3100/ready" || erreur "Loki de $SUPERVISION injoignable"
systemctl is-active --quiet alloy || erreur "Alloy ne démarre pas : journalctl -u alloy -n 50"
echo "  Alloy tourne. Interface locale : ssh -L 12345:127.0.0.1:12345 pi4, puis http://127.0.0.1:12345"
echo "  Dans une minute, sur Grafana (http://$SUPERVISION:3000), Explore → Prometheus : up{job=\"todo\"}"
