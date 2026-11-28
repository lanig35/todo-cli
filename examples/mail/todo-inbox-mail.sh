#!/bin/sh
# Enveloppe pour Sieve pipe / maildrop : lance `todo inbox mail` pour le bon utilisateur et ignore les refus
# (un message refusé ne doit pas faire rebondir le courriel). Le motif du refus reste dans le journal (`journalctl -t todo`).
#
# Variables : TODO_BIN (défaut : todo). Les réglages [inbox] se posent dans le fichier de configuration ou TODO_INBOX_*.
TODO_BIN=${TODO_BIN:-todo}
"$TODO_BIN" inbox mail || true
exit 0
