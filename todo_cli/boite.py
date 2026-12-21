"""Capture rapide : groupe `inbox`. Tout ce qui arrive devient une tâche ordinaire portant le tag `inbox`, à trier plus tard.

  inbox add [TEXTE…]       arguments, ou entrée standard (sans argument ou avec `-`) : une ligne = une tâche
  inbox file FICHIER       importe un fichier (une ligne = une tâche), puis le vide (`--keep` : le garde)
  inbox list               les tâches à trier, la plus ancienne d'abord
  inbox clear ID…          « c'est trié » : retire le tag, sans autre changement
  inbox enrich [ID…]       fait compléter les courriels reçus par une IA (voir ia.py ; [ai] enabled)

La saisie rapide est celle de `add` (dates, !priorité, #tags, ~répétition ; `--literal` la désactive). Une capture en lot se
fait sous un seul verrou, avec une seule sauvegarde à la fin : `undo` annule tout le lot. Les hooks et le webhook se
déclenchent comme pour chaque `add`.

Format des lignes : les lignes vides sont ignorées ; une ligne **indentée** complète la tâche précédente (description) ;
un titre de plus de 200 caractères est coupé (le texte complet passe en description).

Pas de doublon : une ligne identique (titre et description) à une tâche encore dans la boîte, ou répétée dans le même lot,
est ignorée (`--keep-duplicates` pour la créer quand même). Aucun fichier d'état : la boîte elle-même fait foi.
"""
import json
import os
import sys
from datetime import datetime

from . import couleurs, etapes, journal, reglages
from .config import STATUT_A_FAIRE
from .formats import sortie_taches
from .saisie import analyser_titre
from .stockage import _lire_taches

TITRE_MAX = 200
_UNITES_JOURS = {"d": 1, "w": 7, "m": 30, "y": 365}


# --------------------------------------------------------------------------- réglages
def tag():
    """Tag de la boîte ([inbox] tag), sans virgule (les tags se passent séparés par des virgules)."""
    return reglages.obtenir("inbox", "tag").replace(",", "").strip().lower() or "inbox"


def delai_alerte_jours():
    """[inbox] warn_after en jours (3 si la valeur est invalide)."""
    from .archive import _parser_anciennete
    lu = _parser_anciennete(reglages.obtenir("inbox", "warn_after"))
    return lu[0] * _UNITES_JOURS[lu[1]] if lu else 3


def a_trier(taches):
    """Les tâches à faire qui portent le tag de la boîte (non triées)."""
    marque = tag()
    return [t for t in taches if t['statut'] == STATUT_A_FAIRE and marque in t['tags']]


def _jour(valeur):
    try:
        return datetime.strptime((valeur or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def age_jours(t, aujourdhui):
    creation = _jour(t.get('date_creation'))
    return (aujourdhui - creation).days if creation else 0


def anciennes(taches, aujourdhui):
    """Les tâches non triées depuis au moins `warn_after` jours, la plus ancienne d'abord."""
    seuil = delai_alerte_jours()
    trouvees = [t for t in a_trier(taches) if age_jours(t, aujourdhui) >= seuil]
    trouvees.sort(key=lambda t: (t.get('date_creation') or "", t['id']))
    return trouvees


# --------------------------------------------------------------------------- lecture des lignes
def lire_lignes(texte):
    """Transforme un texte en [{'titre', 'description'}] : une ligne = une tâche, une ligne indentée complète la précédente."""
    items = []
    for brut in texte.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not brut.strip():
            continue
        if brut[0] in " \t" and items:
            items[-1]["lignes"].append(brut.strip())
            continue
        items.append({"titre": brut.strip(), "lignes": []})
    return [{"titre": i["titre"], "description": "\n".join(i["lignes"])} for i in items]


def _preparer(item, litteral, origine):
    """Titre, description, priorité, échéance, tags et répétition d'une ligne (saisie rapide comprise)."""
    titre, due, prio, tags, repeter = item["titre"], None, None, [], None
    if not litteral:
        analyse = analyser_titre(titre, prefixe_obligatoire=reglages.obtenir('add', 'date_prefix') == 'required')
        if analyse["trouve"]:
            titre, due, prio = analyse["titre"], analyse["due"], analyse["prio"]
            tags, repeter = list(analyse["tags"]), analyse["repeat"]
    description, liste_etapes = item["description"], []
    if not litteral and reglages.obtenir('inbox', 'steps'):          # `- texte` sous la tâche : une étape (pas avec --literal)
        description, liste_etapes = etapes.extraire_puces(description)
    if len(titre) > TITRE_MAX:
        description = titre + ("\n" + description if description else "")
        titre = titre[:TITRE_MAX].rstrip() + "…"
    marques = [tag()] + ([origine] if origine else []) + tags
    return {"titre": titre, "description": description, "prio": prio or reglages.obtenir('add', 'priority'),
            "due": due, "tags": list(dict.fromkeys(marques)), "repeat": repeter, "etapes": liste_etapes,
            "source": item.get("source")}


def _erreur(raison, message, **champs):
    journal.echec(raison, **champs)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {message}", file=sys.stderr)
    return False


# --------------------------------------------------------------------------- capture
def capturer(items, litteral=False, origine=None, dry_run=False, doublons=False, maximum=None, fmt="text", ids_sortie=None, sauvegarde=True):
    """Crée une tâche par élément, sous le verrou déjà pris, avec une seule sauvegarde. Retourne True si tout s'est bien passé.

    Rien n'est créé si le lot dépasse `maximum` ([inbox] max_per_run). Un hook `before_add` qui refuse une tâche ne bloque pas
    les autres : le lot est alors signalé en échec (code de sortie 1). `ids_sortie` (liste) reçoit les identifiants créés ;
    `sauvegarde=False` laisse l'appelant faire la sauvegarde (quand il ajoute d'autres modifications au même lot).
    """
    from .taches import ajouter_tache
    from .sauvegardes import sauvegarder_base
    if maximum is not None and maximum < 1:
        return _erreur("invalid_value", "--max doit être un entier supérieur ou égal à 1.")
    limite = maximum if maximum is not None else reglages.obtenir("inbox", "max_per_run")
    if len(items) > limite:
        return _erreur("too_many_lines", f"{len(items)} lignes : le maximum est de {limite} par passage "
                       f"([inbox] max_per_run, ou --max). Rien n'a été créé.", count=len(items), max=limite)
    preparees = [_preparer(i, litteral, origine) for i in items]

    vues = set() if doublons else {(t['titre'], t.get('description') or "", tuple((e['texte'], e['fait']) for e in t['etapes']))
                                   for t in a_trier(_lire_taches())}
    a_creer, ignorees = [], 0
    for p in preparees:
        cle = (p["titre"], p["description"], tuple(p["etapes"]))
        if not doublons and cle in vues:
            ignorees += 1
            continue
        vues.add(cle)
        a_creer.append(p)

    if dry_run:
        if fmt == "json":
            print(json.dumps({"dry_run": True, "tag": tag(), "count": len(a_creer), "ignorees": ignorees,
                              "taches": [{**{k: p[k] for k in ("titre", "description", "prio", "due", "tags", "repeat")},
                                         "etapes": [{"texte": texte, "fait": fait} for texte, fait in p["etapes"]],
                                         **({"source": p["source"]} if p.get("source") else {})} for p in a_creer]},
                             indent=2, ensure_ascii=False))
        else:
            print(f" 🔍 Simulation : {len(a_creer)} tâche(s) seraient ajoutée(s) à la boîte (#{tag()}), rien n'est modifié.")
            for p in a_creer:
                print(f"    {couleurs.CLR_DIM}•{couleurs.CLR_RESET} {p['titre']}"
                      + (f" {couleurs.CLR_DIM}(+ {len(p['etapes'])} étape(s)){couleurs.CLR_RESET}" if p["etapes"] else ""))
            if ignorees:
                print(f"    {couleurs.CLR_DIM}{ignorees} doublon(s) ignoré(s).{couleurs.CLR_RESET}")
        return True

    creees, refusees = [], 0
    for p in a_creer:
        try:
            identifiant = ajouter_tache(p["titre"], p["description"], p["prio"], p["due"], ",".join(p["tags"]), silencieux=True,
                                        sauvegarder=False, repeter=p["repeat"], etapes_texte=p["etapes"], source=p.get("source"))
        except SystemExit:                       # un hook before_add a refusé cette tâche : les autres continuent
            refusees += 1
            continue
        creees.append((identifiant, p["titre"]))
    if ids_sortie is not None:
        ids_sortie.extend(identifiant for identifiant, _ in creees)
    if creees:
        if sauvegarde:
            sauvegarder_base()                   # une seule sauvegarde pour le lot : `undo` l'annule d'un coup
        journal.definir_commande("add")          # hooks, webhook et journal le traitent comme autant d'`add`
        journal.noter(via="inbox")

    if fmt != "json":
        if creees:
            print(f" 📥 {len(creees)} tâche(s) ajoutée(s) à la boîte (#{tag()}) {couleurs.CLR_DIM}→ todo inbox list{couleurs.CLR_RESET}")
            for identifiant, titre in creees[:10]:
                print(f"    {couleurs.CLR_DIM}•{couleurs.CLR_RESET} {titre} {couleurs.CLR_DIM}(id: {identifiant[:8]}){couleurs.CLR_RESET}")
            if len(creees) > 10:
                print(f"    {couleurs.CLR_DIM}… et {len(creees) - 10} autre(s){couleurs.CLR_RESET}")
        elif not refusees:
            print(f" {couleurs.CLR_DIM}📥 Rien à ajouter{' (doublons ignorés)' if ignorees else ''}.{couleurs.CLR_RESET}")
        if ignorees and creees:
            print(f"    {couleurs.CLR_DIM}{ignorees} doublon(s) ignoré(s) (--keep-duplicates pour les créer).{couleurs.CLR_RESET}")
    if refusees:
        print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} {refusees} tâche(s) refusée(s) par un hook.", file=sys.stderr)
    return refusees == 0


def _lire_entree():
    if sys.stdin is None or sys.stdin.isatty():
        _erreur("no_input", "rien à lire : donnez un texte (`todo inbox add \"…\"`) ou redirigez l'entrée standard.")
        return None
    return sys.stdin.read()


def commande_ajouter(textes, description, litteral, dry_run, doublons, maximum, fmt):
    """`inbox add [TEXTE…]` : un texte en arguments (une tâche), ou l'entrée standard (une tâche par ligne)."""
    if textes and textes != ["-"]:
        titre = " ".join(textes).strip()
        if not titre:
            return _erreur("empty_title", "le titre ne peut pas être vide.")
        items = [{"titre": titre, "description": description or ""}]
    else:
        if description:
            return _erreur("invalid_combination", "--desc s'utilise avec un texte en argument, pas avec l'entrée standard.")
        entree = _lire_entree()
        if entree is None:
            return False
        items = lire_lignes(entree)
    return capturer(items, litteral, None, dry_run, doublons, maximum, fmt)


class _Refus(Exception):
    """Message refusé (expéditeur, DKIM, illisible) : rien n'est créé. `code` et `champs` vont au journal."""

    def __init__(self, code, message, **champs):
        super().__init__(message)
        self.code, self.champs = code, champs


def _examiner_courriel(octets):
    """(message, texte du corps, empreinte) d'un message accepté ; _Refus sinon."""
    from . import courriel
    try:
        message = courriel.lire_message(octets)
    except ValueError as e:
        raise _Refus("invalid_message", str(e) + ".") from None
    adresse = courriel.expediteur(message)
    if not courriel.autorise(adresse, reglages.obtenir("inbox", "allowed_senders")):
        raise _Refus("sender_not_allowed", f"expéditeur non autorisé : {adresse or '(inconnu)'} ([inbox] allowed_senders).", sender=adresse)
    if reglages.obtenir("inbox", "require_dkim") and not courriel.authentifie(message):
        raise _Refus("not_authenticated", "message non authentifié : aucun en-tête Authentication-Results avec dkim=pass ([inbox] require_dkim).")
    texte = courriel.corps(message)
    return message, texte, courriel.empreinte(message, texte)


def _creer_courriel(message, texte, litteral, dry_run, fmt, sauvegarde=True):
    """Crée la tâche d'un message accepté (et ses pièces jointes si [inbox] mail_attachments). Retourne (ok, identifiant ou None)."""
    from . import courriel, pieces_jointes
    from .sauvegardes import sauvegarder_base
    objet, reste = courriel.titre(message, texte)
    pieces = courriel.pieces_jointes(message) if reglages.obtenir("inbox", "mail_attachments") else []
    ids = []
    ok = capturer([{"titre": objet, "description": reste, "source": courriel.source(message)}], litteral, "mail", dry_run, True, 1, fmt, ids_sortie=ids,
                  sauvegarde=sauvegarde and not pieces)
    if dry_run or not ok or not ids:
        return ok, None
    if pieces:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="todo-mail-") as dossier:
            os.chmod(dossier, 0o700)
            for nom, donnees in pieces:
                chemin = os.path.join(dossier, nom)
                with open(chemin, "wb") as f:
                    f.write(donnees)
                if not pieces_jointes.ajouter(ids[0], [chemin], None, "text", False, sauvegarder=False):
                    print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Pièce jointe '{nom}' non jointe (la tâche est créée).", file=sys.stderr)
        if sauvegarde:
            sauvegarder_base()                   # une seule sauvegarde : la tâche et ses pièces
    return ok, ids[0]


def commande_courriel(litteral, dry_run, fmt):
    """`inbox mail` : lit UN courriel sur l'entrée standard (procmail, maildrop, Sieve `pipe`, mutt…) et en fait une tâche.

    Objet → titre (« Re: » / « Fwd: » retirés ; saisie rapide appliquée), corps texte → description (citations et signature retirées),
    tags `inbox` et `mail`. Refusé (code 1, rien créé) : expéditeur hors `[inbox] allowed_senders`, DKIM absent si `require_dkim`,
    message trop gros. Un message déjà reçu (même Message-ID) est ignoré avec le code 0, pour qu'une redélivrance ne fasse pas de doublon.
    """
    from . import courriel
    flux = getattr(sys.stdin, "buffer", None)
    if flux is None or sys.stdin.isatty():
        return _erreur("no_input", "rien à lire : `todo inbox mail` lit un courriel sur l'entrée standard (`todo inbox mail < message.eml`).")
    limite = reglages.obtenir("inbox", "max_mail_size") * 1024
    octets = flux.read(limite + 1)
    if len(octets) > limite:
        return _erreur("message_too_large", f"message trop gros (plus de {limite // 1024} Kio, [inbox] max_mail_size).")
    try:
        message, texte, cle = _examiner_courriel(octets)
    except _Refus as r:
        return _erreur(r.code, str(r), **r.champs)
    if not dry_run and courriel.deja_vu(cle):
        if fmt != "json":
            print(f" {couleurs.CLR_DIM}📥 Message déjà reçu (même Message-ID) : ignoré.{couleurs.CLR_RESET}")
        journal.informer("inbox_duplicate")
        return True
    ok, identifiant = _creer_courriel(message, texte, litteral, dry_run, fmt)
    if identifiant:
        courriel.noter_vu(cle)
    return ok


def _restaurer(traitement, chemin):
    """Remet un fichier en cours de traitement à sa place, sans écraser ce qui y a été ajouté entre-temps."""
    if not os.path.exists(chemin):
        os.rename(traitement, chemin)
        return
    with open(traitement, encoding="utf-8", errors="replace") as f:
        contenu = f.read()
    with open(chemin, "a", encoding="utf-8") as f:
        f.write(("\n" if contenu and not contenu.endswith("\n") else "") + contenu)
    os.remove(traitement)


def _vider(traitement, chemin):
    """Import réussi : supprime le fichier de travail et laisse `chemin` en place, vide (un outil de synchronisation ne voit pas
    le fichier disparaître), avec les mêmes droits qu'avant."""
    mode = os.stat(traitement).st_mode & 0o777
    os.remove(traitement)
    if not os.path.exists(chemin):
        descripteur = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        os.close(descripteur)


def commande_fichier(chemin, garder, litteral, dry_run, doublons, maximum, fmt):
    """`inbox file FICHIER` : importe les lignes, puis vide le fichier.

    Hors `--keep` et `--dry-run`, le fichier est d'abord renommé en `FICHIER.processing` (renommage atomique) : une ligne
    ajoutée pendant le traitement va dans un nouveau fichier et n'est pas perdue. En cas d'échec, le fichier est remis en
    place (le contenu ajouté entre-temps est conservé).
    """
    chemin = os.path.abspath(os.path.expanduser(chemin))
    if not os.path.isfile(chemin):
        return _erreur("file_not_found", f"fichier introuvable : {chemin}", file=chemin)
    traitement = chemin + ".processing"
    deplace = not garder and not dry_run
    source = chemin
    if deplace:
        if os.path.exists(traitement):
            return _erreur("processing_left", f"{traitement} existe : reste d'un import interrompu. Traitez-le (`todo inbox file "
                           f"{traitement}`) ou supprimez-le, puis recommencez.", file=traitement)
        try:
            os.rename(chemin, traitement)
        except OSError as e:
            return _erreur("file_unreadable", f"impossible de prendre {chemin} : {e.strerror or e}", file=chemin)
        source = traitement
    try:
        with open(source, encoding="utf-8-sig", errors="replace") as f:
            items = lire_lignes(f.read())
        ok = capturer(items, litteral, "file", dry_run, doublons, maximum, fmt)
    except BaseException:
        if deplace:
            _restaurer(traitement, chemin)
        raise
    if deplace:
        if ok:
            _vider(traitement, chemin)
        else:
            _restaurer(traitement, chemin)
    return ok


# --------------------------------------------------------------------------- liste et tri
def _ligne(t, age):
    prio = {"high": couleurs.CLR_P_HIGH, "medium": couleurs.CLR_P_MED, "low": couleurs.CLR_P_LOW}[t['priorite']]
    autres = [x for x in t['tags'] if x != tag()]
    tags = f" {couleurs.CLR_TAG}" + " ".join(f"#{x}" for x in autres) + couleurs.CLR_RESET if autres else ""
    quand = "aujourd'hui" if age == 0 else f"il y a {age} j"
    texte = (f"  {prio}[{t['priorite'].upper()}]{couleurs.CLR_RESET} {couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}{tags} "
             f"{couleurs.CLR_DIM}({quand} · id: {t['id'][:8]}){couleurs.CLR_RESET}")
    if t.get('description'):
        premiere = t['description'].splitlines()[0]
        texte += f"\n      {couleurs.CLR_DIM}↳ {premiere}{couleurs.CLR_RESET}"
    return texte


def commande_lister(fmt):
    """`inbox list` : les tâches à trier, la plus ancienne d'abord."""
    aujourdhui = datetime.now().date()
    taches = sorted(a_trier(_lire_taches()), key=lambda t: (t.get('date_creation') or "", t['id']))
    if fmt == "json":
        print(json.dumps([{**t, "age_jours": age_jours(t, aujourdhui)} for t in taches], indent=2, ensure_ascii=False))
    elif fmt in ("plain", "table"):
        if taches or fmt == "plain":
            sortie_taches(fmt, taches)
    elif not taches:
        print(f" 📥 {couleurs.CLR_DIM}Boîte vide : rien à trier.{couleurs.CLR_RESET}")
    else:
        print(f"\n {couleurs.CLR_CYAN}─── 📥 À TRIER ({len(taches)}) ───{couleurs.CLR_RESET}")
        for t in taches:
            print(_ligne(t, age_jours(t, aujourdhui)))
        print(f" {couleurs.CLR_DIM}Trier : todo task edit ID --due … --prio … ; puis todo inbox clear ID…{couleurs.CLR_RESET}\n")
    return True


def commande_vider(ids):
    """`inbox clear ID…` : retire le tag des tâches triées (rien d'autre ne change ; compte comme une modification)."""
    from .taches import modifier_tache
    journal.definir_commande("edit")
    return modifier_tache(list(ids), tags_retrait=tag())


# --------------------------------------------------------------------------- relève IMAP
def commande_relever(litteral, dry_run, maximum, fmt, enrichir=None):
    """`inbox fetch` : relève les messages non lus d'une boîte IMAP ([inbox] imap_*) et en fait des tâches, comme `inbox mail`.

    `enrichir` (option --enrich / --no-enrich ; None : [ai] enrich_on_fetch) fait ensuite compléter les tâches créées par l'IA
    (voir ia.py) ; un échec de l'IA ne change pas le code de sortie de la relève.

    Les mêmes règles s'appliquent à chaque message (expéditeurs, DKIM, taille, pas de doublon par Message-ID). Les tâches sont créées
    et sauvegardées (une seule sauvegarde pour toute la relève) AVANT de toucher au serveur : si la suite échoue, les messages restent
    non lus et le prochain passage les reconnaît (doublons ignorés). Un message refusé est seulement marqué lu : jamais supprimé ni déplacé.
    """
    from . import courriel, releve_imap
    from .sauvegardes import sauvegarder_base
    limite = maximum if maximum is not None else reglages.obtenir("inbox", "max_per_run")
    if limite < 1:
        return _erreur("invalid_value", "--max doit être un entier supérieur ou égal à 1.")
    taille_max = reglages.obtenir("inbox", "max_mail_size") * 1024
    apres = reglages.obtenir("inbox", "imap_after")
    dossier = reglages.obtenir("inbox", "imap_folder").strip() or "INBOX"
    classe = reglages.obtenir("inbox", "imap_done_folder").strip()
    if apres == "move" and not classe:
        return _erreur("invalid_value", "imap_after = move demande [inbox] imap_done_folder.")

    creees, doublons, refuses, apercu = [], 0, [], []
    traites, lus_seulement = [], []
    etat = {"messages": 0, "restants": 0, "hook": 0, "sauvegarde": False}
    erreur = None

    def sauver():
        if creees and not etat["sauvegarde"]:
            sauvegarder_base()                   # une seule sauvegarde pour toute la relève : `undo` l'annule d'un coup
            etat["sauvegarde"] = True

    try:
        with releve_imap.Releve(lecture_seule=dry_run) as r:
            r.selectionner(dossier)
            uids = r.non_lus()
            lot = uids[:limite]
            etat["messages"], etat["restants"] = len(lot), len(uids) - len(lot)
            tailles = r.tailles(lot)
            for uid in lot:
                if tailles.get(uid, 0) > taille_max:
                    refuses.append({"uid": uid, "raison": "message_too_large", "message": f"plus de {taille_max // 1024} Kio ([inbox] max_mail_size)"})
                    lus_seulement.append(uid)
                    continue
                octets = r.lire(uid)
                if len(octets) > taille_max:
                    refuses.append({"uid": uid, "raison": "message_too_large", "message": f"plus de {taille_max // 1024} Kio ([inbox] max_mail_size)"})
                    lus_seulement.append(uid)
                    continue
                try:
                    message, texte, cle = _examiner_courriel(octets)
                except _Refus as ref:
                    refuses.append({"uid": uid, "raison": ref.code, "message": str(ref)})
                    lus_seulement.append(uid)
                    continue
                if courriel.deja_vu(cle):
                    doublons += 1
                    traites.append(uid)
                    continue
                if dry_run:
                    apercu.append(courriel.titre(message, texte)[0])
                    continue
                ok, identifiant = _creer_courriel(message, texte, litteral, False, "json", sauvegarde=False)
                if identifiant:
                    courriel.noter_vu(cle)
                    creees.append((identifiant, courriel.titre(message, texte)[0]))
                    traites.append(uid)
                else:                            # un hook before_add a refusé la tâche : le message n'est pas retenté
                    etat["hook"] += 1
                    lus_seulement.append(uid)
            if not dry_run:
                sauver()
                try:
                    if apres == "delete":
                        r.marquer_lu(lus_seulement)
                        if not r.supprimer(traites) and fmt != "json":
                            print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Le serveur n'a pas UIDPLUS : les messages sont marqués supprimés "
                                  f"mais pas expurgés.", file=sys.stderr)
                    elif apres == "move":
                        r.marquer_lu(lus_seulement)
                        if traites:
                            r.creer_dossier(classe)
                            r.deplacer(traites, classe)
                    else:
                        r.marquer_lu(traites + lus_seulement)
                except releve_imap.ErreurImap as e:
                    erreur = f"{e} Les tâches sont créées ; les messages restants seront reconnus (doublons) au prochain passage."
    except releve_imap.ErreurImap as e:
        erreur = str(e)
    finally:
        sauver()
    if creees:
        journal.definir_commande("add")          # hooks, webhook et journal : autant d'`add` que de tâches créées
    journal.noter(via="inbox", messages=etat["messages"], refuses=len(refuses))
    for ref in refuses:
        journal.informer("inbox_mail_refused", raison=ref["raison"], uid=ref["uid"])
    enrichissement = _enrichir_releve([i for i, _ in creees], enrichir) if creees and not dry_run else None

    if fmt == "json":
        print(json.dumps({"dry_run": dry_run, "messages": etat["messages"], "restants": etat["restants"],
                          "creees": [{"id": i, "titre": t} for i, t in creees], "apercu": apercu, "doublons": doublons,
                          "refuses": refuses, "erreur": erreur, "enrichissement": enrichissement}, indent=2, ensure_ascii=False))
    else:
        _resume_releve(etat, creees, apercu, doublons, refuses, dry_run)
        if enrichissement is not None:
            from . import ia
            if "erreur" in enrichissement:
                print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} Enrichissement impossible : {enrichissement['erreur']}", file=sys.stderr)
            else:
                ia.afficher(enrichissement, "text")
    if erreur:
        return _erreur("imap_error", erreur)
    return etat["hook"] == 0


def _enrichir_releve(ids, demande):
    """Enrichit les tâches que la relève vient de créer ; None si ce n'est pas demandé, {"erreur": …} si c'est impossible."""
    from . import ia
    if demande is None:                                  # pas d'option : le réglage, et seulement si l'IA est activée
        if not (reglages.obtenir("ai", "enrich_on_fetch") and reglages.obtenir("ai", "enabled")):
            return None
    elif not demande:
        return None
    try:
        bilan = ia.enrichir(ids, releve=True)
    except ia.ErreurConfig as e:
        journal.informer("ai_unavailable", raison=str(e)[:120])
        return {"erreur": str(e)}
    for x in bilan["echecs"]:
        journal.informer("ai_failed", id=x["id"][:8], raison=x["raison"])
    if (bilan.get("usage") or {}).get("appels"):
        from . import ia_usage
        ia_usage.avertir_budget()
    return bilan


def _resume_releve(etat, creees, apercu, doublons, refuses, dry_run):
    pale = couleurs.CLR_DIM
    if not etat["messages"]:
        print(f" {pale}📥 Aucun message non lu.{couleurs.CLR_RESET}")
        return
    if dry_run:
        print(f" 🔍 Simulation : {len(apercu)} tâche(s) seraient créées sur {etat['messages']} message(s) non lu(s), rien n'est modifié.")
        for titre in apercu[:10]:
            print(f"    {pale}•{couleurs.CLR_RESET} {titre}")
    elif creees:
        print(f" 📥 {len(creees)} tâche(s) ajoutée(s) à la boîte (#{tag()}) depuis {etat['messages']} message(s) {pale}→ todo inbox list{couleurs.CLR_RESET}")
        for identifiant, titre in creees[:10]:
            print(f"    {pale}•{couleurs.CLR_RESET} {titre} {pale}(id: {identifiant[:8]}){couleurs.CLR_RESET}")
        if len(creees) > 10:
            print(f"    {pale}… et {len(creees) - 10} autre(s){couleurs.CLR_RESET}")
    else:
        print(f" {pale}📥 Rien à ajouter ({etat['messages']} message(s) examiné(s)).{couleurs.CLR_RESET}")
    if doublons:
        print(f"    {pale}{doublons} message(s) déjà reçu(s) (même Message-ID) : ignoré(s).{couleurs.CLR_RESET}")
    for ref in refuses[:10]:
        print(f"    {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} message {ref['uid']} refusé : {ref['message']}")
    if len(refuses) > 10:
        print(f"    {pale}… et {len(refuses) - 10} autre(s) refus{couleurs.CLR_RESET}")
    if etat["restants"]:
        print(f"    {pale}{etat['restants']} message(s) non lu(s) restent pour le prochain passage ([inbox] max_per_run, ou --max).{couleurs.CLR_RESET}")
    if etat["hook"]:
        print(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} {etat['hook']} message(s) refusé(s) par un hook.", file=sys.stderr)
