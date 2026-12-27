"""Interface web de todo-cli : pages Jinja + Bootstrap servies par le serveur Flask de `todo serve`.

Comme l'API, l'interface ne touche pas à la base : chaque action lance le CLI (voir serveur.Moteur), avec les mêmes verrous,
hooks, journal et `undo`.

Sécurité : connexion par le jeton du serveur (formulaire) -> cookie de session signé (HttpOnly, SameSite=Lax, 12 h) dont la clé
dérive du jeton (changer le jeton déconnecte tout le monde) ; jeton CSRF sur chaque formulaire POST ; échappement automatique de
Jinja ; en-têtes CSP (aucun script en ligne), X-Frame-Options, Cache-Control: no-store ; redirections `next` limitées au site.
"""
import concurrent.futures
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from urllib.parse import quote

from . import boite, changements, etapes, pieces_jointes, reglages, sources, texte_riche, web_dates, web_graphiques
from .etat_systeme import hote_seul
from .serveur import PREFIXE, ErreurApi, _RE_ID, etag_de, options_ajout, options_capture, options_modification

_TRIS = ("alpha", "status", "priority", "due")
_PRIORITES = ("low", "medium", "high")
_ACTIONS = ("done", "undone", "start", "unstart", "pause", "resume", "cancel", "postpone", "move")
_MESSAGES = {"done": "Tâche terminée.", "undone": "Tâche rouverte.", "start": "Tâche démarrée.",
             "pause": "Tâche suspendue.", "resume": "Tâche reprise.", "cancel": "Tâche annulée.",
             "time_log": "Temps noté.", "time_remove": "Entrée du temps supprimée.", "remaining": "Reste à faire enregistré.",
             "unstart": "Démarrage annulé.", "postpone": "Échéance reportée.", "move": "Tâche déplacée.",
             "delete": "Tâche supprimée.", "edit": "Tâche modifiée.", "add": "Tâche ajoutée.", "note": "Note ajoutée.",
             "note_edit": "Note modifiée.", "note_delete": "Note supprimée.",
             "clear": "Tâche marquée comme triée.", "step_add": "Étape(s) ajoutée(s).", "step_done": "Étape cochée.",
             "step_undone": "Étape décochée.", "step_edit": "Étape modifiée.", "step_move": "Étape déplacée.",
             "step_remove": "Étape supprimée.", "restore": "Tâche remise dans la liste.",
             "purge": "Tâche supprimée définitivement de l'archive.", "revert": "Version restaurée.",
             "attach_add": "Pièce jointe ajoutée.", "attach_remove": "Pièce jointe retirée.",
             "after": "Dépendances modifiées."}
# Actions qu'on peut annuler depuis le message qui les confirme (bouton « Annuler », POST /undo) : toutes les écritures
# d'un seul projet. Pas `move` (deux projets touchés, `undo` n'en rétablirait qu'un) ni `purge` (présentée comme définitive).
_ANNULABLES = {"done", "undone", "start", "unstart", "pause", "resume", "cancel", "time_log", "time_remove", "remaining", "postpone", "delete", "edit", "add", "note", "clear", "restore",
               "note_edit", "note_delete", "revert", "capture", "step_add", "step_done", "step_undone", "step_edit", "step_move", "step_remove",
               # pièces jointes : un fichier retiré va à la corbeille, d'où `undo` le reprend (pieces_jointes.py)
               "attach_add", "attach_remove", "after"}
# Actions groupées (cases à cocher des listes) : une seule commande pour toutes les tâches cochées, donc une seule
# sauvegarde et un seul « Annuler ». Valeur : (commande, options fixes, accord au singulier, au pluriel).
_ACTIONS_LOT = {
    "done": (["done"], ["-y"], "terminée", "terminées"),
    "undone": (["task", "undone"], ["-y"], "rouverte", "rouvertes"),
    "start": (["task", "start"], ["-y"], "démarrée", "démarrées"),
    "unstart": (["task", "unstart"], ["-y"], "remise à faire", "remises à faire"),
    "pause": (["task", "pause"], ["-y"], "suspendue", "suspendues"),
    "resume": (["task", "resume"], ["-y"], "reprise", "reprises"),
    "cancel": (["task", "cancel"], ["-y"], "annulée", "annulées"),
    "postpone": (["task", "postpone"], ["-y"], "reportée", "reportées"),
    "prio": (["task", "edit"], ["-y"], "modifiée", "modifiées"),
    "add_tag": (["task", "edit"], ["-y"], "modifiée", "modifiées"),
    "remove_tag": (["task", "edit"], ["-y"], "modifiée", "modifiées"),
    "move": (["task", "move"], ["-y"], "déplacée", "déplacées"),
    "remove": (["task", "remove"], ["-y"], "supprimée", "supprimées"),
    "clear": (["inbox", "clear"], [], "marquée comme triée", "marquées comme triées"),
}
MAX_LOT = 500                                         # tâches cochées au plus par envoi
# Types d'entrées du journal des changements, pour la page « Système » (le code brut s'affiche pour les autres)
_LIBELLES_CHANGEMENTS = {
    "add": "création", "edit": "modification", "done": "terminée", "reopen": "rouverte", "remove": "suppression",
    "start": "démarrée", "stop": "arrêtée", "postpone": "reportée", "note": "note", "move": "déplacée", "deleted": "supprimée",
    "archive": "archivée", "unarchive": "désarchivée", "attachment_add": "pièce jointe ajoutée", "attachment_remove": "pièce jointe retirée",
    "step_add": "étape ajoutée", "step_done": "étape cochée", "step_undone": "étape décochée", "step_edit": "étape modifiée",
    "step_move": "étape déplacée", "step_remove": "étape retirée", "undo": "annulation", "resync": "relecture complète",
    "sync": "synchronisation", "restore": "restauration", "revert": "version restaurée", "import": "import",
}


def _etat(t):
    """État fin d'une tâche lue par le CLI (`etat`, 4.60.0) ; déduit pour une réponse qui ne l'aurait pas."""
    return t.get("etat") or ("done" if t.get("statut") == "TERMINE" else "doing" if t.get("demarree") else "todo")


def _depuis(secondes):
    """« il y a 3 h 12 min » (durée depuis le lancement du serveur)."""
    minutes, _ = divmod(int(secondes), 60)
    heures, minutes = divmod(minutes, 60)
    jours, heures = divmod(heures, 24)
    if jours:
        return f"il y a {jours} j {heures} h"
    if heures:
        return f"il y a {heures} h {minutes:02d} min"
    return f"il y a {minutes} min" if minutes else "il y a moins d'une minute"


APERCU_LIGNES_MAX = 20     # aperçu de la zone de capture : les 20 premières tâches


_RE_TELEVERSEMENT = re.compile(r"^/tasks/[^/]+/attachments$")


def _disposition(nom):
    """En-tête Content-Disposition d'un téléchargement : nom ASCII de repli, et le vrai nom en UTF-8 (RFC 6266)."""
    repli = "".join(c for c in nom if 32 <= ord(c) < 127 and c not in '"\\;') or "piece"
    return f"attachment; filename=\"{repli}\"; filename*=UTF-8''{quote(nom, safe='')}"


_GESTES_ETAPE = {"done": "step_done", "undone": "step_undone", "edit": "step_edit", "move": "step_move", "remove": "step_remove"}
# Tout vient du serveur lui-même (Bootstrap et polices dans static/vendor/ depuis 4.37.0) : aucune origine extérieure.
_CSP = ("default-src 'none'; style-src 'self'; script-src 'self'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'")
_RE_VUE = re.compile(r"^[\w.-]{1,64}$")
DELAI_SYNCHRO = 300                                  # secondes : une synchronisation peut être longue (plusieurs lots)
_RE_ANCIENNETE = re.compile(r"^\d{1,4}[dwmy]$")
_TRIS_ARCHIVE = ("done", "archived", "alpha", "priority")


def _lignes(texte):
    """Une étape par ligne (lignes vides ignorées)."""
    return [ligne.strip() for ligne in (texte or "").splitlines() if ligne.strip()]


def _csv(texte):
    return [t.strip() for t in (texte or "").split(",") if t.strip()]


def adresse_sure(cible, defaut="/"):
    """`next` n'est suivi que s'il désigne une page de ce site (pas d'URL absolue, ni `//hote`, ni antislash)."""
    if cible and cible.startswith("/") and not cible.startswith("//") and "\\" not in cible and "\n" not in cible:
        return cible
    return defaut


PARALLELE = 3                       # appels au CLI en même temps pour une page : le fil de la requête + 2 fils du pool
DUREE_SECURITE = 300                # secondes : au-delà, le menu est relu même si aucun indice n'a bougé (filet de sécurité)
# Pages sans menu de navigation : rien à préparer d'avance
_SANS_NAVIGATION = ("/api/", "/static/", "/events", "/quick-entry", "/favicon", "/login", "/logout")


# Pages qui lisent elles-mêmes ce que le menu affiche : leur lecture remplit le cache, le menu ne la refait pas (4.51.0)
_LECTURES_PARTAGEES = {"page_boite": ("a_trier",), "page_vues": ("vues",), "page_projets": ("projets",)}


def etat_fichier(chemin):
    """(date de modification, taille) d'un fichier ou d'un dossier, None s'il n'existe pas : un `stat`, sans lancer le CLI."""
    try:
        st = os.stat(chemin)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def signature(dossier):
    """Indice bon marché qui change à chaque écriture dans le projet, sans lancer le CLI : la dernière séquence du journal
    des changements ; si le journal est désactivé (`[changes] enabled = false`), la date et la taille des fichiers de la base."""
    if reglages.obtenir("changes", "enabled"):
        return ("seq", changements.derniere_sequence(dossier))
    try:
        return ("stat", tuple(sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in os.scandir(dossier)
                                     if e.name.startswith("todo_") and e.is_file())))
    except OSError:
        return ("stat", None)


def enregistrer(app, moteur, token):
    from flask import abort, flash, g, make_response, redirect, render_template, request, session, url_for
    from markupsafe import Markup
    from . import config

    app.secret_key = hmac.new(token.encode(), b"todo-web-session", hashlib.sha256).digest()
    web_dates.enregistrer(app)
    app.config.update(SESSION_COOKIE_NAME="todo_session", SESSION_COOKIE_SAMESITE="Lax",
                      PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=12))
    # Cache du menu : chaque entrée garde l'indice disque pris avant sa lecture, sans lancer le CLI (4.49.0, 4.51.0) :
    # - `projets` : dossier projects/, fichier de configuration, signature et projet.json de chaque projet (`signatures`) ;
    # - `("vues", projet)` : views.json du projet (`signature_vues`) ;
    # - `("a_trier", projet)` : dernière séquence du journal, ou fichiers de la base (`signature`).
    # Tant que rien ne bouge sur le disque, le menu ne coûte aucun appel ; DUREE_SECURITE borne l'âge des deux premières.
    cache = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=PARALLELE - 1, thread_name_prefix="todo-web")

    def dans_le_pool(fonction):
        """Soumet une lecture au pool ; sa durée est comptée dans la requête en cours (Server-Timing, journal)."""
        mesures = getattr(moteur.contexte, "mesures", None)

        def lancer():
            moteur.contexte.mesures = mesures
            try:
                return fonction()
            finally:
                moteur.contexte.mesures = None
        return pool.submit(lancer)

    def en_parallele(*fonctions):
        """Lectures lancées en même temps (la première dans le fil de la requête, les autres dans le pool) ; leurs
        résultats dans l'ordre. Une exception est relevée après la fin de toutes, pour ne rien laisser tourner."""
        futurs = [dans_le_pool(f) for f in fonctions[1:]]
        resultats, erreur = [], None
        for fonction in [fonctions[0], *futurs]:
            try:
                resultats.append(fonction() if callable(fonction) else fonction.result())
            except Exception as e:                                         # noqa: BLE001 (relevée plus bas)
                resultats.append(None)
                erreur = erreur or e
        if erreur is not None:
            raise erreur
        return resultats

    # ------------------------------------------------------------------ outils
    def projet_actif():
        nom = session.get("projet")
        return nom if nom and config._MOTIF_PROJET.match(nom) else None

    def etat_synchro(dossier):
        """Dernière synchronisation du projet (liaisons, âge lisible, alerte `[sync] stale_after`), ou None s'il n'a jamais été synchronisé."""
        from . import rappel
        if not dossier:
            return None
        try:
            sync = rappel.synchronisation(dossier=dossier)
        except (OSError, ValueError):
            return None
        if sync:
            sync["depuis"] = rappel.duree_ecoulee(sync["heures"]) if sync["heures"] is not None else None
            for lien in sync["liens"]:
                lien["quand"] = lien["derniere"].replace("T", " ")[:16] if lien.get("derniere") else None
        return sync

    def dossier_de(projet, projets):
        """Dossier du projet (actif si `projet` est None) d'après la liste des projets, ou None."""
        if not projets:
            return None
        courant = projet or projets.get("courant", "")
        return next((p.get("dossier") for p in projets.get("projets", []) if p.get("projet") == courant), None)

    def signatures(projets):
        """Indice de la liste des projets : dossier `projects/` (création, renommage, suppression), fichier de configuration
        (projet courant), et pour chaque projet sa `signature` (compteurs) et son `projet.json` (description)."""
        racine = dossier_de("default", projets)
        return (etat_fichier(os.path.join(racine, config._SOUS_DOSSIER)) if racine else None,
                etat_fichier(reglages.chemin_config()),
                tuple((p["projet"], signature(p["dossier"]), etat_fichier(os.path.join(p["dossier"], config._FICHIERS["PROJECT_FILE"])))
                      for p in projets.get("projets", []) if p.get("dossier")))

    def signature_vues(projet, projets):
        """Indice des vues d'un projet : son fichier `views.json` ; None si le dossier du projet n'est pas encore connu."""
        dossier = dossier_de(projet, projets)
        return ("vues", etat_fichier(os.path.join(dossier, config._FICHIERS["VIEWS_FILE"]))) if dossier else None

    # Lectures du menu. Chacune prend son indice AVANT de lancer le CLI : une écriture pendant la lecture périme l'entrée,
    # jamais l'inverse. Les pages qui affichent la même chose les appellent aussi (_LECTURES_PARTAGEES).
    def lire_projets():
        avant = cache.get("projets")
        cle = signatures(avant[1]) if avant else None
        valeur = moteur.json(["project", "list"])
        cache["projets"] = (time.monotonic(), valeur, cle if cle is not None else signatures(valeur))
        return valeur

    def lire_vues(projet):
        p = cache.get("projets")
        cle = signature_vues(projet, p[1] if p else None)
        valeur = moteur.json(["view", "list"], projet).get("vues", [])
        cache[("vues", projet)] = (cle, valeur)
        return valeur

    def lire_boite(projet):
        p = cache.get("projets")
        dossier = dossier_de(projet, p[1] if p else None)
        cle = signature(dossier) if dossier else None
        taches = moteur.json(["inbox", "list"], projet)
        cache[("a_trier", projet)] = (cle, len(taches))
        return taches

    def sans_erreur(fonction, *args):
        """Une lecture du menu qui échoue laisse le menu tel qu'il était (ou vide) : jamais d'erreur de page pour lui."""
        def lancer():
            try:
                fonction(*args)
            except (ErreurApi, AttributeError, TypeError, KeyError):
                pass
        return lancer

    def lectures_navigation(projet, sauf=()):
        """Lectures du menu dont l'indice a bougé (ou plus vieilles que DUREE_SECURITE) : fonctions sans contexte Flask.
        `sauf` : celles que la page fera elle-même."""
        maintenant, lectures = time.monotonic(), []
        p = cache.get("projets")
        projets = p[1] if p else None
        if "projets" not in sauf and not (p and maintenant - p[0] < DUREE_SECURITE and p[2] == signatures(p[1])):
            lectures.append(sans_erreur(lire_projets))
        v = cache.get(("vues", projet))
        if "vues" not in sauf and not (v and v[0] is not None and p and maintenant - p[0] < DUREE_SECURITE
                                       and v[0] == signature_vues(projet, projets)):
            lectures.append(sans_erreur(lire_vues, projet))
        dossier = dossier_de(projet, projets)
        a = cache.get(("a_trier", projet))
        if "a_trier" not in sauf and not (a and dossier and a[0] == signature(dossier)):
            lectures.append(sans_erreur(lire_boite, projet))
        return lectures

    def navigation():
        if g.get("nav") is not None:
            return g.nav
        projet = projet_actif()
        futurs = g.pop("nav_futurs", None)
        if futurs is not None:                               # préparées au début de la requête (prechauffer)
            for f in futurs:
                f.result()
        else:
            lectures = lectures_navigation(projet)
            if lectures:
                en_parallele(*lectures)
        p, v, a = cache.get("projets"), cache.get(("vues", projet)), cache.get(("a_trier", projet))
        projets = p[1] if p else {"courant": "", "projets": []}
        courant = projet or projets.get("courant", "")
        g.nav = {"projets": projets.get("projets", []), "courant": courant, "vues": v[1] if v else [],
                 "a_trier": a[1] if a else 0, "synchro": etat_synchro(dossier_de(projet, projets))}
        return g.nav

    def jeton_csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    def identifiant(valeur):
        if not _RE_ID.match(valeur):
            raise ErreurApi(404, "unknown_id", "Tâche introuvable.")
        return valeur

    def page_erreur(statut, message):
        return make_response(render_template("erreur.html", statut=statut, message=message), statut)

    app.extensions["todo_page_erreur"] = page_erreur

    @app.context_processor
    def contexte():
        return {"csrf_token": jeton_csrf, "nav": navigation, "aujourdhui": datetime.date.today().isoformat(),
                "annulation": annulation_possible(),
                # choix d'affichage ([web] theme, density) : lus à chaque page, appliqués par <html> et <body>
                "theme": reglages.obtenir("web", "theme"), "densite": reglages.obtenir("web", "density"),
                "source_libelle": sources.libelle, "taille_lisible": pieces_jointes.taille_lisible, "connecte": bool(session.get("ok")), "chemin": request.full_path.rstrip("?"), "version": __import__("todo_cli").__version__}

    # ------------------------------------------------------------------ annulation (« Annuler » dans le message)
    def annulation_possible():
        """Le bouton « Annuler » suppose le journal des changements (`[changes] enabled`) : sans lui, rien ne garantit
        que la dernière modification est bien celle qu'on annule, et les confirmations restent."""
        return bool(reglages.obtenir("changes", "enabled"))

    def derniere_seq():
        """Numéro de la dernière entrée du journal des changements du projet actif, ou None s'il ne se lit pas.

        Lu directement dans `changes.jsonl` (4.49.0), comme le fait déjà `GET /changes` : un appel au CLI de moins par action."""
        projet = projet_actif()
        p = cache.get("projets")
        dossier = dossier_de(projet, p[1] if p else None)
        try:
            if not dossier:
                dossier = moteur.json(["project", "current"], projet)["dossier"]
        except (ErreurApi, KeyError, TypeError):
            return None
        return changements.derniere_sequence(dossier)

    def noter_annulable():
        """Appelée sous le verrou d'écriture, juste après une écriture réussie : retient où en est le journal, pour
        que « Annuler » vérifie plus tard que rien d'autre n'a changé depuis (autre onglet, CLI, TUI, synchronisation)."""
        if g.get("annulable") and annulation_possible():
            g.seq_apres = derniere_seq()

    def offrir_annulation(message, retablir=False):
        """Message de succès avec un bouton « Annuler » (ou « Rétablir » après une annulation)."""
        if g.get("seq_apres") is None:
            flash(message, "success")
            return
        session["annulable"] = {"projet": projet_actif(), "seq": g.seq_apres, "retablir": retablir}
        flash(message, "retablir" if retablir else "annulable")

    def ecrire(mots, options=(), positionnels=(), id_=None, etag=None, entree=None):
        """Écriture sous le verrou du serveur ; `etag` (champ caché du formulaire) refuse une tâche modifiée entre-temps."""
        with moteur.ecriture:
            if etag and id_:
                if etag_de(moteur.json(["show"], projet_actif(), positionnels=[id_])) != etag:
                    raise ErreurApi(412, "precondition_failed",
                                    "La tâche a été modifiée depuis l'ouverture du formulaire : relisez-la avant de réessayer.")
            resultat = moteur.ecrire(mots, projet_actif(), list(options), list(positionnels), entree=entree)
            noter_annulable()
        oublier(mots)
        return resultat

    def oublier(mots):
        """Après une écriture : seules les vues (hors journal des changements) sont à relire ; projets et boîte suivent la
        signature du projet. Une commande `project …` relit tout."""
        if mots[:1] == ["view"]:
            for cle in [c for c in cache if isinstance(c, tuple) and c[0] == "vues"]:
                cache.pop(cle, None)
        elif mots[:1] == ["project"]:
            cache.clear()

    def ecrire_texte(mots, options, ids):
        """Écriture par une commande sans sortie JSON (archive) : le code de sortie décide ; le message d'erreur est la dernière ligne utile."""
        with moteur.ecriture:
            code, sortie, erreur = moteur.lancer(mots, projet_actif(), list(options), fin=list(ids))
            if code == 0:
                noter_annulable()
        cache.clear()
        if code != 0:
            lignes = [ligne.strip() for ligne in (erreur or sortie).splitlines() if ligne.strip()]
            raise ErreurApi(422, "failed", lignes[-1] if lignes else "L'opération a échoué.")

    def ecrire_projet(mots, nom, *options, suivant=()):
        """Commande `project …` (sortie JSON propre, y compris en cas d'erreur) : retourne l'objet, ou lève l'erreur détaillée."""
        with moteur.ecriture:
            code, sortie, erreur = moteur.lancer(mots, None, list(options), [nom, *suivant])
        cache.clear()
        try:
            objet = json.loads(sortie)
        except ValueError:
            objet = None
        if code == 0 and isinstance(objet, dict):
            return objet
        detail = objet.get("detail") if isinstance(objet, dict) else None
        if not detail:
            lignes = [ligne.strip() for ligne in (erreur or sortie).splitlines() if ligne.strip()]
            detail = lignes[-1] if lignes else "L'opération a échoué."
        raise ErreurApi(422, objet.get("erreur", "failed") if isinstance(objet, dict) else "failed", detail)

    def retour(defaut):
        return redirect(adresse_sure(request.form.get("next"), defaut))

    def tenter(action, fonction, defaut):
        """Exécute une écriture : message de succès ou d'erreur (avec « Annuler » si l'action s'y prête), puis redirection."""
        g.annulable = action in _ANNULABLES
        try:
            resultat = fonction()
        except ErreurApi as e:
            flash(e.message, "info" if e.code == "nothing_to_edit" else "danger")
            return retour(defaut)
        if isinstance(resultat, dict) and resultat.get("count") == 0:
            flash("Rien à faire (déjà dans cet état ?).", "info")
        else:
            offrir_annulation(_MESSAGES[action])
        return retour(defaut)

    def tranche(mots, options, page):
        """Une page de résultats (`[web] page_size`) avec son total ; une page au-delà de la fin devient la dernière."""
        from . import reglages
        taille = reglages.obtenir("web", "page_size")
        page = int(page) if page.isdigit() and int(page) >= 1 else 1
        if taille:
            for _ in range(2):                         # 2e passage : page demandée au-delà de la fin -> dernière page
                debut = (page - 1) * taille + 1
                r = moteur.json(mots, projet_actif(), [*options, f"--limit={taille}", f"--start={debut}", "--with-total"])
                if r["tasks"] or r["total"] == 0:
                    break
                page = (r["total"] - 1) // taille + 1
        else:
            r = moteur.json(mots, projet_actif(), [*options, "--with-total"])
        total = r["total"]
        pages = (total - 1) // taille + 1 if taille and total else 1
        return r["tasks"], {"page": page, "pages": pages, "total": total, "premiere": (page - 1) * taille + 1 if taille else 1,
                            "derniere": (page - 1) * taille + len(r["tasks"]) if taille else total, "params": {}}

    # ------------------------------------------------------------------ garde, en-têtes
    @app.before_request
    def garde():
        chemin = request.path
        if request.method == "POST" and _RE_TELEVERSEMENT.match(chemin):
            # téléversement d'une pièce jointe : la limite est [attachments] max_size (+ 64 Ko pour le reste du formulaire),
            # pas [server] max_body ; avec Flask < 3.1 la limite par requête n'existe pas et max_body s'applique
            try:
                request.max_content_length = reglages.obtenir("attachments", "max_size") * 1024 * 1024 + 65536
            except AttributeError:
                pass
        if chemin.startswith(PREFIXE) or chemin.startswith("/static/") or chemin == "/favicon.ico":
            return None
        if request.method == "POST":
            voulu, fourni = session.get("csrf", ""), request.form.get("csrf", "")
            if not voulu or not hmac.compare_digest(voulu.encode(), fourni.encode()):
                return page_erreur(400, "Formulaire expiré ou invalide (jeton CSRF) : rechargez la page et recommencez.")
        if chemin == "/login" or session.get("ok"):
            return None
        return redirect(url_for("connexion", next=request.full_path.rstrip("?")))

    @app.before_request
    def prechauffer():
        """Page affichée (GET, session ouverte) : les lectures du menu dont le cache est périmé partent tout de suite dans le
        pool, pendant que la page fait sa propre lecture ; `navigation()` n'a plus qu'à les attendre."""
        if request.method != "GET" or not session.get("ok") or request.path.startswith(_SANS_NAVIGATION) or "/attachments/" in request.path:
            return None
        lectures = lectures_navigation(projet_actif(), _LECTURES_PARTAGEES.get(request.endpoint, ()))
        if lectures:
            g.nav_futurs = [dans_le_pool(f) for f in lectures]
        return None

    @app.get("/favicon.ico")
    def favicon():
        """Icône d'onglet pour les navigateurs qui la demandent à la racine (les pages la déclarent en SVG)."""
        return app.send_static_file("favicon-32.png")

    @app.after_request
    def entetes(reponse):
        if not request.path.startswith(PREFIXE):
            reponse.headers["Content-Security-Policy"] = _CSP
            reponse.headers["X-Frame-Options"] = "DENY"
            reponse.headers["X-Content-Type-Options"] = "nosniff"
            reponse.headers["Referrer-Policy"] = "same-origin"
            if request.path.startswith("/static/vendor/"):
                # dossiers versionnés (bootstrap-5.3.3/…) : le contenu d'une adresse ne change jamais
                reponse.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif not request.path.startswith("/static/"):
                reponse.headers["Cache-Control"] = "no-store"
        return reponse

    @app.get("/events")
    def evenements():
        """Flux SSE (session) : un événement `change` par modification du projet affiché ; la page de liste s'en sert pour proposer d'actualiser."""
        return app.extensions["todo_ouvrir_flux"](projet_actif())

    # ------------------------------------------------------------------ connexion
    def _compter_refus(raison):
        m = app.extensions.get("todo_metriques")
        if m is not None:
            m.refus.inc(raison)

    @app.route("/login", methods=["GET", "POST"])
    def connexion():
        if request.method == "POST":
            limiteur = app.extensions.get("todo_limiteur")
            ip = request.remote_addr or "?"
            echecs = 0
            if limiteur is not None:
                echecs, reste = limiteur.etat(ip)
                if reste:                                # bloquée : le jeton n'est même pas comparé
                    _compter_refus("too_many_attempts")
                    minutes = max(1, (reste + 59) // 60)
                    flash(f"Trop d'essais depuis cette adresse : réessayez dans {minutes} min.", "danger")
                    r = make_response(render_template("login.html", suivant=request.form.get("next", "")), 429)
                    r.headers["Retry-After"] = str(reste)
                    return r
            if hmac.compare_digest(request.form.get("jeton", "").encode(), token.encode()):
                if echecs and limiteur is not None:
                    limiteur.succes(ip)
                suite = adresse_sure(request.form.get("next"))
                session.clear()
                session.permanent = True
                session["ok"] = True
                jeton_csrf()
                return redirect(suite)
            _compter_refus("web_login")
            echecs = limiteur.echec(ip) if limiteur is not None else 0
            if echecs and echecs == limiteur.limite and app.extensions.get("todo_metriques") is not None:
                app.extensions["todo_metriques"].blocages.inc()
            if not echecs:
                time.sleep(1)                            # sans Redis : ralentit les essais en rafale (avec Redis : compté, pas d'attente)
            flash("Jeton invalide.", "danger")
            return make_response(render_template("login.html", suivant=request.form.get("next", "")), 401)
        return render_template("login.html", suivant=request.args.get("next", ""))

    @app.post("/logout")
    def deconnexion():
        session.clear()
        return redirect(url_for("connexion"))

    @app.post("/project")
    def changer_projet():
        nom = request.form.get("projet", "")
        if nom and not config._MOTIF_PROJET.match(nom):
            flash("Nom de projet invalide.", "danger")
        elif nom:
            session["projet"] = nom
        else:
            session.pop("projet", None)
        return redirect(url_for("accueil"))

    # ------------------------------------------------------------------ synchronisation
    def resume_synchro(url, objet):
        """Une phrase lisible à partir du bilan JSON de `sync --pull --push`."""
        tire, pousse = objet.get("pull") or {}, objet.get("push") or {}
        recu = sum(tire.get(k, 0) for k in ("ajoutees", "mises_a_jour", "supprimees", "archivees"))
        morceaux = []
        if tire:
            morceaux.append(f"↓ {recu} modification{'s' if recu > 1 else ''} reçue{'s' if recu > 1 else ''}")
        if pousse:
            envoyees = pousse.get("envoyees", 0)
            morceaux.append(f"↑ {envoyees} tâche{'s' if envoyees > 1 else ''} envoyée{'s' if envoyees > 1 else ''}")
        ecrasees = [*tire.get("ecrasees", []), *pousse.get("ecrasees", [])]
        texte = f"Synchronisation avec {url} : " + (", ".join(morceaux) or "rien à échanger") + "."
        if ecrasees:
            titres = " ; ".join(f"« {e.get('titre', '?')} » ({'version locale' if e.get('perdante') == 'locale' else 'version de la référence'} remplacée)"
                                for e in ecrasees[:5])
            texte += f" {len(ecrasees)} version{'s' if len(ecrasees) > 1 else ''} remplacée{'s' if len(ecrasees) > 1 else ''} : {titres}{' …' if len(ecrasees) > 5 else ''}."
        return texte

    @app.get("/sync")
    def page_synchro():
        return render_template("synchro.html", synchro=navigation()["synchro"])

    @app.post("/sync/run")
    def form_synchroniser():
        """Synchronise (pull puis push) avec une liaison déjà enregistrée du projet affiché ; une adresse inconnue est refusée."""
        liens = (navigation()["synchro"] or {}).get("liens", [])
        url = request.form.get("url", "")
        choisis = [lien for lien in liens if lien["url"] == url] if url else liens
        if not choisis:
            flash("Liaison de synchronisation inconnue pour ce projet.", "danger")
            return redirect(url_for("page_synchro"))
        for lien in choisis:
            options = [f"--pull={lien['url']}", f"--push={lien['url']}", f"--remote-project={lien['projet']}"]
            try:
                with moteur.ecriture:
                    code, sortie, erreur = moteur.lancer(["sync"], projet_actif(), options, delai=DELAI_SYNCHRO)
            except ErreurApi as e:
                flash(f"Synchronisation avec {lien['url']} : {e.message}", "danger")
                continue
            finally:
                cache.clear()
            try:
                objet = json.loads(sortie)
            except ValueError:
                objet = None
            if code == 0 and isinstance(objet, dict):
                flash(resume_synchro(lien["url"], objet), "success")
            else:
                detail = objet.get("detail") if isinstance(objet, dict) else None
                if not detail:
                    lignes = [ligne.strip() for ligne in (erreur or sortie).splitlines() if ligne.strip()]
                    detail = lignes[-1] if lignes else "échec"
                flash(f"Synchronisation avec {lien['url']} impossible : {detail}", "danger")
        return retour(url_for("page_synchro"))

    # ------------------------------------------------------------------ projets
    def nom_projet(valeur):
        if not config._MOTIF_PROJET.match(valeur or ""):
            raise ErreurApi(404, "unknown_project", "Projet introuvable.")
        return valeur

    @app.get("/projects")
    def page_projets():
        from . import garde
        r = lire_projets()                                   # remplit aussi le menu (_LECTURES_PARTAGEES)
        for p in r["projets"]:
            p["synchro"] = garde.etats(p["dossier"])
        return render_template("projets.html", projets=r["projets"], actif=projet_actif() or r["courant"])

    @app.post("/projects")
    def form_creer_projet():
        nom = request.form.get("nom", "").strip()
        if not config._MOTIF_PROJET.match(nom):
            flash("Nom invalide : minuscules, chiffres, - et _, 32 caractères au plus, commençant par une lettre ou un chiffre.", "danger")
            return redirect(url_for("page_projets"))
        try:
            ecrire_projet(["project", "create"], nom, f"--description={request.form.get('description', '').strip()}")
        except ErreurApi as e:
            flash(e.message, "danger")
            return redirect(url_for("page_projets"))
        if request.form.get("ouvrir"):
            session["projet"] = nom
            flash(f"Projet « {nom} » créé et ouvert.", "success")
            return redirect(url_for("accueil"))
        flash(f"Projet « {nom} » créé.", "success")
        return redirect(url_for("page_projets"))

    @app.post("/projects/<nom>/describe")
    def form_decrire_projet(nom):
        nom = nom_projet(nom)
        texte = request.form.get("description", "").strip()
        try:
            ecrire_projet(["project", "describe"], nom, *([] if texte else ["--clear"]), suivant=[texte] if texte else [])
        except ErreurApi as e:
            flash(e.message, "danger")
            return redirect(url_for("page_projets"))
        flash(f"Description de « {nom} » {'enregistrée' if texte else 'supprimée'}.", "success")
        return redirect(url_for("page_projets"))

    @app.post("/projects/<nom>/rename")
    def form_renommer_projet(nom):
        ancien, nouveau = nom_projet(nom), request.form.get("nouveau", "").strip()
        if not config._MOTIF_PROJET.match(nouveau):
            flash("Nouveau nom invalide : minuscules, chiffres, - et _, 32 caractères au plus.", "danger")
            return redirect(url_for("page_projets"))
        try:
            ecrire_projet(["project", "rename"], ancien, suivant=[nouveau])
        except ErreurApi as e:
            flash(e.message, "danger")
            return redirect(url_for("page_projets"))
        if session.get("projet") == ancien:
            session["projet"] = nouveau
        flash(f"Projet « {ancien} » renommé en « {nouveau} ». Une liaison de synchronisation existante est conservée.", "success")
        return redirect(url_for("page_projets"))

    @app.post("/projects/<nom>/delete")
    def form_supprimer_projet(nom):
        nom = nom_projet(nom)
        if request.form.get("confirmation", "").strip() != nom:
            flash(f"Suppression annulée : tapez exactement « {nom} » pour confirmer.", "danger")
            return redirect(url_for("page_projets"))
        try:
            ecrire_projet(["project", "delete"], nom, "-y", "--force")
        except ErreurApi as e:
            flash(e.message, "danger")
            return redirect(url_for("page_projets"))
        if session.get("projet") == nom:
            session.pop("projet", None)
        flash(f"Projet « {nom} » supprimé (déplacé dans la corbeille du dossier de données ; rien n'est supprimé sur les machines synchronisées).", "success")
        return redirect(url_for("page_projets"))

    # ------------------------------------------------------------------ lecture
    @app.get("/")
    def accueil():
        statut = request.args.get("status", "todo")
        tri = request.args.get("sort", "")
        priorite = request.args.get("prio", "")
        options = []
        if statut in ("todo", "done"):
            options.append(f"--status={statut}")
        elif statut in ("doing", "paused", "cancelled"):      # états fins (4.63.0)
            options.append(f"--state={statut}")
        elif statut == "waiting":           # tâches masquées jusqu'à leur date de début (`--wait`)
            options += ["--status=todo", "--waiting"]
        elif statut in ("blocked", "ready"):  # à faire qui attendent une dépendance (`--after`), ou qui n'en attendent aucune
            options += ["--status=todo", f"--{statut}"]
        if request.args.get("q", "").strip():
            options.append(f"--search={request.args['q'].strip()}")
        if request.args.get("tag", "").strip():
            options.append(f"--tag={request.args['tag'].strip()}")
        if tri in _TRIS:
            options.append(f"--sort={tri}")
        if priorite in _PRIORITES:
            options.append(f"--prio={priorite}")
        taches, pagination = tranche(["list"], options, request.args.get("page", "1"))
        filtres = {"status": statut, "sort": tri, "prio": priorite, "q": request.args.get("q", ""), "tag": request.args.get("tag", "")}
        pagination["params"] = {k: v for k, v in filtres.items() if v}
        return render_template("index.html", taches=taches, filtres=filtres, pagination=pagination)

    @app.get("/board")
    def page_tableau():
        """Tableau (kanban) : À faire / En cours (démarrées, `task start`) / Terminé (depuis `[web] board_done_days` jours).

        Lecture seule : chaque carte porte des boutons qui appellent les actions existantes (`form_agir`) ; aucun JavaScript requis.
        Les tâches masquées jusqu'à leur date de début sont absentes, comme dans la liste ; l'ordre est celui de `next`."""
        from . import reglages
        from .prochaine import _rang
        options = ["--limit=0"]
        priorite = request.args.get("prio", "")
        if request.args.get("q", "").strip():
            options.append(f"--search={request.args['q'].strip()}")
        if request.args.get("tag", "").strip():
            options.append(f"--tag={request.args['tag'].strip()}")
        if priorite in _PRIORITES:
            options.append(f"--prio={priorite}")
        jours = reglages.obtenir("web", "board_done_days")
        aujourdhui = datetime.date.today()
        depuis = (aujourdhui - datetime.timedelta(days=jours - 1)).isoformat()      # N jours, aujourd'hui compris
        projet = projet_actif()
        a_faire, termine = en_parallele(lambda: moteur.json(["list"], projet, [*options, "--status=todo"]),
                                        lambda: moteur.json(["list"], projet, [*options, "--state=done", f"--done-after={depuis}"]))

        def ouvertes(etat):
            return sorted((t for t in a_faire if _etat(t) == etat), key=lambda t: _rang(t, aujourdhui))
        # quatre colonnes (4.63.0) : à faire, en cours, suspendues, terminées (les annulées n'y sont pas : liste, `état : annulée`)
        colonnes = [
            {"cle": "todo", "titre": "À faire", "taches": ouvertes("todo")},
            {"cle": "doing", "titre": "En cours", "taches": ouvertes("doing")},
            {"cle": "paused", "titre": "Suspendues", "taches": ouvertes("paused")},
            {"cle": "done", "titre": "Terminé", "taches": sorted(termine, key=lambda t: t.get("date_terminee") or "", reverse=True)},
        ]
        filtres = {"prio": priorite, "q": request.args.get("q", ""), "tag": request.args.get("tag", "")}
        return render_template("board.html", colonnes=colonnes, filtres=filtres, jours=jours)

    @app.get("/tasks/<id_>")
    def detail(id_):
        projet, id_ = projet_actif(), identifiant(id_)
        # dépendances (4.43.0) : titres de celles dont elle dépend, tâches qu'elle bloque, et candidates pour en ajouter ;
        # les deux lectures en même temps (4.49.0)
        tache, toutes = en_parallele(lambda: moteur.json(["show"], projet, positionnels=[id_]),
                                     lambda: moteur.json(["list"], projet, ["--limit=0", "--with-waiting"]))
        par_id = {t["id"]: t for t in toutes if isinstance(t, dict)}
        apres = [par_id.get(d, {"id": d, "titre": d[:8], "statut": "?"}) for d in (tache.get("apres") or [])]
        bloque = [t for t in par_id.values() if tache["id"] in (t.get("apres") or []) and t.get("statut") == "A FAIRE"]
        candidates = sorted((t for t in par_id.values() if t.get("statut") == "A FAIRE" and t["id"] != tache["id"]
                             and t["id"] not in (tache.get("apres") or [])), key=lambda t: t["titre"].lower())
        return render_template("detail.html", t=tache, etag=etag_de(tache), apres=apres, bloque=bloque, candidates=candidates,
                               max_piece=reglages.obtenir("attachments", "max_size"))

    @app.get("/tasks/<id_>/history")
    def page_historique(id_):
        """Versions d'une tâche ; `?version=N` la compare à l'état actuel (la dernière version) et propose de la restaurer."""
        from . import versions as versions_mod
        id_ = identifiant(id_)
        liste = moteur.json(["task", "history"], projet_actif(), positionnels=[id_])["versions"]
        choisie = request.args.get("version", "")
        comparaison = None
        if choisie:
            if not choisie.isdigit() or int(choisie) not in [v["n"] for v in liste]:
                flash("Version inconnue.", "danger")
                return redirect(url_for("page_historique", id_=id_))
            n, actuelle = int(choisie), liste[-1]["n"]
            if n != actuelle:
                projet = projet_actif()
                avant, apres = en_parallele(
                    lambda: moteur.json(["task", "history"], projet, [f"--version={n}"], positionnels=[id_]),
                    lambda: moteur.json(["task", "history"], projet, [f"--version={actuelle}"], positionnels=[id_]))
                comparaison = {"n": n, "date": avant.get("date"), "lignes": versions_mod._lignes_diff(avant["tache"], apres["tache"])}
            else:
                comparaison = {"n": n, "date": liste[-1].get("date"), "lignes": None}
        courante = moteur.json(["show"], projet_actif(), positionnels=[id_])
        return render_template("historique.html", t=courante, etag=etag_de(courante), versions=liste, comparaison=comparaison)

    @app.post("/tasks/<id_>/revert")
    def form_revenir(id_):
        id_ = identifiant(id_)
        f = request.form
        if not f.get("to", "").isdigit() or int(f["to"]) < 1:
            flash("Version inconnue.", "danger")
            return retour(url_for("page_historique", id_=id_))
        return tenter("revert", lambda: ecrire(["task", "revert"], [f"--to={int(f['to'])}"], [id_], id_, f.get("etag")),
                      url_for("detail", id_=id_))

    @app.get("/agenda")
    def page_agenda():
        jours = request.args.get("days", "7")
        jours = int(jours) if jours.isdigit() and 1 <= int(jours) <= 60 else 7
        return render_template("agenda.html", ag=moteur.json(["agenda"], projet_actif(), [f"--days={jours}"]), jours=jours)

    # ------------------------------------------------------------------ aperçu de la saisie rapide (4.45.0)
    @app.get("/quick-entry/preview")
    def apercu_saisie():
        """Fragment HTML sous un champ de saisie : ce que todo comprendra (`todo task parse`), mis à jour pendant la frappe
        par app.js. Modes : `tache` (nouvelle tâche ; `rapide` = case cochée, `garder` = champs remplis à part),
        `capture` (une ligne pour la boîte), `lignes` (zone de capture de la boîte : une ligne = une tâche)."""
        texte = request.args.get("texte", "")[:20000]
        mode = request.args.get("mode", "tache")
        if mode not in ("tache", "capture", "lignes"):
            raise ErreurApi(400, "invalid_parameter", "mode : tache, capture ou lignes")
        litteral = request.args.get("litteral") == "1"
        rapide = mode != "tache" or request.args.get("rapide") == "1"
        garder = [c for c in request.args.get("garder", "").split(",") if c in ("due", "prio", "tags", "repeat")] if mode == "tache" else []
        if mode == "lignes":
            items = boite.lire_lignes(texte)
        else:
            items = [{"titre": texte.strip(), "description": ""}] if texte.strip() else []
        reste = max(0, len(items) - APERCU_LIGNES_MAX)
        items = items[:APERCU_LIGNES_MAX]
        apercus = []
        if items and not litteral:
            resultat = app.extensions["todo_apercu_saisie"]([i["titre"] for i in items], False, mode != "tache", garder)
            apercus = resultat if isinstance(resultat, list) else [resultat]
        avec_etapes = mode == "lignes" and reglages.obtenir("inbox", "steps")
        for a, i in zip(apercus, items):
            # comme `inbox add` : sous une tâche, une ligne `- texte` est une étape ([inbox] steps), le reste la description
            a["description"], a["etapes"] = etapes.extraire_puces(i["description"]) if avec_etapes else (i["description"], [])
            a["trop_long"] = mode != "tache" and len(a["titre"]) > boite.TITRE_MAX
        reponse = make_response(render_template("_apercu_saisie.html", apercus=apercus, mode=mode, rapide=rapide,
                                                litteral=litteral, reste=reste, titre_max=boite.TITRE_MAX))
        reponse.headers["Content-Type"] = "text/html; charset=utf-8"
        return reponse

    # ------------------------------------------------------------------ système (4.44.0)
    def code_en_ligne(texte):
        """Messages du CLI : `commande` devient <code>commande</code>, le reste est échappé."""
        from markupsafe import escape
        return Markup(re.sub(r"`([^`\n]+)`", r"<code>\1</code>", str(escape(texte or ""))))
    app.add_template_filter(code_en_ligne, "code_en_ligne")
    # texte enrichi (4.87.0) : Markdown léger des descriptions, notes, étapes… (texte_riche échappe tout)
    app.add_template_filter(lambda texte: Markup(texte_riche.en_html(texte)), "riche")
    app.add_template_filter(lambda texte: Markup(texte_riche.en_html_ligne(texte)), "riche_ligne")
    app.add_template_global(texte_riche.liens, "liens")
    # états et temps de travail (4.63.0)
    from . import etats as _etats, temps as _temps
    app.add_template_filter(_temps.lisible, "duree")
    app.add_template_filter(_etat, "etat")
    app.add_template_global(lambda t: _etats.delai(t) if t.get("demarree") else None, "delai")
    app.add_template_global(lambda t: _etats.depuis_quand(t, "paused"), "suspendue_depuis")
    app.add_template_global(_temps.depassement, "depassement")

    @app.get("/system")
    def page_systeme():
        """État du système (`admin status`), diagnostic (`admin doctor`, lecture seule) et réglages (`config show`)."""
        projet = projet_actif()
        avec_pieces = request.args.get("pj") == "1"
        etat, (code, sortie, erreur), reglages_ = en_parallele(
            lambda: moteur.json(["admin", "status"], projet),
            lambda: moteur.lancer(["admin", "doctor"], projet, [] if avec_pieces else ["--no-attachments"]),
            lambda: moteur.json(["config", "show"]))
        etat["serveur"] = app.extensions["todo_infos_serveur"]()
        try:
            diagnostic = json.loads(sortie)
        except ValueError:
            diagnostic = {"echec": (erreur or sortie).strip().splitlines()[-1:] or ["Diagnostic impossible."]}
        for r in reglages_.get("reglages", []):
            if r.get("cle") == "hooks.webhook_url" and r.get("valeur"):
                r["valeur"] = hote_seul(str(r["valeur"]))
        modifies = [r for r in reglages_.get("reglages", []) if r.get("origine") != "défaut"]
        sections = {}
        for r in reglages_.get("reglages", []):
            sections.setdefault(r["cle"].split(".", 1)[0], []).append(r)
        return render_template("systeme.html", etat=etat, diag=diagnostic, avec_pieces=avec_pieces, fichier=reglages_,
                               modifies=modifies, sections=sections, synchro=navigation()["synchro"],
                               depuis=_depuis(etat["serveur"]["depuis_secondes"]), libelles_changements=_LIBELLES_CHANGEMENTS)

    @app.post("/system/queues/<file>/flush")
    def form_vider_file(file):
        """« Renvoyer maintenant » une file d'attente : `hooks flush` (webhook) ou `mqtt flush`."""
        if file not in ("webhook", "mqtt"):
            raise ErreurApi(404, "not_found", "File inconnue.")
        mots = ["hooks", "flush"] if file == "webhook" else ["mqtt", "flush"]
        libelle = "du webhook" if file == "webhook" else "MQTT"
        with moteur.ecriture:
            code, sortie, erreur = moteur.lancer(mots, projet_actif(), delai=DELAI_SYNCHRO)
        try:
            objet = json.loads(sortie)
        except ValueError:
            objet = None
        if code == 0 and isinstance(objet, dict):
            if file == "webhook":
                envoyes, restants = objet.get("sent", 0), objet.get("pending", 0)
            else:
                envoyes, restants = objet.get("acked", 0), objet.get("queued", 0)
            flash(f"File {libelle} : {envoyes} envoyé(s), {restants} encore en attente.", "success" if not restants else "warning")
        else:
            lignes = [ligne.strip(" ❌").removeprefix("Erreur :").strip() for ligne in (erreur or sortie).splitlines() if ligne.strip()]
            flash(f"File {libelle} : {lignes[-1] if lignes else 'échec du renvoi.'}", "danger")
        return redirect(url_for("page_systeme") + "#connecteurs")

    @app.get("/stats")
    def page_stats():
        projet = projet_actif()

        def archive():
            try:
                return list(moteur.json(["archive", "list"], projet))
            except ErreurApi:                                # archive vide ou absente
                return []
        # graphiques (4.42.0) : liste (toutes, masquées comprises) + archive, telles que le CLI les donne ; les trois
        # lectures en même temps (4.49.0)
        brut, taches, archivees = en_parallele(lambda: moteur.json(["report", "stats"], projet),
                                               lambda: moteur.json(["list"], projet, ["--limit=0", "--with-waiting"]),
                                               archive)
        taches = list(taches) + archivees
        donnees = web_graphiques.series([t for t in taches if isinstance(t, dict)], datetime.date.today())
        return render_template("stats.html", s={k: v for k, v in brut.items() if not k.startswith("tag.")},
                               tags=sorted(((k[4:], v) for k, v in brut.items() if k.startswith("tag.")), key=lambda x: -x[1]),
                               g=donnees, svg_terminees=Markup(web_graphiques.svg_terminees(donnees)),
                               svg_retard=Markup(web_graphiques.svg_retard(donnees)))

    @app.get("/inbox")
    def page_boite():
        from .boite import tag
        return render_template("inbox.html", taches=lire_boite(projet_actif()), marque=tag())   # remplit aussi le compteur du menu

    @app.get("/views/<nom>")
    def page_vue(nom):
        if not _RE_VUE.match(nom):
            raise ErreurApi(404, "not_found", "Vue inconnue.")
        resultat = moteur.json(["view", "run"], projet_actif(), fin=[nom, "--format=json"])
        liste = resultat if isinstance(resultat, list) and all(isinstance(x, dict) and "titre" in x for x in resultat) else None
        return render_template("vue.html", nom=nom, taches=liste, brut=None if liste is not None else resultat)

    # ------------------------------------------------------------------ gérer les vues (4.43.0)
    # Les vues sont des préférences (views.json, à côté de la base) : `undo` ne les couvre pas, d'où les confirmations.
    @app.get("/views")
    def page_vues():
        return render_template("vues.html", vues=lire_vues(projet_actif()))      # remplit aussi le menu

    @app.post("/views")
    def form_enregistrer_vue():
        """Enregistre les filtres de la liste (`status`, `q`, `tag`, `prio`, `sort`) comme vue : `view save NOM list …`."""
        f = request.form
        nom = f.get("nom", "").strip()
        if not _RE_VUE.match(nom):
            flash("Nom de vue : lettres, chiffres, - et _ seulement.", "danger")
            return retour(url_for("accueil"))
        statut = f.get("status", "todo")
        args = ["list"]
        if statut in ("todo", "done"):         # « all » : sans --status
            args.append(f"--status={statut}")
        elif statut == "waiting":
            args += ["--status=todo", "--waiting"]
        elif statut in ("blocked", "ready"):
            args += ["--status=todo", f"--{statut}"]
        for champ, option in (("q", "--search"), ("tag", "--tag")):
            if f.get(champ, "").strip():
                args.append(f"{option}={f[champ].strip()}")
        if f.get("prio") in _PRIORITES:
            args.append(f"--prio={f['prio']}")
        if f.get("sort", "").strip():
            args.append(f"--sort={f['sort'].strip()}")
        options = ["--replace"] if f.get("remplacer") else []
        try:
            ecrire(["view", "save"], options, [nom, *args])
        except ErreurApi as e:
            flash(e.message + (" Cochez « Remplacer » pour l'écraser." if "existe" in e.message else ""), "danger")
            return retour(url_for("accueil"))
        flash(f"Vue « {nom} » enregistrée.", "success")
        return redirect(url_for("page_vue", nom=nom))

    @app.post("/views/<nom>/rename")
    def form_renommer_vue(nom):
        nouveau = request.form.get("nouveau", "").strip()
        if not _RE_VUE.match(nom) or not _RE_VUE.match(nouveau):
            flash("Nom de vue : lettres, chiffres, - et _ seulement.", "danger")
            return redirect(url_for("page_vues"))
        try:
            ecrire(["view", "rename"], [], [nom, nouveau])
        except ErreurApi as e:
            flash(e.message, "danger")
            return redirect(url_for("page_vues"))
        flash(f"Vue « {nom} » renommée en « {nouveau} ».", "success")
        return redirect(url_for("page_vues"))

    @app.post("/views/<nom>/delete")
    def form_supprimer_vue(nom):
        if not _RE_VUE.match(nom):
            raise ErreurApi(404, "not_found", "Vue inconnue.")
        try:
            ecrire(["view", "remove"], [], [nom])
        except ErreurApi as e:
            flash(e.message, "danger")
            return redirect(url_for("page_vues"))
        flash(f"Vue « {nom} » supprimée.", "success")
        return redirect(url_for("page_vues"))

    # ------------------------------------------------------------------ archive
    def tache_archivee(id_):
        r = moteur.json(["archive", "list"], projet_actif(), [f"--id={identifiant(id_)}"])
        taches = r["tasks"] if isinstance(r, dict) else r
        if not taches:
            raise ErreurApi(404, "unknown_id", "Tâche archivée introuvable.")
        return taches[0]

    @app.get("/archive")
    def page_archive():
        tri = request.args.get("sort", "")
        ancien = request.args.get("older", "").strip()
        options = []
        if request.args.get("q", "").strip():
            options.append(f"--search={request.args['q'].strip()}")
        if request.args.get("tag", "").strip():
            options.append(f"--tag={request.args['tag'].strip()}")
        if tri in _TRIS_ARCHIVE:
            options.append(f"--sort={tri}")
        if _RE_ANCIENNETE.match(ancien):
            options.append(f"--older-than={ancien}")
        else:
            ancien = ""
        taches, pagination = tranche(["archive", "list"], options, request.args.get("page", "1"))
        filtres = {"sort": tri, "older": ancien, "q": request.args.get("q", ""), "tag": request.args.get("tag", "")}
        pagination["params"] = {k: v for k, v in filtres.items() if v}
        return render_template("archive.html", taches=taches, filtres=filtres, pagination=pagination)

    @app.get("/archive/<id_>")
    def detail_archive(id_):
        return render_template("archive_detail.html", t=tache_archivee(id_))

    @app.post("/archive/<id_>/restore")
    def form_restaurer(id_):
        id_ = identifiant(id_)
        return tenter("restore", lambda: ecrire_texte(["archive", "restore"], (), [id_]), url_for("page_archive"))

    @app.post("/archive/<id_>/purge")
    def form_purger(id_):
        id_ = identifiant(id_)
        return tenter("purge", lambda: ecrire_texte(["archive", "purge"], ["-y"], [id_]), url_for("page_archive"))

    @app.post("/undo")
    def form_annuler():
        """Bouton « Annuler » (ou « Rétablir ») du message qui suit une action : `todo undo`, seulement si la dernière
        modification du projet est toujours celle que ce navigateur vient de faire. Un second appel rétablit."""
        offre = session.get("annulable")
        defaut = url_for("accueil")
        # le formulaire porte le numéro de l'offre : un double clic, ou un ancien message resté ouvert dans un autre
        # onglet, ne peut pas annuler puis rétablir dans la foulée
        if (not offre or offre.get("projet") != projet_actif() or str(offre.get("seq")) != request.form.get("seq")
                or not annulation_possible()):
            flash("Plus rien à annuler ici.", "info")
            return retour(defaut)
        session.pop("annulable")
        with moteur.ecriture:
            if derniere_seq() != offre.get("seq"):
                flash("Impossible d'annuler : la liste a été modifiée depuis (autre onglet, CLI, TUI ou synchronisation). "
                      "L'historique de la tâche permet encore de revenir à une version précédente.", "danger")
                return retour(defaut)
            # `undo` n'a pas de sortie JSON : un `fin` non vide évite le --format=json ajouté d'office
            code, sortie, erreur = moteur.lancer(["undo"], projet_actif(), [], [], fin=["--color=never"])
            if code == 0:
                g.annulable = True
                noter_annulable()
        cache.clear()
        if code != 0:
            lignes = [ligne.strip() for ligne in (erreur or sortie).splitlines() if ligne.strip()]
            flash(lignes[-1] if lignes else "L'annulation a échoué.", "danger")
            return retour(defaut)
        retabli = offre.get("retablir")
        offrir_annulation("Action rétablie." if retabli else "Action annulée.", retablir=not retabli)
        return retour(defaut)

    # ------------------------------------------------------------------ écriture
    @app.post("/tasks")
    def form_ajouter():
        f = request.form
        corps = {"titre": f.get("titre", "")}
        for champ in ("description", "priorite", "date_echeance", "date_debut", "recurrence"):
            if f.get(champ, "").strip():
                corps[champ] = f[champ].strip()
        if _csv(f.get("tags")):
            corps["tags"] = _csv(f["tags"])
        if f.get("saisie_rapide"):
            corps["saisie_rapide"] = True
        if _lignes(f.get("etapes")):
            corps["etapes"] = [re.sub(r"^[-*]\s+(\[[ xX]\]\s+)?", "", ligne) for ligne in _lignes(f["etapes"])]

        def faire():
            titre, options = options_ajout(corps)
            return ecrire(["add"], options, [titre])
        return tenter("add", faire, url_for("accueil"))

    @app.post("/inbox")
    def form_capturer():
        """Capture : une ligne = une tâche à trier (saisie rapide, sauf case « tel quel »)."""
        corps = {"texte": request.form.get("texte", ""), "saisie_rapide": not request.form.get("litteral")}
        g.annulable = True
        try:
            texte, options = options_capture(corps)
            resultat = ecrire(["inbox", "add"], options, entree=texte)
        except ErreurApi as e:
            flash("Rien à capturer : saisissez un texte." if e.code == "empty_title" else e.message, "danger")
            return retour(url_for("page_boite"))
        n = resultat.get("count", 0) if isinstance(resultat, dict) else 0
        if n:
            offrir_annulation(f"{n} tâche{'s' if n > 1 else ''} ajoutée{'s' if n > 1 else ''} à la boîte.")
        else:
            flash("Rien à ajouter (doublon ?).", "info")
        return retour(url_for("page_boite"))

    @app.post("/inbox/<id_>/clear")
    def form_trier(id_):
        id_ = identifiant(id_)
        return tenter("clear", lambda: ecrire(["inbox", "clear"], [], [id_], id_, request.form.get("etag")), url_for("page_boite"))

    @app.post("/tasks/<id_>/edit")
    def form_modifier(id_):
        id_ = identifiant(id_)
        f = request.form
        corps = {"titre": f.get("titre", ""), "description": f.get("description", ""),
                 "priorite": f.get("priorite", "medium"), "tags": _csv(f.get("tags")),
                 "date_echeance": f.get("date_echeance", "").strip() or None,
                 "date_debut": f.get("date_debut", "").strip() or None,
                 "recurrence": f.get("recurrence", "").strip() or None}
        if "estimation" in f:                              # temps estimé (4.63.0) : 45m, 2h, 1h30 ; vide = aucun
            corps["estimation"] = f.get("estimation", "").strip() or None
        return tenter("edit", lambda: ecrire(["task", "edit"], options_modification(corps) + ["-y"], [id_], id_, f.get("etag")),
                      url_for("detail", id_=id_))

    @app.post("/tasks/<id_>/note")
    def noter(id_):
        id_ = identifiant(id_)
        texte = request.form.get("note", "").strip()
        if not texte:
            flash("La note est vide.", "info")
            return retour(url_for("detail", id_=id_))
        return tenter("note", lambda: ecrire(["task", "edit"], options_modification({"note": texte}) + ["-y"], [id_]),
                      url_for("detail", id_=id_))

    @app.post("/tasks/<id_>/notes/<int:numero>/<geste>")
    def form_note(id_, numero, geste):
        """Corrige (`edit`, la date est gardée) ou supprime (`delete`) la note n° `numero` (4.87.0)."""
        id_ = identifiant(id_)
        defaut = url_for("detail", id_=id_) + "#notes"
        if geste == "delete":
            return tenter("note_delete", lambda: ecrire(["note", "delete"], [], [id_, str(numero)]), defaut)
        if geste != "edit":
            abort(404)
        texte = request.form.get("note", "").strip()
        if not texte:
            flash("La note est vide : pour l'enlever, utilisez « Supprimer ».", "info")
            return retour(defaut)
        return tenter("note_edit", lambda: ecrire(["note", "edit"], [], [id_, str(numero), texte]), defaut)

    @app.post("/text/preview")
    def apercu_texte():
        """Fragment HTML de l'onglet « Aperçu » des zones de texte (4.87.0) : le texte tel qu'il sera affiché. POST, car
        une description peut dépasser ce qu'une adresse accepte (gunicorn : 4094 octets par ligne de requête)."""
        texte = request.form.get("texte", "")[:20000]
        rendu = texte_riche.en_html_ligne(texte) if request.form.get("ligne") else texte_riche.en_html(texte)
        reponse = make_response(rendu or '<p class="text-body-secondary">Rien à afficher.</p>')
        reponse.headers["Content-Type"] = "text/html; charset=utf-8"
        return reponse

    # ------------------------------------------------------------------ pièces jointes (4.43.0)
    @app.post("/tasks/<id_>/attachments")
    def form_joindre(id_):
        """Téléverse un fichier et le joint par `attachment add` (copie dans le stockage de la tâche)."""
        id_ = identifiant(id_)
        defaut = url_for("detail", id_=id_) + "#pieces"
        fichier = request.files.get("fichier")
        nom = os.path.basename((fichier.filename or "").replace("\\", "/")).strip() if fichier else ""
        if not nom or nom in (".", ".."):
            flash("Choisissez un fichier.", "info")
            return retour(defaut)
        commentaire = request.form.get("commentaire", "").strip()[:200]
        with tempfile.TemporaryDirectory(prefix="todo-televersement-") as dossier:
            chemin = os.path.join(dossier, nom)
            fichier.save(chemin)
            options = [f"--comment={commentaire}"] if commentaire else []
            return tenter("attach_add", lambda: ecrire(["attachment", "add"], options, [id_, chemin]), defaut)

    @app.get("/tasks/<id_>/attachments/<int:numero>")
    def telecharger_piece(id_, numero):
        """Télécharge la pièce n° `numero` : `attachment save` dans un dossier temporaire, puis envoi en pièce jointe
        (jamais affichée dans la page : un HTML ou un SVG joint ne s'exécute pas sous l'origine du site)."""
        id_ = identifiant(id_)
        tache = moteur.json(["show"], projet_actif(), positionnels=[id_])
        pieces = tache.get("pieces_jointes") or []
        if not 1 <= numero <= len(pieces):
            raise ErreurApi(404, "not_found", "Pièce jointe introuvable.")
        with tempfile.TemporaryDirectory(prefix="todo-telechargement-") as dossier:
            moteur.json(["attachment", "save"], projet_actif(), [f"--to={dossier}", "--force"], positionnels=[id_, str(numero)])
            noms = os.listdir(dossier)
            if len(noms) != 1:
                raise ErreurApi(500, "internal", "Pièce jointe illisible.")
            with open(os.path.join(dossier, noms[0]), "rb") as entree:
                contenu = entree.read()
        reponse = make_response(contenu)
        reponse.headers["Content-Type"] = "application/octet-stream"
        reponse.headers["Content-Disposition"] = _disposition(pieces[numero - 1].get("nom") or noms[0])
        reponse.headers["X-Content-Type-Options"] = "nosniff"
        return reponse

    @app.post("/tasks/<id_>/attachments/<int:numero>/remove")
    def form_retirer_piece(id_, numero):
        id_ = identifiant(id_)
        return tenter("attach_remove", lambda: ecrire(["attachment", "remove"], [], [id_, str(numero)]),
                      url_for("detail", id_=id_) + "#pieces")

    # ------------------------------------------------------------------ dépendances (4.43.0)
    @app.post("/tasks/<id_>/after")
    def form_dependance(id_):
        """Ajoute ou retire une tâche à faire d'abord : `task edit --after` (qui remplace la liste entière)."""
        id_ = identifiant(id_)
        defaut = url_for("detail", id_=id_) + "#dependances"
        geste, cible = request.form.get("geste", ""), request.form.get("cible", "").strip()
        if geste not in ("add", "remove") or not cible:
            flash("Choisissez une tâche." if geste == "add" else "Action inconnue.", "info")
            return retour(defaut)
        cible = identifiant(cible)
        actuelles = moteur.json(["show"], projet_actif(), positionnels=[id_]).get("apres") or []
        nouvelles = [d for d in actuelles if d != cible] + ([cible] if geste == "add" and cible not in actuelles else [])
        if nouvelles == actuelles:
            flash("Rien à faire (déjà dans cet état ?).", "info")
            return retour(defaut)
        return tenter("after", lambda: ecrire(["task", "edit"], [f"--after={','.join(nouvelles)}", "-y"], [id_]), defaut)

    @app.post("/tasks/<id_>/delete")
    def form_supprimer(id_):
        id_ = identifiant(id_)
        return tenter("delete", lambda: ecrire(["task", "remove"], ["-y"], [id_], id_, request.form.get("etag")),
                      url_for("accueil"))

    # ------------------------------------------------------------------ étapes (checklist)
    def tenter_etape(geste, id_, faire):
        """Écriture d'étape : mêmes messages que `tenter`, plus l'avis « tâche terminée » (`[steps] auto_done`)."""
        defaut = url_for("detail", id_=id_) + "#etapes"
        g.annulable = True
        try:
            resultat = faire()
        except ErreurApi as e:
            flash(e.message, "danger")
            return retour(defaut)
        if isinstance(resultat, dict) and (resultat.get("count") == 0 or resultat.get("changees") == []):    # déjà cochée / décochée
            flash("Rien à faire (déjà dans cet état ?).", "info")
        else:
            message = _MESSAGES[_GESTES_ETAPE.get(geste, "step_add")]
            if isinstance(resultat, dict) and resultat.get("terminee"):
                message += " Toutes les étapes sont cochées : la tâche est terminée."
            offrir_annulation(message)
        return retour(defaut)

    @app.post("/tasks/<id_>/steps")
    def form_ajouter_etapes(id_):
        id_ = identifiant(id_)
        lignes = _lignes(request.form.get("etapes"))
        if not lignes:
            flash("Saisissez au moins une étape (une par ligne).", "info")
            return retour(url_for("detail", id_=id_) + "#etapes")
        return tenter_etape("add", id_, lambda: ecrire(["step", "add"], ["--from-file=-"], [id_], id_, request.form.get("etag"),
                                                       entree="\n".join(lignes) + "\n"))

    @app.post("/tasks/<id_>/steps/<int:numero>/<geste>")
    def form_etape(id_, numero, geste):
        if geste not in _GESTES_ETAPE:
            raise ErreurApi(404, "not_found", "Action inconnue.")
        id_ = identifiant(id_)
        f = request.form
        options, positionnels = [], [id_, str(numero)]
        if geste == "edit":
            texte = f.get("texte", "").strip()
            if not texte:
                flash("Le texte de l'étape est vide.", "info")
                return retour(url_for("detail", id_=id_) + "#etapes")
            positionnels.append(texte)
        elif geste == "move":
            if not f.get("to", "").isdigit():
                flash("Position invalide.", "danger")
                return retour(url_for("detail", id_=id_) + "#etapes")
            options.append(f"--to={int(f['to'])}")
        return tenter_etape(geste, id_, lambda: ecrire(["step", geste], options, positionnels, id_, f.get("etag")))

    # ------------------------------------------------------------------ temps de travail (4.63.0)
    @app.post("/tasks/<id_>/time")
    def form_noter_temps(id_):
        """Ajoute du temps passé (`task log`) : durée, jour (vide = aujourd'hui), note, et le nouveau reste à faire s'il est donné."""
        id_ = identifiant(id_)
        f = request.form
        defaut = url_for("detail", id_=id_) + "#temps"
        duree = f.get("duree", "").strip()
        if not duree:
            flash("Indiquez le temps passé (45m, 2h, 1h30).", "info")
            return retour(defaut)
        options = []
        for champ, option in (("date", "date"), ("note", "note"), ("reste", "remaining")):
            if f.get(champ, "").strip():
                options.append(f"--{option}={f[champ].strip()}")
        return tenter("time_log", lambda: ecrire(["task", "log"], options, [id_, duree], id_, f.get("etag")), defaut)

    @app.post("/tasks/<id_>/time/<int:numero>/remove")
    def form_supprimer_temps(id_, numero):
        id_ = identifiant(id_)
        return tenter("time_remove", lambda: ecrire(["task", "log"], [f"--delete={numero}"], [id_], id_, request.form.get("etag")),
                      url_for("detail", id_=id_) + "#temps")

    @app.post("/tasks/<id_>/remaining")
    def form_reste(id_):
        """Saisit le reste à faire (`task remaining`) ; gardé dans l'historique pour le burn-down."""
        id_ = identifiant(id_)
        f = request.form
        defaut = url_for("detail", id_=id_) + "#temps"
        reste = f.get("reste", "").strip()
        if not reste:
            flash("Indiquez le reste à faire (45m, 2h, 0m quand il ne reste rien).", "info")
            return retour(defaut)
        return tenter("remaining", lambda: ecrire(["task", "remaining"], [], [id_, reste], id_, f.get("etag")), defaut)

    @app.post("/tasks/bulk")
    def form_lot():
        """Action sur les tâches cochées (champ `ids`, répété) : une seule commande du CLI, annulable d'un coup (sauf
        le déplacement vers un autre projet)."""
        f = request.form
        defaut = url_for("accueil")
        action = f.get("action", "")
        if action not in _ACTIONS_LOT:
            flash("Choisissez une action avec ses boutons." if not action else "Action inconnue.", "info" if not action else "danger")
            return retour(defaut)
        ids = list(dict.fromkeys(i.strip() for i in f.getlist("ids") if i.strip()))
        if not ids:
            flash("Cochez au moins une tâche.", "info")
            return retour(defaut)
        if len(ids) > MAX_LOT:
            flash(f"Trop de tâches cochées ({len(ids)}) : {MAX_LOT} au plus à la fois.", "danger")
            return retour(defaut)
        ids = [identifiant(i) for i in ids]
        mots, options, singulier, pluriel = _ACTIONS_LOT[action]
        options = list(options)
        valeur = ""
        if action == "postpone":
            valeur = f.get("date", "").strip()
            options.append(f"--to={valeur}")
        elif action == "prio":
            valeur = f.get("prio", "")
            if valeur in _PRIORITES:
                options.append(f"--prio={valeur}")
        elif action in ("add_tag", "remove_tag"):
            valeur = ",".join(_csv(f.get("tag")))
            options.append(f"--{action.replace('_', '-')}={valeur}")
        elif action == "move":
            valeur = f.get("projet", "").strip()
            if valeur:
                options.append(f"--to={nom_projet(valeur)}")
        if action in ("postpone", "prio", "add_tag", "remove_tag", "move") and not valeur or (action == "prio" and valeur not in _PRIORITES):
            flash({"postpone": "Indiquez la nouvelle date.", "prio": "Choisissez une priorité.", "move": "Choisissez le projet.",
                   }.get(action, "Indiquez le tag."), "info")
            return retour(defaut)
        g.annulable = action != "move"
        try:
            resultat = ecrire(mots, options, ids)
        except ErreurApi as e:
            flash(e.message, "danger")
            return retour(defaut)
        n = resultat.get("count", len(ids)) if isinstance(resultat, dict) else len(ids)
        if not n:
            flash("Rien à faire (déjà dans cet état ?).", "info")
            return retour(defaut)
        message = f"{n} tâche{'s' if n > 1 else ''} {pluriel if n > 1 else singulier}."
        echecs = resultat.get("failed", 0) if isinstance(resultat, dict) else 0
        if echecs:
            message += f" {echecs} non modifiée{'s' if echecs > 1 else ''} (voir le journal)."
        offrir_annulation(message)
        return retour(defaut)

    @app.post("/tasks/<id_>/<action>")
    def form_agir(id_, action):
        if action not in _ACTIONS:
            raise ErreurApi(404, "not_found", "Action inconnue.")
        id_ = identifiant(id_)
        f = request.form
        options = ["-y"]
        cible = f.get("to", "").strip()
        if action in ("postpone", "move"):
            if not cible:
                flash("Indiquez une date." if action == "postpone" else "Indiquez le projet cible.", "danger")
                return retour(url_for("detail", id_=id_))
            options.append(f"--to={cible}")
        if f.get("note", "").strip() and action in ("done", "start", "unstart", "undone", "pause", "resume", "cancel", "postpone"):
            options.append(f"--note={f['note'].strip()}")
        mots = ["done"] if action == "done" else ["task", action]
        # après un déplacement, la tâche n'est plus dans ce projet : retour à la liste
        defaut = url_for("accueil") if action == "move" else url_for("detail", id_=id_)
        return tenter(action, lambda: ecrire(mots, options, [id_], id_, f.get("etag")), defaut)
