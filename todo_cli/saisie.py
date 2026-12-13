"""Saisie rapide : extrait date, priorité, tags et récurrence d'un titre libre.

    todo add 'Appeler Paul demain !high #pro #urgent ~weekly'

Marqueurs reconnus (un mot isolé, séparé par des espaces) :
  - date         : aujourd'hui, demain, après-demain, +3d / +2w / +1m / +1y, un jour de la semaine
                   ou AAAA-MM-JJ, avec ou sans « @ » (`@lundi`) ; avec `prefixe_obligatoire`, seule la
                   forme `@lundi` est une date, et `lundi` reste dans le titre ;
  - priorité     : `!high` `!medium` `!low` (ou `!haute` `!moyenne` `!basse`, `!h` `!m` `!l`) ;
  - tag          : `#pro` (commence par une lettre : `#42` reste dans le titre) ;
  - récurrence   : `~weekly`, `~2w`, `~mensuel`…
Un mot qui ressemble à un marqueur sans en être un (`!bravo`, `@truc`) reste dans le titre.
Si plusieurs marqueurs de même nature sont présents, le dernier l'emporte (les tags s'additionnent).
"""
import re
from .dates import _parser_recurrence, _resoudre_date, _sans_accents

_PRIORITES = {"high": "high", "haute": "high", "h": "high",
              "medium": "medium", "moyenne": "medium", "m": "medium",
              "low": "low", "basse": "low", "l": "low"}
_TAG = re.compile(r"#([^\W\d_][\w-]*)")


def analyser_titre(texte, due=True, prio=True, tags=True, repeat=True, prefixe_obligatoire=False):
    """Analyse un titre de saisie rapide.

    Les paramètres due / prio / tags / repeat désactivent l'extraction du marqueur correspondant
    (utile quand l'option explicite équivalente est fournie : elle est prioritaire et le mot reste
    alors dans le titre). prefixe_obligatoire : une date n'est reconnue que précédée de « @ »
    (réglage [add] date_prefix = required), pour qu'un « demain » du titre n'en soit pas une.

    Retourne un dict : titre (nettoyé), due (texte de date), prio, tags (liste), repeat — None ou
    liste vide pour ce qui n'a pas été trouvé — et `trouve` (vrai si quelque chose a été extrait).
    Si le titre se réduirait à rien, il est conservé tel quel et rien n'est extrait.
    """
    mots = _classer(texte, due, prio, tags, repeat, prefixe_obligatoire)
    res = {"titre": texte, "due": None, "prio": None, "tags": [], "repeat": None, "trouve": False}
    restants = [m for m, nature, _ in mots if nature == "titre"]
    if len(restants) == len(mots) or not restants:
        return res
    for _mot, nature, valeur in mots:
        if nature == "tag":
            if valeur not in res["tags"]:
                res["tags"].append(valeur)
        elif nature != "titre":
            res[nature] = valeur                      # le dernier marqueur de chaque nature l'emporte
    return {**res, "titre": " ".join(restants), "trouve": True}


def _classer(texte, due=True, prio=True, tags=True, repeat=True, prefixe_obligatoire=False):
    """Chaque mot du texte avec sa nature (titre, due, prio, tags, repeat) et sa valeur : la règle de la saisie rapide."""
    resultat = []
    for mot in texte.split():
        if prio and mot.startswith("!") and _sans_accents(mot[1:]).lower() in _PRIORITES:
            resultat.append((mot, "prio", _PRIORITES[_sans_accents(mot[1:]).lower()]))
        elif tags and _TAG.fullmatch(mot):
            resultat.append((mot, "tag", mot[1:].lower()))
        elif repeat and mot.startswith("~") and _parser_recurrence(mot[1:]) is not None:
            resultat.append((mot, "repeat", mot[1:]))
        elif due and (not prefixe_obligatoire or mot.startswith("@")) and _resoudre_date(mot.lstrip("@") if mot.startswith("@") else mot) is not None:
            resultat.append((mot, "due", mot.lstrip("@") if mot.startswith("@") else mot))
        else:
            resultat.append((mot, "titre", None))
    return resultat


_NATURES = {"titre": "titre", "due": "echeance", "prio": "priorite", "tag": "tag", "repeat": "recurrence"}
_LIBELLES_PRIORITE = {"high": "haute", "medium": "moyenne", "low": "basse"}


def apercu(texte, litteral=False, explicites=(), boite=False, aujourdhui=None):
    """Ce que la saisie rapide comprendrait de `texte`, sans rien créer (4.45.0 : `todo task parse`, `GET /api/v1/parse`, web).

    Mêmes règles que `todo add` (et que `todo inbox add` avec `boite`) : `explicites` liste les champs donnés à part
    (`due`, `prio`, `tags`, `repeat`), dont les marqueurs restent alors dans le titre ; `litteral` désactive tout.
    Retourne le titre, l'échéance (texte saisi et date résolue), la priorité (trouvée, et celle qui s'appliquera), les tags
    (avec celui de la boîte), la récurrence et son libellé, chaque mot avec sa nature (`ignore` : un marqueur que le dernier
    de même nature remplace), et des avertissements en clair.
    """
    from datetime import date
    from . import reglages
    from .dates import _libelle_recurrence
    aujourdhui = aujourdhui or date.today()
    texte = " ".join((texte or "").split())
    prefixe = reglages.obtenir("add", "date_prefix") == "required"
    explicites = set(explicites)
    if litteral:
        mots = [(m, "titre", None) for m in texte.split()]
    else:
        mots = _classer(texte, due="due" not in explicites, prio="prio" not in explicites, tags="tags" not in explicites,
                        repeat="repeat" not in explicites, prefixe_obligatoire=prefixe)
    analyse = analyser_titre(texte, due="due" not in explicites, prio="prio" not in explicites, tags="tags" not in explicites,
                             repeat="repeat" not in explicites, prefixe_obligatoire=prefixe) if not litteral else None
    compris = bool(analyse and analyse["trouve"])
    avertissements = []
    if not compris:
        if any(n != "titre" for _, n, _ in mots):
            avertissements.append("Le titre ne serait fait que de marqueurs : le texte est gardé tel quel.")
        mots = [(m, "titre", None) for m, _, _ in mots]
        analyse = {"titre": texte, "due": None, "prio": None, "tags": [], "repeat": None}
    # le dernier marqueur de chaque nature (sauf les tags, qui s'additionnent) l'emporte : les précédents sont ignorés
    derniers = {}
    for i, (_m, nature, _v) in enumerate(mots):
        if nature not in ("titre", "tag"):
            derniers[nature] = i
    jetons = []
    for i, (mot, nature, _valeur) in enumerate(mots):
        jeton = {"texte": mot, "nature": _NATURES[nature]}
        if nature not in ("titre", "tag") and derniers[nature] != i:
            jeton["ignore"] = True
        jetons.append(jeton)
    for nature, libelle in (("due", "dates"), ("prio", "priorités"), ("repeat", "récurrences")):
        doubles = [m for m, n, _ in mots if n == nature]
        if len(doubles) > 1:
            avertissements.append(f"Plusieurs {libelle} ({', '.join(doubles)}) : la dernière l'emporte.")
    echeance = None
    if analyse["due"]:
        echeance = _resoudre_date(analyse["due"], aujourdhui)
        if echeance is not None and echeance < aujourdhui:
            avertissements.append(f"L'échéance {echeance.isoformat()} est déjà passée.")
    if prefixe and not litteral and "due" not in explicites and any(n == "titre" and _resoudre_date(m) is not None for m, n, _ in mots):
        avertissements.append("Les dates s'écrivent avec « @ » ([add] date_prefix = required) : « demain » seul reste dans le titre.")
    tags = list(analyse["tags"])
    if boite:
        from .boite import tag as tag_boite
        tags = list(dict.fromkeys([tag_boite(), *tags]))
    return {
        "texte": texte, "titre": analyse["titre"], "compris": compris, "litteral": bool(litteral), "boite": bool(boite),
        "echeance": echeance.isoformat() if echeance else None, "echeance_texte": analyse["due"],
        "priorite": analyse["prio"], "priorite_effective": analyse["prio"] or reglages.obtenir("add", "priority"),
        "priorite_libelle": _LIBELLES_PRIORITE.get(analyse["prio"] or reglages.obtenir("add", "priority")),
        "tags": tags, "recurrence": _parser_recurrence(analyse["repeat"]) if analyse["repeat"] else None,
        "recurrence_libelle": _libelle_recurrence(_parser_recurrence(analyse["repeat"])) if analyse["repeat"] else None,
        "jetons": jetons, "avertissements": avertissements,
    }


CHAMPS_EXPLICITES = ("due", "prio", "tags", "repeat")


def commande_apercu(textes, litteral=False, boite=False, garder="", fmt="text"):
    """`todo task parse` : affiche l'aperçu de chaque texte (texte, plain ou JSON : un objet, ou une liste s'il y en a
    plusieurs). Ne lit ni n'écrit la base."""
    import json
    import sys
    from . import couleurs
    explicites = [c.strip() for c in garder.split(",") if c.strip()]
    inconnus = [c for c in explicites if c not in CHAMPS_EXPLICITES]
    if inconnus:
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --keep : champ(s) inconnu(s) {', '.join(inconnus)} "
              f"(possibles : {', '.join(CHAMPS_EXPLICITES)}).", file=sys.stderr)
        return False
    if isinstance(textes, str):
        textes = [textes]
    apercus = [apercu(t, litteral=litteral, explicites=explicites, boite=boite) for t in textes]
    if fmt == "json":
        print(json.dumps(apercus[0] if len(apercus) == 1 else apercus, ensure_ascii=False, indent=2))
        return True
    for i, a in enumerate(apercus):
        if i and fmt != "plain":
            print()
        _afficher_apercu(a, fmt)
    return True


def _afficher_apercu(a, fmt):
    from . import couleurs
    if fmt == "plain":
        print("\t".join([a["titre"], a["echeance"] or "", a["priorite_effective"], ",".join(a["tags"]), a["recurrence"] or ""]))
        return
    c = couleurs
    print(f"  Titre      {c.CLR_BOLD}{a['titre']}{c.CLR_RESET}")
    if a["echeance"]:
        print(f"  Échéance   {a['echeance']}  {c.CLR_DIM}({a['echeance_texte']}){c.CLR_RESET}")
    print(f"  Priorité   {a['priorite_libelle']}" + ("" if a["priorite"] else f"  {c.CLR_DIM}(par défaut){c.CLR_RESET}"))
    if a["tags"]:
        print(f"  Tags       {' '.join('#' + t for t in a['tags'])}")
    if a["recurrence"]:
        print(f"  Répétition {a['recurrence_libelle']}  {c.CLR_DIM}({a['recurrence']}){c.CLR_RESET}")
    if not a["compris"] and not a["litteral"] and not a["avertissements"]:
        print(f"  {c.CLR_DIM}Aucun marqueur : le texte est le titre.{c.CLR_RESET}")
    for avertissement in a["avertissements"]:
        print(f"  {c.CLR_TODO}⚠️  {avertissement}{c.CLR_RESET}")
