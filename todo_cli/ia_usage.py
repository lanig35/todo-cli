"""Consommation de l'IA (4.74.0) : appels à Claude, jetons et échecs, comptés à chaque appel ; `todo report ai`.

Chaque réponse de l'API Messages décompte ses jetons dans un objet `usage` (`input_tokens`, `output_tokens`,
`cache_creation_input_tokens`, `cache_read_input_tokens`). todo l'ajoute à un fichier unique pour tous les projets,
<stockage>/compteurs/ia.json, qui ne contient AUCUN texte de tâche ni de courriel :

    {"version": 1,
     "totaux": {"<modèle>|<voie>|<commande>": {"appels_ok", "appels_echec", "entree", "sortie", "cache_ecriture",
                                                "cache_lecture", "duree", "essais"}},
     "echecs": {"<raison>": n},
     "jours": {"AAAA-MM-JJ": {"<modèle>": {"appels", "entree", "sortie", "cache_ecriture", "cache_lecture"}}},
     "dernier_appel": {"<voie>": "AAAA-MM-JJTHH:MM:SS"}}

  - `totaux` et `echecs` ne font que croître (compteurs au sens de Prometheus, lus plus tard par `todo report metrics`) ;
  - `jours` garde le détail des JOURS_GARDES derniers jours, pour `todo report ai` et le budget du mois ;
  - voie : `direct` (todo appelle l'API) ou `amqp` (un worker RabbitMQ l'a appelée ; c'est `amqp consume`, sur la machine de
    référence, qui compte : un worker d'une autre machine est compté, et jamais deux fois) ;
  - commande : `inbox_enrich`, `fetch_enrich` (`inbox fetch --enrich`) ou `ai_worker`.

Le fichier est écrit sous verrou (fcntl), dans un fichier temporaire renommé ensuite. Une erreur d'écriture n'empêche jamais
l'enrichissement : elle donne un avertissement dans le journal.

Budget (`[ai] monthly_token_budget`, 0 = aucun) : au-delà de 80 % puis de 100 % des jetons du mois, un avertissement ;
les enrichissements continuent (choix du 2026-12-21). Le coût en dollars n'est pas calculé ici : les prix changent et
dépendent du modèle (voir Grafana).
"""
import json
import os
from datetime import date, datetime, timedelta

from . import config, couleurs, journal, reglages

FICHIER = os.path.join("compteurs", "ia.json")
JOURS_GARDES = 90
TYPES = ("entree", "sortie", "cache_ecriture", "cache_lecture")
_CHAMPS_API = {"entree": "input_tokens", "sortie": "output_tokens", "cache_ecriture": "cache_creation_input_tokens",
               "cache_lecture": "cache_read_input_tokens"}
VOIES = ("direct", "amqp")
SEUIL_ALERTE = 0.8


def chemin():
    return os.path.join(config.dossier(), FICHIER)


def usage_de(brut):
    """Jetons d'un objet `usage` de l'API (dict), en entiers ≥ 0 ; tout ce qui manque ou est invalide vaut 0."""
    brut = brut if isinstance(brut, dict) else {}
    u = {}
    for nom, champ in _CHAMPS_API.items():
        v = brut.get(champ, brut.get(nom))              # accepte aussi nos noms (usage renvoyé par un worker et déjà converti)
        u[nom] = v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0
    return u


def total(u):
    """Jetons d'un usage, tous types confondus (ce que compte le budget)."""
    return sum(u.get(k, 0) for k in TYPES)


def vide():
    return {"version": 1, "totaux": {}, "echecs": {}, "jours": {}, "dernier_appel": {}}


def lire(fichier=None):
    """Le contenu du fichier (structure vide s'il n'existe pas ou s'il est illisible)."""
    try:
        with open(fichier or chemin(), encoding="utf-8") as f:
            donnees = json.load(f)
    except (OSError, ValueError):
        return vide()
    if not isinstance(donnees, dict):
        return vide()
    base = vide()
    for cle in base:
        if isinstance(donnees.get(cle), type(base[cle])):
            base[cle] = donnees[cle]
    return base


def _modifier(fonction):
    """Lit, modifie par `fonction(donnees)` et réécrit le fichier sous verrou exclusif. N'échoue jamais."""
    import fcntl
    fichier = chemin()
    try:
        os.makedirs(os.path.dirname(fichier), exist_ok=True)
        with open(fichier + ".lock", "a") as verrou:
            fcntl.flock(verrou, fcntl.LOCK_EX)
            donnees = lire(fichier)
            fonction(donnees)
            temporaire = fichier + ".tmp"
            with open(temporaire, "w", encoding="utf-8") as f:
                json.dump(donnees, f, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(temporaire, fichier)
    except OSError as e:
        journal.avertir("ai_usage", detail=f"{FICHIER} : {e}")


def _elaguer(jours, aujourdhui):
    limite = (aujourdhui - timedelta(days=JOURS_GARDES - 1)).isoformat()
    for jour in [j for j in jours if j < limite]:
        del jours[jour]


def enregistrer(modele, voie, commande, usage=None, duree=0.0, ok=True, raison=None, essais=0, maintenant=None):
    """Compte UN appel à l'API (réussi ou non). `usage` : l'objet de l'API (ou déjà converti) ; `raison` : code de l'échec."""
    maintenant = maintenant or datetime.now()
    u = usage_de(usage)
    modele = str(modele or reglages.obtenir("ai", "model"))[:80]
    voie = voie if voie in VOIES else "direct"

    def ajouter(d):
        t = d["totaux"].setdefault(f"{modele}|{voie}|{commande}", {})
        for cle in ("appels_ok", "appels_echec", *TYPES, "essais"):
            t.setdefault(cle, 0)
        t.setdefault("duree", 0.0)
        t["appels_ok" if ok else "appels_echec"] += 1
        for k in TYPES:
            t[k] += u[k]
        t["duree"] = round(t["duree"] + max(float(duree or 0), 0.0), 3)
        t["essais"] += max(int(essais or 0), 0)
        if not ok:
            d["echecs"][raison or "error"] = d["echecs"].get(raison or "error", 0) + 1
        jour = d["jours"].setdefault(maintenant.date().isoformat(), {}).setdefault(modele, {})
        jour["appels"] = jour.get("appels", 0) + 1
        for k in TYPES:
            jour[k] = jour.get(k, 0) + u[k]
        quand = maintenant.strftime("%Y-%m-%dT%H:%M:%S")
        if quand > str(d["dernier_appel"].get(voie) or ""):
            d["dernier_appel"][voie] = quand
        _elaguer(d["jours"], maintenant.date())

    _modifier(ajouter)
    return u


def noter_echec(raison):
    """Un échec APRÈS un appel réussi (réponse sans JSON valide, proposition refusée par la validation de todo)."""
    def ajouter(d):
        d["echecs"][raison] = d["echecs"].get(raison, 0) + 1
    _modifier(ajouter)


def cumuler(cumul, u):
    """Ajoute un usage au cumul d'un passage (`bilan["usage"]`)."""
    cumul["appels"] = cumul.get("appels", 0) + 1
    for k in TYPES:
        cumul[k] = cumul.get(k, 0) + u.get(k, 0)
    return cumul


# ---------------------------------------------------------------------------------------------- budget du mois
def jetons_du_mois(donnees=None, aujourdhui=None):
    aujourdhui = aujourdhui or date.today()
    donnees = donnees if donnees is not None else lire()
    mois = aujourdhui.strftime("%Y-%m")
    return sum(total(u) for jour, modeles in donnees["jours"].items() if jour.startswith(mois) for u in modeles.values())


def etat_budget(donnees=None, aujourdhui=None):
    """{"budget", "jetons", "part"} du mois en cours, ou None sans budget réglé."""
    budget = reglages.obtenir("ai", "monthly_token_budget")
    if not budget:
        return None
    jetons = jetons_du_mois(donnees, aujourdhui)
    return {"budget": budget, "jetons": jetons, "part": round(jetons / budget, 4)}


def avertir_budget(aujourdhui=None):
    """Avertit (stderr et journal) quand les jetons du mois dépassent 80 % puis 100 % du budget ; rien n'est bloqué."""
    import sys
    b = etat_budget(aujourdhui=aujourdhui)
    if not b or b["part"] < SEUIL_ALERTE:
        return b
    depasse = b["part"] >= 1
    texte = (f"budget mensuel de l'IA {'dépassé' if depasse else 'presque atteint'} : {_nombre(b['jetons'])} jetons sur "
             f"{_nombre(b['budget'])} ({round(b['part'] * 100)} %) — [ai] monthly_token_budget ; les enrichissements continuent.")
    print(f" {couleurs.CLR_TODO}⚠️  {texte}{couleurs.CLR_RESET}", file=sys.stderr)
    journal.avertir("ai_budget", jetons=b["jetons"], budget=b["budget"], part=round(b["part"] * 100))
    return b


# ---------------------------------------------------------------------------------------------- `todo report ai`
def _nombre(n):
    return f"{n:,}".replace(",", "\u202f")


def construire_rapport(donnees, jours=30, aujourdhui=None):
    """Consommation des `jours` derniers jours (par jour et par modèle), totaux depuis le début, échecs, budget du mois."""
    aujourdhui = aujourdhui or date.today()
    depuis = aujourdhui - timedelta(days=jours - 1)
    par_jour, par_modele = [], {}
    j = depuis
    while j <= aujourdhui:
        modeles = donnees["jours"].get(j.isoformat(), {})
        ligne = {"date": j.isoformat(), "appels": 0, **dict.fromkeys(TYPES, 0)}
        for modele, u in modeles.items():
            m = par_modele.setdefault(modele, {"modele": modele, "appels": 0, **dict.fromkeys(TYPES, 0)})
            for cle in ("appels", *TYPES):
                ligne[cle] += u.get(cle, 0)
                m[cle] += u.get(cle, 0)
        ligne["total"] = total(ligne)
        par_jour.append(ligne)
        j += timedelta(days=1)
    for m in par_modele.values():
        m["total"] = total(m)
    totaux = {"appels_ok": 0, "appels_echec": 0, **dict.fromkeys(TYPES, 0), "duree": 0.0, "essais": 0}
    par_voie = {}
    for cle, t in donnees["totaux"].items():
        voie = cle.split("|")[1] if cle.count("|") == 2 else "direct"
        v = par_voie.setdefault(voie, {"voie": voie, "appels": 0, "jetons": 0})
        v["appels"] += t.get("appels_ok", 0) + t.get("appels_echec", 0)
        v["jetons"] += total(t)
        for k in totaux:
            totaux[k] += t.get(k, 0)
    totaux["duree"] = round(totaux["duree"], 3)
    totaux["total"] = total(totaux)
    appels = totaux["appels_ok"] + totaux["appels_echec"]
    totaux["duree_moyenne"] = round(totaux["duree"] / appels, 3) if appels else 0.0
    return {"jours": jours, "depuis": depuis.isoformat(), "jusqu_a": aujourdhui.isoformat(), "unite": "jetons",
            "periode": {"appels": sum(x["appels"] for x in par_jour), **{k: sum(x[k] for x in par_jour) for k in TYPES},
                        "total": sum(x["total"] for x in par_jour)},
            "par_jour": par_jour, "par_modele": sorted(par_modele.values(), key=lambda m: (-m["total"], m["modele"])),
            "par_voie": sorted(par_voie.values(), key=lambda v: v["voie"]), "totaux": totaux,
            "echecs": dict(sorted(donnees["echecs"].items(), key=lambda e: (-e[1], e[0]))),
            "mois": {"jetons": jetons_du_mois(donnees, aujourdhui), "budget": reglages.obtenir("ai", "monthly_token_budget")},
            "dernier_appel": donnees["dernier_appel"]}


def rapport(jours=30, fmt="text", pager=True, aujourdhui=None):
    from .rapports import _en_json, _pied, _sortie, _titre
    donnees = lire()
    r = construire_rapport(donnees, jours, aujourdhui)
    if fmt == "json":
        _en_json(r)
        return
    pale, gras, raz = couleurs.CLR_DIM, couleurs.CLR_BOLD, couleurs.CLR_RESET
    texte = [_titre(f"🤖 USAGE DE L'IA ({jours} derniers jours, en jetons)")]
    actifs = [x for x in r["par_jour"] if x["appels"]]
    if actifs:
        maximum = max(x["total"] for x in actifs)
        texte.append(f"  {pale}{'Jour':<12}{'Appels':>7}{'Entrée':>10}{'Sortie':>10}{'Cache':>10}{'Total':>11}{raz}")
        for x in actifs:
            barre = "█" * max(1, round(x["total"] * 16 / maximum)) if maximum else ""
            cache = x["cache_ecriture"] + x["cache_lecture"]
            texte.append(f"  {x['date']:<12}{x['appels']:>7}{_nombre(x['entree']):>10}{_nombre(x['sortie']):>10}"
                         f"{_nombre(cache):>10}{gras}{_nombre(x['total']):>11}{raz} {couleurs.CLR_TODO}{barre}{raz}")
    else:
        texte.append(f"  {pale}Aucun appel à l'IA sur la période.{raz}")
    if r["par_modele"]:
        texte.append(_titre("Par modèle"))
        for m in r["par_modele"]:
            texte.append(f"  {m['modele']} : {m['appels']} appel(s), {_nombre(m['total'])} jetons "
                         f"{pale}(entrée {_nombre(m['entree'])}, sortie {_nombre(m['sortie'])}){raz}")
    if r["echecs"]:
        texte.append(_titre("Échecs depuis le début"))
        texte.append("  " + ", ".join(f"{raison} × {n}" for raison, n in r["echecs"].items()))
    morceaux = [f"{_nombre(r['periode']['total'])} jetons sur la période",
                f"{_nombre(r['totaux']['total'])} depuis le début ({r['totaux']['appels_ok'] + r['totaux']['appels_echec']} appel(s))"]
    if r["mois"]["budget"]:
        part = round(r["mois"]["jetons"] * 100 / r["mois"]["budget"])
        morceaux.append(f"ce mois : {_nombre(r['mois']['jetons'])} / {_nombre(r['mois']['budget'])} ({part} %)")
    else:
        morceaux.append(f"ce mois : {_nombre(r['mois']['jetons'])} (aucun budget)")
    texte += _pied(*morceaux)
    rangees = [[x["date"], m, str(u.get("appels", 0)), *(str(u.get(k, 0)) for k in TYPES)]
               for x in r["par_jour"] for m, u in sorted(donnees["jours"].get(x["date"], {}).items())]
    _sortie(fmt, ("DATE", "MODÈLE", "APPELS", "ENTRÉE", "SORTIE", "CACHE_ÉCRITURE", "CACHE_LECTURE"), rangees,
            "Aucun appel à l'IA sur la période.", texte, pager)
