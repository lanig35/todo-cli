"""Commande `remind` : rappel des tâches en retard (et du jour) à l'ouverture du terminal ou par cron.

Elle n'écrit rien quand il n'y a rien à signaler, pour pouvoir figurer dans `~/.bashrc` ou une
crontab. Trois fichiers d'état vivent dans le dossier de stockage, hors de la base :
  remind_off     présent : rappels désactivés (`--disable`) ; la variable TODO_NO_REMIND fait de même
  remind_last    date du dernier rappel affiché (`--once-a-day`)
  remind_status  résumé d'une ligne, mis à jour par `--write-status`, à lire depuis l'invite du shell
"""
import json
import os
from datetime import datetime
from . import boite, couleurs, garde, reglages, journal
from .config import PRIORITES, STATUT_A_FAIRE
from . import config
from .dates import en_attente, _jours_restants, _libelle_echeance
from .formats import imprimer_plain, tableau
from .stockage import _lire_taches, etiquette_projet


# --------------------------------------------------------------------------- état
def rappels_actifs():
    """Faux si un des interrupteurs coupe les rappels : `remind --disable` (fichier d'état), ou le
    réglage [remind] enabled (TODO_REMIND_ENABLED, fichier de configuration) ; TODO_NO_REMIND les coupe
    toujours. Les interrupteurs se cumulent : un seul suffit pour couper."""
    return reglages.obtenir("remind", "enabled") and not os.path.exists(config.REMIND_OFF)


def _lire(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _ecrire(chemin, texte):
    """Écriture atomique ; un échec (disque en lecture seule…) n'est jamais fatal pour un rappel."""
    tmp = f"{chemin}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(texte)
        os.replace(tmp, chemin)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _supprimer(chemin):
    try:
        os.remove(chemin)
    except FileNotFoundError:
        pass


def etat_rappels():
    """État des rappels : actif ou non, ce qui les coupe, et date du dernier rappel `--once-a-day`.

    Plusieurs interrupteurs peuvent être actifs en même temps : `desactive_par` les liste tous
    (« commande remind --disable », « variable TODO_NO_REMIND », « fichier »…).
    """
    raisons = []
    if os.path.exists(config.REMIND_OFF):
        raisons.append("commande remind --disable")
    valeur, origine = reglages.obtenir_avec_origine("remind", "enabled")
    if not valeur:
        raisons.append(origine)
    return {"actif": not raisons, "desactive_par": raisons, "dernier_rappel": _lire(config.REMIND_LAST) or None}


def _afficher_json(document):
    print(json.dumps(document, indent=2, ensure_ascii=False))


def _afficher_etat_tabulaire(fmt):
    """État des rappels en plain (`clé<TAB>valeur`, une ligne par cause) ou en tableau."""
    etat = etat_rappels()
    if fmt == "plain":
        imprimer_plain([("actif", "true" if etat["actif"] else "false")]
                       + [("desactive_par", raison) for raison in etat["desactive_par"]]
                       + ([("dernier_rappel", etat["dernier_rappel"])] if etat["dernier_rappel"] else []))
    else:
        print(tableau(("CHAMP", "VALEUR"), [("Actif", "oui" if etat["actif"] else "non"),
                                           ("Désactivé par", " · ".join(etat["desactive_par"]) or "—"),
                                           ("Dernier rappel", etat["dernier_rappel"] or "—")]))
    return True


def desactiver_rappels(fmt="text"):
    _ecrire(config.REMIND_OFF, "")
    journal.noter(modifie=True, state="disabled")
    _ecrire(config.REMIND_STATUS, "")  # le résumé affiché dans l'invite disparaît tout de suite
    if fmt == "json":
        return _afficher_json(etat_rappels())
    if fmt in ("plain", "table"):
        return _afficher_etat_tabulaire(fmt)
    print(f" 🔕 Rappels désactivés. Pour les réactiver : {couleurs.CLR_BOLD}todo reminder enable{couleurs.CLR_RESET}")


def activer_rappels(fmt="text"):
    _supprimer(config.REMIND_OFF)
    journal.noter(modifie=True, state="enabled")
    _supprimer(config.REMIND_LAST)  # le prochain `--once-a-day` peut s'afficher dès maintenant
    if fmt == "json":
        return _afficher_json(etat_rappels())
    if fmt in ("plain", "table"):
        return _afficher_etat_tabulaire(fmt)
    print(" 🔔 Rappels activés.")
    if not reglages.obtenir("remind", "enabled"):
        _, origine = reglages.obtenir_avec_origine("remind", "enabled")
        print(f"    {couleurs.CLR_DIM}Attention : ils restent coupés ici par le réglage [remind] enabled ({origine}).{couleurs.CLR_RESET}")


def afficher_etat_rappels(fmt="text"):
    if fmt == "json":
        return _afficher_json(etat_rappels())
    if fmt in ("plain", "table"):
        return _afficher_etat_tabulaire(fmt)
    if os.path.exists(config.REMIND_OFF):
        print(" 🔕 Rappels désactivés (todo reminder enable pour les réactiver).")
    elif not reglages.obtenir("remind", "enabled"):
        _, origine = reglages.obtenir_avec_origine("remind", "enabled")
        print(f" 🔕 Rappels coupés par le réglage [remind] enabled ({origine}).")
    else:
        print(" 🔔 Rappels activés.")
    dernier = _lire(config.REMIND_LAST)
    if dernier:
        print(f"    {couleurs.CLR_DIM}Dernier rappel affiché avec --once-a-day : {dernier}.{couleurs.CLR_RESET}")


# --------------------------------------------------------------------------- contenu
_JOURS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def jour_de_revue(aujourdhui):
    """Vrai si [review] day désigne le jour de la semaine d'`aujourdhui` (vide = pas de rappel de revue)."""
    return reglages.obtenir("review", "day") == _JOURS[aujourdhui.weekday()]


def _ligne_revue():
    return f" {couleurs.CLR_BOLD}📋 Jour de la revue hebdomadaire{couleurs.CLR_RESET} {couleurs.CLR_DIM}→ todo report review{couleurs.CLR_RESET}"


def _ligne_boite(nombre):
    return (f" {couleurs.CLR_BOLD}📥 {nombre} tâche(s) à trier{couleurs.CLR_RESET} "
            f"{couleurs.CLR_DIM}(depuis {boite.delai_alerte_jours()} j ou plus) → todo inbox list{couleurs.CLR_RESET}")


def _ordre(t):
    """Priorité haute d'abord, puis échéance la plus ancienne, puis création, id (déterministe)."""
    return (-PRIORITES.index(t['priorite']), t['date_echeance'], t.get('date_creation') or "", t['id'])


def construire_rappel(taches, aujourdhui, bientot=0):
    """Répartit les tâches à faire en retard / pour aujourd'hui / dans les `bientot` prochains jours."""
    retards, du_jour, a_venir = [], [], []
    for t in taches:
        if t['statut'] != STATUT_A_FAIRE or en_attente(t, aujourdhui):   # masquée jusqu'à sa date de début
            continue
        jours = _jours_restants(t, aujourdhui)
        if jours is None:
            continue
        if jours < 0:
            retards.append(t)
        elif jours == 0:
            du_jour.append(t)
        elif jours <= bientot:
            a_venir.append(t)
    for liste in (retards, du_jour, a_venir):
        liste.sort(key=_ordre)
    return retards, du_jour, a_venir


def _compteurs(retards, du_jour, a_venir):
    """['2 tâche(s) en retard', "1 pour aujourd'hui", '3 dans les prochains jours'] (parties non vides)."""
    morceaux = []
    if retards:
        morceaux.append(f"{len(retards)} tâche(s) en retard")
    if du_jour:
        morceaux.append(f"{len(du_jour)} pour aujourd'hui")
    if a_venir:
        morceaux.append(f"{len(a_venir)} dans les prochains jours")
    return morceaux


def resume_une_ligne(retards, du_jour, a_venir, revue=False, a_trier=0):
    """Résumé court, sans couleur, pour l'invite du shell ; chaîne vide s'il n'y a rien."""
    morceaux = []
    if retards:
        morceaux.append(f"{len(retards)} en retard")
    if du_jour:
        morceaux.append(f"{len(du_jour)} aujourd'hui")
    if a_venir:
        morceaux.append(f"{len(a_venir)} à venir")
    if not (morceaux or revue or a_trier):
        return ""
    texte = ("⚠ " + " · ".join(morceaux)) if morceaux else ""
    if a_trier:
        texte += (" · " if texte else "") + f"📥 {a_trier}"
    if revue:
        texte += (" · " if texte else "") + "📋 revue"
    return texte + " "


def _ligne(t, aujourdhui):
    prio = {"high": couleurs.CLR_P_HIGH, "medium": couleurs.CLR_P_MED, "low": couleurs.CLR_P_LOW}[t['priorite']]
    return (f"   {prio}[{t['priorite'].upper()}]{couleurs.CLR_RESET} {couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}"
            f"{_libelle_echeance(t, aujourdhui)}{etiquette_projet(t)} {couleurs.CLR_DIM}(id: {t['id'][:8]}){couleurs.CLR_RESET}")


def texte_rappel(retards, du_jour, a_venir, aujourdhui, limite, revue=False, a_trier=0):
    """Le rappel complet (en-tête, `limite` tâches au plus, pied de page), ou '' s'il n'y a rien.

    `revue` ajoute l'invitation à la revue hebdomadaire (seule, s'il n'y a pas de tâche à signaler) ; `a_trier` : nombre de
    tâches de la boîte `inbox` en attente depuis trop longtemps.
    """
    if not (retards or du_jour or a_venir):
        return "\n".join(l for l in ((_ligne_boite(a_trier) if a_trier else ""), (_ligne_revue() if revue else "")) if l)
    couleur = couleurs.CLR_DEL if retards else couleurs.CLR_P_HIGH
    lignes = [f" {couleur}{couleurs.CLR_BOLD}⚠️  {' · '.join(_compteurs(retards, du_jour, a_venir))}{couleurs.CLR_RESET}"]
    toutes = retards + du_jour + a_venir
    lignes.extend(_ligne(t, aujourdhui) for t in toutes[:limite])
    if len(toutes) > limite:
        lignes.append(f"   {couleurs.CLR_DIM}… et {len(toutes) - limite} autre(s){couleurs.CLR_RESET}")
    suite = "todo next" if not retards else "todo list --overdue"
    lignes.append(f" {couleurs.CLR_DIM}→ {suite}{couleurs.CLR_RESET}")
    if a_trier:
        lignes.append(_ligne_boite(a_trier))
    if revue:
        lignes.append(_ligne_revue())
    return "\n".join(lignes)


# --------------------------------------------------------------------------- synchronisation
def synchronisation(maintenant=None, dossier=None):
    """Dernière synchronisation du projet courant, ou None s'il n'a jamais été synchronisé (aucun état `sync_*.json`).

    `{"liens": [{url, projet, derniere}], "derniere": ISO|None, "heures": float|None, "ancienne": bool}` : `derniere` est la plus récente des
    synchronisations (pull ou push réussi), `ancienne` vrai au-delà de `[sync] stale_after` heures (0 : jamais).
    """
    liens = garde.etats(dossier)
    if not liens:
        return None
    maintenant = maintenant or datetime.now()
    dates = []
    for lien in liens:
        try:
            dates.append(datetime.fromisoformat(lien["derniere"]))
        except (TypeError, ValueError):
            continue
    derniere = max(dates) if dates else None
    heures = (maintenant - derniere).total_seconds() / 3600 if derniere else None
    limite = reglages.obtenir("sync", "stale_after")
    return {"liens": liens, "derniere": derniere.isoformat(timespec="seconds") if derniere else None,
            "heures": round(heures, 2) if heures is not None else None,
            "ancienne": bool(limite) and (heures is None or heures > limite)}


def duree_ecoulee(heures):
    """« 5 min », « 3 h », « 2 j » : durée lisible à partir d'un nombre d'heures."""
    if heures < 1:
        return f"{max(1, round(heures * 60))} min"
    if heures < 48:
        return f"{round(heures)} h"
    return f"{round(heures / 24)} j"


def _ligne_synchro(sync):
    """La ligne « dernière synchronisation » du rappel : en alerte si elle est ancienne, discrète sinon ; '' s'il n'y a rien à dire."""
    if not sync:
        return ""
    quand = f"il y a {duree_ecoulee(sync['heures'])}" if sync["heures"] is not None else "date inconnue"
    lieu = sync["liens"][0]["url"] if len(sync["liens"]) == 1 else f"{len(sync['liens'])} références"
    if sync["ancienne"]:
        return f" {couleurs.CLR_DEL}⚠️  Dernière synchronisation {quand}{couleurs.CLR_RESET} {couleurs.CLR_DIM}({lieu}) → todo sync --pull --push{couleurs.CLR_RESET}"
    return f" {couleurs.CLR_DIM}🔄 Dernière synchronisation {quand} ({lieu}){couleurs.CLR_RESET}"


# --------------------------------------------------------------------------- CouchDB (4.73.0)
def envoi_couchdb(maintenant=None):
    """Dernier envoi complet du projet courant vers CouchDB, ou None si ce n'est pas à surveiller ici (connecteur inactif,
    autre machine que la référence, projet non retenu). Sans réseau. `{"last_push", "hours", "stale"}`."""
    if not reglages.obtenir("couchdb", "enabled"):
        return None
    from . import couchdb_todo
    attendue = couchdb_todo.machine_attendue()
    projet = config.projet()
    if not attendue or attendue != couchdb_todo.machine_ici() or couchdb_todo.decision(projet) != "retenu":
        return None
    f = couchdb_todo.fraicheur([projet], maintenant)
    return {"project": projet, "last_push": f["oldest"], "hours": f["hours"], "stale": f["stale"]}


def _ligne_couchdb(envoi):
    """La ligne d'alerte « envoi vers CouchDB ancien » ; '' s'il n'y a rien à signaler (on ne la montre qu'en alerte)."""
    if not envoi or not envoi["stale"]:
        return ""
    quand = f"il y a {duree_ecoulee(envoi['hours'])}" if envoi["hours"] is not None else "jamais"
    return (f" {couleurs.CLR_DEL}⚠️  Dernier envoi vers CouchDB : {quand}{couleurs.CLR_RESET} "
            f"{couleurs.CLR_DIM}(cron ou timer en panne ? → todo couchdb push){couleurs.CLR_RESET}")


# --------------------------------------------------------------------------- commande
def _taches_json(taches, aujourdhui):
    """Les tâches telles que `list --format json` les décrit, plus `jours_restants` (négatif = en retard)."""
    return [{**t, "jours_restants": _jours_restants(t, aujourdhui)} for t in taches]


def rappel_json(bientot=0):
    """Document JSON du rappel : toujours émis (même vide), sans limite de nombre de tâches.

    Contrairement au texte, qui reste muet quand il n'y a rien à signaler, un consommateur de JSON
    (jq, script) a besoin d'un document valide à chaque appel. Si les rappels sont désactivés, les
    listes sont vides et `desactive_par` en donne la raison.
    """
    aujourdhui = datetime.now().date()
    etat = etat_rappels()
    taches = _lire_taches() if etat["actif"] else []
    retards, du_jour, a_venir = construire_rappel(taches, aujourdhui, bientot)
    non_tries = boite.anciennes(taches, aujourdhui)
    return {
        "date": aujourdhui.isoformat(),
        "actif": etat["actif"],
        "desactive_par": etat["desactive_par"],
        "bientot_jours": bientot,
        "revue": {"jour": reglages.obtenir("review", "day") or None, "aujourdhui": bool(etat["actif"] and jour_de_revue(aujourdhui))},
        "inbox": {"tag": boite.tag(), "depuis_jours": boite.delai_alerte_jours(), "total": len(non_tries),
                  "taches": _taches_json(non_tries, aujourdhui)},
        "compteurs": {"retards": len(retards), "aujourdhui": len(du_jour), "a_venir": len(a_venir),
                      "total": len(retards) + len(du_jour) + len(a_venir)},
        "retards": _taches_json(retards, aujourdhui),
        "aujourdhui": _taches_json(du_jour, aujourdhui),
        "a_venir": _taches_json(a_venir, aujourdhui),
        "synchronisation": synchronisation(),
        "couchdb": envoi_couchdb(),
    }


def _afficher_rappel_tabulaire(fmt, bientot):
    """Rappel en plain ou en tableau : une ligne par tâche, sans limite, rien s'il n'y a rien à signaler."""
    if not rappels_actifs():
        return
    aujourdhui = datetime.now().date()
    retards, du_jour, a_venir = construire_rappel(_lire_taches(), aujourdhui, bientot)
    rangees = [(categorie, _jours_restants(t, aujourdhui), t['id'] if fmt == "plain" else t['id'][:8], t['priorite'], t['titre'])
               for categorie, liste in (("retard", retards), ("aujourdhui", du_jour), ("a_venir", a_venir)) for t in liste]
    if fmt == "plain":
        imprimer_plain(rangees)
    elif rangees:
        print(tableau(("QUAND", "JOURS", "ID", "PRIO", "TITRE"), rangees))


def rappeler(limite=5, bientot=0, une_fois_par_jour=False, ecrire_statut=False, fmt="text", resume=False):
    """Affiche le rappel (ou, avec `ecrire_statut`, met à jour le résumé d'une ligne sans rien afficher ;
    avec `resume`, affiche ce résumé seul, sans espace final, et rien s'il n'y a rien à signaler)."""
    if fmt == "json":
        return _afficher_json(rappel_json(bientot))
    if fmt in ("plain", "table") and not (une_fois_par_jour or ecrire_statut or resume):
        return _afficher_rappel_tabulaire(fmt, bientot)
    if not rappels_actifs():
        if ecrire_statut:
            _ecrire(config.REMIND_STATUS, "")
        return

    aujourdhui = datetime.now().date()
    taches = _lire_taches()
    retards, du_jour, a_venir = construire_rappel(taches, aujourdhui, bientot)
    non_tries = len(boite.anciennes(taches, aujourdhui))

    if ecrire_statut or resume:
        ligne = resume_une_ligne(retards, du_jour, a_venir, jour_de_revue(aujourdhui), non_tries)
        if ecrire_statut:
            _ecrire(config.REMIND_STATUS, ligne)
        elif ligne:
            print(ligne.strip())
        return

    texte = texte_rappel(retards, du_jour, a_venir, aujourdhui, limite, jour_de_revue(aujourdhui), non_tries)
    sync = synchronisation()
    if sync and (texte or sync["ancienne"]):          # discrète avec le rappel ; seule, uniquement pour signaler une synchronisation ancienne
        texte = "\n".join(x for x in (texte, _ligne_synchro(sync)) if x)
    texte = "\n".join(x for x in (texte, _ligne_couchdb(envoi_couchdb())) if x)     # seulement en alerte
    if not texte:
        return
    if une_fois_par_jour:
        if _lire(config.REMIND_LAST) == aujourdhui.isoformat():
            return
        _ecrire(config.REMIND_LAST, aujourdhui.isoformat())
    print(texte)
