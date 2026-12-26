"""État et actions de la TUI, sans aucun code d'écran (donc testable sans terminal) : tout passe par `client.Client`."""
from .client import ErreurClient

STATUTS = ("todo", "doing", "paused", "done", "cancelled", "")     # "" = toutes ; doing, paused, cancelled : états fins (4.65.0)
LIBELLES_STATUT = {"todo": "à faire", "doing": "en cours", "paused": "suspendues", "done": "terminées", "cancelled": "annulées", "": "toutes"}
ETATS_FINS = ("doing", "paused", "cancelled")   # filtrés par le paramètre `state` de l'API, les autres par `status`
TRIS = ("", "due", "priority", "alpha")
LIBELLES_TRI = {"": "défaut", "due": "échéance", "priority": "priorité", "alpha": "alphabétique"}
PRIORITES = ("low", "medium", "high")
LIBELLES_ACTION = {"done": "Tâche terminée", "undone": "Tâche rouverte", "start": "Tâche démarrée",
                   "unstart": "Démarrage annulé", "postpone": "Échéance reportée", "move": "Tâche déplacée",
                   "pause": "Tâche suspendue", "resume": "Tâche reprise", "cancel": "Tâche annulée"}


def etat_de(t):
    """État fin d'une tâche de l'API (`etat`, 4.60.0) ; déduit pour un serveur plus ancien."""
    return t.get("etat") or ("done" if t.get("statut") != "A FAIRE" else "doing" if t.get("demarree") else "todo")


class Etat:
    def __init__(self, client, projet=None, bloc=0):
        self.client = client
        self.projet = projet                   # None = projet courant du serveur
        self.bloc = max(0, bloc or 0)          # taille d'un bloc de chargement ; 0 = tout charger d'un coup
        self.total = 0                         # nombre de tâches correspondant aux filtres (>= len(self.taches))
        self.charges = 0                       # tâches déjà chargées : un rechargement en relit autant
        self.statut, self.recherche, self.tag, self.prio, self.tri = "todo", "", "", "", ""
        self.taches, self.sel = [], 0
        self.boite = False                     # vrai : la liste est la boîte de capture (tâches à trier), pas les filtres habituels
        self.projets, self.courant = [], ""
        self.fiche = self.etag = None
        self.etape = 0                         # étape sélectionnée dans la fiche (index dans `fiche["etapes"]`)
        self.refus_etapes = False              # `done` refusé à cause d'étapes ouvertes : l'écran peut proposer de forcer
        self.message = ("", "")
        self.versions = []                     # historique de la fiche ouverte, la plus récente d'abord
        self.version_sel = 0                   # index dans `versions`
        self.comparaisons = {}                 # n -> [(champ, avant, après)] : version n comparée à l'état actuel

    # ------------------------------------------------------------------ outils
    def _essayer(self, fonction):
        """Exécute un appel ; en cas d'échec, mémorise le message d'erreur et retourne (None, False)."""
        try:
            return fonction(), True
        except ErreurClient as e:
            self.message = ("erreur", e.message)
            self.derniere_erreur = e
            return None, False

    def dire(self, texte, niveau="ok"):
        self.message = (niveau, texte)

    def filtres(self):
        statut = {"status": "", "state": self.statut} if self.statut in ETATS_FINS else {"status": self.statut}
        return {**statut, "search": self.recherche, "tag": self.tag, "prio": self.prio, "sort": self.tri}

    def libelle_filtres(self):
        if self.boite:
            return "boîte à trier"
        parties = [LIBELLES_STATUT[self.statut]]
        if self.recherche:
            parties.append(f"« {self.recherche} »")
        if self.tag:
            parties.append(f"#{self.tag}")
        if self.prio:
            parties.append(f"prio {self.prio}")
        if self.tri:
            parties.append(f"tri {LIBELLES_TRI[self.tri]}")
        return " · ".join(parties)

    # ------------------------------------------------------------------ liste
    def courante(self):
        return self.taches[self.sel] if 0 <= self.sel < len(self.taches) else None

    def charger(self, garder=None):
        """Relit la liste (et les projets) ; garde la sélection sur la même tâche si elle existe encore.

        Avec des blocs, relit au moins un bloc et autant de tâches qu'il y en avait de chargées
        (sauf si `self.charges` a été remis à 0 par un changement de filtre ou de projet).
        """
        garder = garder or (self.courante() or {}).get("id")
        if self.boite:
            taches, ok = self._essayer(lambda: self.client.boite(self.projet))
            total = len(taches or [])
        else:
            limite = max(self.bloc, self.charges) if self.bloc else None
            page, ok = self._essayer(lambda: self.client.taches_page(self.projet, limit=limite, **self.filtres()))
            if not ok:
                return False
            taches, total = page
        if not ok:
            return False
        self.taches, self.total, self.charges = taches, total, len(taches)
        self.sel = next((i for i, t in enumerate(taches) if t["id"] == garder), min(self.sel, max(len(taches) - 1, 0)))
        donnees, ok = self._essayer(self.client.projets)
        if ok:
            self.projets, self.courant = donnees.get("projets", []), donnees.get("courant", "")
        return True

    def reste(self):
        """Nombre de tâches pas encore chargées."""
        return 0 if self.boite else max(0, self.total - len(self.taches))

    def besoin_suite(self, marge=5):
        """Vrai si la sélection approche de la fin des tâches chargées et qu'il en reste à charger."""
        return bool(self.reste()) and self.sel >= len(self.taches) - 1 - marge

    def charger_suite(self, tout=False):
        """Charge le bloc suivant (ou tout le reste) à la suite de la liste."""
        if not self.reste():
            return True
        limite = self.reste() if tout or not self.bloc else self.bloc
        page, ok = self._essayer(lambda: self.client.taches_page(
            self.projet, limit=limite, start=len(self.taches) + 1, **self.filtres()))
        if not ok:
            return False
        suite, total = page
        connus = {t["id"] for t in self.taches}
        self.taches += [t for t in suite if t["id"] not in connus]
        self.total, self.charges = max(total, len(self.taches)), len(self.taches)
        return True

    def nom_projet(self):
        return self.projet or self.courant or "?"

    def bouger(self, delta):
        if self.taches:
            self.sel = max(0, min(len(self.taches) - 1, self.sel + delta))

    def aller(self, fin):
        if fin:
            self.charger_suite(tout=True)          # « fin » = vraiment la dernière tâche, pas celle du bloc chargé
        self.sel = max(len(self.taches) - 1, 0) if fin else 0

    def cycler_statut(self):
        self.statut = STATUTS[(STATUTS.index(self.statut) + 1) % len(STATUTS)]
        self.charges = 0
        return self.charger()

    def cycler_tri(self):
        self.tri = TRIS[(TRIS.index(self.tri) + 1) % len(TRIS)]
        self.charges = 0
        return self.charger()

    def cycler_prio(self):
        ordre = ("",) + PRIORITES
        self.prio = ordre[(ordre.index(self.prio) + 1) % len(ordre)]
        self.charges = 0
        return self.charger()

    def definir_recherche(self, texte):
        self.recherche = texte.strip()
        self.charges = 0
        return self.charger()

    def definir_tag(self, texte):
        self.tag = texte.strip().lstrip("#")
        self.charges = 0
        return self.charger()

    def reinitialiser_filtres(self):
        self.statut, self.recherche, self.tag, self.prio, self.tri = "todo", "", "", "", ""
        self.charges = 0
        return self.charger()

    def changer_projet(self, nom):
        ancien = self.projet
        self.projet = nom or None
        self.sel, self.charges = 0, 0
        if not self.charger():
            self.projet = ancien
            return False
        return True

    # ------------------------------------------------------------------ fiche
    def ouvrir_fiche(self, id_=None):
        id_ = id_ or (self.courante() or {}).get("id")
        if not id_:
            return False
        resultat, ok = self._essayer(lambda: self.client.tache(id_, self.projet))
        if ok:
            self.fiche, self.etag = resultat
            self.etape = max(0, min(self.etape, len(self.fiche.get("etapes") or []) - 1))
        return ok

    def fermer_fiche(self):
        self.fiche = self.etag = None
        self.etape = 0

    def _recharger_apres(self, ferme=False):
        self.charger(garder=(self.fiche or {}).get("id"))
        if ferme:
            self.fermer_fiche()
        elif self.fiche:
            self.ouvrir_fiche(self.fiche["id"])

    def _ecrire(self, fonction, succes, ferme=False):
        """Écriture sur la fiche ouverte (avec `If-Match`) ou sur la sélection de la liste (sans)."""
        resultat, ok = self._essayer(fonction)
        if not ok:
            if getattr(self, "derniere_erreur", None) is not None and self.derniere_erreur.conflit and self.fiche:
                self.dire("Tâche modifiée ailleurs : fiche relue, recommencez.", "erreur")
                self.ouvrir_fiche(self.fiche["id"])
            return False
        tache, _ = resultat
        self.dire(succes if tache is not None else "Rien à faire (déjà dans cet état ?).", "ok" if tache is not None else "info")
        self._recharger_apres(ferme)
        return True

    def _cible(self):
        """(id, etag) : la fiche ouverte, sinon la tâche sélectionnée."""
        if self.fiche:
            return self.fiche["id"], self.etag
        t = self.courante()
        return (t["id"], None) if t else (None, None)

    # ------------------------------------------------------------------ écritures
    def action(self, nom, corps=None):
        id_, etag = self._cible()
        if not id_:
            self.dire("Aucune tâche sélectionnée.", "info")
            return False
        return self._ecrire(lambda: self.client.action(id_, nom, corps, self.projet, etag), LIBELLES_ACTION[nom],
                            ferme=(nom == "move"))

    def basculer_termine(self, forcer=False):
        """Termine / rouvre. Étapes encore ouvertes et refus du serveur (`[steps] on_done`) : `refus_etapes` passe à vrai,
        et `forcer=True` (après confirmation de l'utilisateur) termine quand même."""
        t = self.fiche or self.courante()
        if not t:
            self.dire("Aucune tâche sélectionnée.", "info")
            return False
        self.refus_etapes = False
        if t["statut"] != "A FAIRE":
            return self.action("undone")
        ok = self.action("done", {"force": True} if forcer else None)
        erreur = getattr(self, "derniere_erreur", None)
        if not ok and erreur is not None and erreur.code in ("open_steps", "confirmation_required"):
            self.refus_etapes = True
        return ok

    def basculer_demarrage(self):
        """`s` : démarre une tâche à faire, suspend une tâche en cours, reprend une tâche suspendue (4.65.0)."""
        t = self.fiche or self.courante()
        if not t:
            self.dire("Aucune tâche sélectionnée.", "info")
            return False
        etat = etat_de(t)
        if etat in ("done", "cancelled"):
            self.dire("Tâche fermée : d pour la rouvrir.", "info")
            return False
        return self.action({"todo": "start", "doing": "pause", "paused": "resume"}[etat])

    def annuler_demarrage(self):
        """`z` : annule un démarrage posé par erreur (en cours ou suspendue -> à faire)."""
        t = self.fiche or self.courante()
        if not t:
            self.dire("Aucune tâche sélectionnée.", "info")
            return False
        return self.action("unstart")

    def annuler_tache(self, motif=""):
        """`C` : annule la tâche (fermée sans être faite) ; le motif va dans ses notes."""
        return self.action("cancel", {"note": motif.strip()} if motif and motif.strip() else None)

    # ------------------------------------------------------------------ temps de travail (4.65.0)
    def noter_temps(self, duree, note="", reste=""):
        id_, etag = self._cible()
        if not id_:
            self.dire("Aucune tâche sélectionnée.", "info")
            return False
        return self._ecrire(lambda: self.client.noter_temps(id_, duree.strip(), note=note.strip() or None, reste=reste.strip() or None,
                                                             projet=self.projet, etag=etag), "Temps noté.")

    def saisir_reste(self, reste):
        id_, etag = self._cible()
        if not id_:
            self.dire("Aucune tâche sélectionnée.", "info")
            return False
        return self._ecrire(lambda: self.client.saisir_reste(id_, reste.strip(), self.projet, etag), "Reste à faire enregistré.")

    def estimer(self, texte):
        """Temps estimé (45m, 2h, 1h30) ; vide le retire."""
        return self.modifier({"estimation": texte.strip() or None}, "Estimation modifiée.")

    def ajouter(self, titre, rapide=True):
        if not titre.strip():
            self.dire("Titre vide.", "info")
            return False
        champs = {"titre": titre.strip(), **({"saisie_rapide": True} if rapide else {})}
        resultat, ok = self._essayer(lambda: self.client.ajouter(champs, self.projet))
        if not ok:
            return False
        self.dire("Tâche ajoutée.")
        self.charger(garder=(resultat[0] or {}).get("id"))
        return True

    def basculer_boite(self):
        """Alterne entre la liste habituelle et la boîte de capture (tâches à trier, la plus ancienne d'abord)."""
        self.boite = not self.boite
        self.sel, self.charges = 0, 0
        ok = self.charger()
        if not ok:
            self.boite = not self.boite                # échec : on reste où l'on était
            return False
        self.dire(f"Boîte : {len(self.taches)} à trier." if self.boite else "Retour aux tâches.", "info")
        return True

    def capturer(self, texte):
        """Capture rapide (une ligne = une tâche, saisie rapide active) ; la boîte est rechargée si elle est affichée."""
        if not texte.strip():
            self.dire("Rien à capturer.", "info")
            return False
        creees, ok = self._essayer(lambda: self.client.capturer(texte, self.projet))
        if not ok:
            return False
        n = len(creees)
        self.dire(f"{n} capture{'s' if n > 1 else ''} ajoutée{'s' if n > 1 else ''} à la boîte." if n else "Déjà dans la boîte : rien d'ajouté.",
                  "ok" if n else "info")
        self.charger(garder=(creees[0]["id"] if creees and self.boite else None))
        return True

    def trier(self):
        """« C'est trié » : retire la tâche (fiche ouverte, sinon sélection) de la boîte."""
        id_, etag = self._cible()
        if not id_:
            self.dire("Aucune tâche sélectionnée.", "info")
            return False
        return self._ecrire(lambda: self.client.trier(id_, self.projet, etag), "Tâche triée : retirée de la boîte.")

    def modifier(self, champs, succes="Tâche modifiée."):
        id_, etag = self._cible()
        if not id_:
            return False
        return self._ecrire(lambda: self.client.modifier(id_, champs, self.projet, etag), succes)

    def noter(self, texte):
        if not texte.strip():
            self.dire("Note vide.", "info")
            return False
        return self.modifier({"note": texte.strip()}, "Note ajoutée.")

    def changer_priorite(self):
        t = self.fiche or self.courante()
        if not t:
            return False
        suivante = PRIORITES[(PRIORITES.index(t["priorite"]) + 1) % len(PRIORITES)]
        return self.modifier({"priorite": suivante}, f"Priorité : {suivante}.")

    def supprimer(self):
        id_, etag = self._cible()
        if not id_:
            return False
        return self._ecrire(lambda: self.client.supprimer(id_, self.projet, etag), "Tâche supprimée (annulable : todo undo).",
                            ferme=True)

    # ------------------------------------------------------------------ étapes (checklist de la fiche ouverte)
    def etapes(self):
        return (self.fiche or {}).get("etapes") or []

    def bouger_etape(self, delta):
        n = len(self.etapes())
        if n:
            self.etape = max(0, min(n - 1, self.etape + delta))

    def _etape_ciblee(self):
        """(id de la tâche, étape sélectionnée) ; None si aucune fiche ou aucune étape."""
        if not self.fiche or not self.etapes():
            self.dire("Aucune étape sélectionnée (+ pour en ajouter).", "info")
            return None
        return self.fiche["id"], self.etapes()[self.etape]

    def ajouter_etape(self, texte):
        if not self.fiche:
            return False
        if not texte.strip():
            self.dire("Étape vide.", "info")
            return False
        n = len(self.etapes())
        ok = self._ecrire(lambda: self.client.ajouter_etapes(self.fiche["id"], texte.strip(), self.projet, self.etag), "Étape ajoutée.")
        if ok and self.etapes():
            self.etape = len(self.etapes()) - 1 if len(self.etapes()) > n else self.etape
        return ok

    def basculer_etape(self):
        cible = self._etape_ciblee()
        if not cible:
            return False
        id_, e = cible
        if e["fait"]:
            return self._ecrire(lambda: self.client.decocher_etape(id_, e["id"], self.projet, self.etag), "Étape décochée.")
        return self._ecrire(lambda: self.client.cocher_etape(id_, e["id"], self.projet, self.etag), "Étape cochée.")

    def modifier_etape(self, texte):
        cible = self._etape_ciblee()
        if not cible:
            return False
        if not texte.strip():
            self.dire("Étape vide.", "info")
            return False
        id_, e = cible
        return self._ecrire(lambda: self.client.modifier_etape(id_, e["id"], texte.strip(), self.projet, self.etag), "Étape modifiée.")

    def deplacer_etape(self, delta):
        cible = self._etape_ciblee()
        if not cible:
            return False
        id_, e = cible
        vers = self.etape + 1 + delta                       # positions 1…n
        if not 1 <= vers <= len(self.etapes()):
            self.dire("Déjà en " + ("première" if delta < 0 else "dernière") + " position.", "info")
            return False
        ok = self._ecrire(lambda: self.client.deplacer_etape(id_, e["id"], vers, self.projet, self.etag), "Étape déplacée.")
        if ok:
            self.etape = vers - 1                           # la sélection suit l'étape
        return ok

    def supprimer_etape(self):
        cible = self._etape_ciblee()
        if not cible:
            return False
        id_, e = cible
        return self._ecrire(lambda: self.client.supprimer_etape(id_, e["id"], self.projet, self.etag), "Étape supprimée.")

    # ------------------------------------------------------------------ fiche : champs, notes, pièces jointes, temps (4.83.0)
    def definir_recurrence(self, texte):
        """daily, weekly, monthly, yearly ou 3d / 2w / 1m / 1y ; vide la retire."""
        return self.modifier({"recurrence": texte.strip() or None}, "Récurrence modifiée." if texte.strip() else "Récurrence retirée.")

    def definir_dependances(self, texte):
        """Tâches à faire avant celle-ci : identifiants (ou leurs débuts) séparés par des virgules ou des espaces ; vide = aucune."""
        ids = [x for x in texte.replace(",", " ").split() if x]
        return self.modifier({"apres": ids}, "Dépendances modifiées." if ids else "Dépendances retirées.")

    def _fiche_ouverte(self):
        if not self.fiche:
            self.dire("Ouvrez d'abord la fiche de la tâche.", "info")
            return None
        return self.fiche["id"]

    def modifier_note(self, numero, texte):
        id_ = self._fiche_ouverte()
        if not id_:
            return False
        if not texte.strip():
            self.dire("Note vide : rien de changé (X la supprime).", "info")
            return False
        return self._ecrire(lambda: self.client.modifier_note(id_, numero, texte.strip(), self.projet, self.etag), "Note modifiée.")

    def supprimer_note(self, numero):
        id_ = self._fiche_ouverte()
        return bool(id_) and self._ecrire(lambda: self.client.supprimer_note(id_, numero, self.projet, self.etag),
                                          "Note supprimée (annulable : todo undo).")

    def supprimer_temps(self, numero):
        id_ = self._fiche_ouverte()
        return bool(id_) and self._ecrire(lambda: self.client.supprimer_temps(id_, numero, self.projet, self.etag), "Entrée de temps supprimée.")

    def _ecrire_sans_tache(self, fonction, succes):
        """Comme `_ecrire`, pour une route qui ne renvoie pas la tâche (pièces jointes) : succès = pas d'erreur."""
        _, ok = self._essayer(fonction)
        if not ok:
            if getattr(self, "derniere_erreur", None) is not None and self.derniere_erreur.conflit and self.fiche:
                self.dire("Tâche modifiée ailleurs : fiche relue, recommencez.", "erreur")
                self.ouvrir_fiche(self.fiche["id"])
            return False
        self.dire(succes)
        self._recharger_apres()
        return True

    def joindre(self, chemin, commentaire=""):
        id_ = self._fiche_ouverte()
        return bool(id_) and self._ecrire_sans_tache(lambda: self.client.joindre(id_, chemin, commentaire, self.projet, self.etag),
                                                     "Fichier joint.")

    def detacher(self, numero):
        id_ = self._fiche_ouverte()
        return bool(id_) and self._ecrire_sans_tache(lambda: self.client.detacher(id_, numero, self.projet, self.etag),
                                                     "Pièce jointe détachée.")

    def telecharger(self, numero):
        """Octets de la pièce jointe n° `numero` de la fiche ouverte, ou None (message d'erreur posé)."""
        id_ = self._fiche_ouverte()
        if not id_:
            return None
        contenu, ok = self._essayer(lambda: self.client.telecharger_piece(id_, numero, self.projet))
        return contenu if ok else None

    # ------------------------------------------------------------------ historique de la fiche
    def ouvrir_historique(self):
        if not self.fiche:
            return False
        donnees, ok = self._essayer(lambda: self.client.historique(self.fiche["id"], self.projet))
        if not ok:
            return False
        self.versions = list(reversed(donnees.get("versions") or []))
        self.version_sel, self.comparaisons = 0, {}
        if not self.versions:
            self.dire("Aucun historique pour cette tâche.", "info")
            return False
        return True

    def bouger_version(self, delta):
        self.version_sel = max(0, min(self.version_sel + delta, len(self.versions) - 1))

    def version_choisie(self):
        return self.versions[self.version_sel] if self.versions else None

    def comparer_version(self):
        """Différences entre la version sélectionnée et l'état actuel (la plus récente) : [(champ, avant, après)] ; None = c'est l'état actuel."""
        from .versions import _lignes_diff
        v = self.version_choisie()
        if not v or self.version_sel == 0:
            return None
        if v["n"] not in self.comparaisons:
            id_ = self.fiche["id"]
            avant, ok = self._essayer(lambda: self.client.historique(id_, self.projet, v["n"]))
            apres, ok2 = self._essayer(lambda: self.client.historique(id_, self.projet, self.versions[0]["n"])) if ok else (None, False)
            if not (ok and ok2):
                return []
            self.comparaisons[v["n"]] = _lignes_diff(avant["tache"], apres["tache"])
        return self.comparaisons[v["n"]]

    def restaurer_version(self):
        v = self.version_choisie()
        if not v or self.version_sel == 0 or not self.fiche:
            self.dire("Choisissez une version antérieure à l'état actuel.", "info")
            return False
        id_, etag, n = self.fiche["id"], self.etag, v["n"]
        return self._ecrire(lambda: self.client.revenir(id_, n, self.projet, etag), f"Version {n} restaurée.")

    # ------------------------------------------------------------------ autres vues
    def agenda(self, jours=7):
        donnees, ok = self._essayer(lambda: self.client.agenda(self.projet, jours))
        return donnees if ok else None

    def stats(self):
        donnees, ok = self._essayer(lambda: self.client.stats(self.projet))
        return donnees if ok else None
