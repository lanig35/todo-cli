#!/usr/bin/env bash
# Règle l'envoi des alertes de Grafana par courriel, avec le même serveur SMTP que examples/cron/rappel-courriel.sh
# (msmtp) — todo-cli 4.81.0. Voir docs/grafana.md, section 3.
#
#   sudo ./configurer-courriel.sh                        # questions, valeurs proposées lues dans ~/.msmtprc
#   sudo MSMTPRC=/home/pi/.msmtprc ./configurer-courriel.sh
#
# Écrit un bloc « todo-cli : courriel » dans /etc/default/grafana-server (serveur, compte, expéditeur, destinataire) et
# le mot de passe SMTP dans /etc/grafana/smtp-password (640, root:grafana), lu par Grafana avec $__file{…} : il n'est
# jamais sur une ligne de commande ni dans un fichier lisible par tous. Peut être relancé pour changer une valeur.
set -euo pipefail

erreur() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || erreur "à lancer avec sudo"
[[ -f /etc/default/grafana-server ]] || erreur "Grafana n'est pas installé : lancer d'abord installer.sh"

# Valeurs proposées : celles du compte par défaut de ~/.msmtprc de l'utilisateur qui a lancé sudo.
MSMTPRC="${MSMTPRC:-$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)/.msmtprc}"
lire_msmtp() { [[ -r "$MSMTPRC" ]] && awk -v cle="$1" '$1 == cle { print $2; exit }' "$MSMTPRC" || true; }
hote="$(lire_msmtp host)"; port="$(lire_msmtp port)"; compte="$(lire_msmtp user)"; expediteur="$(lire_msmtp from)"
[[ -n "$hote" ]] && echo "Valeurs proposées lues dans $MSMTPRC."

demander() {   # demander VARIABLE "question" "défaut"
    local reponse
    read -r -p "$2${3:+ [$3]} : " reponse
    printf -v "$1" '%s' "${reponse:-$3}"
    [[ -n "${!1}" ]] || erreur "valeur obligatoire"
}
demander hote "Serveur SMTP" "$hote"
demander port "Port (587 : STARTTLS ; 465 : TLS direct)" "${port:-587}"
demander compte "Compte SMTP" "$compte"
demander expediteur "Adresse d'expédition" "${expediteur:-$compte}"
demander destinataire "Destinataire des alertes (plusieurs : séparés par ;)" "$expediteur"
read -r -s -p "Mot de passe SMTP (laisser vide pour garder l'actuel) : " mot_de_passe
echo

if [[ -n "$mot_de_passe" ]]; then
    ( umask 027; printf '%s' "$mot_de_passe" > /etc/grafana/smtp-password )
    chown root:grafana /etc/grafana/smtp-password
    chmod 640 /etc/grafana/smtp-password
fi
unset mot_de_passe
[[ -s /etc/grafana/smtp-password ]] || erreur "aucun mot de passe SMTP enregistré"

[[ "$port" == "465" ]] && politique="NoStartTLS" || politique="MandatoryStartTLS"
sed -i '/^# todo-cli : courriel, début/,/^# todo-cli : courriel, fin/d' /etc/default/grafana-server
cat >> /etc/default/grafana-server <<EOF
# todo-cli : courriel, début (configurer-courriel.sh)
GF_SMTP_ENABLED=true
GF_SMTP_HOST=$hote:$port
GF_SMTP_USER=$compte
GF_SMTP_PASSWORD=\$__file{/etc/grafana/smtp-password}
GF_SMTP_FROM_ADDRESS=$expediteur
GF_SMTP_FROM_NAME=Supervision todo
GF_SMTP_STARTTLS_POLICY=$politique
TODO_ALERTES_DEST=$destinataire
# todo-cli : courriel, fin
EOF
# Point de contact et politique d'envoi : seulement maintenant, car un point de contact sans adresse empêcherait Grafana
# de démarrer.
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
install -D -m 0640 -g grafana "$ICI/../alertes/todo-courriel.yaml" /etc/grafana/provisioning/alerting/todo-courriel.yaml
systemctl restart grafana-server
echo "Courriel réglé. Essai : Grafana → Alerting → Contact points → todo-courriel → Test."
