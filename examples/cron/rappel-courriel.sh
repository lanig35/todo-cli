#!/bin/sh
# Envoie le rappel de todo-cli par courriel (retards, tâches du jour, échéances proches, boîte à trier, jour de la revue).
# Lecture seule : rien n'est modifié. N'envoie RIEN quand il n'y a rien à signaler.
#
# L'envoi passe par la commande `mail` (mailutils, bsd-mailx…), par exemple relayée par msmtp : voir le README,
# « Rappel par courriel ». Crontab, par exemple en semaine à 7 h 30 :
#   30 7 * * 1-5  /home/vous/bin/rappel-courriel.sh
#
# Variables (toutes facultatives) :
#   TODO_BIN        commande todo                       (défaut : todo)
#   RAPPEL_DEST     destinataire                        (défaut : l'utilisateur courant)
#   RAPPEL_SUJET    début de l'objet                    (défaut : « todo ») ; l'objet devient « todo : ⚠ 2 en retard · 1 aujourd'hui »
#   RAPPEL_SOON     échéances des N prochains jours     (défaut : [remind] soon)
#   RAPPEL_LIMIT    nombre de tâches listées au plus    (défaut : [remind] limit)
#   RAPPEL_PROJET   un seul projet                      (défaut : TOUS les projets, chaque tâche étiquetée [projet])
#
# Sans commande `mail`, le rappel est écrit sur la sortie standard : cron l'envoie alors lui-même à MAILTO.
# Les rappels coupés par `todo reminder disable` (ou [remind] enabled = false) rendent le script muet.
set -eu

TODO_BIN=${TODO_BIN:-todo}
DEST=${RAPPEL_DEST:-$(id -un)}
SUJET=${RAPPEL_SUJET:-todo}

OPTIONS=""
[ -n "${RAPPEL_SOON:-}" ] && OPTIONS="$OPTIONS --soon $RAPPEL_SOON"
[ -n "${RAPPEL_LIMIT:-}" ] && OPTIONS="$OPTIONS --limit $RAPPEL_LIMIT"
PROJET=""
[ -n "${RAPPEL_PROJET:-}" ] && PROJET="-p $RAPPEL_PROJET"

# shellcheck disable=SC2086  # les options sont volontairement découpées
RAPPEL=$("$TODO_BIN" --no-color $PROJET reminder check --format text $OPTIONS)
[ -n "$RAPPEL" ] || exit 0          # rien à signaler : pas de courriel

# shellcheck disable=SC2086
RESUME=$("$TODO_BIN" --no-color $PROJET reminder check --summary $OPTIONS)
OBJET="$SUJET : ${RESUME:-rappel}"  # résumé vide : seule une synchronisation ancienne est signalée

if command -v mail >/dev/null 2>&1; then
    printf '%s\n' "$RAPPEL" | mail -s "$OBJET" "$DEST"
else
    printf '%s\n\n%s\n' "$OBJET" "$RAPPEL"
fi
