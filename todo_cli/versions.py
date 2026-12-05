"""Commande `task history` : consulter (et purger) les versions successives d'une tâche."""
import dbm
import json
import sys

from . import config, couleurs, historique, journal
from .formats import imprimer_plain, tableau
from .stockage import _base_existe, _resoudre_id

_COURT = 60


def _texte(valeur):
    """Valeur d'un champ sur une ligne, tronquée."""
    if valeur is None or valeur == "" or valeur == []:
        return "—"
    texte = valeur if isinstance(valeur, str) else json.dumps(valeur, ensure_ascii=False)
    texte = " ".join(texte.split())
    return texte if len(texte) <= _COURT else texte[:_COURT - 1] + "…"


def _precedente(versions, i):
    return versions[i - 1]["tache"] if i else {}


def _resume(versions, i):
    """Champs modifiés par la version `i` par rapport à la précédente (la première : tous ceux qu'elle remplit)."""
    return historique.champs_modifies(_precedente(versions, i), versions[i]["tache"]) if i else ["(version initiale)"]


def _identifier(id_recherche):
    """Identifiant complet de la tâche vivante désignée, ou None (le message d'erreur est déjà affiché)."""
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à afficher.{couleurs.CLR_RESET}")
        return None
    with dbm.open(config.DB_NAME, "r") as db:
        cle = _resoudre_id(db, id_recherche)
    return cle.decode("utf-8", errors="replace") if cle is not None else None


def _vide(identifiant, fmt):
    if fmt == "json":
        print(json.dumps({"id": identifiant, "versions": []}, indent=2, ensure_ascii=False))
    elif fmt == "text":
        quoi = "L'historique est désactivé ([history] enabled)." if not historique.actif() else \
            "Aucune version enregistrée : l'historique de cette tâche commence à sa prochaine modification."
        print(f" 🕘 {couleurs.CLR_DIM}{quoi}{couleurs.CLR_RESET}")
    return True


def _lignes_diff(avant, apres):
    return [(c, _texte(avant.get(c)), _texte(apres.get(c))) for c in historique.champs_modifies(avant, apres)]


def commande_historique(id_recherche, numero=None, diff=False, purge=False, tout=False, confirmer=True, fmt="text"):
    """`task history [ID] [--version N] [--diff] [--purge] [--all]`. Retourne True si tout s'est bien passé."""
    if purge and tout:
        return _purger_tout(confirmer, fmt)
    if not id_recherche:
        print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Indiquez l'identifiant de la tâche.", file=sys.stderr)
        journal.echec("missing_argument")
        return False
    identifiant = _identifier(id_recherche)
    if identifiant is None:
        return False
    if purge:
        nb = historique.purger([identifiant])
        journal.noter(modifie=bool(nb), history_purged=nb)
        if fmt == "json":
            print(json.dumps({"id": identifiant, "purgee": bool(nb)}, indent=2, ensure_ascii=False))
        elif fmt == "text":
            print(f" 🧹 Historique de la tâche {identifiant[:8]} {'supprimé' if nb else 'déjà vide'}.")
        return True

    versions = historique.lire(identifiant)
    if not versions:
        return _vide(identifiant, fmt)

    if numero is not None:
        trouvees = [i for i, v in enumerate(versions) if v["n"] == numero]
        if not trouvees:
            existantes = ", ".join(str(v["n"]) for v in versions)
            print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Version {numero} introuvable pour la tâche {identifiant[:8]} (disponibles : {existantes}).", file=sys.stderr)
            journal.echec("unknown_version")
            return False
        i = trouvees[0]
        if diff:
            return _afficher_diff(identifiant, versions, [i], fmt)
        return _afficher_version(identifiant, versions[i], fmt)
    if diff:
        return _afficher_diff(identifiant, versions, list(range(len(versions))), fmt)
    return _afficher_liste(identifiant, versions, fmt)


def _afficher_liste(identifiant, versions, fmt):
    if fmt == "json":
        sortie = [{"n": v["n"], "date": v.get("date"), "origine": v.get("origine"), "commande": v.get("commande"), "rev": v.get("rev"),
                   "champs": _resume(versions, i) if i else None} for i, v in enumerate(versions)]
        print(json.dumps({"id": identifiant, "versions": sortie}, indent=2, ensure_ascii=False))
        return True
    lignes = [(str(v["n"]), v.get("date") or "—", v.get("origine") or "—", v.get("commande") or "—", ", ".join(_resume(versions, i)))
              for i, v in enumerate(versions)]
    if fmt == "plain":
        imprimer_plain(lignes)
    elif fmt == "table":
        print(tableau(("N", "DATE", "MACHINE", "COMMANDE", "CHAMPS MODIFIÉS"), lignes))
    else:
        print(f"\n {couleurs.CLR_CYAN}─── 🕘 HISTORIQUE de {identifiant[:8]} : {_texte(versions[-1]['tache'].get('titre'))} ───{couleurs.CLR_RESET}")
        for n, date, machine, commande, champs in lignes:
            print(f"  {couleurs.CLR_BOLD}v{n:<3}{couleurs.CLR_RESET} {date}  {couleurs.CLR_DIM}{machine} · {commande}{couleurs.CLR_RESET}  {champs}")
        print(f"  {couleurs.CLR_DIM}La dernière version est l'état actuel. `task history ID --version N` l'affiche, `--diff` montre les changements.{couleurs.CLR_RESET}")
    return True


def _afficher_version(identifiant, version, fmt):
    tache = {"id": identifiant, **version["tache"]}
    if fmt == "json":
        print(json.dumps({"n": version["n"], "date": version.get("date"), "origine": version.get("origine"),
                          "commande": version.get("commande"), "tache": tache}, indent=2, ensure_ascii=False))
        return True
    lignes = [(champ, _texte(valeur)) for champ, valeur in version["tache"].items()]
    if fmt == "plain":
        imprimer_plain(lignes)
    elif fmt == "table":
        print(tableau(("CHAMP", "VALEUR"), lignes))
    else:
        print(f"\n {couleurs.CLR_CYAN}─── 🕘 VERSION {version['n']} de {identifiant[:8]} ({version.get('date') or 'date inconnue'}) ───{couleurs.CLR_RESET}")
        for champ, valeur in lignes:
            print(f"  {couleurs.CLR_BOLD}{champ:<16}{couleurs.CLR_RESET} {valeur}")
    return True


def _afficher_diff(identifiant, versions, indices, fmt):
    blocs = []
    for i in indices:
        if i == 0:
            continue                      # la première version n'a rien avant elle
        blocs.append((versions[i]["n"], versions[i].get("date"), versions[i].get("commande"),
                      _lignes_diff(versions[i - 1]["tache"], versions[i]["tache"]),
                      historique.champs_modifies(versions[i - 1]["tache"], versions[i]["tache"])))
    if fmt == "json":
        sortie = [{"n": versions[i]["n"], "date": versions[i].get("date"), "commande": versions[i].get("commande"),
                   "changements": {c: {"avant": versions[i - 1]["tache"].get(c), "apres": versions[i]["tache"].get(c)}
                                   for c in historique.champs_modifies(versions[i - 1]["tache"], versions[i]["tache"])}}
                  for i in indices if i]
        print(json.dumps({"id": identifiant, "differences": sortie}, indent=2, ensure_ascii=False))
        return True
    if not blocs:
        if fmt == "text":
            print(f" 🕘 {couleurs.CLR_DIM}Version initiale : rien à comparer.{couleurs.CLR_RESET}")
        return True
    if fmt == "plain":
        imprimer_plain((str(n), champ, avant, apres) for n, _, _, lignes, _ in blocs for champ, avant, apres in lignes)
    elif fmt == "table":
        print(tableau(("N", "CHAMP", "AVANT", "APRÈS"), [(str(n), champ, avant, apres) for n, _, _, lignes, _ in blocs for champ, avant, apres in lignes]))
    else:
        for n, date, commande, lignes, _ in blocs:
            print(f"\n {couleurs.CLR_BOLD}v{n}{couleurs.CLR_RESET} {date or ''} {couleurs.CLR_DIM}({commande or '—'}){couleurs.CLR_RESET}")
            for champ, avant, apres in lignes:
                print(f"    {champ:<16} {couleurs.CLR_DEL}{avant}{couleurs.CLR_RESET} → {couleurs.CLR_DONE}{apres}{couleurs.CLR_RESET}")
    return True


def _purger_tout(confirmer, fmt):
    ids = historique.identifiants()
    if not ids:
        if fmt == "text":
            print(f" 🕘 {couleurs.CLR_DIM}Aucun historique à supprimer.{couleurs.CLR_RESET}")
        return True
    if confirmer:
        try:
            reponse = input(f" {couleurs.CLR_DEL}⚠️ Supprimer{couleurs.CLR_RESET} l'historique de {len(ids)} tâche(s) du projet ? (y/N) : ").strip().lower()
        except EOFError:
            reponse = ""
        if reponse != "y":
            print(" ❌ Opération annulée.")
            return False
    nb = historique.purger()
    journal.noter(modifie=True, history_purged=nb)
    if fmt == "json":
        print(json.dumps({"purgees": nb}, indent=2))
    elif fmt == "text":
        print(f" 🧹 Historique supprimé pour {nb} tâche(s).")
    return True
