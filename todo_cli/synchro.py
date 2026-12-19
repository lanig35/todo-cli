"""Synchronisation avec une machine de référence : `todo sync --pull`, `--push` (étoile : la référence exécute `todo serve`).

**La version la plus récente gagne**, tâche par tâche (`revision.cle_ordre`). Le même arbitre sert aux deux sens : au pull c'est
cette machine qui arbitre entre sa version et celle de la référence ; au push c'est la référence (route `POST /sync/push`, qui
lance `todo sync --receive`) qui arbitre entre sa version et la nôtre.

- **Base** : pour chaque tâche, `sync_<empreinte>.json` retient la version de la référence qu'on a vue la dernière fois. Elle sert à
  savoir ce qui n'est pas encore échangé (version locale ≠ base : à envoyer) et si les deux côtés ont **divergé** depuis (les deux
  ≠ base). Sans base connue (état de la 4.3), on se rabat sur « version écrite sur cette machine ».
- **Divergence** : la plus récente l'emporte, mais les **notes** des deux versions sont fusionnées par union (clé : date, texte,
  action) ; si la fusion ajoute des notes, le résultat est une nouvelle version, plus récente que les deux. Tout autre champ de
  la version perdante est écrasé, et **signalé** dans le rapport (`ecrasees`), jamais en silence.
- **Suppressions** : par les tombes (étape 2) ; une tombe plus récente que la version supprime, une version plus récente que la
  tombe est gardée. Une suppression qui emporte une version non échangée est signalée comme un écrasement.
- **Archive** : l'emplacement (liste ou archive) fait partie de la version. Archiver ou récupérer une tâche en change la révision,
  donc la version la plus récente décide aussi de l'endroit où la tâche vit : elle est déplacée en conséquence. La référence expose
  son archive (`GET /archive`) et marque dans le flux les tâches archivées (`archived`). Une tâche archivée ici est envoyée comme
  les autres, avec `archivee: true`. Les deux machines doivent être en 4.5 ou plus.
- Les pièces jointes ne voyagent pas, seules leurs métadonnées (le lien vers un fichier local est retiré).
- Un projet absent de la référence n'est créé que sur demande explicite (`--push --create-project`). Le nom du projet distant est
  retenu dans l'état de synchronisation : renommer le projet ici ne casse donc pas le lien (le renommage et la suppression d'un
  projet ne sont pas propagés).

La lecture ou l'envoi par le réseau se fait hors verrou ; le verrou local n'est tenu que le temps d'appliquer.
"""
import dbm
import glob
import hashlib
import json
import os
import signal
import sys
import threading
import time

from . import __version__, changements, client, config, couleurs, echange, historique, journal, pieces_jointes, reglages, revision, temps, tombes, verrou
from .sauvegardes import sauvegarder_base
from .stockage import _lire_archive, _lire_taches, _normaliser_pieces, _normaliser_tache

TRANCHE = 500          # tâches lues par requête lors d'une lecture complète
LIMITE_JOURNAL = 1000  # entrées du journal lues par requête
LOT_ENVOI = 200        # tâches envoyées par requête au push
VERSION_MINIMALE = (4, 5, 0)    # la référence doit connaître l'archive (GET /archive, `archived` dans le flux, `archivee` au push)


def fichier_etat(url, projet_distant):
    """Point de reprise du couple (serveur, projet distant) pour le projet local courant."""
    empreinte = hashlib.sha1(f"{url.rstrip('/')}\n{projet_distant}".encode()).hexdigest()[:10]
    return os.path.join(config.DB_DIR, f"sync_{empreinte}.json")


def _empreinte_valide(v):
    return (isinstance(v, (list, tuple)) and len(v) == 3 and revision.valide("rev", v[0])
            and revision.valide("origine", v[1]) and revision.valide("maj", v[2]))


def lire_etat(fichier):
    """État de synchronisation : `{"last_seq": int|None, "base": {id: (rev, origine, maj)}|None}`, ou None s'il manque ou est abîmé.

    `base` vaut None pour un état de la 4.3 (sans base) : on relit alors tout pour la construire.
    """
    try:
        with open(fichier, encoding="utf-8") as f:
            brut = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(brut, dict):
        return None
    seq = brut.get("last_seq")
    if seq is not None and not (isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0):
        return None
    base = brut.get("base")
    if base is not None:
        if not isinstance(base, dict) or not all(_empreinte_valide(v) for v in base.values()):
            return None
        base = {i: tuple(v) for i, v in base.items()}
    return {"last_seq": seq, "base": base}


def _ecrire_etat(fichier, url, projet, last_seq, base):
    temporaire = f"{fichier}.tmp"
    with open(temporaire, "w", encoding="utf-8") as f:
        json.dump({"url": url.rstrip("/"), "projet": projet, "last_seq": last_seq, "base": {i: list(v) for i, v in sorted(base.items())},
                   "derniere": time.strftime("%Y-%m-%dT%H:%M:%S")}, f, ensure_ascii=False, indent=1)
    os.replace(temporaire, fichier)


def projet_distant_par_defaut(url):
    """Projet de la référence lié au projet local courant : celui que l'état de synchronisation retient pour cette adresse.

    Le lien survit ainsi à un renommage du projet local. Sans état, ou si plusieurs projets distants sont liés (dont le nom du
    projet local), c'est le nom du projet local.
    """
    noms = []
    for fichier in glob.glob(os.path.join(config.DB_DIR, "sync_*.json")):
        try:
            with open(fichier, encoding="utf-8") as f:
                brut = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(brut, dict) and brut.get("url") == url.rstrip("/") and isinstance(brut.get("projet"), str) and brut["projet"]:
            noms.append(brut["projet"])
    local = config.projet()
    return local if local in noms or len(set(noms)) != 1 else noms[0]


def _version_reference(c):
    """Message d'erreur si la référence est trop ancienne pour échanger l'archive, sinon None (une version illisible passe)."""
    try:
        brut = str(c.sante().get("version", ""))
        version = tuple(int(x) for x in brut.split(".")[:3])
    except (ValueError, AttributeError):
        return None
    if version < VERSION_MINIMALE:
        return (f"la référence est en {brut} : la synchronisation de l'archive demande la "
                f"{'.'.join(map(str, VERSION_MINIMALE))} ou plus des deux côtés (ici {__version__})")
    return None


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
                taches[e["id"]] = {**e["task"], "archivee": True} if e.get("archived") else e["task"]
        courant = r["last_seq"]
        if len(r["results"]) < LIMITE_JOURNAL:
            return taches, courant, relire


def _lire_toutes(c, projet):
    """Toutes les tâches de la référence : la liste, puis l'archive (marquée `archivee`)."""
    taches = {}
    for lire, marque in ((c.taches_page, False), (c.archive_page, True)):
        debut = 1
        while True:
            page, total = lire(projet, limit=TRANCHE, start=debut)
            for t in page:
                taches[t["id"]] = {**t, "archivee": True} if marque else t
            debut += len(page)
            if not page or debut > total:
                break
    return taches


def lire_distant(c, projet, depuis, complet=False):
    """`(tâches, tombes, last_seq, lecture_complete)` de la référence.

    Les tombes sont toujours lues en entier (peu nombreuses) : une suppression n'est donc jamais manquée. La séquence de reprise est
    prise AVANT une lecture complète : ce qui change pendant la lecture sera relu au passage suivant (la comparaison des
    versions rend cela sans danger).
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


# ------------------------------------------------------------------------------------------------ arbitrage
def _enregistrement(r):
    """Tâche reçue -> (identifiant, enregistrement prêt pour la base), ou (None, raison). Archivée : `date_archivage` y figure."""
    identifiant, rec = echange._valider({**r, "id": r.get("id")}, bool(r.get("archivee")))
    if identifiant is None:
        return None, rec
    rec["pieces_jointes"] = [{k: v for k, v in p.items() if k != "lien"} for p in _normaliser_pieces(r.get("pieces_jointes"))]
    rev, origine, maj = revision.lire(r)
    if rev and origine and maj:
        rec.update(rev=rev, origine=origine, maj=maj)
    return identifiant, rec


def _ordre(x):
    return revision.cle_ordre(x)


def _empreinte(x):
    return revision.lire(x)


def _meme_contenu(a, b):
    """Même contenu (hors révision), les deux étant ramenés à la forme normalisée de la base."""
    na, nb = (_normaliser_tache(json.dumps(x).encode("utf-8")) for x in (a, b))
    return revision.contenu_sans_revision(na) == revision.contenu_sans_revision(nb)


def _cle_note(n):
    return (n.get("date", ""), n.get("texte", ""), n.get("action", "note"))


def fusionner_notes(gagnante, autre):
    """Union des notes de deux versions : `(notes, nombre de notes ajoutées à celles de la gagnante)`, dans l'ordre des dates."""
    vues = {_cle_note(n) for n in gagnante}
    en_plus = [n for n in autre if _cle_note(n) not in vues]
    return sorted([*gagnante, *en_plus], key=lambda n: n.get("date", "")), len(en_plus)


def fusionner_journaux(gagnante, autre):
    """Fusion d'une divergence : notes, journal du temps et historique du reste à faire des deux versions (union).

    Retourne `(champs à remplacer dans la gagnante, nombre d'éléments ajoutés)`.
    """
    notes, ajoutees = fusionner_notes(gagnante["notes"], autre["notes"])
    champs = {"notes": notes} if ajoutees else {}
    travail, en_plus = temps.fusionner(gagnante, autre)
    champs.update(travail)
    return champs, ajoutees + en_plus


_JOURNAUX = {"notes": [], "temps": [], "reste_historique": [], "reste": None}


def _en_archive(enregistrement):
    """Un enregistrement archivé porte `date_archivage` ; jamais une tâche de la liste (`unarchive` la retire)."""
    return "date_archivage" in enregistrement


def _stocke(t):
    """Une tâche lue en base, sans son identifiant : la forme qu'on y écrit."""
    return {k: v for k, v in t.items() if k != "id"}


def planifier(entrantes, tombes_entrantes, bases, base_connue=True):
    """Ce qu'il faut faire ici, d'après les versions d'ici et celles qui arrivent : sans aucune écriture.

    `entrantes` {id: tâche} et `tombes_entrantes` {id: tombe} viennent de l'autre machine ; `bases` {id: (rev, origine, maj)} est la
    version commune la plus récente connue. Retourne `(actions, bilan, tombes_a_adopter, tombes_a_oublier)` ; `actions` :
    ("ecrire", id, enregistrement) dans la liste, ("archiver", id, enregistrement) dans l'archive (la tâche quitte alors l'autre
    emplacement), ou ("supprimer", id, "taches"|"archive"). `bilan["resultats"]` donne le sort de chaque identifiant.
    Pour chaque identifiant la version la plus récente parmi la locale (ou l'archivée), l'entrante et la tombe l'emporte ; à
    égalité, la locale puis la tombe passent avant l'entrante.
    """
    locales = {t["id"]: t for t in _lire_taches()}
    archivees = {t["id"]: t for t in _lire_archive()}
    tombes_locales = tombes.lire()
    machine = revision.machine()
    bilan = {"ajoutees": 0, "mises_a_jour": 0, "supprimees": 0, "identiques": 0, "conservees": 0, "fusionnees": 0, "archivees": 0,
             "ecrasees": [], "invalides": [], "resultats": {}}
    actions, a_adopter, a_oublier = [], {}, []

    def non_echangee(v, base):
        """Cette version n'a pas encore été vue de l'autre machine."""
        return _empreinte(v) != base if base_connue else v.get("origine") == machine

    def ecrire(identifiant, enregistrement):
        """Planifie l'écriture d'une version, dans l'emplacement que cette version indique."""
        archive = _en_archive(enregistrement)
        actions.append(("archiver" if archive else "ecrire", identifiant, enregistrement))
        bilan["archivees"] += archive

    def ecrase(identifiant, perdante, locale_v, entrante_v, cause):
        """Note qu'une version est perdue au profit d'une autre. `perdante` : "locale" (la nôtre) ou "entrante" (celle qui arrive)."""
        titre = (locale_v if perdante == "locale" else entrante_v)["titre"]
        bilan["ecrasees"].append({"id": identifiant, "titre": titre, "perdante": perdante, "cause": cause,
                                  "version_locale": locale_v.get("rev", 0), "version_distante": entrante_v.get("rev", 0) if entrante_v else 0})

    for identifiant in sorted(set(entrantes) | set(tombes_entrantes)):
        brute, r = entrantes.get(identifiant), None
        if brute is not None:
            cle, rec = _enregistrement(brute)
            if cle is None:
                bilan["invalides"].append({"id": identifiant, "raison": rec})
                bilan["resultats"][identifiant] = {"statut": "invalide"}
                continue
            r = rec
        base = bases.get(identifiant)
        tombe_e, tombe_l = tombes_entrantes.get(identifiant), tombes_locales.get(identifiant)
        tombe = max((x for x in (tombe_e, tombe_l) if x), key=_ordre, default=None)
        locale, archivee = locales.get(identifiant), archivees.get(identifiant)
        vivante = locale or archivee
        candidats = [(_ordre(x), rang, nom) for nom, rang, x in (("locale", 2, vivante), ("tombe", 1, tombe), ("entrante", 0, r)) if x]
        if not candidats:
            continue
        gagnant = max(candidats)[2]
        sort = bilan["resultats"].setdefault(identifiant, {})
        diverge = base_connue is False or r is None or _empreinte(r) != base      # l'entrante a changé depuis la base commune
        if gagnant == "locale":
            if r is None:
                if tombe_e is not None:
                    sort["statut"] = "rejetee"          # la tombe reçue est plus ancienne que la tâche d'ici
                continue
            if _empreinte(r) == _empreinte(vivante):
                bilan["identiques"] += 1
                sort["statut"] = "identique"
            elif non_echangee(vivante, base) and diverge:
                champs, ajoutees = fusionner_journaux(vivante, r)
                if ajoutees:                                                   # divergence : notes et temps des deux sont gardés
                    fusion = revision.estampiller({**_stocke(vivante), **champs}, vivante, r)
                    ecrire(identifiant, fusion)
                    bilan["fusionnees"] += 1
                    if not _meme_contenu({**r, **_JOURNAUX}, {**vivante, **_JOURNAUX}):
                        ecrase(identifiant, "entrante", vivante, r, "fusionnee")
                    sort["statut"] = "fusionnee"
                    continue
                if not _meme_contenu(r, vivante):
                    ecrase(identifiant, "entrante", vivante, r, "remplacee")
                bilan["conservees"] += 1
                sort["statut"] = "rejetee"
            else:
                bilan["conservees"] += 1
                sort["statut"] = "rejetee"
        elif gagnant == "tombe":
            if tombe_e is not None and (tombe_l is None or _ordre(tombe_e) > _ordre(tombe_l)):
                a_adopter[identifiant] = tombe_e
            if vivante is not None:
                actions.append(("supprimer", identifiant, "taches" if locale else "archive"))
                bilan["supprimees"] += 1
                if non_echangee(vivante, base):
                    ecrase(identifiant, "locale", vivante, tombe_e or tombe_l, "supprimee")
                sort["statut"] = "supprimee"
            else:
                sort["statut"] = "acceptee" if tombe_e is not None else "identique"
        else:  # la version entrante l'emporte
            if tombe_l is not None:
                a_oublier.append(identifiant)
            if vivante is None:
                bilan["ajoutees"] += 1
                ecrire(identifiant, r)
                sort["statut"] = "acceptee"
                continue
            bilan["mises_a_jour"] += 1
            sort["statut"] = "acceptee"
            ecrite = r
            if non_echangee(vivante, base) and diverge:
                champs, ajoutees = fusionner_journaux(r, vivante)
                if ajoutees:
                    ecrite = revision.estampiller({**r, **champs}, vivante, r)
                    bilan["fusionnees"] += 1
                    sort["statut"] = "fusionnee"
                if not _meme_contenu({**r, **_JOURNAUX}, {**vivante, **_JOURNAUX}):
                    ecrase(identifiant, "locale", vivante, r, "remplacee")
            ecrire(identifiant, ecrite)
    return actions, bilan, a_adopter, a_oublier


def appliquer(actions, a_adopter, a_oublier):
    """Écrit le plan (verrou exclusif déjà pris). Les tâches supprimées vont à la corbeille des pièces jointes comme avec `remove`.

    Une tâche écrite dans un emplacement est retirée de l'autre, APRÈS l'écriture (comme `archive add` : une interruption laisse un
    doublon récupérable plutôt qu'une tâche perdue).
    """
    with dbm.open(config.DB_NAME, "c") as db, dbm.open(config.ARCHIVE_NAME, "c") as archive:
        for action, identifiant, objet in actions:
            cle = identifiant.encode("utf-8")
            if action in ("ecrire", "archiver"):
                cible, autre = (db, archive) if action == "ecrire" else (archive, db)
                revision.recopier(cible, cle, objet, historique=action == "ecrire")
                if action == "archiver":
                    historique.supprimer([cle])          # une tâche archivée n'a plus d'historique
                if cle in autre:
                    del autre[cle]
                journal.noter(ids=[cle], titres=[objet["titre"]], modifie=True)
            else:
                base = db if objet == "taches" else archive
                if cle in base:
                    del base[cle]
                    historique.supprimer([cle])
                    pieces_jointes.mettre_a_la_corbeille(identifiant)
                    journal.noter(ids=[cle], modifie=True)
    tombes.adopter(a_adopter)
    tombes.oublier(a_oublier)


def _arbitrer_et_appliquer(entrantes, tombes_entrantes, bases, base_connue, simuler):
    """Verrou exclusif, plan, application et sauvegarde (sauf simulation) ; retourne le bilan, `resultats` compris."""
    if not simuler:
        verrou.prendre(verrou.EXCLUSIF, reglages.obtenir("general", "lock_timeout"))
        changements.memoriser_avant()
    actions, bilan, a_adopter, a_oublier = planifier(entrantes, tombes_entrantes, bases, base_connue)
    if not simuler and (actions or a_adopter or a_oublier):
        appliquer(actions, a_adopter, a_oublier)
        sauvegarder_base()          # APRÈS fermeture des bases ; `undo` rétablit l'état précédent
    return bilan


# ------------------------------------------------------------------------------------------------ erreurs
def _erreur(raison, message):
    journal.echec(raison)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {message}", file=sys.stderr)
    return False


def _client(url):
    """`(client, url effective)` ou `(None, message)`."""
    try:
        return client.depuis_reglages(url or None), (url or reglages.obtenir("client", "url"))
    except (RuntimeError, ValueError) as e:
        return None, str(e)


def _message_reseau(e, envoi=False):
    texte = f"{e.code} : {e.message}"
    if e.code == "not_found" and "projet" in e.message:
        texte += (" — ajoutez --create-project pour le créer sur la référence" if envoi
                  else " — pour le créer sur la référence en y envoyant vos tâches : todo sync --push --create-project")
        texte += " (renommé sur la référence ? indiquez son nouveau nom avec --remote-project)"
    return texte


# ------------------------------------------------------------------------------------------------ pull
def tirer(url=None, projet_distant=None, complet=False, simuler=False):
    """`todo sync --pull` : applique ici ce que la référence a de plus récent. Retourne `(succès, résumé)`."""
    c, url_effective = _client(url)
    if c is None:
        return _erreur("invalid_parameter", url_effective), None
    projet_distant = projet_distant or projet_distant_par_defaut(url_effective)
    fichier = fichier_etat(url_effective, projet_distant)
    etat = lire_etat(fichier)
    base_connue = bool(etat and etat["base"] is not None)
    try:
        trop_ancienne = _version_reference(c)
        if trop_ancienne:
            return _erreur("sync_failed", trop_ancienne), None
        distantes, tombes_distantes, dernier, lecture_complete = lire_distant(
            c, projet_distant, etat["last_seq"] if etat else None, complet or not base_connue)
    except client.ErreurClient as e:
        return _erreur("sync_failed", f"lecture de la référence impossible ({_message_reseau(e)})"), None
    except RuntimeError as e:
        return _erreur("sync_failed", str(e)), None
    bases = etat["base"] if base_connue else {}
    if lecture_complete and not base_connue:       # première lecture complète avec un état sans base : l'ancienne règle s'applique encore
        bases = {}
    bilan = _arbitrer_et_appliquer(distantes, tombes_distantes, bases, base_connue or not etat, simuler)
    verrou.liberer()
    if not simuler:
        nouvelle = {} if lecture_complete else dict(bases)
        for identifiant, r in distantes.items():
            if bilan["resultats"].get(identifiant, {}).get("statut") not in ("supprimee", "invalide"):
                nouvelle[identifiant] = _empreinte(r)
        for identifiant in tombes_distantes:
            if bilan["resultats"].get(identifiant, {}).get("statut") == "supprimee":
                nouvelle.pop(identifiant, None)
        _ecrire_etat(fichier, url_effective, projet_distant, dernier, nouvelle)
    bilan.pop("resultats")                # détail par tâche, interne : pas dans le résumé renvoyé
    journal.noter(pulled=bilan["ajoutees"] + bilan["mises_a_jour"], deleted_by_sync=bilan["supprimees"],
                  overwritten=len(bilan["ecrasees"]) or None, merged=bilan["fusionnees"] or None,
                  full=lecture_complete or None, dry_run=simuler or None)
    resume = {"url": url_effective.rstrip("/"), "projet": projet_distant, "simulation": simuler, "lecture_complete": lecture_complete,
              "last_seq": dernier, **bilan}
    return not bilan["invalides"], resume


def afficher_pull(r):
    for i in r["invalides"]:
        print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} {i['id'][:8]} ignorée : {i['raison']}.", file=sys.stderr)
    for e in r["ecrasees"]:
        if e["perdante"] != "locale":
            continue                      # la version de la référence est plus ancienne : le prochain envoi la remplacera (signalé alors)
        quoi = "supprimée" if e["cause"] == "supprimee" else "écrasée"
        print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Version locale {quoi} : '{e['titre']}' ({e['id'][:8]}, rév. {e['version_locale']} → {e['version_distante']}).")
    morceaux = [f"{r['ajoutees']} ajoutée(s)", f"{r['mises_a_jour']} mise(s) à jour", f"{r['supprimees']} supprimée(s)"]
    if r["fusionnees"]:
        morceaux.append(f"{r['fusionnees']} avec notes fusionnées")
    if r["conservees"]:
        morceaux.append(f"{r['conservees']} gardée(s) (version locale plus récente)")
    if r["archivees"]:
        morceaux.append(f"dont {r['archivees']} dans l'archive")
    if r["identiques"]:
        morceaux.append(f"{r['identiques']} déjà à jour")
    mode = "Simulation" if r["simulation"] else "Synchronisation"
    lecture = "lecture complète" if r["lecture_complete"] else "depuis la séquence précédente"
    print(f" 🔄 {mode} depuis {r['url']} (projet {r['projet']}, {lecture}) : " + ", ".join(morceaux) + ".")


# ------------------------------------------------------------------------------------------------ push
def _a_envoyer(base):
    """`(tâches à envoyer, tombes à envoyer)` : ce que la référence n'a pas encore vu. Lecture sous verrou partagé, brève."""
    verrou.prendre(verrou.PARTAGE, reglages.obtenir("general", "lock_timeout"))
    try:
        locales = [*_lire_taches(), *({**t, "archivee": True} for t in _lire_archive())]
        tombes_locales = tombes.lire()
    finally:
        verrou.liberer()
    taches = [t for t in locales if _empreinte(t) != base.get(t["id"])]
    vivantes = {t["id"]: t for t in locales}
    envoyees = {i: t for i, t in tombes_locales.items() if i not in vivantes or tombes.l_emporte_sur(t, vivantes[i])}
    return taches, envoyees


def _pour_envoi(t):
    """La tâche telle qu'elle voyage : ni identifiant en double ni lien vers un fichier local."""
    t = dict(t)
    t["pieces_jointes"] = [{k: v for k, v in p.items() if k != "lien"} for p in t.get("pieces_jointes", [])]
    return t


def pousser(url=None, projet_distant=None, creer_projet=False, simuler=False):
    """`todo sync --push` : envoie à la référence ce qu'elle n'a pas encore vu ; elle arbitre. Retourne `(succès, résumé)`."""
    c, url_effective = _client(url)
    if c is None:
        return _erreur("invalid_parameter", url_effective), None
    projet_distant = projet_distant or projet_distant_par_defaut(url_effective)
    fichier = fichier_etat(url_effective, projet_distant)
    etat = lire_etat(fichier)
    base = dict(etat["base"] or {}) if etat else {}
    taches, tombes_a_envoyer = _a_envoyer(base)
    total = {"envoyees": len(taches), "tombes": len(tombes_a_envoyer), "ajoutees": 0, "mises_a_jour": 0, "supprimees": 0, "identiques": 0,
             "conservees": 0, "fusionnees": 0, "archivees": 0, "ecrasees": [], "invalides": [], "projet_a_creer": False}
    resultats = {}
    lots = [taches[i:i + LOT_ENVOI] for i in range(0, len(taches), LOT_ENVOI)] or [[]]
    try:
        trop_ancienne = _version_reference(c)
        if trop_ancienne:
            return _erreur("sync_failed", trop_ancienne), None
        for numero, lot in enumerate(lots):
            corps = {"tasks": [{"task": _pour_envoi(t), "base": list(base[t["id"]]) if t["id"] in base else None} for t in lot],
                     "tombstones": tombes_a_envoyer if numero == 0 else {}}
            if not lot and not corps["tombstones"]:
                continue
            r = c.pousser(projet_distant, corps, creer_projet=creer_projet, simulation=simuler)
            for cle in ("ajoutees", "mises_a_jour", "supprimees", "identiques", "conservees", "fusionnees", "archivees"):
                total[cle] += r.get(cle, 0)
            total["ecrasees"] += r.get("ecrasees", [])
            total["invalides"] += r.get("invalides", [])
            total["projet_a_creer"] = total["projet_a_creer"] or bool(r.get("projet_a_creer"))
            resultats.update(r.get("resultats", {}))
    except client.ErreurClient as e:
        return _erreur("sync_failed", f"envoi à la référence impossible ({_message_reseau(e, envoi=True)})"), None
    if not simuler:
        envoyee = {t["id"]: _empreinte(t) for t in taches}
        for identifiant, sort in resultats.items():
            statut = sort.get("statut")
            if identifiant in envoyee and statut in ("acceptee", "fusionnee", "identique"):
                base[identifiant] = envoyee[identifiant]
            elif identifiant in tombes_a_envoyer and statut in ("acceptee", "supprimee", "identique"):
                base.pop(identifiant, None)
        _ecrire_etat(fichier, url_effective, projet_distant, etat["last_seq"] if etat else None, base)
    journal.noter(pushed=total["envoyees"], dry_run=simuler or None)
    return not total["invalides"], {"url": url_effective.rstrip("/"), "projet": projet_distant, "simulation": simuler, **total}


def afficher_push(r):
    for i in r["invalides"]:
        print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} {i['id'][:8]} refusée par la référence : {i['raison']}.", file=sys.stderr)
    for e in r["ecrasees"]:
        if e["perdante"] == "locale":     # « locale » = côté référence, qui arbitre
            quoi = "supprimée" if e["cause"] == "supprimee" else "écrasée"
            print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Version de la référence {quoi} : '{e['titre']}' ({e['id'][:8]}, rév. {e['version_locale']} → {e['version_distante']}).")
        else:
            print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Votre version refusée (la référence est plus récente) : '{e['titre']}' ({e['id'][:8]}) ; `todo sync --pull` la reprend.")
    morceaux = [f"{r['ajoutees']} créée(s)", f"{r['mises_a_jour']} mise(s) à jour", f"{r['supprimees']} supprimée(s)"]
    if r["fusionnees"]:
        morceaux.append(f"{r['fusionnees']} avec notes fusionnées")
    if r["conservees"]:
        morceaux.append(f"{r['conservees']} refusée(s) (la référence est plus récente : `todo sync --pull` les récupère)")
    if r["archivees"]:
        morceaux.append(f"dont {r['archivees']} dans l'archive de la référence")
    if r["identiques"]:
        morceaux.append(f"{r['identiques']} déjà à jour")
    mode = "Simulation" if r["simulation"] else "Envoi"
    print(f" 📤 {mode} vers {r['url']} (projet {r['projet']}, {r['envoyees']} tâche(s) et {r['tombes']} tombe(s) présentées) : " + ", ".join(morceaux) + ".")
    if r.get("projet_a_creer"):
        print(f"    Le projet '{r['projet']}' n'existe pas sur la référence : il serait créé (--create-project).")


# ------------------------------------------------------------------------------------------------ suivi continu
GROUPEMENT = 1.5         # secondes d'attente après un événement : une rafale de changements ne fait qu'une synchronisation
PAS_LOCAL = 1.0          # secondes entre deux regards sur le journal local
ATTENTE_MAX = 300        # attente maximale entre deux essais après un échec (doublée à chaque échec)


def _actif(bilan):
    """Le bilan d'un sens contient-il quelque chose à dire ?"""
    return bool(bilan) and any(bilan.get(c) for c in ("ajoutees", "mises_a_jour", "supprimees", "fusionnees", "ecrasees", "invalides"))


def suivre(url=None, projet_distant=None, creer_projet=False, sens=("pull", "push"), intervalle=None, duree=None, fmt="text"):
    """`todo sync --follow` : reste en fonctionnement et synchronise dès que quelque chose change, jusqu'à Ctrl-C, SIGTERM ou `duree`.

    Déclencheurs : un changement sur la référence (flux SSE `GET /changes?feed=eventsource`, reprise automatique après une coupure),
    un changement local (journal des changements du projet, regardé toutes les `PAS_LOCAL` secondes) et, toutes les `intervalle`
    secondes (`[sync] interval`, 0 = jamais), une synchronisation de contrôle. Les déclencheurs rapprochés sont groupés (`GROUPEMENT`).
    Le premier échec (adresse, jeton, projet) arrête tout, code 1 ; ensuite une panne réseau se rattrape seule, avec une attente qui
    double jusqu'à `ATTENTE_MAX`. Retourne True si le suivi s'est arrêté normalement.
    """
    c, url_effective = _client(url)
    if c is None:
        return _erreur("invalid_parameter", url_effective)
    projet_distant = projet_distant or projet_distant_par_defaut(url_effective)
    intervalle = reglages.obtenir("sync", "interval") if intervalle is None else intervalle
    arret, reveil = threading.Event(), threading.Event()
    etat_flux = {"erreur": None}

    def ecouter():
        try:
            for _ in c.suivre_changements("now", projet_distant, arret=arret):
                reveil.set()
        except client.ErreurClient as e:                       # 401, 503 (trop de flux), 410… : on continue avec les seuls autres déclencheurs
            etat_flux["erreur"] = e
            reveil.set()
        except Exception as e:                                 # le flux ne doit jamais faire tomber le suivi
            etat_flux["erreur"] = e
            reveil.set()

    ancien = None
    if threading.current_thread() is threading.main_thread():
        ancien = signal.signal(signal.SIGTERM, lambda *_: (arret.set(), reveil.set()))     # arrêt propre (systemd) : on finit la synchronisation en cours
    flux = threading.Thread(target=ecouter, daemon=True, name="sync-flux")
    flux.start()

    def horodatage():
        return time.strftime("%H:%M:%S")

    def cycle(premier=False):
        """Une synchronisation (tirer puis envoyer) ; True si elle a réussi. Un message est écrit seulement s'il y a quelque chose à dire."""
        bilans, ok = {}, True
        if "pull" in sens:
            _, bilans["pull"] = tirer(url_effective, projet_distant, False, False)
            ok = bilans["pull"] is not None             # une tâche invalide est signalée mais ne compte pas comme une panne
        if ok and "push" in sens:
            _, bilans["push"] = pousser(url_effective, projet_distant, creer_projet if premier else False, False)
            ok = bilans["push"] is not None
        if any(_actif(b) for b in bilans.values()):
            if fmt == "json":
                print(json.dumps({"heure": horodatage(), **{k: v for k, v in bilans.items() if v is not None}}, ensure_ascii=False), flush=True)
            else:
                print(f" 🕒 {horodatage()}", flush=True)
                if _actif(bilans.get("pull")):
                    afficher_pull(bilans["pull"])
                if _actif(bilans.get("push")):
                    afficher_push(bilans["push"])
        return ok

    fin = time.monotonic() + duree if duree else None
    try:
        if not cycle(premier=True):
            arret.set()
            return False
        sequence_locale = changements.derniere_sequence()
        prochain_controle = time.monotonic() + intervalle if intervalle else None
        echecs, prochain_essai = 0, 0.0
        if fmt != "json":
            print(f" 🔁 Suivi de {url_effective} (projet {projet_distant}) : Ctrl-C pour arrêter.", flush=True)
        while not arret.is_set():
            maintenant = time.monotonic()
            if fin is not None and maintenant >= fin:
                break
            echeances = [PAS_LOCAL] + ([fin - maintenant] if fin is not None else []) + \
                        ([prochain_controle - maintenant] if prochain_controle is not None else []) + ([prochain_essai - maintenant] if echecs else [])
            declencheur = reveil.wait(max(0.0, min(echeances)))
            if arret.is_set():
                break
            if etat_flux["erreur"] is not None:
                print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Flux de la référence interrompu ({etat_flux['erreur']}) : "
                      f"suivi par vérifications périodiques seulement.", file=sys.stderr, flush=True)
                etat_flux["erreur"] = None
                if not intervalle:
                    intervalle = 60            # sans flux ni vérification périodique, plus rien ne viendrait de la référence
                    prochain_controle = time.monotonic()
            maintenant = time.monotonic()
            local = "push" in sens and changements.derniere_sequence() != sequence_locale
            controle = prochain_controle is not None and maintenant >= prochain_controle
            if echecs:                                  # panne en cours : on ne réessaie qu'à l'heure prévue
                reveil.clear()
                if maintenant < prochain_essai:
                    continue
            elif not (declencheur or local or controle):
                continue
            elif declencheur or local:
                arret.wait(GROUPEMENT)                  # laisse arriver la suite d'une rafale
                if arret.is_set():
                    break
            reveil.clear()
            if cycle():
                if echecs and fmt != "json":
                    print(f" ✅ {horodatage()} Synchronisation rétablie.", flush=True)
                echecs = 0
            else:
                echecs += 1
                prochain_essai = time.monotonic() + min(ATTENTE_MAX, 5 * 2 ** min(echecs - 1, 6))
            sequence_locale = changements.derniere_sequence()
            if intervalle:
                prochain_controle = time.monotonic() + intervalle
    except KeyboardInterrupt:
        pass
    finally:
        arret.set()
        if ancien is not None:
            signal.signal(signal.SIGTERM, ancien)
    return True


# ------------------------------------------------------------------------------------------------ côté référence
def bilan_projet_absent(corps):
    """Bilan d'une SIMULATION d'envoi vers un projet qui n'existe pas encore (`--dry-run --create-project`) : tout serait créé.

    Le projet n'étant pas créé pour une simulation, il n'y a rien à arbitrer : chaque tâche valide serait ajoutée.
    """
    bilan = {"simulation": True, "ajoutees": 0, "mises_a_jour": 0, "supprimees": 0, "identiques": 0, "conservees": 0, "fusionnees": 0,
             "archivees": 0, "ecrasees": [], "invalides": [], "resultats": {}, "projet_a_creer": True}
    for entree in corps.get("tasks", []):
        brute = entree.get("task") if isinstance(entree, dict) else None
        if not isinstance(brute, dict):
            bilan["invalides"].append({"id": "", "raison": "ce n'est pas un objet"})
            continue
        identifiant, rec = _enregistrement(brute)
        if identifiant is None:
            bilan["invalides"].append({"id": str(brute.get("id", "")), "raison": rec})
            continue
        bilan["ajoutees"] += 1
        bilan["archivees"] += _en_archive(rec)
        bilan["resultats"][identifiant] = {"statut": "acceptee"}
    return bilan


def recevoir(simuler=False):
    """`todo sync --receive` (lancé par `POST /sync/push`) : arbitre ce que lui envoie une autre machine, JSON sur l'entrée standard."""
    try:
        corps = json.load(sys.stdin)
        entrantes, bases = {}, {}
        for e in corps["tasks"]:
            t = e["task"]
            entrantes[t["id"]] = t
            if e.get("base") is not None:
                if not _empreinte_valide(e["base"]):
                    raise ValueError("base invalide")
                bases[t["id"]] = tuple(e["base"])
        tombes_entrantes = {i: t for i, t in corps.get("tombstones", {}).items() if tombes._valide(t)}
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        return _erreur("invalid_body", f"corps de synchronisation invalide : {type(e).__name__} {e}")
    bilan = _arbitrer_et_appliquer(entrantes, tombes_entrantes, bases, True, simuler)
    verrou.liberer()
    journal.noter(received=len(entrantes), overwritten=len(bilan["ecrasees"]) or None, merged=bilan["fusionnees"] or None,
                  dry_run=simuler or None)
    print(json.dumps({"simulation": simuler, **bilan}, ensure_ascii=False))
    return True            # les tâches refusées sont dans le bilan (`invalides`), pas dans le code de sortie
