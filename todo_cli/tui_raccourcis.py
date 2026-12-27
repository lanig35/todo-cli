"""Table des raccourcis de la TUI : la seule description des touches de chaque écran (4.82.0).

Tout en découle : `tui.Ecran` exécute une touche en cherchant ici l'action à appeler (méthode `a_<action>`), la barre du bas
(`barre`) et la page d'aide « ? » (`lignes_aide`) sont fabriquées à partir de la même liste. Une touche ne peut donc plus marcher sans
être documentée, ni l'inverse ; les tests vérifient en plus que chaque action existe et que le README cite chaque touche.

Module pur (sans curses) : les touches y sont désignées par leur nom (`NOMS_SPECIAUX`), et `tui.nom_touche` traduit un code curses en nom.
"""
from typing import NamedTuple


class Raccourci(NamedTuple):
    touches: tuple              # noms des touches : ("j", "↓") ; plusieurs touches pour la même action
    action: str | None          # méthode `a_<action>` de `tui.Ecran` ; None = ligne d'explication seule (légende de la liste)
    libelle: str                # texte de la page d'aide
    groupe: str                 # section de la page d'aide
    barre: str = ""             # texte dans la barre du bas, touche comprise ("j/k naviguer") ; vide = absent de la barre
    rang: int = 2               # ordre dans la barre : 0 et 1 = essentiel (montré d'abord sur un terminal étroit), 2 = ensuite


NOMS_SPECIAUX = ("↑", "↓", "←", "→", "PgUp", "PgDn", "Home", "End", "Entrée", "Esc", "Espace")
SEPARATEUR = " · "
SUITE = "… ? aide"                # fin de la barre quand tout ne tient pas sur la largeur du terminal


def _r(touches, action, libelle, groupe, barre="", rang=2):
    return Raccourci(tuple(touches.split()) if isinstance(touches, str) else tuple(touches), action, libelle, groupe, barre, rang)


def _defilement(groupe, unite):
    """Touches de défilement d'une fiche ou d'une page (`unite` : « ligne »)."""
    return [
        _r("j ↓", "defiler_bas", f"descendre d'une {unite}", groupe, "j/k défiler", 1),
        _r("k ↑", "defiler_haut", f"monter d'une {unite}", groupe),
        _r("}", "defiler_demi_bas", "descendre d'une demi-page", groupe),
        _r("{", "defiler_demi_haut", "monter d'une demi-page", groupe),
        _r("PgDn", "defiler_page_bas", "page suivante", groupe),
        _r("PgUp", "defiler_page_haut", "page précédente", groupe),
        _r("Home", "defiler_debut", "aller au début", groupe),
        _r("G End", "defiler_fin", "aller à la fin", groupe),
    ]


# Actions valables dans la liste (sur la tâche sélectionnée) comme dans la fiche (sur la tâche ouverte).
AGIR = "Agir sur la tâche"
COMMUN_AGIR = [
    _r("d", "terminer", "terminer / rouvrir (une tâche terminée ou annulée) ; si des étapes restent à cocher, propose de terminer quand même",
       AGIR, "d terminer", 1),
    _r("s", "demarrer", "démarrer (à faire) · suspendre (en cours) · reprendre (suspendue)", AGIR, "s démarrer", 1),
    _r("z", "arreter", "arrêter : annule un démarrage posé par erreur (la tâche redevient à faire)", AGIR),
    _r("C", "annuler_tache", "annuler la tâche (fermée sans être faite ; motif facultatif, gardé en note)", AGIR),
    _r("T", "noter_temps", "noter du temps passé (45m, 1h30), avec une note et le nouveau reste à faire (facultatifs)", AGIR, "T temps"),
    _r("R", "saisir_reste", "saisir le reste à faire (0m quand il ne reste rien ; gardé pour le burn-down)", AGIR),
    _r("p", "reporter", "reporter (date : +3d, lundi, 2026-12-01…)", AGIR, "p reporter"),
    _r("m", "deplacer", "déplacer vers un autre projet", AGIR, "m déplacer"),
    _r("x", "supprimer", "supprimer (annulable : todo undo)", AGIR, "x supprimer"),
    _r("v", "trier", "« c'est trié » : retire la tâche de la boîte", AGIR, "v trié"),
]
MODIFIER = "Modifier"
COMMUN_MODIFIER = [
    _r("n", "noter", "ajouter une note (une ligne ; + dans la section Notes de la fiche : l'écrire dans l'éditeur)", MODIFIER),
    _r("!", "changer_priorite", "changer la priorité (haute, moyenne, basse)", MODIFIER),
]
AIDE = _r("?", "aide", "aide des touches de cet écran", "Autres", "? aide")
ANNULER = _r("u", "annuler", "annuler la dernière modification du projet : la montre et demande confirmation ; refusé si le projet a "
             "changé entre-temps ; u de nouveau la rétablit", "Autres", "u annuler")
JOURNAL = _r("L", "journal", "journal des erreurs : explication et remède de chaque erreur depuis le lancement (« ⚠ n » dans l'en-tête : "
             "erreurs pas encore lues)", "Autres")

ECRANS = {
    "liste": [
        _r("j ↓", "bas", "tâche suivante", "Naviguer", "j/k naviguer", 1),
        _r("k ↑", "haut", "tâche précédente", "Naviguer"),
        _r("}", "demi_bas", "descendre d'une demi-page", "Naviguer"),
        _r("{", "demi_haut", "monter d'une demi-page", "Naviguer"),
        _r("PgDn", "page_bas", "page suivante", "Naviguer"),
        _r("PgUp", "page_haut", "page précédente", "Naviguer"),
        _r("Home", "debut", "première tâche", "Naviguer"),
        _r("G End", "fin", "dernière tâche (charge d'abord toute la liste)", "Naviguer"),
        _r("Entrée l →", "ouvrir", "ouvrir la fiche", "Naviguer", "Entrée fiche", 1),
        _r(("« n sur N tâches »",), None, "en haut : liste chargée par blocs ([tui] chunk), la suite arrive en descendant, End charge tout",
           "Lire la liste"),
        _r(("↑ 12 au-dessus",), None, "en haut et en bas de la liste : nombre de tâches hors de l'écran (et pas encore chargées)",
           "Lire la liste"),
        _r(("✎2 ⧉1 [2/5]",), None, "nombre de notes, de pièces jointes, étapes cochées / total", "Lire la liste"),
        _r(("▶ ⏸ ✗ ! ⏱1h/2h",), None, "en cours, suspendue, annulée, bloquée ; temps passé / estimé (rouge : dépassement)", "Lire la liste"),
        _r("a", "ajouter", "ajouter (saisie rapide : « Appeler Paul demain !high #pro »)", "Ajouter", "a ajouter", 1),
        _r("i", "capturer", "capturer dans la boîte : une idée à trier plus tard (même saisie rapide)", "Ajouter", "i capturer"),
        _r("I", "boite", "afficher la boîte (tâches à trier, la plus ancienne d'abord) / revenir aux tâches", "Ajouter", "I boîte"),
        _r("Espace", "cocher", "cocher / décocher la tâche (● en début de ligne)", "Sélection", "Espace cocher"),
        _r("*", "tout_cocher", "cocher toutes les tâches chargées, ou tout décocher", "Sélection"),
        _r("Esc", "vider_selection", "décocher toutes les tâches", "Sélection"),
        _r("#", "tags_lot", "ajouter ou retirer un tag : aux tâches cochées, sinon à la tâche choisie", "Sélection"),
        _r(("cochées",), None, "avec des tâches cochées (« n cochées » dans la barre de titre), d s z C p m x v et ! agissent sur toutes, "
           "après confirmation, en un seul appel au serveur ; u annule le tout (sauf un déplacement vers un autre projet)", "Sélection"),
        *COMMUN_AGIR,
        _r("e", "modifier_titre", "modifier le titre", MODIFIER, "e titre"),
        *COMMUN_MODIFIER,
        _r("/", "chercher", "rechercher", "Filtres", "/ chercher", 1),
        _r("t", "filtrer_tag", "filtrer par tag", "Filtres"),
        _r("f", "filtrer_statut", "statut : à faire, en cours, suspendues, terminées, annulées, toutes", "Filtres"),
        _r("F", "filtres", "panneau des filtres : état, priorité, échéance (en retard, aujourd'hui, 7 jours, sans), bloquées / prêtes, "
           "tag, recherche — appliqués ensemble à la fermeture", "Filtres", "F filtres"),
        _r("o", "trier_liste", "ordre de tri", "Filtres"),
        _r("c", "reinitialiser", "réinitialiser les filtres", "Filtres"),
        _r("P", "projet", "changer de projet", "Filtres", "P projet"),
        _r("V", "vue_groupee", "liste simple / groupée par échéance (en retard, aujourd'hui, demain, cette semaine, plus tard, sans) ; "
           "charge toute la liste", "Vues", "V par échéance"),
        _r("b", "tableau", "tableau : une colonne par état (à faire, en cours, suspendues… selon le filtre d'état), comme le web",
           "Vues", "b tableau"),
        _r("g", "agenda", "agenda des 7 prochains jours", "Autres"),
        _r("S", "statistiques", "statistiques", "Autres"),
        _r("r", "recharger", "recharger la liste", "Autres"),
        ANNULER,
        JOURNAL,
        AIDE,
        _r("q Q", "quitter", "quitter", "Autres", "q quitter"),
    ],
    "fiche": [                                               # 4.83.0 : un curseur de ligne, six sections numérotées
        _r("j ↓", "curseur_bas", "ligne suivante (la ligne choisie est en surbrillance)", "Naviguer", "j/k ligne", 1),
        _r("k ↑", "curseur_haut", "ligne précédente", "Naviguer"),
        _r("}", "curseur_demi_bas", "descendre d'une demi-page", "Naviguer"),
        _r("{", "curseur_demi_haut", "monter d'une demi-page", "Naviguer"),
        _r("PgDn", "curseur_page_bas", "page suivante", "Naviguer"),
        _r("PgUp", "curseur_page_haut", "page précédente", "Naviguer"),
        _r("Home", "curseur_debut", "première ligne (le titre)", "Naviguer"),
        _r("G End", "curseur_fin", "dernière ligne", "Naviguer"),
        _r("1 2 3 4 5 6", "section", "aller à une section : 1 détails, 2 étapes, 3 description, 4 notes, 5 pièces jointes, 6 temps passé",
           "Naviguer", "1-6 section", 1),
        _r("Entrée e", "modifier_ligne", "modifier la ligne choisie : un champ des détails (titre, échéance, récurrence, tags, après…), "
           "une étape, la description ou une note (dans l'éditeur), enregistrer une pièce jointe", "Ligne choisie", "Entrée modifier", 1),
        _r("+", "ajouter_ici", "ajouter dans la section de la ligne : une note (Notes, dans l'éditeur), un fichier (Pièces jointes), "
           "du temps (Temps passé), sinon une étape", "Ligne choisie", "+ ajouter"),
        _r("X", "supprimer_ligne", "supprimer l'élément choisi : étape, note, pièce jointe ou entrée de temps (après confirmation)",
           "Ligne choisie"),
        _r("[", "etape_precedente", "étape précédente (la ligne passe sur l'étape ; ▸ marque l'étape sélectionnée)", "Étapes", "[ ] étape"),
        _r("]", "etape_suivante", "étape suivante", "Étapes"),
        _r("Espace", "cocher_etape", "cocher / décocher l'étape choisie", "Étapes", "Espace cocher", 1),
        _r("E", "modifier_etape", "modifier le texte de l'étape", "Étapes"),
        _r("<", "monter_etape", "monter l'étape", "Étapes"),
        _r(">", "descendre_etape", "descendre l'étape", "Étapes"),
        *COMMUN_MODIFIER,
        _r("D", "modifier_description", "description, dans l'éditeur ($VISUAL, $EDITOR, sinon vi)", MODIFIER),
        _r("w", "modifier_echeance", "échéance (vide : aucune)", MODIFIER),
        _r("W", "modifier_debut", "masquée jusqu'au (date de début ; vide : aucune)", MODIFIER),
        _r("t", "modifier_tags", "tags (séparés par des virgules)", MODIFIER),
        _r("=", "modifier_estimation", "temps estimé (45m, 2h, 1h30 ; vide le retire)", MODIFIER),
        *COMMUN_AGIR,
        _r("o", "liens", "liens de la fiche (ceux de la ligne choisie d'abord) : ouvrir dans le navigateur s'il y a un affichage "
           "graphique, et copier l'adresse (OSC 52, marche par SSH si le terminal l'accepte)", "Autres", "o liens"),
        _r("H", "historique", "historique de la tâche : versions comparées à l'état actuel, restauration", "Autres", "H historique"),
        _r("r", "relire_fiche", "relire la fiche", "Autres"),
        ANNULER,
        JOURNAL,
        AIDE,
        _r("Esc q h ←", "retour_liste", "retour à la liste", "Autres", "Esc retour", 0),
    ],
    "tableau": [                                             # 4.85.0 : une colonne par état
        _r("h ←", "colonne_gauche", "colonne de gauche", "Naviguer", "h/l colonne", 1),
        _r("l →", "colonne_droite", "colonne de droite", "Naviguer"),
        _r("j ↓", "carte_bas", "tâche suivante dans la colonne", "Naviguer", "j/k tâche", 1),
        _r("k ↑", "carte_haut", "tâche précédente", "Naviguer"),
        _r("Home", "carte_debut", "première tâche de la colonne", "Naviguer"),
        _r("G End", "carte_fin", "dernière tâche de la colonne", "Naviguer"),
        _r("Entrée", "ouvrir_carte", "ouvrir la fiche (Esc y revient au tableau)", "Naviguer", "Entrée fiche", 1),
        _r("<", "deplacer_gauche", "passer la tâche dans la colonne de gauche (arrêter, reprendre…)", "Déplacer", "< > déplacer", 1),
        _r(">", "deplacer_droite", "passer la tâche dans la colonne de droite (démarrer, suspendre, terminer…)", "Déplacer"),
        *COMMUN_AGIR,
        _r("e", "modifier_titre", "modifier le titre", MODIFIER),
        *COMMUN_MODIFIER,
        _r("r", "recharger", "recharger", "Autres"),
        ANNULER,
        JOURNAL,
        AIDE,
        _r("b Esc q", "fermer_tableau", "retour à la liste", "Autres", "b retour", 0),
    ],
    "filtres": [                                             # 4.85.0 : panneau des filtres
        _r("j ↓", "filtre_suivant", "filtre suivant", "Naviguer", "j/k filtre", 1),
        _r("k ↑", "filtre_precedent", "filtre précédent", "Naviguer"),
        _r("Entrée Espace l →", "changer_filtre", "valeur suivante (tag et recherche : saisie)", "Changer", "Entrée changer", 1),
        _r("h ←", "filtre_arriere", "valeur précédente", "Changer"),
        _r("c", "effacer_filtres", "tout effacer (sauf le tri)", "Changer", "c effacer"),
        AIDE,
        _r("Esc q F", "fermer_filtres", "appliquer les filtres et revenir à la liste", "Autres", "Esc appliquer", 0),
        _r("x", "abandonner_filtres", "revenir à la liste sans rien changer", "Autres", "x abandonner"),
    ],
    "historique": [
        _r("j ↓", "version_suivante", "version plus ancienne", "Naviguer", "j/k version", 1),
        _r("k ↑", "version_precedente", "version plus récente", "Naviguer"),
        _r("R", "restaurer", "restaurer la version choisie (après confirmation ; annulable : todo undo)", "Agir", "R restaurer", 1),
        JOURNAL,
        AIDE,
        _r("Esc q h ←", "retour_fiche", "retour à la fiche", "Autres", "Esc retour à la fiche", 1),
    ],
    "page": [                                                # agenda, statistiques
        *_defilement("Naviguer", "ligne"),
        JOURNAL,
        AIDE,
        _r("Esc q h ←", "retour_liste", "retour à la liste", "Autres", "q retour", 1),
    ],
    "aide": [
        *_defilement("Naviguer", "ligne"),
        _r("Esc q h ← ?", "fermer_page", "fermer l'aide (retour à l'écran d'où elle a été ouverte)", "Autres", "q retour", 1),
    ],
    "journal": [                                             # journal des erreurs (4.84.0)
        *_defilement("Naviguer", "ligne"),
        AIDE,
        _r("Esc q h ← L", "fermer_page", "fermer le journal (retour à l'écran d'où il a été ouvert)", "Autres", "q retour", 1),
    ],
}

NOMS_ECRANS = {"liste": "liste des tâches", "fiche": "fiche d'une tâche", "historique": "historique d'une tâche",
               "page": "agenda et statistiques", "aide": "aide", "journal": "journal des erreurs",
               "tableau": "tableau par état", "filtres": "panneau des filtres"}


def trouver(ecran, touche):
    """Raccourci de l'écran pour la touche nommée `touche`, ou None."""
    for r in ECRANS[ecran]:
        if r.action and touche in r.touches:
            return r
    return None


def barre(ecran, n):
    """Barre du bas : les raccourcis de l'écran, les essentiels (rang 1) d'abord, autant qu'il en tient sur `n` cellules (sinon
    « … ? aide » à la fin)."""
    morceaux = [r.barre for r in sorted(ECRANS[ecran], key=lambda r: r.rang) if r.barre]
    texte = SEPARATEUR.join(morceaux)
    if len(texte) <= n:
        return texte
    garde = []
    for m in morceaux:
        if len(SEPARATEUR.join(garde + [m])) + len(SEPARATEUR) + len(SUITE) > n:
            break
        garde.append(m)
    return SEPARATEUR.join(garde + [SUITE]) if garde else SUITE[:n]


def lignes_aide(ecran):
    """[(touches, libellé, est_titre)] de la page d'aide d'un écran, groupées par section dans l'ordre de la table."""
    groupes = {}
    for r in ECRANS[ecran]:
        groupes.setdefault(r.groupe, []).append(r)
    sortie = [(f"Touches de l'écran « {NOMS_ECRANS[ecran]} »", "", True), ("", "", False)]
    for nom, liste in groupes.items():
        sortie.append((nom, "", True))
        sortie += [(" ".join(r.touches), r.libelle, False) for r in liste]
        sortie.append(("", "", False))
    sortie.append(("Chaque écran a sa propre aide : ? depuis la fiche ou l'historique montre leurs touches.", "", False))
    return sortie
