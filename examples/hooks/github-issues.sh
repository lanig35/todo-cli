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
#   GITHUB_CANCELLED_REASONS  raisons de fermeture qui **annulent** la tâche au lieu de la terminer (4.66.0), séparées par
#                      des virgules (défaut not_planned,duplicate ; vide = toujours terminer, comme avant 4.66.0)
#
# Tableau GitHub Projects (facultatif, depuis 4.58.0) : la colonne d'une issue démarre ou arrête la tâche.
#   GITHUB_PROJECT          numéro du tableau (dans son adresse : github.com/users/<propriétaire>/projects/<numéro>) ;
#                           avec ce réglage, le script lit les issues **du tableau** (toutes à chaque passage) au lieu de
#                           celles du dépôt : activer l'ajout automatique des issues au tableau (workflow « Auto-add »)
#   GITHUB_PROJECT_OWNER    propriétaire du tableau (défaut : celui du dépôt)
#   GITHUB_PROJECT_KIND     users (défaut) ou orgs, selon que le tableau appartient à un compte ou à une organisation
#   GITHUB_STATUS_FIELD     champ des colonnes (défaut Status)
#   GITHUB_STARTED_STATUSES colonnes « en cours », séparées par des virgules (défaut In progress) : started=true ;
#                           toute autre colonne (Backlog, Done…) : started=false ; sans colonne : pas d'avis
#   Le jeton de gh doit avoir la portée read:project (gh auth refresh -s read:project).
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
        -h|--help) sed -n '2,41p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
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
# Fermée « not planned » ou en doublon : state = cancelled (tâche annulée, pas terminée ; serveur todo ≥ 4.66.0).
raisons=$(printf %s "${GITHUB_CANCELLED_REASONS-not_planned,duplicate}" | sed -e 's/,,*/,/g' -e 's/^,//' -e 's/,$//')
case "$raisons" in
    *[!a-z_,]*) log "GITHUB_CANCELLED_REASONS : des noms de raison GitHub (not_planned, duplicate…) séparés par des virgules"; exit 2 ;;
esac
annulees="[$(printf %s "$raisons" | sed 's/[^,][^,]*/"&"/g')]"
# shellcheck disable=SC2016   # $r est une variable jq, pas du shell
etat_jq='(if .state == "closed" and ((.state_reason // "") as $r | any('"$annulees"'[]; . == $r)) then "cancelled" else .state end)'

projet=${GITHUB_PROJECT:-}
if [ -n "$projet" ]; then
    # ---- Mode tableau : les éléments du tableau (API REST des projets), avec la valeur de la colonne.
    case $projet in ''|*[!0-9]*) log "GITHUB_PROJECT doit être un numéro de tableau : $projet"; exit 2 ;; esac
    genre=${GITHUB_PROJECT_KIND:-users}
    case $genre in users|orgs) ;; *) log "GITHUB_PROJECT_KIND vaut users ou orgs : $genre"; exit 2 ;; esac
    base="$genre/${GITHUB_PROJECT_OWNER:-${repo%%/*}}/projectsV2/$projet"
    # Noms en JSON (guillemets, accents) pour les mettre tels quels dans les filtres jq.
    nom_champ=$(python3 -c 'import json, sys; print(json.dumps(sys.argv[1]))' "${GITHUB_STATUS_FIELD:-Status}")
    en_cours=$(python3 -c 'import json, sys
print(json.dumps([c.strip().lower() for c in sys.argv[1].split(",") if c.strip()]))' "${GITHUB_STARTED_STATUSES:-In progress}")
    # 1. Identifiant du champ des colonnes : l'API ne rend que les champs demandés par leur identifiant.
    if ! "${GH:-gh}" api --paginate "$base/fields?per_page=100" --jq '.[] | [.id, .name] | @tsv' > "$tmp/champs" 2> "$tmp/erreur"; then
        log "GitHub n'a pas répondu pour le tableau $base : $(cat "$tmp/erreur")"
        log "(portée read:project ? gh auth refresh -s read:project ; tableau d'organisation ? GITHUB_PROJECT_KIND=orgs)"
        exit 1
    fi
    champ=$(python3 -c 'import json, sys
nom = json.loads(sys.argv[1])
for ligne in open(sys.argv[2], encoding="utf-8"):
    ident, _, libelle = ligne.rstrip("\n").partition("\t")
    if libelle == nom:
        print(ident); break' "$nom_champ" "$tmp/champs")
    if [ -z "$champ" ]; then
        log "pas de champ $nom_champ dans le tableau ; champs : $(cut -f2 "$tmp/champs" | paste -sd, -)"; exit 2
    fi
    # 2. Les éléments : issues de ce dépôt seulement (pas les brouillons, les PR, ni les éléments archivés du tableau).
    #    La colonne d'une issue peut changer sans que l'issue change : updated = la plus récente des deux dates.
    # shellcheck disable=SC2016   # les $colonne… sont des variables jq, pas du shell
    filtre='.[] | select(.content_type == "Issue" and .archived_at == null)
        | select((.content.repository_url // "") | endswith("/repos/'"$repo"'"))
        | ([.fields[]? | select(.name == '"$nom_champ"') | .value | select(. != null)
            | (if type == "object" then (.name // .raw // null) else . end)
            | (if type == "object" then .raw else . end)] | first) as $colonne
        | .updated_at as $maj_element | .content
        | {id: "github:'"$repo"'#\(.number)", title: "#\(.number) \(.title)", state: '"$etat_jq"', url: .html_url,
           tags: ([.labels[]?.name] | .[0:20]), '"$corps_issue"'
           updated: ([.updated_at, $maj_element] | max)}
        + (if $colonne == null then {} else
             {started: ('"$en_cours"' | any(.[]; . == ($colonne | tostring | ascii_downcase)))} end)
        | tojson'
    chemin="$base/items?per_page=100&fields=$champ"
    since=
    origine="le tableau n°$projet"
else
# Une ligne JSON par issue, au format neutre du webhook. L'API « issues » renvoie aussi les pull requests : écartées.
# state=all pour voir les fermetures ; since = modifiées depuis le dernier passage.
filtre=".[] | select(.pull_request | not) | {
    id: \"github:$repo#\\(.number)\",
    title: \"#\\(.number) \\(.title)\",
    state: $etat_jq,
    url: .html_url,
    tags: ([.labels[].name] | .[0:20]),
    $corps_issue
    updated: .updated_at } | tojson"
chemin="repos/$repo/issues?state=all&per_page=100&sort=updated&direction=asc"
[ -n "$since" ] && chemin="$chemin&since=$since"
[ -n "${GITHUB_QUERY:-}" ] && chemin="$chemin&$GITHUB_QUERY"
origine="${since:-le début}"
fi

if ! "${GH:-gh}" api --paginate "$chemin" --jq "$filtre" > "$tmp/issues" 2> "$tmp/erreur"; then
    log "GitHub n'a pas répondu : $(cat "$tmp/erreur")"; exit 1
fi

if [ "$essai" = 1 ]; then
    cat "$tmp/issues"
    log "$(wc -l < "$tmp/issues") issue(s) lue(s) depuis $origine (essai : rien n'est envoyé)"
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
echo "github-issues : $repo depuis $origine — $total issue(s) : $crees créée(s), $maj mise(s) à jour, $inchangees inchangée(s), $ignorees ignorée(s), $refusees refusée(s)"
