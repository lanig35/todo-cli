"""Outil de développement : génération de tâches factices (`todo admin seed`, nécessite `faker`).

Deux profils :

  realistic (défaut)  un jeu de données qui ressemble à un vrai usage et alimente toutes les fonctions de todo : historique
                      simulé sur `--days` jours (créations étalées, tâches terminées puis archivées), titres par domaine avec des
                      tags assortis, notes, étapes, dépendances, récurrences, tâches démarrées ou en attente, boîte de réception
                      (dont des courriels avec leur `source`), tâches `#worker`, plusieurs versions dans l'historique et, avec
                      `--attachments`, de petites pièces jointes.
  minimal             le comportement d'avant 4.47.0 : titre, description, priorité, échéance et tags, pour les tests de charge.

Règles de cohérence (vérifiées par tests/test_seed.py et par `admin doctor`) : une dépendance désigne toujours une tâche créée
avant (jamais de cycle) et une tâche terminée ne dépend que de tâches terminées ; création ≤ démarrage ≤ fin ≤ archivage ≤ maintenant ;
une tâche récurrente a une échéance ; la date de début précède l'échéance ; les étapes d'une tâche terminée sont toutes cochées.

`--seed N` rend le résultat reproductible (mêmes titres, mêmes identifiants, mêmes dates relatives à l'heure de lancement).
Les tâches sont écrites directement (une seule ouverture de la base, une seule sauvegarde), sans hooks ni webhook, comme `import`.
"""
import dbm
import hashlib
import json
import os
import random
import re
import sys
import uuid
from datetime import datetime, timedelta

from . import config, couleurs, journal, reglages, revision
from .config import PRIORITES, STATUT_A_FAIRE, STATUT_TERMINE
from .sauvegardes import sauvegarder_base

PROFILS = ("realistic", "minimal")
JOURS_DEFAUT = 90
_FMT = "%Y-%m-%d %H:%M"
_JOUR = "%Y-%m-%d"

# Proportions du profil realistic (part des tâches concernées)
PARTS = {
    "boite": 0.08,           # tâches à trier (tag de la boîte) ; la moitié avec un courriel d'origine
    "worker": 0.03,          # tâches dont les étapes partent aux workers RabbitMQ
    "recurrente": 0.08,
    "description": 0.6,
    "echeance": 0.85,
    "notes": 0.30,
    "etapes": 0.25,
    "dependances": 0.15,
    "demarree": 0.10,        # parmi les tâches à faire
    "attente": 0.05,         # parmi les tâches à faire : date de début future (`--wait`)
    "demarree_avant_fin": 0.5,   # parmi les terminées : démarrées avant d'être finies (rapport cycle)
    "archivee": 0.7,         # parmi les terminées depuis plus de 30 jours
    "versions": 0.10,
    "pieces": 0.05,          # avec --attachments
    # états et temps de travail (4.64.0)
    "suspendue": 0.35,       # parmi les tâches à faire démarrées : suspendues
    "suspension_passee": 0.25,   # parmi les démarrées : une suspension (pause puis reprise) dans leur historique
    "annulee": 0.12,         # parmi les fermées : annulées plutôt que terminées
    "estimation": 0.45,      # tâches estimées (hors boîte et séries)
    "temps_sans_estimation": 0.10,   # tâches non estimées avec du temps noté quand même
}
ESTIMATIONS = (30, 45, 60, 90, 120, 180, 240, 360, 480)      # minutes

# ---------------------------------------------------------------------------------------------------- textes
# {champs} remplis par Faker : societe, prenom, nom, ville, mot, mois, jour, produit, appli, module, n
DOMAINES = {
    # domaine: (poids, tags possibles en plus, titres, étapes)
    "pro": (30, ["urgent"], [
        "Préparer la réunion avec {societe}", "Relancer {prenom} {nom} pour le devis", "Rédiger le compte rendu du comité {mot}",
        "Mettre à jour le tableau de bord de {mois}", "Envoyer la facture à {societe}", "Planifier l'entretien annuel de {prenom}",
        "Relire la proposition commerciale pour {societe}", "Organiser le point d'équipe de {jour}", "Préparer la présentation pour {societe}",
    ], ["Rassembler les chiffres", "Écrire un premier jet", "Faire relire par {prenom}", "Corriger", "Envoyer", "Classer le document"]),
    "dev": (20, ["urgent"], [
        "Corriger le bug de connexion de {appli}", "Écrire les tests du module {module}", "Relire la PR #{n}",
        "Mettre à jour les dépendances de {appli}", "Documenter l'API {module}", "Migrer la base de {appli}",
        "Analyser la lenteur de la page {module}",
    ], ["Reproduire le problème", "Écrire un test", "Corriger", "Lancer la suite de tests", "Ouvrir la PR", "Déployer"]),
    "perso": (15, [], [
        "Appeler {prenom}", "Réserver le restaurant pour l'anniversaire de {prenom}", "Organiser le week-end à {ville}",
        "Trier les photos de {ville}", "Répondre à l'invitation de {prenom}", "Écrire à {prenom} {nom}",
    ], ["Choisir une date", "Prévenir {prenom}", "Réserver", "Confirmer"]),
    "achat": (12, [], [
        "Acheter {produit}", "Commander {produit} en ligne", "Comparer les prix de {produit}", "Rapporter {produit} au magasin",
    ], ["Comparer trois modèles", "Lire les avis", "Commander", "Vérifier la livraison"]),
    "sante": (8, [], [
        "Prendre rendez-vous chez le dentiste", "Renouveler l'ordonnance", "Prendre rendez-vous chez le Dr {nom}",
        "Envoyer la feuille de soins à la mutuelle", "Faire la prise de sang",
    ], ["Appeler le cabinet", "Noter le rendez-vous", "Préparer la carte Vitale"]),
    "admin": (10, ["urgent"], [
        "Payer la taxe foncière", "Déclarer les revenus", "Renouveler le passeport", "Résilier l'abonnement {societe}",
        "Envoyer l'attestation d'assurance à {societe}", "Classer les factures de {mois}",
    ], ["Retrouver les justificatifs", "Remplir le formulaire", "Envoyer", "Archiver l'accusé de réception"]),
    "maison": (5, [], [
        "Changer l'ampoule de la cuisine", "Appeler le plombier", "Tondre la pelouse", "Faire réviser la chaudière",
        "Repeindre la chambre",
    ], ["Acheter le matériel", "Protéger le sol", "Faire le travail", "Nettoyer"]),
}
RECURRENTES = [  # (titre, récurrence, tag)
    ("Sortir les poubelles", "1w", "maison"), ("Faire les courses", "1w", "achat"), ("Arroser les plantes", "3d", "maison"),
    ("Sauvegarder l'ordinateur", "1w", "dev"), ("Point hebdomadaire avec {prenom}", "1w", "pro"), ("Payer le loyer", "1m", "admin"),
    ("Relever les compteurs", "1m", "maison"), ("Revue mensuelle du budget", "1m", "admin"), ("Faire du sport", "2d", "sante"),
]
WORKER = [
    "Convertir les vidéos de {ville}", "Générer les miniatures de l'album {mot}", "Indexer les documents de {mois}",
    "Transcrire l'enregistrement de la réunion {mot}",
]
ETAPES_WORKER = ["Télécharger les fichiers", "Convertir", "Vérifier le résultat", "Publier"]
BOITE = ["Idée : {phrase}", "Voir avec {prenom} pour {mot}", "Penser à {produit}", "Lire l'article sur {mot}"]
SUJETS_COURRIEL = ["Demande de devis — {societe}", "Facture {mois}", "Invitation : {mot}", "Re: point {mot}", "À relire avant {jour}"]
NOTES = ["Appelé, rappeler demain.", "En attente de la réponse de {prenom}.", "Devis reçu : {n} €.", "Vu avec {prenom} : d'accord sur le principe.",
         "Il manque un document.", "{phrase}"]
NOTES_REPORT = ["Reporté faute de temps.", "Reporté : {prenom} est absent.", "Reporté à la demande de {societe}."]
NOTES_FIN = ["Fait, rien à signaler.", "Terminé avec un peu de retard.", "Envoyé à {prenom}."]
NOTES_PAUSE = ["En attente de la réponse de {prenom}.", "Bloqué : il manque les chiffres de {mois}.", "Priorité donnée à {societe}.",
               "En attente de la livraison."]
NOTES_ANNULATION = ["Plus nécessaire.", "Fait par {prenom} entre-temps.", "Projet abandonné par {societe}.", "Doublon."]
NOTES_TEMPS = ["Premier jet.", "Recherche.", "Réunion avec {prenom}.", "Corrections.", "Relecture.", "Mise au propre.", None, None]
PRODUITS = ["des ampoules", "une imprimante", "un câble HDMI", "des piles", "un sac à dos", "une cafetière", "des chaussures de course",
            "un disque dur externe", "du papier", "un casque audio"]
APPLIS = ["todo-cli", "le site vitrine", "l'appli mobile", "l'intranet", "le portail client"]
MODULES = ["paiement", "export", "recherche", "connexion", "notifications", "statistiques"]
VILLES = ["Rennes", "Brest", "Lyon", "Nantes", "Bordeaux", "Lille", "Annecy", "Marseille", "Quimper", "Saint-Malo", "Toulouse"]
SUJETS = ["budget", "recrutement", "sécurité", "qualité", "planning", "formation", "déménagement", "salon", "partenariat",
          "lancement", "vacances", "inventaire"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi"]
_ELISIONS = [(re.compile(r"\bde le "), "du "), (re.compile(r"\bde les "), "des "), (re.compile(r"\bde des "), "de "),
             (re.compile(r"\bde du "), "de "), (re.compile(r"\bde une "), "d'une "), (re.compile(r"\bde un "), "d'un "),
             (re.compile(r"\bà le "), "au "), (re.compile(r"\bà les "), "aux "),
             (re.compile(r"\b([dD])e ([AEIOUYÉÈaeiouyéèh])"), r"\1'\2")]


def _elisions(texte):
    """« de le site » → « du site », « de Anne » → « d'Anne »… (les modèles sont en français, les valeurs y sont insérées)."""
    for motif, remplacement in _ELISIONS:
        texte = motif.sub(remplacement, texte)
    return texte


PIECES = [("compte-rendu.txt", "text"), ("devis-{societe}.csv", "csv"), ("liste.md", "md"), ("notes-{mot}.txt", "text")]


class _Generateur:
    """Produit les tâches en mémoire ; rien n'est écrit ici."""

    def __init__(self, fake, rng, jours, maintenant, tag_boite, tag_worker, pieces):
        self.fake, self.rng, self.jours, self.maintenant = fake, rng, jours, maintenant
        self.tag_boite, self.tag_worker, self.avec_pieces = tag_boite, tag_worker, pieces

    # --------------------------------------------------------------------- utilitaires
    def _remplir(self, modele):
        f, r = self.fake, self.rng
        valeurs = {"societe": f.company(), "prenom": f.first_name(), "nom": f.last_name(), "ville": r.choice(VILLES), "mot": r.choice(SUJETS),
                   "mois": r.choice(MOIS), "jour": r.choice(JOURS), "produit": r.choice(PRODUITS), "appli": r.choice(APPLIS),
                   "module": r.choice(MODULES), "n": r.randint(10, 999), "phrase": f.sentence(nb_words=6).rstrip(".")}
        return _elisions(modele.format(**valeurs))

    def _identifiant(self):
        return str(uuid.UUID(int=self.rng.getrandbits(128), version=4))

    def _entre(self, debut, fin):
        """Instant au hasard entre deux datetimes (debut si l'intervalle est vide)."""
        ecart = (fin - debut).total_seconds()
        return debut + timedelta(seconds=self.rng.uniform(0, ecart)) if ecart > 0 else debut

    def _priorite(self):
        return self.rng.choices(PRIORITES, weights=(30, 45, 25))[0]

    def _etapes(self, modeles, terminee, fin):
        r = self.rng
        textes = [self._remplir(m) for m in modeles[:r.randint(2, min(6, len(modeles)))]]
        cochees = len(textes) if terminee else r.randint(0, len(textes))
        return [{"id": f"s{i + 1}", "texte": texte, "fait": i < cochees,
                 "date_fait": fin.strftime(_FMT) if i < cochees else None} for i, texte in enumerate(textes)]

    def _notes(self, creation, fin, terminee, reportee):
        r = self.rng
        dates = sorted(self._entre(creation, fin) for _ in range(r.randint(1, 4)))
        notes = [{"date": d.strftime(_FMT), "texte": self._remplir(r.choice(NOTES)), "action": "note"} for d in dates]
        if reportee:
            notes[r.randrange(len(notes))].update(texte=self._remplir(r.choice(NOTES_REPORT)), action="postpone")
        if terminee and r.random() < 0.4:
            notes.append({"date": fin.strftime(_FMT), "texte": self._remplir(r.choice(NOTES_FIN)), "action": "done"})
        return notes

    # --------------------------------------------------------------------- profils
    def minimal(self):
        """Comme avant 4.47.0 : titre, description, priorité, échéance (-3 à +10 jours, 15 % sans) et 0 à 2 tags."""
        r, f = self.rng, self.fake
        echeance = None if r.random() < 0.15 else (self.maintenant + timedelta(days=r.randint(-3, 10))).strftime(_JOUR)
        return {"id": self._identifiant(), "titre": f.sentence(nb_words=3), "description": f.sentence(nb_words=10),
                "priorite": r.choice(PRIORITES), "statut": STATUT_A_FAIRE, "date_creation": self.maintenant.strftime(_FMT),
                "date_echeance": echeance, "tags": r.sample(['pro', 'perso', 'dev', 'achat', 'urgent', 'sante', 'admin'], k=r.randint(0, 2)),
                "recurrence": None, "apres": []}

    def realiste(self, nombre):
        """Liste de tâches cohérentes, de la plus ancienne à la plus récente, avec leurs marques (`_archivee`, `_variante`…)."""
        debut_periode = self.maintenant - timedelta(days=self.jours)
        creations = sorted(self._entre(debut_periode, self.maintenant - timedelta(minutes=5)) for _ in range(nombre))
        taches = [self._une(creation) for creation in creations]
        self._relier(taches)
        return taches

    def _une(self, creation):
        r, p, n = self.rng, PARTS, self.maintenant
        age = (n - creation).total_seconds() / 86400
        tirage = r.random()
        genre = "boite" if tirage < p["boite"] else "worker" if tirage < p["boite"] + p["worker"] else \
            "recurrente" if tirage < p["boite"] + p["worker"] + p["recurrente"] else "normale"
        t = {"id": self._identifiant(), "description": "", "priorite": self._priorite(), "statut": STATUT_A_FAIRE,
             "date_creation": creation.strftime(_FMT), "date_echeance": None, "tags": [], "recurrence": None, "apres": []}
        modeles_etapes = None
        if genre == "boite":
            t["tags"] = [self.tag_boite]
            t["priorite"] = "medium"
            if r.random() < 0.5:
                t["titre"] = self._remplir(r.choice(SUJETS_COURRIEL))
                t["description"] = self.fake.paragraph(nb_sentences=3)
                t["source"] = {"type": "mail", "de": self.fake.name(), "adresse": self.fake.email(), "date": creation.strftime(_FMT),
                               "message_id": f"<{r.getrandbits(64):016x}@{self.fake.domain_name()}>"}
            else:
                t["titre"] = self._remplir(r.choice(BOITE))
            return t                                     # la boîte : des tâches brutes, à trier
        if genre == "recurrente":
            titre, rec, tag = r.choice(RECURRENTES)
            t.update(titre=self._remplir(titre), recurrence=rec, tags=[tag])
            echeance = (n + timedelta(days=r.randint(-2, 7))).date()
            t["date_echeance"] = t["ancre"] = max(echeance, creation.date()).strftime(_JOUR)
            return t                                     # une série en cours : toujours à faire
        if genre == "worker":
            t.update(titre=self._remplir(r.choice(WORKER)), tags=[self.tag_worker, "dev"])
            modeles_etapes = ETAPES_WORKER
        else:
            domaine = r.choices(list(DOMAINES), weights=[d[0] for d in DOMAINES.values()])[0]
            _, extras, titres, modeles_etapes = DOMAINES[domaine]
            t["titre"] = self._remplir(r.choice(titres))
            t["tags"] = [domaine] + ([e for e in extras if t["priorite"] == "high" and r.random() < 0.5])
            if r.random() < 0.08:
                t["tags"].append(r.choice([d for d in DOMAINES if d != domaine]))
        if r.random() < p["description"]:
            t["description"] = self.fake.paragraph(nb_sentences=r.randint(1, 3))

        # Terminée ? D'autant plus probable que la tâche est ancienne (≈ 35 à 40 % au total sur 90 jours)
        terminee = r.random() < 0.1 + 0.6 * min(age / max(self.jours, 1), 1) and age > 0.05
        if r.random() < p["echeance"]:
            if terminee:
                echeance = creation + timedelta(days=r.randint(0, 20))
            else:
                echeance = max(n + timedelta(days=r.randint(-10, 30)), creation)
            t["date_echeance"] = echeance.strftime(_JOUR)
        fin = n
        if terminee:
            fin = self._entre(creation, min(n, creation + timedelta(days=r.uniform(0.1, 25))))
            t["statut"], t["date_terminee"] = STATUT_TERMINE, fin.strftime(_FMT)
            if r.random() < p["demarree_avant_fin"]:
                t["demarree"] = self._entre(creation, fin).strftime(_FMT)
            if (n - fin).days > 30 and r.random() < p["archivee"]:
                t["_archivee"] = self._entre(fin + timedelta(days=30), n).strftime(_FMT)
        else:
            tirage = r.random()
            if tirage < p["attente"]:
                debut = (n + timedelta(days=r.randint(1, 14))).date()
                t["date_debut"] = debut.strftime(_JOUR)
                if t["date_echeance"] and t["date_echeance"] < t["date_debut"]:
                    t["date_echeance"] = (debut + timedelta(days=r.randint(0, 14))).strftime(_JOUR)
            elif tirage < p["attente"] + p["demarree"]:
                t["demarree"] = self._entre(creation, n).strftime(_FMT)
        if genre == "worker" or r.random() < p["etapes"]:
            t["etapes"] = self._etapes(modeles_etapes, terminee, fin)
        if r.random() < p["notes"]:
            reportee = bool(t["date_echeance"]) and r.random() < 0.3
            t["notes"] = self._notes(creation, fin, terminee, reportee)
        if "_archivee" not in t and r.random() < p["versions"]:
            t["_variante"] = True
        if self.avec_pieces and r.random() < p["pieces"]:
            t["_pieces"] = [self._piece(creation, fin) for _ in range(r.randint(1, 2))]
        self._etat(t, creation, fin)
        self._temps(t, creation, fin)
        return t

    # --------------------------------------------------------------------- états et temps de travail (4.64.0)
    def _etat(self, t, creation, fin):
        """`etat` et `transitions` : suspendues parmi les en cours, une suspension passée parfois, annulées parmi les fermées."""
        r, p, n = self.rng, PARTS, self.maintenant
        transitions = []
        demarree = datetime.strptime(t["demarree"], _FMT) if t.get("demarree") else None
        fermee = t["statut"] == STATUT_TERMINE
        if fermee and r.random() < p["annulee"]:
            etat = "cancelled"
            t.setdefault("notes", []).append({"date": t["date_terminee"], "texte": self._remplir(r.choice(NOTES_ANNULATION)),
                                              "action": "cancel"})
            t["etapes"] = [{**e, "fait": e["fait"] and r.random() < 0.5} for e in t.get("etapes", [])]   # pas forcément tout coché
            for e in t["etapes"]:
                e["date_fait"] = e["date_fait"] if e["fait"] else None
        else:
            etat = "done" if fermee else "doing" if demarree else "todo"
        if demarree:
            transitions.append({"instant": t["demarree"], "de": "todo", "vers": "doing"})
            borne = fin if fermee else n
            if r.random() < p["suspension_passee"] and (borne - demarree).total_seconds() > 7200:
                debut_pause = self._entre(demarree, demarree + (borne - demarree) / 2)
                reprise = self._entre(debut_pause, borne - (borne - debut_pause) / 4)
                transitions += [{"instant": debut_pause.strftime(_FMT), "de": "doing", "vers": "paused"},
                                {"instant": reprise.strftime(_FMT), "de": "paused", "vers": "doing"}]
            if not fermee and r.random() < p["suspendue"]:
                depuis = max(self._entre(demarree, n), datetime.strptime(transitions[-1]["instant"], _FMT))
                transitions.append({"instant": depuis.strftime(_FMT), "de": "doing", "vers": "paused"})
                t.setdefault("notes", []).append({"date": depuis.strftime(_FMT), "texte": self._remplir(r.choice(NOTES_PAUSE)),
                                                  "action": "pause"})
                t["notes"].sort(key=lambda x: x["date"])
                etat = "paused"
        if fermee:
            transitions.append({"instant": t["date_terminee"], "de": transitions[-1]["vers"] if transitions else "todo", "vers": etat})
        t["etat"], t["transitions"] = etat, transitions

    def _temps(self, t, creation, fin):
        """Estimation, journal du temps passé (`task log`) et historique du reste à faire (burn-down), cohérents entre eux.

        Terminée : passé ≈ estimation × un facteur (sous- ou sur-estimation), reste ramené à 0 à la fin. En cours ou suspendue : une
        partie de l'estimation passée, parfois au-delà. Annulée : un peu de temps, puis plus rien. Les autres : rien de noté."""
        r, p, n = self.rng, PARTS, self.maintenant
        if self.tag_boite in t["tags"] or t["recurrence"]:
            return
        estimee = r.random() < p["estimation"]
        etat = t["etat"]
        if estimee:
            t["estimation"] = r.choice(ESTIMATIONS)
        if etat == "todo":
            if estimee and r.random() < 0.6:            # estimée et pas commencée : le reste vaut l'estimation (charge, burn-down)
                t["reste_historique"] = [{"instant": creation.strftime(_FMT), "minutes": t["estimation"]}]
                t["reste"] = t["estimation"]
            return
        if not estimee and r.random() >= p["temps_sans_estimation"]:
            return
        base = t.get("estimation") or r.choice(ESTIMATIONS)
        if etat == "done":
            total = base * r.lognormvariate(0.1, 0.35)        # médiane ≈ ×1,1 : on sous-estime un peu, comme souvent
        elif etat == "cancelled":
            total = base * r.uniform(0, 0.4)
        else:
            total = base * r.uniform(0.15, 1.3)
        total = int(round(total / 15) * 15)
        if total <= 0:
            return
        debut = datetime.strptime(t["demarree"], _FMT) if t.get("demarree") else creation
        borne = fin if t["statut"] == STATUT_TERMINE else n
        nombre = max(1, min(6, total // 60 + r.randint(0, 1)))
        instants = sorted(self._entre(debut, borne) for _ in range(nombre))
        parts = [total // nombre] * nombre
        parts[-1] += total - sum(parts)
        journal, historique, cumul = [], [], 0
        if estimee:
            historique.append({"instant": debut.strftime(_FMT), "minutes": t["estimation"]})
        for instant, minutes in zip(instants, parts, strict=True):
            if minutes <= 0:
                continue
            entree = {"date": instant.strftime(_JOUR), "minutes": minutes, "cree": instant.strftime(_FMT) + ":00"}
            note = r.choice(NOTES_TEMPS)
            if note:
                entree["note"] = self._remplir(note)
            journal.append(entree)
            cumul += minutes
            if estimee and r.random() < 0.7:                 # le reste n'est pas ressaisi à chaque fois
                reste = max(0, int(round((t["estimation"] - cumul) * r.uniform(0.9, 1.4) / 15) * 15))
                historique.append({"instant": instant.strftime(_FMT), "minutes": reste})
        if etat == "done" and historique:
            historique.append({"instant": t["date_terminee"], "minutes": 0})
        t["temps"] = journal
        if historique:
            t["reste_historique"] = historique
            t["reste"] = historique[-1]["minutes"]

    def _piece(self, creation, fin):
        modele, genre = self.rng.choice(PIECES)
        nom = self._remplir(modele).replace(" ", "-").replace("/", "-")
        if genre == "csv":
            contenu = "article;quantité;prix\n" + "".join(f"{self.fake.word()};{self.rng.randint(1, 9)};{self.rng.randint(5, 500)}\n"
                                                          for _ in range(self.rng.randint(3, 8)))
        elif genre == "md":
            contenu = "# " + self.fake.sentence(nb_words=4) + "\n\n" + "".join(f"- {self.fake.sentence(nb_words=5)}\n" for _ in range(5))
        else:
            contenu = "\n\n".join(self.fake.paragraphs(nb=self.rng.randint(1, 3))) + "\n"
        return nom, contenu, self._entre(creation, fin).strftime(_FMT)

    def _relier(self, taches):
        """Dépendances : vers des tâches créées avant ; une tâche terminée ne dépend que de tâches terminées (avant elle)."""
        r = self.rng
        for i, t in enumerate(taches):
            if i == 0 or t["recurrence"] or self.tag_boite in t["tags"] or r.random() >= PARTS["dependances"]:
                continue
            fenetre = taches[max(0, i - 15):i]               # des tâches proches dans le temps : des chaînes plausibles
            if t["statut"] == STATUT_TERMINE:
                candidates = [c for c in fenetre if c["statut"] == STATUT_TERMINE and c["date_terminee"] <= t["date_terminee"]]
            else:
                candidates = [c for c in fenetre if not c["recurrence"] and self.tag_boite not in c["tags"]]
            if candidates:
                t["apres"] = [c["id"] for c in r.sample(candidates, k=min(len(candidates), r.choice((1, 1, 1, 2))))]


def _variante(t):
    """Version antérieure plausible d'une tâche : titre plus court, autre priorité ou autre échéance."""
    v = {k: val for k, val in t.items() if not k.startswith("_") and k != "id"}
    v.pop("date_terminee", None)
    v.pop("demarree", None)
    v["statut"], v["etat"], v["transitions"] = STATUT_A_FAIRE, "todo", []
    for champ in ("temps", "reste_historique", "reste"):
        v.pop(champ, None)
    v["priorite"] = "medium" if t["priorite"] != "medium" else "low"
    if t.get("date_echeance") and not t.get("recurrence"):
        v["date_echeance"] = (datetime.strptime(t["date_echeance"], _JOUR) - timedelta(days=3)).strftime(_JOUR)
    v["notes"] = []
    v["etapes"] = [{**e, "fait": False, "date_fait": None} for e in t.get("etapes", [])]
    return v


def bilan(taches):
    """Effectifs par fonctionnalité (pour l'affichage et --format json)."""
    a_faire = [t for t in taches if t["statut"] == STATUT_A_FAIRE]
    ids_a_faire = {t["id"] for t in a_faire}
    aujourdhui = datetime.now().strftime(_JOUR)
    return {
        "total": len(taches),
        "todo": len(a_faire),
        "done": len(taches) - len(a_faire),
        "archived": sum(1 for t in taches if t.get("_archivee")),
        "overdue": sum(1 for t in a_faire if t.get("date_echeance") and t["date_echeance"] < aujourdhui),
        "blocked": sum(1 for t in a_faire if any(d in ids_a_faire for d in t["apres"])),
        "with_dependencies": sum(1 for t in taches if t["apres"]),
        "recurring": sum(1 for t in taches if t["recurrence"]),
        "started": sum(1 for t in a_faire if t.get("demarree")),
        "doing": sum(1 for t in taches if t.get("etat") == "doing"),
        "paused": sum(1 for t in taches if t.get("etat") == "paused"),
        "cancelled": sum(1 for t in taches if t.get("etat") == "cancelled"),
        "with_estimate": sum(1 for t in taches if t.get("estimation")),
        "with_time": sum(1 for t in taches if t.get("temps")),
        "with_remaining": sum(1 for t in taches if t.get("reste_historique")),
        "waiting": sum(1 for t in a_faire if t.get("date_debut", "") > aujourdhui),
        "inbox": sum(1 for t in taches if t.get("_boite")),
        "from_mail": sum(1 for t in taches if t.get("source")),
        "worker": sum(1 for t in taches if t.get("_worker")),
        "with_notes": sum(1 for t in taches if t.get("notes")),
        "with_steps": sum(1 for t in taches if t.get("etapes")),
        "with_versions": sum(1 for t in taches if t.get("_variante")),
        "with_attachments": sum(1 for t in taches if t.get("_pieces")),
    }


_LIBELLES = [("todo", "à faire"), ("done", "terminées"), ("archived", "dont archivées"), ("overdue", "en retard"),
             ("blocked", "bloquées"), ("with_dependencies", "avec dépendances"), ("recurring", "récurrentes"),
             ("started", "démarrées"), ("doing", "en cours"), ("paused", "suspendues"), ("cancelled", "annulées"),
             ("with_estimate", "estimées"), ("with_time", "avec du temps noté"), ("with_remaining", "avec un reste à faire"), ("waiting", "en attente (--wait)"), ("inbox", "dans la boîte"),
             ("from_mail", "venues d'un courriel"), ("worker", "#worker"), ("with_notes", "avec notes"),
             ("with_steps", "avec étapes"), ("with_versions", "avec plusieurs versions"), ("with_attachments", "avec pièces jointes")]


def _ecrire_pieces(t):
    """Crée les fichiers joints de `t` dans son dossier de pièces jointes ; retourne les entrées `pieces_jointes`."""
    from . import pieces_jointes
    dossier = pieces_jointes._dossier_tache(t["id"])
    pieces_jointes._creer_dossier(dossier)
    entrees, pris = [], set()
    for nom, contenu, date in t["_pieces"]:
        nom = pieces_jointes._nom_libre(pieces_jointes.nom_sur(nom), pris)
        pris.add(nom)
        donnees = contenu.encode("utf-8")
        with open(os.path.join(dossier, nom), "wb") as f:
            f.write(donnees)
        entrees.append({"nom": nom, "date": date, "taille": len(donnees), "sha256": hashlib.sha256(donnees).hexdigest()})
    return entrees


def _ecrire(taches):
    """Écrit les tâches : une ouverture de la liste (et de l'archive si besoin), une version de plus pour les `_variante`."""
    archivees = [t for t in taches if t.get("_archivee")]
    with dbm.open(config.DB_NAME, "c") as db:
        for t in taches:
            if t.get("_archivee"):
                continue
            cle = t["id"].encode("utf-8")
            propre = {k: v for k, v in t.items() if not k.startswith("_") and k != "id"}
            if t.get("_pieces"):
                propre["pieces_jointes"] = _ecrire_pieces(t)
            if t.get("_variante"):
                ancienne = revision.ecrire(db, cle, _variante(t))
                revision.ecrire(db, cle, propre, ancienne)
            else:
                revision.ecrire(db, cle, propre)
    if archivees:
        with dbm.open(config.ARCHIVE_NAME, "c") as archive:
            for t in archivees:
                propre = {k: v for k, v in t.items() if not k.startswith("_") and k != "id"}
                revision.ecrire(archive, t["id"].encode("utf-8"), {**propre, "date_archivage": t["_archivee"]}, historique=False)


def peupler_fausses_taches(nombre, profil="realistic", graine=None, jours=JOURS_DEFAUT, pieces=False, dry_run=False,
                           fmt="text", locale="fr_FR"):
    """Génère `nombre` tâches factices dans le projet courant ; retourne le bilan (dict)."""
    try:
        from faker import Faker
    except ImportError:
        journal.echec("missing_faker")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Le module 'faker' est requis. Lancez : pip install faker", file=sys.stderr)
        sys.exit(1)
    try:
        fake = Faker(locale)
    except AttributeError:
        journal.echec("invalid_locale", locale=locale)
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Langue Faker inconnue : {locale} (ex. fr_FR, en_US).", file=sys.stderr)
        sys.exit(2)
    rng = random.Random(graine)
    if graine is not None:
        fake.seed_instance(graine)

    sortie = sys.stderr if fmt == "json" else sys.stdout
    if not dry_run:
        print(f" ⏳ Génération de {couleurs.CLR_BOLD}{nombre}{couleurs.CLR_RESET} tâches factices (profil {profil})...", file=sortie)

    gen = _Generateur(fake, rng, jours, datetime.now().replace(second=0, microsecond=0),
                      _tag_boite(), (reglages.obtenir("amqp", "steps_tag") or "worker").strip().lower().lstrip("#") or "worker", pieces)
    taches = gen.realiste(nombre) if profil == "realistic" else [gen.minimal() for _ in range(nombre)]
    for t in taches:                                     # marques pour le bilan
        if gen.tag_boite in t["tags"]:
            t["_boite"] = True
        if gen.tag_worker in t["tags"]:
            t["_worker"] = True
    resume = bilan(taches)

    if not dry_run:
        _ecrire(taches)
        journal.noter(ids=[t["id"] for t in taches], count=nombre, modifie=True)
        sauvegarder_base()

    if fmt == "json":
        print(json.dumps({"ok": True, "action": "seed", "project": config.projet(), "profile": profil, "seed": graine,
                          "dry_run": dry_run, "days": jours if profil == "realistic" else None, "counts": resume},
                         indent=2, ensure_ascii=False))
    else:
        _afficher(resume, profil, dry_run)
    return resume


def _tag_boite():
    from . import boite
    return boite.tag()


def _afficher(resume, profil, dry_run):
    if dry_run:
        print(f" 🔎 {couleurs.CLR_BOLD}Aperçu{couleurs.CLR_RESET} (--dry-run, rien n'est écrit) : {resume['total']} tâches, profil {profil}.")
    else:
        print(f" {couleurs.CLR_DONE}🎉 {resume['total']} tâches factices ajoutées.{couleurs.CLR_RESET}")
    if profil == "minimal":
        return
    largeur = max(len(lib) for _, lib in _LIBELLES)
    for cle, libelle in _LIBELLES:
        if resume[cle]:
            print(f"    {couleurs.CLR_DIM}{libelle.ljust(largeur)}{couleurs.CLR_RESET}  {resume[cle]}")
