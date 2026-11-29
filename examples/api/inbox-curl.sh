#!/bin/sh
# Boîte de capture par l'API REST, avec curl : une visite guidée de POST /inbox, GET /inbox et POST /inbox/{id}/clear.
#
#   export TODO_SERVER_TOKEN=…            # le jeton du serveur (`todo serve` doit tourner)
#   sh examples/api/inbox-curl.sh         # ATTENTION : crée de vraies captures, puis les marque triées
#
# Variables : API (défaut http://127.0.0.1:8765/api/v1), PROJET (défaut : le projet courant du serveur).
set -eu
: "${TODO_SERVER_TOKEN:?définissez TODO_SERVER_TOKEN (le jeton du serveur)}"
API=${API:-http://127.0.0.1:8765/api/v1}
Q=${PROJET:+?project=$PROJET}                      # ?project=perso pour viser un autre projet
H="Authorization: Bearer $TODO_SERVER_TOKEN"
J="Content-Type: application/json"
joli() { python3 -m json.tool; }
titres() { python3 -c "import sys, json
for t in json.load(sys.stdin)['tasks']: print(f\"  {t['age_jours']} j  {t['titre']}  ({t['id'][:8]})\")"; }

echo "1. Une capture, saisie rapide active (demain, !priorité, #tag sont compris)"
curl -sS -H "$H" -H "$J" -d '{"texte": "Appeler le plombier demain !high #maison"}' "$API/inbox$Q" | joli

echo "2. Plusieurs captures d'un coup : une ligne = une tâche, une ligne indentée = la description de la précédente"
curl -sS -H "$H" -H "$J" -d '{"texte": "Acheter du pain\nIdée : article sur DBM\n  à voir ce week-end\nRelancer le devis +3d"}' "$API/inbox$Q" >/dev/null
echo "   (une seule sauvegarde : « todo undo » annule tout le lot)"

echo "3. Texte pris tel quel, sans saisie rapide"
curl -sS -H "$H" -H "$J" -d '{"texte": "Réunion #3 !urgent demain", "saisie_rapide": false}' "$API/inbox$Q" >/dev/null

echo "4. Une ligne déjà dans la boîte est ignorée (200, count 0) ; \"doublons\": true la crée quand même"
curl -sS -o /dev/null -w "   sans doublons : HTTP %{http_code}\n" -H "$H" -H "$J" -d '{"texte": "Acheter du pain"}' "$API/inbox$Q"
curl -sS -o /dev/null -w "   avec doublons : HTTP %{http_code}\n" -H "$H" -H "$J" -d '{"texte": "Acheter du pain", "doublons": true}' "$API/inbox$Q"

echo "5. Lire la boîte (la plus ancienne d'abord, avec l'âge en jours)"
curl -sS -H "$H" "$API/inbox$Q" | titres

echo "6. Marquer une tâche comme triée (retire seulement le tag de la boîte)"
ID=$(curl -sS -H "$H" "$API/inbox$Q" | python3 -c 'import sys, json; print(json.load(sys.stdin)["tasks"][0]["id"])')
curl -sS -D - -o /dev/null -H "$H" -X POST "$API/inbox/$ID/clear$Q" | grep -i '^\(HTTP\|etag\)'
echo "   Avec un ETag lu auparavant, -H 'If-Match: \"…\"' refuse (412) si la tâche a changé entre-temps."

echo "7. La boîte après le tri"
curl -sS -H "$H" "$API/inbox$Q" | titres
