"""`todo inbox triage` : trier la boîte de capture une tâche à la fois, au clavier (lignes de texte, aucune dépendance, utilisable en SSH).

Pour chaque tâche (la plus ancienne d'abord) on prépare des changements (`d` échéance, `p` priorité, `g` tags, `e` titre, `n` note), puis
Entrée les applique et retire la tâche de la boîte (« c'est trié »). `m` la range dans un autre projet, `f` la termine, `x` la supprime,
`s` la laisse dans la boîte pour plus tard, `q` quitte.

Chaque action est une vraie commande de `todo` lancée dans un sous-processus (`task edit`, `done`, `task move`, `task remove`,
`inbox clear`) : hooks, webhook, journal, verrous, sauvegarde et `undo` se comportent exactement comme pour cette commande tapée à la
main ; `todo undo` annule la dernière action. Ce module ne touche jamais à la base lui-même et ne tient aucun verrou pendant qu'il attend
la frappe.
"""
import json
import os
import subprocess
import sys

from . import config, couleurs, journal
from .boite import _erreur, tag

_PROGRAMME = "import sys; sys.path.insert(0, {racine!r}); sys.argv[0] = 'todo'; from todo_cli.cli import executer; executer()"
_AIDE = """  Entrée / t   c'est trié : applique les changements préparés et retire la tâche de la boîte
  d DATE       échéance (demain, +3d, lundi, 2026-12-01 ; none pour l'effacer)
  p PRIO       priorité : low, medium ou high (l, m, h)
  g TAGS       ajoute des tags (pro,maison)
  e TITRE      nouveau titre
  n NOTE       ajoute une note
  m PROJET     déplace la tâche dans ce projet (elle quitte la boîte)
  f            terminée tout de suite (« fait en deux minutes »)
  x            supprime (corbeille, `todo undo` possible) après confirmation
  s            passer : la tâche reste dans la boîte
  r            annuler les changements préparés
  ?            cette aide        q   quitter"""
_PRIORITES = {"l": "low", "low": "low", "m": "medium", "medium": "medium", "h": "high", "high": "high"}


class _Fin(Exception):
    """Fin de saisie (Ctrl-D) ou demande de quitter."""


def _lancer(argv, fichier_config=None, projet=None):
    """(code, sortie, erreur) d'une commande `todo` dans un sous-processus, sans couleurs, sur le projet de la boîte (ou `projet`)."""
    racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = ["--color=never", f"--project={projet or config.projet()}"]
    if fichier_config:
        base.append(f"--config={fichier_config}")
    env = {k: v for k, v in os.environ.items() if k not in ("TODO_PROJECT", "TODO_FORMAT", "TODO_COLOR")}
    argv = list(argv)
    place = argv.index("--") if "--" in argv else len(argv)                # les options globales avant `--` : jamais prises pour un identifiant
    argv[place:place] = base
    r = subprocess.run([sys.executable, "-c", _PROGRAMME.format(racine=racine), *argv], capture_output=True, text=True,
                       env=env, stdin=subprocess.DEVNULL, timeout=120)
    return r.returncode, r.stdout, r.stderr


def _message(texte):
    """Première ligne utile d'une sortie de commande, sans pictogramme de tête."""
    import re
    for ligne in (texte or "").splitlines():
        ligne = re.sub(r"\x1b\[[0-9;]*m", "", ligne).strip()
        if ligne:
            return re.sub(r"^[^\w'\"`(]+", "", ligne) or ligne
    return ""


def _lire(invite):
    try:
        return input(invite)
    except EOFError:
        raise _Fin() from None


def _afficher(t, rang, total):
    pale, gras, rst = couleurs.CLR_DIM, couleurs.CLR_BOLD, couleurs.CLR_RESET
    age = t.get("age_jours", 0)
    autres = [x for x in t.get("tags", []) if x != tag()]
    print(f"\n [{rang}/{total}] {gras}{t['titre']}{rst}")
    print(f"      {pale}capturée il y a {age} j · priorité {t['priorite']} · échéance {t.get('date_echeance') or '—'}"
          + (f" · #{' #'.join(autres)}" if autres else "") + rst)
    description = (t.get("description") or "").strip()
    if description:
        lignes = description.splitlines()
        for ligne in lignes[:4]:
            print(f"      {pale}│{rst} {ligne[:100]}")
        if len(lignes) > 4:
            print(f"      {pale}│ … ({len(lignes) - 4} ligne(s) de plus){rst}")


def _resume(en_attente):
    noms = {"due": "échéance", "prio": "priorité", "tags": "tags", "title": "titre", "note": "note"}
    return ", ".join(f"{noms[k]} → {v}" for k, v in en_attente.items())


def _appliquer(identifiant, en_attente, fichier_config):
    """Un seul `task edit` : changements préparés + retrait du tag de la boîte. Retourne (ok, message)."""
    argv = ["task", "edit", "-y", f"--remove-tag={tag()}"]
    if "title" in en_attente:
        argv.append(f"--title={en_attente['title']}")
    for cle, option in (("due", "--due"), ("prio", "--prio"), ("note", "--note")):
        if cle in en_attente:
            argv.append(f"{option}={en_attente[cle]}")
    if "tags" in en_attente:
        argv.append(f"--add-tag={en_attente['tags']}")
    code, sortie, erreur = _lancer([*argv, "--", identifiant], fichier_config)
    return code == 0, _message(erreur or sortie)


def _executer(argv, identifiant, fichier_config, projet=None):
    code, sortie, erreur = _lancer([*argv, "--", identifiant], fichier_config, projet)
    return code == 0, _message(erreur or sortie)


def commande_trier(maximum, fichier_config=None):
    """`inbox triage` : boucle interactive. Retourne False si une action a échoué (code de sortie 1)."""
    if maximum is not None and maximum < 1:
        return _erreur("invalid_value", "--max doit être un entier supérieur ou égal à 1.")
    try:
        import readline  # noqa: F401  (édition de ligne et historique pour input(), si disponible)
    except ImportError:
        pass
    code, sortie, erreur = _lancer(["inbox", "list", "--format=json"], fichier_config)
    if code != 0:
        return _erreur("triage_list_failed", _message(erreur or sortie) or "lecture de la boîte impossible.")
    try:
        taches = json.loads(sortie)
    except ValueError:
        return _erreur("triage_list_failed", "réponse illisible de `inbox list`.")
    sortie_liste = taches
    if not taches:
        print(f" {couleurs.CLR_DIM}📥 Rien à trier : la boîte est vide.{couleurs.CLR_RESET}")
        return True
    code, sortie, _ = _lancer(["project", "list", "--format=json"], fichier_config)
    try:
        projets = {p["projet"] for p in json.loads(sortie).get("projets", [])} if code == 0 else set()
    except (ValueError, AttributeError, KeyError, TypeError):
        projets = set()
    total = len(taches) if maximum is None else min(len(taches), maximum)
    taches = taches[:total]
    print(f" 📥 {total} tâche(s) à trier (la plus ancienne d'abord, projet « {config.projet()} »). "
          f"{couleurs.CLR_DIM}? : aide · Entrée : c'est trié · q : quitter{couleurs.CLR_RESET}")
    bilan = {"triees": 0, "terminees": 0, "deplacees": 0, "supprimees": 0, "passees": 0}
    echecs = 0
    try:
        for rang, t in enumerate(taches, start=1):
            _afficher(t, rang, total)
            en_attente = {}
            while True:
                invite = f" {couleurs.CLR_DIM}[{_resume(en_attente)}]{couleurs.CLR_RESET}\n" if en_attente else ""
                reponse = _lire(invite + " ➜ ").strip()
                mot, _, argument = reponse.partition(" ")
                mot, argument = mot.lower(), argument.strip()
                if reponse == "" or mot == "t":
                    ok, message = _appliquer(t["id"], en_attente, fichier_config)
                    if ok:
                        bilan["triees"] += 1
                        print(f"   {couleurs.CLR_DONE}✓ Trié.{couleurs.CLR_RESET}")
                        break
                    echecs += 1
                    print(f"   {couleurs.CLR_DEL}❌ {message}{couleurs.CLR_RESET} (corrigez avec d, p, g, e, n ou r, ou passez avec s)")
                elif mot in ("d", "p", "g", "e", "n"):
                    if not argument:
                        argument = _lire({"d": "   Échéance : ", "p": "   Priorité (low, medium, high) : ", "g": "   Tags à ajouter : ",
                                          "e": "   Nouveau titre : ", "n": "   Note : "}[mot]).strip()
                    if not argument:
                        print("   (rien changé)")
                    elif mot == "p" and argument.lower() not in _PRIORITES:
                        print("   Priorité : low, medium ou high (l, m, h).")
                    else:
                        cle = {"d": "due", "p": "prio", "g": "tags", "e": "title", "n": "note"}[mot]
                        en_attente[cle] = _PRIORITES[argument.lower()] if mot == "p" else argument.replace(" ", "") if mot == "g" else argument
                elif mot == "r":
                    en_attente.clear()
                    print("   (changements annulés)")
                elif mot == "m":
                    cible = argument or _lire("   Projet cible : ").strip()
                    if not cible:
                        print("   (rien changé)")
                    elif projets and cible not in projets:
                        print(f"   Projet inconnu : « {cible} » (`todo project list`).")
                    elif cible == config.projet():
                        print("   C'est déjà ce projet : utilisez Entrée.")
                    else:
                        ok, message = (True, "")
                        if en_attente:                                    # changements préparés : un `task edit` qui retire aussi le tag
                            ok, message = _appliquer(t["id"], en_attente, fichier_config)
                        if ok:
                            ok, message = _executer(["task", "move", "-y", f"--to={cible}"], t["id"], fichier_config)
                        if ok and not en_attente:                         # le tag est encore là : on le retire dans le projet d'arrivée
                            reussi, motif = _executer(["inbox", "clear"], t["id"], fichier_config, cible)
                            if not reussi:
                                print(f"   {couleurs.CLR_DEL}⚠️ Déplacée, mais le tag « {tag()} » n'a pas pu être retiré : {motif}{couleurs.CLR_RESET}")
                        if ok:
                            bilan["deplacees"] += 1
                            print(f"   ➜ Déplacée dans « {cible} ».")
                            break
                        echecs += 1
                        print(f"   {couleurs.CLR_DEL}❌ {message}{couleurs.CLR_RESET}")
                elif mot == "f":
                    ok, message = (True, "")
                    if en_attente:
                        ok, message = _appliquer(t["id"], en_attente, fichier_config)
                    if ok:
                        ok, message = _executer(["done", "-y"], t["id"], fichier_config)
                    if ok:
                        bilan["terminees"] += 1
                        print("   ✓ Terminée.")
                        break
                    echecs += 1
                    print(f"   {couleurs.CLR_DEL}❌ {message}{couleurs.CLR_RESET}")
                elif mot == "x":
                    if _lire(f"   Supprimer « {t['titre'][:50]} » ? (o/N) ").strip().lower() in ("o", "oui", "y", "yes"):
                        ok, message = _executer(["task", "remove", "-y"], t["id"], fichier_config)
                        if ok:
                            bilan["supprimees"] += 1
                            print("   ✓ Supprimée (`todo undo` l'annule).")
                            break
                        echecs += 1
                        print(f"   {couleurs.CLR_DEL}❌ {message}{couleurs.CLR_RESET}")
                elif mot == "s":
                    bilan["passees"] += 1
                    print("   → Passée : elle reste dans la boîte.")
                    break
                elif mot == "q":
                    raise _Fin()
                elif mot in ("?", "h", "aide"):
                    print(_AIDE)
                else:
                    print("   Commande inconnue (? pour l'aide).")
    except (_Fin, KeyboardInterrupt):
        print()
    fait = bilan["triees"] + bilan["terminees"] + bilan["deplacees"] + bilan["supprimees"]
    parties = [f"{n} {nom}" for nom, n in (("triée(s)", bilan["triees"]), ("terminée(s)", bilan["terminees"]), ("déplacée(s)", bilan["deplacees"]),
                                            ("supprimée(s)", bilan["supprimees"]), ("passée(s)", bilan["passees"])) if n]
    reste = len(sortie_liste) - fait
    print(f" 📥 Tri terminé : {', '.join(parties) if parties else 'rien fait'}."
          + (f" {reste} tâche(s) restent dans la boîte." if reste else " La boîte est vide."))
    journal.informer("inbox_triage", faites=fait, passees=bilan["passees"], echecs=echecs)
    return echecs == 0
