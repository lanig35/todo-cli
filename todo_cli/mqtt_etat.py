"""État d'un projet publié en messages MQTT retenus (retain), et groupe de commandes `todo mqtt`.

Après chaque commande qui modifie quelque chose, l'état du projet est publié sur le broker de `[mqtt] host`, un topic par
valeur, chacun **retenu** : un abonné qui arrive plus tard reçoit aussitôt la dernière valeur, sans attendre la prochaine
modification.

    todo/<projet>/stats/a_faire              12      tâches à faire visibles (hors tâches masquées par une date de début)
    todo/<projet>/stats/en_retard            3       dont l'échéance est passée
    todo/<projet>/stats/aujourdhui           1       dont l'échéance est aujourd'hui
    todo/<projet>/stats/en_cours             1       démarrées (`task start`), pas terminées
    todo/<projet>/stats/a_trier              2       dans la boîte de capture (tag `inbox`)
    todo/<projet>/stats/masquees             4       masquées jusqu'à leur date de début (`--wait`)
    todo/<projet>/stats/terminees_aujourdhui 5       terminées aujourd'hui
    todo/<projet>/prochaine/id               3f9a…   la tâche que `todo next` propose ; vide s'il n'y en a pas
    todo/<projet>/prochaine/titre            Appeler Paul   (absent avec `[mqtt] payload = ids`)
    todo/<projet>/prochaine/echeance         2026-12-10     vide sans échéance
    todo/<projet>/etat                       {"a_faire": 12, …, "maj": "2026-12-09T20:31:02+0100"}   tout, en JSON

Le préfixe `todo` se règle par `[mqtt] topic_prefix`. Une valeur vide publiée avec RETAIN **efface** le message retenu : c'est
ainsi que `todo mqtt clear` retire un projet du broker, et que la suppression ou le renommage d'un projet nettoie ses topics.

Publier ne doit jamais faire échouer une commande : un broker injoignable ou un refus donne un avertissement (stderr et journal).
"""
import json
import os
import sys
from datetime import datetime

from . import boite, config, couleurs, journal, mqtt, reglages, verrou
from .config import STATUT_A_FAIRE, STATUT_TERMINE
from .dates import en_attente, _jours_restants

COMPTEURS = ("a_faire", "en_retard", "aujourdhui", "en_cours", "a_trier", "masquees", "terminees_aujourdhui")
PROCHAINE = ("id", "titre", "echeance")


def avertir(message):
    rouge, raz = couleurs._couleurs_erreur()
    print(f" {rouge}⚠️{raz} MQTT : {message}", file=sys.stderr)
    journal.avertir("mqtt", detail=message)


# ---------------------------------------------------------------------------------------------- réglages
def hote():
    return reglages.obtenir("mqtt", "host").strip()


def actif():
    """Vrai si une publication est configurée : un hôte, et `[mqtt] enabled` (TODO_MQTT_ENABLED=0 coupe tout)."""
    return bool(hote()) and reglages.obtenir("mqtt", "enabled")


def prefixe():
    """Préfixe des topics, sans `/` au début ni à la fin ; `todo` s'il est vide ou invalide (jokers)."""
    valeur = reglages.obtenir("mqtt", "topic_prefix").strip().strip("/")
    if not valeur or "+" in valeur or "#" in valeur:
        if valeur:
            avertir(f"topic_prefix « {valeur} » invalide (les jokers + et # sont interdits) ; « todo » est utilisé")
        return "todo"
    return valeur


def avec_titres():
    return reglages.obtenir("mqtt", "payload") == "full"


def client():
    """Client MQTT construit depuis la section [mqtt] (sans connexion)."""
    ca = reglages.obtenir("mqtt", "ca_file").strip()
    return mqtt.Client(hote(), port=reglages.obtenir("mqtt", "port") or None, utilisateur=reglages.obtenir("mqtt", "username"),
                       mot_de_passe=reglages.obtenir("mqtt", "password"), tls=reglages.obtenir("mqtt", "tls"),
                       ca=os.path.expanduser(ca) if ca else None, delai=reglages.obtenir("mqtt", "timeout"),
                       keepalive=reglages.obtenir("mqtt", "keepalive"))


# ---------------------------------------------------------------------------------------------- état d'un projet
def _taches(projet):
    """Tâches de la liste d'un projet, en lecture seule (liste vide si la base n'existe pas)."""
    import dbm
    import glob
    from .stockage import _charger_taches
    chemin = os.path.join(config.dossier_du_projet(projet), config._FICHIERS["DB_NAME"])
    if not glob.glob(f"{chemin}*"):
        return []
    with dbm.open(chemin, "r") as db:
        return _charger_taches(db)


def calculer_etat(taches, maintenant=None):
    """Compteurs et prochaine tâche d'une liste de tâches (dictionnaire prêt à publier)."""
    from .prochaine import choisir_prochaines
    maintenant = maintenant or datetime.now().astimezone()
    aujourdhui = maintenant.date()
    jour = aujourdhui.isoformat()
    etat = dict.fromkeys(COMPTEURS, 0)
    for t in taches:
        if t["statut"] == STATUT_TERMINE:
            if (t.get("date_terminee") or "").startswith(jour):
                etat["terminees_aujourdhui"] += 1
            continue
        if t["statut"] != STATUT_A_FAIRE:
            continue
        if en_attente(t, aujourdhui):
            etat["masquees"] += 1
            continue
        etat["a_faire"] += 1
        jours = _jours_restants(t, aujourdhui)
        if jours is not None and jours < 0:
            etat["en_retard"] += 1
        elif jours == 0:
            etat["aujourdhui"] += 1
        if t.get("demarree"):
            etat["en_cours"] += 1
    etat["a_trier"] = len(boite.a_trier([t for t in taches if not en_attente(t, aujourdhui)]))
    # La prochaine tâche, comme `todo next` : la boîte non triée n'est pas proposée si [inbox] hide_from_next
    masque = boite.tag() if reglages.obtenir("inbox", "hide_from_next") else None
    choisies, _ =choisir_prochaines(taches, 1, aujourdhui, exclure=masque)
    p = choisies[0] if choisies else None
    etat["prochaine"] = {"id": p["id"] if p else "", "titre": p["titre"] if p else "", "echeance": (p["date_echeance"] or "") if p else ""}
    etat["maj"] = maintenant.strftime("%Y-%m-%dT%H:%M:%S%z")
    return etat


def messages_etat(projet, etat, titres=True):
    """[(topic, charge)] à publier (tous retenus) pour l'état d'un projet."""
    base = f"{prefixe()}/{projet}"
    messages = [(f"{base}/stats/{cle}", str(etat[cle])) for cle in COMPTEURS]
    prochaine = dict(etat["prochaine"])
    if not titres:
        prochaine["titre"] = ""               # charge vide : efface un titre retenu par une publication précédente
    messages += [(f"{base}/prochaine/{cle}", prochaine[cle]) for cle in PROCHAINE]
    document = {**{cle: etat[cle] for cle in COMPTEURS}, "prochaine": {k: v for k, v in prochaine.items() if titres or k != "titre"},
                "projet": projet, "maj": etat["maj"]}
    messages.append((f"{base}/etat", json.dumps(document, ensure_ascii=False)))
    return messages


def messages_effacement(projet):
    """[(topic, "")] : une charge vide retenue efface chaque topic d'un projet chez le broker."""
    base = f"{prefixe()}/{projet}"
    return ([(f"{base}/stats/{cle}", "") for cle in COMPTEURS] + [(f"{base}/prochaine/{cle}", "") for cle in PROCHAINE]
            + [(f"{base}/etat", "")])


def envoyer(messages):
    """Publie des messages retenus en une connexion. Retourne None si tout est parti, sinon le message d'erreur."""
    try:
        with client() as c:
            for topic, charge in messages:
                c.publier(topic, charge, retain=True)
    except (mqtt.ErreurMQTT, ValueError) as e:
        return str(e)
    return None


# ---------------------------------------------------------------------------------------------- après une modification
def apres_modification(bilan):
    """Publie l'état du projet modifié (et du projet de destination d'un `task move`). Ne lève jamais.

    Appelé par `hooks.declencher` à la fin d'une commande qui a modifié quelque chose, que des hooks soient définis ou non.
    L'état est lu tant que le verrou de la base est tenu, puis le verrou est relâché avant d'aller sur le réseau.
    """
    try:
        if not (bilan.get("modifie") and bilan.get("commande")) or not actif():
            return
        if bilan["commande"].startswith("view_"):          # les vues ne changent pas les tâches
            return
        if bilan["commande"] in ("project_delete", "project_rename"):
            return                                         # déjà traités par `apres_projet` (effacement de l'ancien nom)
        projets = [config.projet()]
        destination = (bilan.get("champs") or {}).get("to")
        if destination and destination != projets[0]:
            projets.append(destination)
        projets = [p for p in projets if config.existe(p)]
        titres = avec_titres()
        messages = [m for p in projets for m in messages_etat(p, calculer_etat(_taches(p)), titres)]
        verrou.liberer()
        erreur = envoyer(messages)
        if erreur:
            avertir(f"{erreur} ; état non publié (`todo mqtt publish` pour réessayer)")
        else:
            journal.informer("mqtt_publish", projects=",".join(projets), messages=len(messages))
    except Exception as e:                                 # un bug ici ne doit jamais faire échouer la commande
        avertir(f"erreur interne ({e})")


def apres_projet(ancien, nouveau=None):
    """Projet supprimé (`nouveau` None) ou renommé : efface ses topics, et publie ceux du nouveau nom. Ne lève jamais."""
    try:
        if not actif():
            return
        messages = messages_effacement(ancien)
        if nouveau:
            messages += messages_etat(nouveau, calculer_etat(_taches(nouveau)), avec_titres())
        erreur = envoyer(messages)
        if erreur:
            avertir(f"{erreur} ; les topics du projet '{ancien}' restent sur le broker (`todo mqtt clear --name {ancien}`)")
    except Exception as e:
        avertir(f"erreur interne ({e})")


# ---------------------------------------------------------------------------------------------- commandes `todo mqtt …`
def _non_configure():
    journal.echec("mqtt_not_configured")
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} aucun broker configuré (réglage mqtt.host ou TODO_MQTT_HOST).",
          file=sys.stderr)
    return False


def _afficher(messages, fmt, envoye, titre):
    """Messages publiés (ou qui le seraient, avec --dry-run) : topic et charge."""
    from .formats import imprimer_plain, tableau
    if fmt == "json":
        print(json.dumps({"sent": envoye, "broker": hote() or None, "messages": [{"topic": t, "payload": c, "retain": True}
                                                                                  for t, c in messages]},
                         indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain(messages)
    elif fmt == "table":
        print(tableau(("TOPIC", "CHARGE"), [(t, c if c else "(vide)") for t, c in messages]))
    else:
        print(f"\n {couleurs.CLR_CYAN}─── 📡 {titre} ───{couleurs.CLR_RESET}")
        largeur = max(len(t) for t, _ in messages)
        for t, c in messages:
            print(f"  {t:<{largeur}}  {couleurs.CLR_BOLD}{c if c else couleurs.CLR_DIM + '(vide : efface le message retenu)'}"
                  f"{couleurs.CLR_RESET}")
        if envoye:
            print(f"\n  ✅ {len(messages)} message(s) retenu(s) publié(s) sur {hote()}.\n")
        else:
            print(f"\n  {couleurs.CLR_DIM}Simulation (--dry-run) : rien n'a été envoyé.{couleurs.CLR_RESET}\n")


def commande_publier(tous_projets=False, simulation=False, fmt="text"):
    """`mqtt publish` : publie maintenant l'état du projet courant (ou de tous), par exemple depuis cron après minuit."""
    if not simulation and not hote():
        return _non_configure()
    projets = config.projets() if tous_projets else [config.projet()]
    titres = avec_titres()
    messages = [m for p in projets for m in messages_etat(p, calculer_etat(_taches(p)), titres)]
    return _publier(messages, simulation, fmt, f"ÉTAT · {', '.join(projets)}", "mqtt_publish", projets)


def commande_effacer(nom=None, simulation=False, fmt="text"):
    """`mqtt clear` : efface du broker les messages retenus d'un projet (le courant, ou `--name` : un projet déjà supprimé)."""
    if nom is not None:
        try:
            config.valider_nom(nom)
        except ValueError as e:
            journal.echec("invalid_project_name", projet=nom)
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e}", file=sys.stderr)
            return False
    if not simulation and not hote():
        return _non_configure()
    projet = nom or config.projet()
    return _publier(messages_effacement(projet), simulation, fmt, f"EFFACEMENT · {projet}", "mqtt_clear", [projet])


def _publier(messages, simulation, fmt, titre, evenement, projets):
    if simulation:
        _afficher(messages, fmt, False, titre)
        return True
    verrou.liberer()                                       # pas de verrou de la base pendant l'accès au réseau
    erreur = envoyer(messages)
    if erreur:
        journal.echec("mqtt_unreachable", detail=erreur)
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} MQTT : {erreur}", file=sys.stderr)
        return False
    journal.informer(evenement, projects=",".join(projets), messages=len(messages))
    _afficher(messages, fmt, True, titre)
    return True


def commande_verifier(fmt="text"):
    """`mqtt check` : se connecte au broker et se déconnecte aussitôt, pour vérifier hôte, port, TLS et identifiants."""
    if not hote():
        return _non_configure()
    c = client()
    try:
        c.connecter()
        c.deconnecter()
        erreur = None
    except mqtt.ErreurMQTT as e:
        erreur = str(e)
    cible = f"{c.hote}:{c.port}"
    if erreur:
        journal.echec("mqtt_unreachable", detail=erreur)
    else:
        journal.informer("mqtt_check", broker=cible)
    if fmt == "json":
        print(json.dumps({"ok": not erreur, "broker": cible, "tls": c.tls, "username": c.utilisateur or None, "error": erreur},
                         indent=2, ensure_ascii=False))
    elif erreur:
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} MQTT : {erreur}", file=sys.stderr)
    elif fmt == "plain":
        print(f"ok\t{cible}")
    else:
        print(f" ✅ Connexion acceptée par {cible}" + (" (TLS)" if c.tls else "") + (f", utilisateur « {c.utilisateur} »" if c.utilisateur else "")
              + ".")
    return not erreur


# ---------------------------------------------------------------------------------------------- `todo mqtt watch`
def _hexa(octets, maxi=48):
    texte = " ".join(f"{o:02x}" for o in octets[:maxi])
    return texte + (f" … ({len(octets)} octets)" if len(octets) > maxi else "")


def _tracer(sens, octets):
    """`--hex` : chaque paquet envoyé (→) ou reçu (←), son type et ses premiers octets, sur stderr."""
    nom = mqtt.NOMS.get(octets[0] >> 4, f"type {octets[0] >> 4}")
    print(f" {couleurs.CLR_DIM}{sens} {nom:<10} {_hexa(octets)}{couleurs.CLR_RESET}", file=sys.stderr, flush=True)


def _info(texte, fmt):
    """Messages d'état : sur stdout en texte, sur stderr sinon (stdout ne garde que les messages reçus, pour un pipe)."""
    print(texte, file=sys.stdout if fmt == "text" else sys.stderr, flush=True)


def _afficher_message(m, fmt):
    heure = datetime.now().strftime("%H:%M:%S")
    charge = m.texte()
    if fmt == "json":
        print(json.dumps({"time": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"), "topic": m.topic, "payload": charge,
                          "retain": m.retain, "qos": m.qos}, ensure_ascii=False), flush=True)
    elif fmt == "plain":
        print("\t".join((heure, "1" if m.retain else "0", str(m.qos), m.topic,
                         charge.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n"))), flush=True)
    else:
        marque = f"{couleurs.CLR_DIM}retenu {couleurs.CLR_RESET}" if m.retain else f"{couleurs.CLR_CYAN}nouveau{couleurs.CLR_RESET}"
        valeur = charge if charge else f"{couleurs.CLR_DIM}(vide : message retenu effacé){couleurs.CLR_RESET}"
        print(f"  {couleurs.CLR_DIM}{heure}{couleurs.CLR_RESET}  {marque}  {m.topic}  {couleurs.CLR_BOLD}{valeur}{couleurs.CLR_RESET}",
              flush=True)


def commande_observer(filtres=None, nombre=None, secondes=None, hexa=False, fmt="text"):
    """`mqtt watch` : s'abonne et affiche les messages qui arrivent, d'abord les retenus, puis les nouveaux, jusqu'à Ctrl+C
    (ou `--count` messages, ou `--seconds` secondes)."""
    if not hote():
        return _non_configure()
    fmt = "text" if fmt == "table" else fmt
    filtres = filtres or [f"{prefixe()}/#"]
    for f in filtres:
        try:
            mqtt.valider_filtre(f)
        except ValueError as e:
            journal.echec("invalid_topic_filter", filtre=f)
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e}", file=sys.stderr)
            return False
    c = client()
    if hexa:
        c.trace = _tracer
    recus = retenus = 0
    fin = None if secondes is None else datetime.now().timestamp() + secondes
    try:
        c.connecter()
        c.abonner(filtres)
        _info(f"\n {couleurs.CLR_CYAN}─── 👀 {', '.join(filtres)} · {c.hote}:{c.port} ───{couleurs.CLR_RESET}"
              f"\n  {couleurs.CLR_DIM}Les messages retenus arrivent d'abord, puis les nouveaux. Ctrl+C pour arrêter.{couleurs.CLR_RESET}", fmt)
        while nombre is None or recus < nombre:
            attente = None if fin is None else fin - datetime.now().timestamp()
            if attente is not None and attente <= 0:
                break
            m = c.recevoir(attente)
            if m is None:
                break                                      # --seconds écoulées
            recus += 1
            retenus += m.retain
            _afficher_message(m, fmt)
        c.deconnecter()
    except KeyboardInterrupt:
        c.deconnecter()
        if fmt == "text":
            print()
    except mqtt.ErreurMQTT as e:
        c.fermer()
        journal.echec("mqtt_unreachable", detail=str(e))
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} MQTT : {e}", file=sys.stderr)
        return False
    journal.informer("mqtt_watch", filters=",".join(filtres), received=recus, retained=retenus)
    _info(f"\n  {recus} message(s) reçu(s), dont {retenus} retenu(s).\n" if fmt == "text"
          else f"{recus} message(s) reçu(s), dont {retenus} retenu(s).", fmt)
    return True
