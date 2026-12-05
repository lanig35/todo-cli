"""Révision des tâches : base de la synchronisation entre machines.

Chaque écriture d'une tâche l'estampille de trois champs :

- `rev`     : compteur de versions de la tâche (1 à la création, +1 à chaque écriture) ;
- `origine` : identifiant de la machine qui a écrit cette version ;
- `maj`     : horloge hybride (millisecondes + compteur, `000000000000000.0000`), jamais en arrière pour une
              même tâche, même si l'horloge de la machine recule.

La version « la plus récente » est celle dont (`maj`, `rev`, `origine`) est le plus grand (`cle_ordre`).
Les tâches écrites avant la 4.1 n'ont pas ces champs : elles valent `rev` 0 et sont estampillées à leur
prochaine écriture (migration paresseuse). Ces champs ne comptent pas dans le contenu d'une tâche
(`contenu_sans_revision`).
"""
import json
import os
import re
import sys
import time
import uuid

from . import config, reglages
from . import historique as historique_mod

CHAMPS = ("rev", "origine", "maj")
_MOTIF_MACHINE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_machine = None


def _fichier_machine():
    return config.MACHINE_ID


def machine():
    """Identifiant de cette machine : `[sync] machine` s'il est réglé, sinon celui du fichier `machine_id` (créé au besoin)."""
    global _machine
    if _machine:
        return _machine
    voulu = str(reglages.obtenir("sync", "machine") or "").strip()
    if voulu:
        if _MOTIF_MACHINE.match(voulu):
            _machine = voulu
            return _machine
        print(f" ⚠️  [sync] machine : '{voulu}' invalide (minuscules, chiffres, - et _, 32 caractères au plus) : ignoré.", file=sys.stderr)
    chemin = _fichier_machine()
    try:
        with open(chemin, encoding="utf-8") as f:
            lu = f.read().strip()
        if _MOTIF_MACHINE.match(lu):
            _machine = lu
            return _machine
    except OSError:
        pass
    _machine = uuid.uuid4().hex[:12]
    try:
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_machine + "\n")
    except FileExistsError:          # une autre commande l'a créé entre-temps : on adopte le sien
        try:
            with open(chemin, encoding="utf-8") as f:
                lu = f.read().strip()
            if _MOTIF_MACHINE.match(lu):
                _machine = lu
        except OSError:
            pass
    except OSError:
        pass                         # stockage non inscriptible : l'identifiant ne vaut que pour cette commande
    return _machine


def reinitialiser():
    """Oublie l'identifiant mémorisé (tests, changement de stockage)."""
    global _machine
    _machine = None


def _horloge(precedente):
    """Horloge hybride strictement supérieure à `precedente` (chaîne `maj` d'une version précédente, ou vide)."""
    maintenant = time.time_ns() // 1_000_000
    ms, compteur = 0, 0
    try:
        a, b = str(precedente or "").split(".")
        ms, compteur = int(a), int(b)
    except ValueError:
        pass
    if maintenant > ms:
        ms, compteur = maintenant, 0
    else:
        compteur += 1
    return f"{ms:015d}.{compteur:04d}"


_MOTIF_MAJ = re.compile(r"^\d{15}\.\d{4}$")


def valide(champ, valeur):
    """La valeur d'un champ de révision (`rev`, `origine`, `maj`) est-elle correcte ?"""
    if champ == "rev":
        return isinstance(valeur, int) and not isinstance(valeur, bool) and valeur > 0
    if champ == "origine":
        return isinstance(valeur, str) and bool(_MOTIF_MACHINE.match(valeur))
    return isinstance(valeur, str) and bool(_MOTIF_MAJ.match(valeur))


def lire(t):
    """(rev, origine, maj) d'une tâche, avec les valeurs d'une tâche jamais estampillée (0, "", "")."""
    return (t["rev"] if valide("rev", t.get("rev")) else 0,
            t["origine"] if valide("origine", t.get("origine")) else "",
            t["maj"] if valide("maj", t.get("maj")) else "")


def cle_ordre(t):
    """Clé de comparaison de deux versions d'une même tâche : la plus grande est la plus récente."""
    rev, origine, maj = lire(t)
    return (maj, rev, origine)


def estampiller(t, *precedents):
    """Estampille `t` comme une nouvelle version, postérieure à lui-même et aux versions `precedents` (dicts de tâches).

    Retourne `t` (modifié sur place).
    """
    versions = [lire(t)] + [lire(p) for p in precedents if p]
    t["rev"] = max(v[0] for v in versions) + 1
    t["origine"] = machine()
    t["maj"] = _horloge(max(v[2] for v in versions))
    return t


def contenu_sans_revision(t):
    """Copie de la tâche sans les champs de révision ni de projet (pour savoir si son contenu a changé)."""
    return {k: v for k, v in t.items() if k not in CHAMPS and k not in ("id", "projet")}


def _stocke(db, cle):
    """L'entrée stockée sous `cle` (dict), ou None."""
    try:
        brut = json.loads(db[cle].decode("utf-8")) if cle in db else None
    except (ValueError, UnicodeDecodeError):
        return None
    return brut if isinstance(brut, dict) else None


def recopier(db, cle, t, historique=True):
    """Écrit `t` tel quel, révision comprise (version reçue d'une autre machine, déjà estampillée : on ne la re-date pas).

    `historique` : False pour une base qui n'a pas d'historique (l'archive, un autre projet)."""
    avant = _stocke(db, cle) if historique else None
    db[cle] = json.dumps(t)
    if historique:
        historique_mod.noter(cle, avant, t)
    return t


def ecrire(db, cle, t, *precedents, historique=True):
    """Écrit la tâche `t` dans la base DBM `db` sous la clé `cle`, estampillée (point d'entrée unique des écritures).

    La version écrite entre dans l'historique de la tâche, sauf `historique=False` (l'archive et les autres projets n'en ont pas)."""
    avant = _stocke(db, cle) if historique else None
    estampiller(t, *precedents)
    db[cle] = json.dumps(t)
    if historique:
        historique_mod.noter(cle, avant, t)
    return t
