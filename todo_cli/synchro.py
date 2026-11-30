"""Synchronisation avec une machine de référence : `todo sync --pull URL` (étape 3 du plan : lecture seule, sans conflit possible).

La machine de référence exécute `todo serve`. Le pull lit ce qui a changé chez elle (journal des changements, depuis le
point de reprise gardé dans `sync_<empreinte>.json`, ou tout si on n'en a pas) et ses tombes (`/tombstones`), puis, pour
chaque tâche, **la version la plus récente gagne** (`revision.cle_ordre`) :

- tâche distante plus récente que la locale (ou absente ici) : elle est copiée telle quelle, révision comprise ;
- tâche locale plus récente (modification pas encore envoyée) : elle est gardée et comptée ;
- tombe plus récente que la tâche locale : la tâche est supprimée et la tombe adoptée ; tombe plus ancienne : sans effet ;
- une version locale **écrasée** (écrite sur cette machine, contenu différent) est listée dans le rapport, jamais en silence.

Rien n'est envoyé à la référence. Les tâches archivées ici ne sont pas touchées par une version distante (l'archive relève de
l'étape 5) ; les pièces jointes ne voyagent pas, seules leurs métadonnées (le lien vers un fichier local est retiré).
La lecture du réseau se fait avant de prendre le verrou local, qui n'est tenu que le temps d'appliquer.
"""
import dbm
import hashlib
import json
import os
import sys
import time

from . import changements, client, config, couleurs, echange, journal, pieces_jointes, reglages, revision, tombes, verrou
from .sauvegardes import sauvegarder_base
from .stockage import _lire_archive, _lire_taches, _normaliser_pieces, _normaliser_tache

TRANCHE = 500          # tâches lues par requête lors d'une lecture complète
LIMITE_JOURNAL = 1000  # entrées du journal lues par requête


def fichier_etat(url, projet_distant):
    """Point de reprise du couple (serveur, projet distant) pour le projet local courant."""
    empreinte = hashlib.sha1(f"{url.rstrip('/')}\n{projet_distant}".encode("utf-8")).hexdigest()[:10]
    return os.path.join(config.DB_DIR, f"sync_{empreinte}.json")


def lire_etat(fichier):
    """Point de reprise (`last_seq`), ou None s'il manque ou est abîmé : on relit alors tout."""
    try:
        with open(fichier, encoding="utf-8") as f:
            etat = json.load(f)
        if isinstance(etat, dict) and isinstance(etat.get("last_seq"), int) and etat["last_seq"] >= 0:
            return etat
    except (OSError, ValueError):
        pass
    return None


def _ecrire_etat(fichier, etat):
    temporaire = f"{fichier}.tmp"
    with open(temporaire, "w", encoding="utf-8") as f:
        json.dump(etat, f, ensure_ascii=False, indent=1)
    os.replace(temporaire, fichier)


# ------------------------------------------------------------------------------------------------ lecture distante
def _lire_journal(c, projet, depuis):
    """Tâches changées depuis `depuis` d'après le journal : `(taches, dernière séquence, tout_relire)`."""
    taches, relire, courant = {}, False, depuis
    while True:
        r = c.changements(courant, projet, limit=LIMITE_JOURNAL, include_docs="true")
        for e in r["results"]:
            if e.get("type") == "resync":
                relire = True
            if "task" in e and e.get("id"):
                taches[e["id"]] = e["task"]
        courant = r["last_seq"]
        if len(r["results"]) < LIMITE_JOURNAL:
            return taches, courant, relire


def _lire_toutes(c, projet):
    taches, debut = {}, 1
    while True:
        page, total = c.taches_page(projet, limit=TRANCHE, start=debut)
        for t in page:
            taches[t["id"]] = t
        debut += len(page)
        if not page or debut > total:
            return taches


def lire_distant(c, projet, depuis, complet=False):
    """`(tâches, tombes, last_seq, lecture_complete)` de la référence.

    Les tombes sont toujours lues en entier (peu nombreuses) : une suppression n'est donc jamais manquée, même si le
    journal ne la détaille pas. La séquence de reprise est prise AVANT une lecture complète : ce qui change pendant la lecture
    sera relu au passage suivant (la comparaison des versions rend cela sans danger).
    """
    distantes_tombes = c.tombes(projet)
    if depuis is not None and not complet:
        try:
            taches, dernier, relire = _lire_journal(c, projet, depuis)
            if not relire:
                return taches, distantes_tombes, dernier, False
        except client.ErreurClient as e:
            if e.statut != 410:        # 410 : le journal ne couvre plus ce point de reprise
                raise
    dernier = c.changements("now", projet)["last_seq"]
    return _lire_toutes(c, projet), distantes_tombes, dernier, True


# ------------------------------------------------------------------------------------------------ application
def _enregistrement(r):
    """Tâche distante -> enregistrement prêt pour la base (révision conservée), ou (None, raison)."""
    identifiant, rec = echange._valider({**r, "id": r.get("id")}, False)
    if identifiant is None:
        return None, rec
    rec["pieces_jointes"] = [{k: v for k, v in p.items() if k != "lien"} for p in _normaliser_pieces(r.get("pieces_jointes"))]
    rev, origine, maj = revision.lire(r)
    if rev and origine and maj:
        rec.update(rev=rev, origine=origine, maj=maj)
    return identifiant, rec


def _ordre(x):
    return revision.cle_ordre(x)


def planifier(distantes, tombes_distantes):
    """Ce qu'il faut faire ici, d'après les versions locales et distantes : fonction pure, sans écriture.

    Retourne `(actions, bilan, tombes_a_adopter, tombes_a_oublier)`. `actions` : ("ecrire", id, enregistrement) ou
    ("supprimer", id, "taches"|"archive"). Pour chaque identifiant, la version la plus récente parmi la locale (ou
    l'archivée), la distante et la tombe l'emporte ; à égalité, la locale puis la tombe passent avant la distante.
    """
    locales = {t["id"]: t for t in _lire_taches()}
    archivees = {t["id"]: t for t in _lire_archive()}
    tombes_locales = tombes.lire()
    machine = revision.machine()
    bilan = {"ajoutees": 0, "mises_a_jour": 0, "supprimees": 0, "identiques": 0, "conservees": 0, "ignorees": 0,
             "ecrasees": [], "invalides": []}
    actions, a_adopter, a_oublier = [], {}, []
    for identifiant in sorted(set(distantes) | set(tombes_distantes)):
        brute = distantes.get(identifiant)
        r = None
        if brute is not None:
            cle, rec = _enregistrement(brute)
            if cle is None:
                bilan["invalides"].append({"id": identifiant, "raison": rec})
            else:
                r = rec
        tombe_d, tombe_l = tombes_distantes.get(identifiant), tombes_locales.get(identifiant)
        tombe = max((x for x in (tombe_d, tombe_l) if x), key=_ordre, default=None)
        locale, archivee = locales.get(identifiant), archivees.get(identifiant)
        vivante = locale or archivee
        candidats = [(_ordre(x), rang, nom) for nom, rang, x in (("locale", 2, vivante), ("tombe", 1, tombe), ("distante", 0, r)) if x]
        if not candidats:
            continue
        gagnant = max(candidats)[2]
        if gagnant == "locale":
            if r is not None:
                if _ordre(r) < _ordre(vivante):
                    bilan["conservees"] += 1
                else:
                    bilan["identiques"] += 1
        elif gagnant == "tombe":
            if tombe_d is not None and (tombe_l is None or _ordre(tombe_d) > _ordre(tombe_l)):
                a_adopter[identifiant] = tombe_d
            if vivante is not None:
                actions.append(("supprimer", identifiant, "taches" if locale else "archive"))
                bilan["supprimees"] += 1
        else:  # la version distante l'emporte
            if tombe_l is not None:
                a_oublier.append(identifiant)
            if archivee is not None and locale is None:
                bilan["ignorees"] += 1       # tâche archivée ici : l'archive se synchronise à l'étape 5
                continue
            if locale is not None:
                if locale.get("origine") == machine and not _meme_contenu(locale, r):
                    bilan["ecrasees"].append({"id": identifiant, "titre": locale["titre"], "version_locale": locale.get("rev", 0),
                                              "version_distante": r.get("rev", 0)})
                bilan["mises_a_jour"] += 1
            else:
                bilan["ajoutees"] += 1
            actions.append(("ecrire", identifiant, r))
    return actions, bilan, a_adopter, a_oublier


def _meme_contenu(locale, distante):
    """Même contenu (hors révision), les deux étant ramenés à la forme normalisée de la base."""
    normalisee = _normaliser_tache(json.dumps(distante).encode("utf-8"))
    return revision.contenu_sans_revision(locale) == revision.contenu_sans_revision(normalisee)


def appliquer(actions, a_adopter, a_oublier):
    """Écrit le plan (verrou exclusif déjà pris). Les tâches supprimées vont à la corbeille des pièces jointes comme avec `remove`."""
    with dbm.open(config.DB_NAME, "c") as db, dbm.open(config.ARCHIVE_NAME, "c") as archive:
        for action, identifiant, objet in actions:
            cle = identifiant.encode("utf-8")
            if action == "ecrire":
                revision.recopier(db, cle, objet)
                journal.noter(ids=[cle], titres=[objet["titre"]], modifie=True)
            else:
                base = db if objet == "taches" else archive
                if cle in base:
                    del base[cle]
                    pieces_jointes.mettre_a_la_corbeille(identifiant)
                    journal.noter(ids=[cle], modifie=True)
    tombes.adopter(a_adopter)
    tombes.oublier(a_oublier)


# ------------------------------------------------------------------------------------------------ commande
def _erreur(raison, message):
    journal.echec(raison)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {message}", file=sys.stderr)
    return False


def tirer(url=None, projet_distant=None, complet=False, simuler=False, fmt="text"):
    """`todo sync --pull [URL]` : applique ici ce que la référence a de plus récent. Retourne False en cas d'échec."""
    try:
        c = client.depuis_reglages(url or None)
    except (RuntimeError, ValueError) as e:
        return _erreur("invalid_parameter", str(e))
    url_effective = url or reglages.obtenir("client", "url")
    projet_distant = projet_distant or config.projet()
    fichier = fichier_etat(url_effective, projet_distant)
    etat = lire_etat(fichier)
    try:
        distantes, tombes_distantes, dernier, lecture_complete = lire_distant(c, projet_distant, etat["last_seq"] if etat else None, complet)
    except client.ErreurClient as e:
        return _erreur("sync_failed", f"lecture de la référence impossible ({e.code} : {e.message})")
    except RuntimeError as e:
        return _erreur("sync_failed", str(e))
    if not simuler:
        verrou.prendre(verrou.EXCLUSIF, reglages.obtenir("general", "lock_timeout"))
        changements.memoriser_avant()
    actions, bilan, a_adopter, a_oublier = planifier(distantes, tombes_distantes)
    if not simuler:
        if actions or a_adopter or a_oublier:
            appliquer(actions, a_adopter, a_oublier)
            sauvegarder_base()          # APRÈS fermeture des bases ; `undo` rétablit l'état précédent
        _ecrire_etat(fichier, {"url": url_effective.rstrip("/"), "projet": projet_distant, "last_seq": dernier,
                               "derniere": time.strftime("%Y-%m-%dT%H:%M:%S")})
    journal.noter(pulled=bilan["ajoutees"] + bilan["mises_a_jour"], deleted_by_sync=bilan["supprimees"],
                  overwritten=len(bilan["ecrasees"]) or None, full=lecture_complete or None, dry_run=simuler or None)
    resume = {"url": url_effective.rstrip("/"), "projet": projet_distant, "simulation": simuler, "lecture_complete": lecture_complete,
              "last_seq": dernier, **bilan}
    if fmt == "json":
        print(json.dumps(resume, indent=2, ensure_ascii=False))
    else:
        _afficher(resume)
    return not bilan["invalides"]


def _afficher(r):
    for i in r["invalides"]:
        print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} {i['id'][:8]} ignorée : {i['raison']}.", file=sys.stderr)
    for e in r["ecrasees"]:
        print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Version locale écrasée : '{e['titre']}' ({e['id'][:8]}, rév. {e['version_locale']} → {e['version_distante']}).")
    morceaux = [f"{r['ajoutees']} ajoutée(s)", f"{r['mises_a_jour']} mise(s) à jour", f"{r['supprimees']} supprimée(s)"]
    if r["conservees"]:
        morceaux.append(f"{r['conservees']} gardée(s) (version locale plus récente)")
    if r["ignorees"]:
        morceaux.append(f"{r['ignorees']} ignorée(s) (archivées ici)")
    if r["identiques"]:
        morceaux.append(f"{r['identiques']} déjà à jour")
    mode = "Simulation" if r["simulation"] else "Synchronisation"
    lecture = "lecture complète" if r["lecture_complete"] else "depuis la séquence précédente"
    print(f" 🔄 {mode} depuis {r['url']} (projet {r['projet']}, {lecture}) : " + ", ".join(morceaux) + ".")
