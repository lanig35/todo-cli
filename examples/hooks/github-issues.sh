#!/bin/sh
# Recopie les issues d'un dépôt GitHub dans un projet todo, par le webhook entrant (todo-cli ≥ 4.55.0).
#
# Le script interroge GitHub avec `gh` (déjà connecté : `gh auth status`), garde les issues modifiées depuis son dernier
# passage, et pousse l'état de chacune à `POST /api/v1/hooks/<source>` de `todo serve`, en local : la machine n'a pas besoin
# d'être joignable depuis Internet, et todo n'a besoin ni d'un jeton GitHub ni d'une commande propre à GitHub.
# todo crée la tâche, puis n'applique que les changements de l'issue (titre, labels, fermeture, réouverture) ; renvoyer le
# même état ne fait rien. Règles complètes : docs/hooks-entrants.md.
#
# À lancer à intervalle régulier : timer systemd (github-issues.service + github-issues.timer, à côté de ce fichier) ou cron.
#
# Réglages, par variables d'environnement (un fichier github-issues.env pour le service) :
#   GITHUB_REPO        dépôt, propriétaire/nom (obligatoire)                        ex. lanig35/todo-cli
#   GITHUB_QUERY       filtres de l'API GitHub, ajoutés tels quels (facultatif)      ex. assignee=lanig35&labels=bug
#   GITHUB_WITH_BODY   1 = envoyer le texte de l'issue (description de la tâche, à la création seulement)
#   TODO_URL           adresse de todo serve (défaut http://127.0.0.1:8765)
#   TODO_HOOK_SOURCE   nom de la source dans [inbound] sources (défaut github)
#   TODO_HOOK_SECRET   secret de la source ; à défaut TODO_INBOUND_SECRET_<SOURCE> (ex. TODO_INBOUND_SECRET_GITHUB),
#                      la même variable que celle de todo serve
#   GITHUB_STATE_FILE  date du dernier passage (défaut ~/.local/state/todo/github-<propriétaire>-<nom>.since)
#
# Options : --full (tout relire, sans tenir compte du dernier passage), --dry-run (afficher ce qui serait envoyé).
# Code de sortie : 0 si tout est passé (des issues refusées une à une par todo sont signalées sans bloquer), 1 si GitHub ou
# todo n'ont pas répondu ou ont refusé la source : la date de reprise n'avance pas, le passage suivant recommence.
#
# Dépendances : sh, gh (≥ 2.0, avec son jq intégré), curl, python3 (signature HMAC sans exposer le secret dans `ps`),
# date de GNU (Raspberry Pi OS, Debian…).
set -u

full=0; essai=0
for arg in "$@"; do
    case $arg in
        --full) full=1 ;;
        --dry-run) essai=1 ;;
        -h|--help) sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "github-issues : option inconnue : $arg" >&2; exit 2 ;;
    esac
done

log() { echo "github-issues : $*" >&2; }

repo=${GITHUB_REPO:-}
case $repo in
    */*) ;;
    *) log "GITHUB_REPO doit valoir propriétaire/nom (ex. lanig35/todo-cli)"; exit 2 ;;
esac
source=${TODO_HOOK_SOURCE:-github}
if ! printf %s "$source" | grep -Eq '^[a-z][a-z0-9_-]{0,19}$'; then
    log "TODO_HOOK_SOURCE invalide : $source"; exit 2
fi
url=${TODO_URL:-http://127.0.0.1:8765}
url=${url%/}/api/v1/hooks/$source
secret=${TODO_HOOK_SECRET:-}
if [ -z "$secret" ]; then
    variable=TODO_INBOUND_SECRET_$(printf %s "$source" | tr 'a-z-' 'A-Z_')
    eval "secret=\${$variable:-}"            # nom validé plus haut : lettres, chiffres, _
fi
if [ -z "$secret" ] && [ "$essai" = 0 ]; then
    log "aucun secret : TODO_HOOK_SECRET ou ${variable:-TODO_INBOUND_SECRET_…}"; exit 2
fi
for outil in gh curl python3; do
    command -v "$outil" >/dev/null 2>&1 || { log "$outil est introuvable"; exit 2; }
done

etat=${GITHUB_STATE_FILE:-${XDG_STATE_HOME:-$HOME/.local/state}/todo/github-$(printf %s "$repo" | tr '/' '-').since}
mkdir -p "$(dirname "$etat")" || exit 1

# Un seul passage à la fois (cron qui se chevauche, lancement à la main pendant le timer).
if command -v flock >/dev/null 2>&1 && [ -z "${GITHUB_ISSUES_VERROU:-}" ]; then
    GITHUB_ISSUES_VERROU=1 exec flock -n -E 0 "$etat.lock" sh "$0" "$@"     # déjà en cours : on laisse faire
fi

# Premier passage (ou --full) : pas de paramètre since du tout. GitHub ne renvoie RIEN pour since=1970-01-01T00:00:00Z
# (l'instant 0), constaté le 2026-12-16 : c'était la valeur par défaut de 4.56.0.
since=
if [ "$full" = 0 ] && [ -s "$etat" ]; then
    since=$(cat "$etat")
fi
# Prochaine reprise : le début de ce passage, moins 5 minutes (écart d'horloge avec GitHub). Relire quelques issues deux
# fois ne coûte rien : todo ignore un état qu'il a déjà.
debut=$(date -u -d "@$(( $(date -u +%s) - 300 ))" +%Y-%m-%dT%H:%M:%SZ)

tmp=$(mktemp -d) || exit 1
trap 'rm -rf "$tmp"' EXIT INT TERM

if [ "${GITHUB_WITH_BODY:-0}" = 1 ]; then
    corps_issue='description: ((.body // "") | .[0:4000]),'
else
    corps_issue=''
fi
# Une ligne JSON par issue, au format neutre du webhook. L'API « issues » renvoie aussi les pull requests : écartées.
# state=all pour voir les fermetures ; since = modifiées depuis le dernier passage.
filtre=".[] | select(.pull_request | not) | {
    id: \"github:$repo#\\(.number)\",
    title: \"#\\(.number) \\(.title)\",
    state: .state,
    url: .html_url,
    tags: ([.labels[].name] | .[0:20]),
    $corps_issue
    updated: .updated_at } | tojson"
chemin="repos/$repo/issues?state=all&per_page=100&sort=updated&direction=asc"
[ -n "$since" ] && chemin="$chemin&since=$since"
[ -n "${GITHUB_QUERY:-}" ] && chemin="$chemin&$GITHUB_QUERY"

if ! "${GH:-gh}" api --paginate "$chemin" --jq "$filtre" > "$tmp/issues" 2> "$tmp/erreur"; then
    log "GitHub n'a pas répondu : $(cat "$tmp/erreur")"; exit 1
fi

if [ "$essai" = 1 ]; then
    cat "$tmp/issues"
    log "$(wc -l < "$tmp/issues") issue(s) modifiée(s) depuis ${since:-le début} (essai : rien n'est envoyé)"
    exit 0
fi

signer() {     # HMAC-SHA256 de l'entrée standard ; le secret passe par l'environnement, pas par la ligne de commande
    SECRET=$secret python3 -c 'import hashlib, hmac, os, sys
print(hmac.new(os.environ["SECRET"].encode(), sys.stdin.buffer.read(), hashlib.sha256).hexdigest())'
}
action() {     # champ "action" (ou message d'erreur) de la réponse de todo
    python3 -c 'import json, sys
try:
    r = json.load(sys.stdin)
except ValueError:
    print("?"); sys.exit()
print(r.get("action") or (r.get("error") or {}).get("message") or "?")' < "$tmp/reponse"
}

crees=0; maj=0; inchangees=0; ignorees=0; refusees=0
while IFS= read -r ligne; do
    printf %s "$ligne" > "$tmp/corps"
    signature=$(signer < "$tmp/corps") || exit 1
    code=$(curl -sS -o "$tmp/reponse" -w '%{http_code}' -X POST "$url" \
                -H 'Content-Type: application/json' -H "X-Todo-Signature: sha256=$signature" \
                --data-binary "@$tmp/corps") || { log "todo serve injoignable ($url)"; exit 1; }
    case $code in
        200|201)
            case $(action) in
                created) crees=$((crees + 1)) ;;
                updated) maj=$((maj + 1)) ;;
                ignored) ignorees=$((ignorees + 1)) ;;
                *) inchangees=$((inchangees + 1)) ;;
            esac ;;
        400|422)       # cette issue seulement (titre trop long…) : signalée, les autres passent
            refusees=$((refusees + 1))
            log "issue refusée par todo (HTTP $code) : $(action) — $(printf %s "$ligne" | cut -c1-120)" ;;
        *)             # 401 secret, 404 source ou projet, 503 sans secret, 5xx : rien ne passera, on s'arrête
            log "todo a refusé l'envoi (HTTP $code) : $(action)"; exit 1 ;;
    esac
done < "$tmp/issues"

printf '%s\n' "$debut" > "$etat.tmp" && mv "$etat.tmp" "$etat"
total=$((crees + maj + inchangees + ignorees + refusees))
echo "github-issues : $repo depuis ${since:-le début} — $total issue(s) : $crees créée(s), $maj mise(s) à jour, $inchangees inchangée(s), $ignorees ignorée(s), $refusees refusée(s)"
