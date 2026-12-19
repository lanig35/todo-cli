"""Étapes (checklist) des tâches : une liste d'éléments à cocher, rangée dans la tâche comme les notes.

Chaque étape est `{"id", "texte", "fait", "date_fait"}`. En ligne de commande, une étape se désigne par son **numéro** (1, 2, 3…, dans
l'ordre de la liste) ; l'`id` interne (`s1`, `s2`…) ne change jamais, même si l'on réordonne : c'est lui qu'utiliseront l'API et le web.
La progression (`{"faits": 2, "total": 5}`) se calcule, elle n'est jamais stockée. Les étapes suivent la tâche : sauvegardes et `undo`.
"""
import json
import re
import sys
from datetime import datetime
from . import couleurs, journal
from . import revision
from .formats import imprimer_plain, tableau

LIMITE = 20                 # étapes par tâche
LONGUEUR_MAX = 200          # caractères par étape

_ID = re.compile(r"^s(\d+)$")
_PUCE = re.compile(r"^\s*[-*]\s+(?:\[([ xX])\]\s*)?(.*)$")


class ErreurEtape(Exception):
    """Refus d'une opération sur les étapes : `code` (journal), `message` (utilisateur), `champs` (journal)."""

    def __init__(self, code, message, **champs):
        super().__init__(message)
        self.code, self.message, self.champs = code, message, champs


# ------------------------------------------------------------------------------------------- modèle
def normaliser(brutes):
    """Liste d'étapes valides ; ce qui n'est pas exploitable est ignoré. Les `id` manquants ou en double sont recréés."""
    etapes, utilises = [], set()
    for e in brutes if isinstance(brutes, list) else []:
        if not isinstance(e, dict) or not isinstance(e.get('texte'), str):
            continue
        texte = " ".join(e['texte'].split())[:LONGUEUR_MAX]
        if not texte:
            continue
        identifiant = e.get('id') if isinstance(e.get('id'), str) and e.get('id') and e.get('id') not in utilises else None
        if identifiant:
            utilises.add(identifiant)
        fait = e.get('fait') is True
        date = e.get('date_fait')
        etapes.append({"id": identifiant, "texte": texte, "fait": fait,
                       "date_fait": date if fait and isinstance(date, str) and date else None})
    for e in etapes:
        if e["id"] is None:
            e["id"] = _identifiant_libre(utilises)
            utilises.add(e["id"])
    return etapes


def _identifiant_libre(utilises):
    plus_grand = max((int(m.group(1)) for m in map(_ID.match, utilises) if m), default=0)
    n = plus_grand + 1
    while f"s{n}" in utilises:
        n += 1
    return f"s{n}"


def progression(etapes):
    return {"faits": sum(1 for e in etapes if e['fait']), "total": len(etapes)}


def avec_progression(t):
    """Copie de la tâche avec sa `progression` calculée (pour les sorties JSON ; elle n'est jamais écrite dans la base)."""
    return {**t, "progression": progression(t.get('etapes') or []),
            "passe_minutes": sum(e['minutes'] for e in t.get('temps') or [])}       # temps passé (4.61.0, voir temps.py)


def etiquette(t):
    """` [2/5]` à côté d'un titre (vert quand tout est coché), ou rien si la tâche n'a pas d'étape."""
    p = progression(t.get('etapes') or [])
    if not p['total']:
        return ""
    couleur = couleurs.CLR_DONE if p['faits'] == p['total'] else couleurs.CLR_DIM
    return f" {couleur}[{p['faits']}/{p['total']}]{couleurs.CLR_RESET}"


def etat(t):
    """`none` (aucune étape), `done` (toutes cochées) ou `open` (au moins une à faire) : valeurs de `--steps`."""
    etapes = t.get('etapes') or []
    return "none" if not etapes else "open" if any(not e['fait'] for e in etapes) else "done"


def valider(texte):
    """Texte d'étape nettoyé (espaces et retours à la ligne réduits à un espace) ; ErreurEtape s'il est vide ou trop long."""
    nettoye = " ".join((texte or "").split())
    if not nettoye:
        raise ErreurEtape("empty_step", "Une étape ne peut pas être vide.")
    if len(nettoye) > LONGUEUR_MAX:
        raise ErreurEtape("step_too_long", f"Étape trop longue ({len(nettoye)} caractères, maximum {LONGUEUR_MAX}).", length=len(nettoye))
    return nettoye


def lire_lignes(texte):
    """[(texte, fait)] d'un texte : une étape par ligne, vides ignorées. Une puce (`- `, `* `) est retirée ; `- [x] ` coche l'étape."""
    resultat = []
    for ligne in texte.splitlines():
        if not ligne.strip():
            continue
        m = _PUCE.match(ligne)
        if m:
            if not m.group(2).strip():
                continue
            resultat.append((m.group(2), m.group(1) in ("x", "X")))
        else:
            resultat.append((ligne, False))
    return resultat


def extraire_puces(texte):
    """(texte sans les puces, [(étape, fait)]) : les lignes `- texte`, `* texte` et `- [x] texte` d'un texte deviennent des étapes.

    Les lignes qui ne sont pas des puces (ou dont le texte dépasse la longueur permise) restent dans le texte, comme tout ce qui dépasse
    la limite d'étapes par tâche : rien n'est jamais perdu.
    """
    reste, trouvees = [], []
    for ligne in (texte or "").split("\n"):
        m = _PUCE.match(ligne)
        propre = " ".join(m.group(2).split()) if m else ""
        if m and propre and len(propre) <= LONGUEUR_MAX and len(trouvees) < LIMITE:
            trouvees.append((propre, m.group(1) in ("x", "X")))
        else:
            reste.append(ligne)
    return "\n".join(reste).strip("\n"), trouvees


def ajouter_a(t, textes):
    """Ajoute à la tâche `t` (en mémoire) des étapes `[(texte, fait)]` déjà validées ; ErreurEtape si la limite est dépassée. Retourne les étapes créées."""
    if len(t['etapes']) + len(textes) > LIMITE:
        libres = LIMITE - len(t['etapes'])
        raise ErreurEtape("too_many_steps", f"Trop d'étapes pour '{t['titre']}' : {LIMITE} au plus ({len(t['etapes'])} déjà, {len(textes)} à ajouter"
                          + (f", {libres} place(s) libre(s))." if libres else ")."), limit=LIMITE)
    maintenant = datetime.now().strftime("%Y-%m-%d %H:%M")
    creees, utilises = [], {e['id'] for e in t['etapes']}
    for texte, fait in textes:
        e = {"id": _identifiant_libre(utilises), "texte": texte, "fait": bool(fait), "date_fait": maintenant if fait else None}
        utilises.add(e["id"])
        t['etapes'].append(e)
        creees.append(e)
    return creees


def ouvertes(t):
    """Étapes de la tâche encore à cocher."""
    return [e for e in t.get('etapes') or [] if not e['fait']]


def copie_decochee(etapes):
    """Les étapes d'une tâche récurrente pour son occurrence suivante : mêmes textes et identifiants, toutes à cocher."""
    return [{**e, "fait": False, "date_fait": None} for e in etapes]


def avant_terminer(t, forcer=False):
    """Applique `[steps] on_done` à une tâche qu'on va terminer ; ne modifie `t` que pour `complete`.

    Retourne (autorisee, remarque) : `remarque` est une phrase à afficher après « validée », ou None. Les refus (`refuse`, ou `ask` sans
    réponse positive) sont déjà expliqués à l'utilisateur et notés au journal.
    """
    restantes = ouvertes(t)
    if not restantes:
        return True, None
    from . import reglages
    regle = "warn" if forcer else reglages.obtenir('steps', 'on_done')
    liste = ", ".join(f"« {e['texte']} »" for e in restantes[:3]) + (" …" if len(restantes) > 3 else "")
    if regle == "complete":
        maintenant = datetime.now().strftime("%Y-%m-%d %H:%M")
        for e in restantes:
            e['fait'], e['date_fait'] = True, maintenant
        return True, f"{couleurs.CLR_DONE}☑{couleurs.CLR_RESET} {len(restantes)} étape(s) cochée(s) en même temps : {liste}."
    if regle == "refuse":
        _erreur("open_steps", f"'{t['titre']}' a encore {len(restantes)} étape(s) à cocher ({liste}) : `step done`, ou `done --force` pour "
                f"terminer quand même ([steps] on_done = {regle}).", count=len(restantes))
        return False, None
    if regle == "ask":
        if not sys.stdin.isatty():
            _erreur("confirmation_required", f"'{t['titre']}' a encore {len(restantes)} étape(s) à cocher ({liste}) : `done --force` pour "
                    f"terminer quand même (aucun terminal pour poser la question).", count=len(restantes))
            return False, None
        try:
            reponse = input(f" {couleurs.CLR_DEL}⚠️{couleurs.CLR_RESET} '{t['titre']}' a encore {len(restantes)} étape(s) à cocher ({liste}). "
                            f"La terminer quand même ? (y/N) : ").strip().lower()
        except EOFError:
            reponse = ""
        if reponse != "y":
            print(" ❌ Tâche laissée en l'état.")
            journal.echec("declined", count=len(restantes))
            return False, None
    return True, f"{couleurs.CLR_DEL}⚠️ Il restait {len(restantes)} étape(s) à cocher : {liste}.{couleurs.CLR_RESET}"


def textes_valides(textes):
    """[(texte validé, fait)] pour `--step` à la création : chaque élément est un texte, ou un couple (texte, fait)."""
    return [(valider(x[0]), x[1]) if isinstance(x, tuple) else (valider(x), False) for x in textes]


def en_json(etapes):
    """Étapes avec leur numéro, pour les sorties JSON."""
    return [{"numero": i, **e} for i, e in enumerate(etapes, 1)]


def _numeros(t, numeros):
    """Numéros dédoublonnés et vérifiés (1..n) ; ErreurEtape sinon."""
    n = len(t['etapes'])
    for numero in numeros:
        if not 1 <= numero <= n:
            quoi = "n'a aucune étape" if not n else f"n'a que {n} étape(s)"
            raise ErreurEtape("invalid_step_number", f"Étape n°{numero} introuvable : '{t['titre']}' {quoi}.", index=numero)
    return list(dict.fromkeys(numeros))


# ------------------------------------------------------------------------------------------- affichage
def case(fait):
    return "☑" if fait else "☐"


def lignes_etapes(etapes, indent="    "):
    """Étapes numérotées, avec leur case."""
    largeur = len(str(len(etapes)))
    lignes = []
    for position, e in enumerate(etapes, 1):
        quand = f" {couleurs.CLR_DIM}(fait le {e['date_fait']}){couleurs.CLR_RESET}" if e['fait'] and e['date_fait'] else ""
        texte = f"{couleurs.CLR_DIM}{e['texte']}{couleurs.CLR_RESET}" if e['fait'] else e['texte']
        lignes.append(f"{indent}{couleurs.CLR_DIM}{position:>{largeur}}.{couleurs.CLR_RESET} {case(e['fait'])} {texte}{quand}")
    return lignes


def _erreur(raison, message, **champs):
    journal.echec(raison, **champs)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {message}")
    return False


# ------------------------------------------------------------------------------------------- accès
def _ouvrir(id_recherche, ecriture):
    """(db, clé, tâche) ; fermer db soi-même. None si la tâche est introuvable (message déjà affiché)."""
    import dbm
    from . import config
    from .stockage import _base_existe, _normaliser_tache, _resoudre_id
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, aucune tâche à qui ajouter des étapes.{couleurs.CLR_RESET}")
        return None
    db = dbm.open(config.DB_NAME, 'w' if ecriture else 'r')
    cle = _resoudre_id(db, id_recherche)
    if cle is None:
        db.close()
        return None
    try:
        t = _normaliser_tache(db[cle])
    except ValueError:
        db.close()
        _erreur("corrupted_entry", "Cette entrée est corrompue et ne peut pas être modifiée.")
        return None
    return db, cle, t


def _modifier(id_recherche, appliquer, fmt):
    """Applique `appliquer(t)` à la tâche, puis écrit, journalise et sauvegarde si elle a changé.

    `appliquer` retourne {"modifie": bool, "texte": message, "json": {...}, "journal": {...}} ou lève ErreurEtape.
    """
    ouverte = _ouvrir(id_recherche, True)
    if ouverte is None:
        return False
    db, cle, t = ouverte
    try:
        try:
            resultat = appliquer(t)
        except ErreurEtape as e:
            return _erreur(e.code, e.message, **e.champs)
        if resultat["modifie"]:
            revision.ecrire(db, cle, t)
    finally:
        db.close()
    if resultat["modifie"]:
        from .sauvegardes import sauvegarder_base        # import tardif : sauvegardes dépend de stockage, qui dépend de ce module
        journal.noter(ids=[cle], titres=[t['titre']], modifie=True, **resultat.get("journal", {}))
        sauvegarder_base()
    else:
        journal.noter(ids=[cle], titres=[t['titre']])           # rien à écrire, mais la tâche reste visée (enveloppe JSON, API)
    from . import ecriture_json                              # import tardif : ecriture_json dépend de ce module
    en_json = ecriture_json._etat["actif"]                    # `--format json` : stdout est réservé à l'enveloppe d'écriture (voir ecriture_json)
    terminee = None
    if resultat.get("terminer"):                              # `[steps] auto_done` : la dernière étape cochée termine la tâche
        from .taches import marquer_terminee
        identifiant = cle.decode('utf-8', errors='replace')
        _afficher_progression(t, resultat)
        print(f" {couleurs.CLR_CYAN}⚡ Toutes les étapes sont cochées : la tâche est terminée ([steps] auto_done).{couleurs.CLR_RESET}")
        terminee = marquer_terminee([identifiant], forcer=True)
    else:
        _afficher_progression(t, resultat)
    if en_json:
        extras = {} if terminee is None else {"terminee": bool(terminee)}
        ecriture_json.ajouter_extras(**resultat["json"], **extras, progression=progression(t['etapes']))
    return True if terminee is None else bool(terminee)


def _afficher_progression(t, resultat):
    p = progression(t['etapes'])
    print(f" {resultat['texte'].replace('{titre}', couleurs.CLR_BOLD + t['titre'] + couleurs.CLR_RESET)} "
          f"{couleurs.CLR_DIM}({p['faits']}/{p['total']}){couleurs.CLR_RESET}")


# ------------------------------------------------------------------------------------------- commandes
def commande_ajouter(id_recherche, mots, fichier, fmt="text"):
    """`step add ID texte…` ajoute une étape ; `step add ID --from-file F` une par ligne (`-` : entrée standard)."""
    if mots and fichier:
        return _erreur("invalid_combination", "--from-file ne se combine pas avec un texte.")
    try:
        if fichier:
            try:
                if fichier == "-":
                    contenu = sys.stdin.read()
                else:
                    with open(fichier, encoding="utf-8") as f:
                        contenu = f.read()
            except (OSError, UnicodeDecodeError) as e:
                return _erreur("unreadable_file", f"Lecture de '{fichier}' impossible : {e.strerror if isinstance(e, OSError) and e.strerror else e}.")
            textes = [(valider(texte), fait) for texte, fait in lire_lignes(contenu)]
            if not textes:
                return _erreur("empty_step", "Aucune étape à ajouter : le fichier est vide.")
        else:
            textes = [(valider(" ".join(mots)), False)]
    except ErreurEtape as e:
        return _erreur(e.code, e.message, **e.champs)

    def appliquer(t):
        creees = ajouter_a(t, textes)
        premier = len(t['etapes']) - len(creees) + 1
        if len(creees) == 1:
            texte = f"{couleurs.CLR_DONE}☐{couleurs.CLR_RESET} Étape n°{premier} ajoutée à '{{titre}}'."
        else:
            texte = f"{couleurs.CLR_DONE}☐{couleurs.CLR_RESET} {len(creees)} étapes ajoutées à '{{titre}}' (n°{premier} à {premier + len(creees) - 1})."
        return {"modifie": True, "texte": texte, "journal": {"steps_added": len(creees)},
                "json": {"ajoutees": [{"numero": premier + i, **e} for i, e in enumerate(creees)]}}
    return _modifier(id_recherche, appliquer, fmt)


def commande_cocher(id_recherche, numeros, fait, fmt="text"):
    """Coche (`fait`) ou décoche les étapes `numeros`."""
    def appliquer(t):
        choisis = _numeros(t, numeros)
        maintenant = datetime.now().strftime("%Y-%m-%d %H:%M")
        changees = []
        for numero in choisis:
            e = t['etapes'][numero - 1]
            if e['fait'] != fait:
                e['fait'], e['date_fait'] = fait, (maintenant if fait else None)
                changees.append(numero)
        quoi = "cochée(s)" if fait else "décochée(s)"
        from . import reglages
        from .config import STATUT_A_FAIRE
        a_terminer = bool(changees and fait and t['statut'] == STATUT_A_FAIRE and not ouvertes(t) and reglages.obtenir('steps', 'auto_done'))
        if changees:
            texte = f"{couleurs.CLR_DONE}{case(fait)}{couleurs.CLR_RESET} Étape(s) n°{', '.join(map(str, changees))} {quoi} sur '{{titre}}'."
        else:
            texte = f"{couleurs.CLR_DIM}Rien à changer : déjà {'cochée' if fait else 'décochée'}(s).{couleurs.CLR_RESET}"
        return {"modifie": bool(changees), "texte": texte, "terminer": a_terminer, "journal": {"steps_changed": len(changees)},
                "json": {"changees": [{"numero": n, **t['etapes'][n - 1]} for n in changees]}}
    return _modifier(id_recherche, appliquer, fmt)


def commande_modifier(id_recherche, numero, mots, fmt="text"):
    """Remplace le texte de l'étape `numero` (son état est conservé)."""
    try:
        texte = valider(" ".join(mots))
    except ErreurEtape as e:
        return _erreur(e.code, e.message, **e.champs)

    def appliquer(t):
        _numeros(t, [numero])
        e = t['etapes'][numero - 1]
        e['texte'] = texte
        return {"modifie": True, "texte": f"✏️  Étape n°{numero} de '{{titre}}' modifiée.", "journal": {"step_edited": numero},
                "json": {"etape": {"numero": numero, **e}}}
    return _modifier(id_recherche, appliquer, fmt)


def commande_deplacer(id_recherche, numero, vers, fmt="text"):
    """Place l'étape `numero` en position `vers` (1 = en tête)."""
    def appliquer(t):
        _numeros(t, [numero])
        if not 1 <= vers <= len(t['etapes']):
            raise ErreurEtape("invalid_step_position", f"Position n°{vers} impossible : '{t['titre']}' a {len(t['etapes'])} étape(s).", index=vers)
        e = t['etapes'].pop(numero - 1)
        t['etapes'].insert(vers - 1, e)
        return {"modifie": numero != vers, "texte": f"↕️  Étape '{e['texte']}' placée en n°{vers} dans '{{titre}}'.",
                "journal": {"step_moved": numero}, "json": {"etape": {"numero": vers, **e}}}
    return _modifier(id_recherche, appliquer, fmt)


def commande_supprimer(id_recherche, numeros, fmt="text"):
    """Supprime les étapes `numeros` (les autres sont renumérotées)."""
    def appliquer(t):
        choisis = _numeros(t, numeros)
        retirees = [t['etapes'][n - 1] for n in choisis]
        t['etapes'] = [e for i, e in enumerate(t['etapes'], 1) if i not in choisis]
        return {"modifie": True, "texte": f"{couleurs.CLR_DEL}🗑️{couleurs.CLR_RESET} {len(retirees)} étape(s) supprimée(s) de '{{titre}}'.",
                "journal": {"steps_removed": len(retirees)}, "json": {"supprimees": retirees}}
    return _modifier(id_recherche, appliquer, fmt)


def commande_lister(id_recherche, fmt="text"):
    """Liste les étapes d'une tâche."""
    ouverte = _ouvrir(id_recherche, False)
    if ouverte is None:
        return False
    db, cle, t = ouverte
    db.close()
    etapes, p = t['etapes'], progression(t['etapes'])
    id_complet = cle.decode('utf-8', errors='replace')
    if fmt == "json":
        print(json.dumps({"id": id_complet, "titre": t['titre'], "etapes": en_json(etapes), "progression": p}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain((i, "x" if e['fait'] else "-", e['texte']) for i, e in enumerate(etapes, 1))
    elif fmt == "table" and etapes:
        print(tableau(("N°", "FAIT", "ÉTAPE"), [(i, case(e['fait']), e['texte']) for i, e in enumerate(etapes, 1)]))
    elif not etapes:
        print(f" {couleurs.CLR_DIM}Aucune étape pour '{t['titre']}'. Ajout : todo step add {id_complet[:8]} \"texte\"{couleurs.CLR_RESET}")
    else:
        print(f"\n {couleurs.CLR_CYAN}─── ☑ ÉTAPES : {t['titre']} ({p['faits']}/{p['total']}) ───{couleurs.CLR_RESET}")
        print("\n".join(lignes_etapes(etapes, "  ")))
        print()
    return True
