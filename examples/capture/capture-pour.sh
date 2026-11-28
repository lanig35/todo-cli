#!/bin/sh
# Capture dans la boîte `todo` d'un autre utilisateur de la machine : « Alain envoie une idée à Pierre ».
#
# Ce script s'installe en ROOT (propriétaire root, jamais modifiable par les autres : sinon Alain pourrait le réécrire et
# l'exécuter avec les droits de Pierre) et se lance AVEC LES DROITS DU DESTINATAIRE grâce à sudo (voir sudoers-capture) :
#
#   sudo install -m 755 -o root -g root capture-pour.sh /usr/local/bin/capture-pierre
#   alias pour-pierre='sudo -u pierre /usr/local/bin/capture-pierre'        # dans le ~/.bashrc d'Alain
#
#   pour-pierre "Appeler le plombier demain"
#   echo "Arroser les plantes" | pour-pierre
#
# La capture arrive dans la boîte de Pierre (`todo inbox list`) avec la mention « (de alain) », écrite à partir du nom que
# donne sudo, pas à partir de ce que tape Alain. Alain ne peut qu'ajouter : ni lire, ni modifier, ni supprimer. Le texte est pris
# tel quel (`--literal` : ni date, ni priorité, ni tag interprétés), sur sa première ligne, 300 caractères au plus. Les hooks de
# Pierre (on_add, webhook) se déclenchent comme pour n'importe quel ajout.
#
# Variable : TODO_BIN (défaut : ~/.local/bin/todo du destinataire, sinon `todo` du PATH). sudo vide l'environnement : la
# variable n'a d'effet que si elle est posée dans le script lui-même.
set -eu

auteur=${SUDO_USER:-$(id -un)}
if [ "$#" -gt 0 ]; then texte=$*; else texte=$(cat); fi
texte=$(printf '%s\n' "$texte" | sed -n '1p' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' | cut -c1-300)
if [ -z "$texte" ]; then
    echo "usage : pour-<destinataire> \"texte de la capture\"   (ou le texte sur l'entrée standard)" >&2
    exit 2
fi

# sudo peut laisser le HOME de l'appelant : on prend celui du destinataire (l'utilisateur qui exécute ce script)
maison=$(getent passwd "$(id -un)" | cut -d: -f6)
[ -n "$maison" ] && HOME=$maison && export HOME

if [ -z "${TODO_BIN:-}" ]; then
    if [ -x "$HOME/.local/bin/todo" ]; then TODO_BIN=$HOME/.local/bin/todo; else TODO_BIN=$(command -v todo || true); fi
fi
if [ -z "$TODO_BIN" ] || [ ! -x "$TODO_BIN" ]; then
    echo "todo introuvable : réglez TODO_BIN dans ce script." >&2
    exit 1
fi

exec "$TODO_BIN" inbox add --literal -- "$texte (de $auteur)"
