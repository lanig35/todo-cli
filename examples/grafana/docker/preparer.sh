#!/usr/bin/env bash
# Prépare les fichiers de configuration de l'essai Docker à partir de ceux du Pi (examples/grafana/pi-supervision/) :
# même configuration, données dans les volumes Docker. Ensuite : docker compose up -d. Voir docs/grafana.md, section 7.
set -euo pipefail
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$ICI/genere"
sed "s|@DONNEES@|/donnees|g" "$ICI/../pi-supervision/loki.yaml" > "$ICI/genere/loki.yaml"
cp "$ICI/../pi-supervision/prometheus.yml" "$ICI/genere/prometheus.yml"
cp "$ICI/../pi-supervision/grafana-datasources.yaml" "$ICI/genere/grafana-datasources.yaml"
if [[ ! -s "$ICI/genere/todo-read-token" ]]; then
    read -r -s -p "Jeton de lecture de todo ([server] read_token) : " jeton
    echo
    ( umask 077; printf '%s' "$jeton" > "$ICI/genere/todo-read-token" )
fi
# Le conteneur Alloy ne tourne pas sous votre utilisateur : il doit pouvoir lire le jeton (fichier local à ce PC d'essai).
chmod 644 "$ICI/genere/todo-read-token"
echo "Prêt : docker compose up -d, puis http://127.0.0.1:3000 (admin / admin)."
