"""`todo inbox mail` : un courriel sur l'entrée standard devient une tâche de la boîte."""
import stat
from email.message import EmailMessage

from outils import jour


def courriel(objet="Appeler Paul", corps="Bonjour", de="Paul Durand <paul@example.org>", mid="<m1@example.org>", extra=None,
             html=None, pieces=()):
    m = EmailMessage()
    m["From"], m["To"] = de, "moi@example.org"
    if objet is not None:
        m["Subject"] = objet
    if mid:
        m["Message-ID"] = mid
    for cle, valeur in (extra or {}).items():
        m[cle] = valeur
    if html is not None:
        m.set_content(html, subtype="html")
    else:
        m.set_content(corps)
    for nom, donnees in pieces:
        m.add_attachment(donnees, maintype="application", subtype="octet-stream", filename=nom)
    return m.as_string()


def titres(todo):
    return [t["titre"] for t in todo("inbox", "list", "--format", "json").json()]


def seule(todo):
    liste = todo("inbox", "list", "--format", "json").json()
    assert len(liste) == 1, liste
    return liste[0]


# ------------------------------------------------------------------------------------------------ contenu
def test_objet_titre_corps_description_et_tags(todo):
    r = todo("inbox", "mail", entree=courriel("Appeler le plombier", "Avant midi.\nMerci"))
    assert r.code == 0 and "1 tâche(s) ajoutée(s)" in r.texte
    t = seule(todo)
    assert t["titre"] == "Appeler le plombier" and t["tags"] == ["inbox", "mail"]
    assert t["description"] == "Avant midi.\nMerci"
    assert t["source"] == {"type": "mail", "de": "Paul Durand", "adresse": "paul@example.org", "message_id": "<m1@example.org>"}


def test_prefixes_re_fwd_retires_et_saisie_rapide_appliquee(todo):
    todo("inbox", "mail", entree=courriel("RE: Fwd: Tr: Appeler le plombier demain !high #maison"))
    t = seule(todo)
    assert t["titre"] == "Appeler le plombier" and t["priorite"] == "high" and t["date_echeance"] == jour(1)
    assert t["tags"] == ["inbox", "mail", "maison"]


def test_literal_garde_l_objet(todo):
    todo("inbox", "mail", "--literal", entree=courriel("Appeler demain #maison"))
    t = seule(todo)
    assert t["titre"] == "Appeler demain #maison" and t["date_echeance"] is None and t["tags"] == ["inbox", "mail"]


def test_citations_et_signature_retirees(todo):
    todo("inbox", "mail", entree=courriel("Sujet", "Réponse utile\n\n> message précédent\n> encore\n\nFin\n\n-- \nPaul\n06 00 00 00 00"))
    d = seule(todo)["description"]
    assert "Réponse utile" in d and "Fin" in d and "précédent" not in d and "06 00" not in d and "Paul\n" not in d


def test_sans_objet_la_premiere_ligne_du_corps_sert_de_titre(todo):
    todo("inbox", "mail", entree=courriel(None, "\nPenser aux piles\nsuite du texte"))
    t = seule(todo)
    assert t["titre"] == "Penser aux piles" and t["description"].endswith("suite du texte")
    assert "Penser aux piles" not in t["description"]


def test_courriel_vide_a_un_titre_par_defaut(todo):
    todo("inbox", "mail", entree=courriel("", ""))
    assert seule(todo)["titre"] == "(courriel sans objet)"


def test_html_seul_converti_en_texte_sans_script(todo):
    todo("inbox", "mail", entree=courriel("Page", html="<html><style>p{x:y}</style><body><p>Premier</p><script>alert(1)</script>"
                                                           "<div>Second &amp; dernier</div></body></html>"))
    d = seule(todo)["description"]
    assert "Premier" in d and "Second & dernier" in d and "alert" not in d and "<p>" not in d and "x:y" not in d


def test_objet_encode_et_jeu_de_caracteres_latin1(todo):
    brut = ("From: Zoé <zoe@example.org>\nSubject: =?iso-8859-1?Q?Caf=E9_=E0_acheter?=\nMessage-ID: <l1@example.org>\n"
            "Content-Type: text/plain; charset=iso-8859-1\nContent-Transfer-Encoding: quoted-printable\n\nUn caf=E9 noir\n")
    assert todo("inbox", "mail", entree=brut).code == 0
    t = seule(todo)
    assert t["titre"] == "Café à acheter" and "Un café noir" in t["description"]


def test_description_longue_tronquee(todo):
    todo("inbox", "mail", entree=courriel("Long", "mot " * 3000))
    d = seule(todo)["description"]
    assert len(d) < 4200 and d.endswith("…")


# ------------------------------------------------------------------------------------------------ doublons
def test_meme_message_id_ignore_avec_le_code_0(todo):
    assert todo("inbox", "mail", entree=courriel(mid="<dup@example.org>")).code == 0
    r = todo("inbox", "mail", entree=courriel(mid="<dup@example.org>"))
    assert r.code == 0 and "déjà reçu" in r.texte
    assert len(titres(todo)) == 1


def test_message_id_different_meme_objet_cree_deux_taches(todo):
    todo("inbox", "mail", entree=courriel("Rappel", mid="<a@example.org>"))
    todo("inbox", "mail", entree=courriel("Rappel", mid="<b@example.org>"))
    assert titres(todo) == ["Rappel", "Rappel"]


def test_sans_message_id_le_meme_courriel_n_est_pas_duplique(todo):
    m = courriel("Sans identifiant", "texte", mid=None, extra={"Date": "Sat, 28 Nov 2026 10:00:00 +0100"})
    todo("inbox", "mail", entree=m)
    todo("inbox", "mail", entree=m)
    assert len(titres(todo)) == 1


def test_une_tache_triee_n_est_pas_recreee_par_une_redelivrance(todo):
    m = courriel("Facture", mid="<tri@example.org>")
    todo("inbox", "mail", entree=m)
    todo("inbox", "clear", todo.id_de("Facture"))
    todo("inbox", "mail", entree=m)
    assert len(todo.par_titre("Facture")) == 1


def test_fichier_d_etat_prive_et_borne(todo):
    todo("inbox", "mail", entree=courriel(mid="<e1@example.org>"))
    etat = todo.db_dir / "inbox_seen"
    assert stat.S_IMODE(etat.stat().st_mode) == 0o600 and len(etat.read_text().split()) == 1
    assert "e1@example.org" not in etat.read_text()                          # empreinte, pas l'identifiant en clair


# ------------------------------------------------------------------------------------------------ sécurité
def test_expediteurs_autorises(todo):
    env = {"TODO_INBOX_ALLOWED_SENDERS": "paul@example.org, @famille.fr; *@travail.org"}
    for i, de in enumerate(("Paul <PAUL@example.org>", "x@famille.fr", "y@travail.org")):
        assert todo("inbox", "mail", entree=courriel(f"ok{i}", de=de, mid=f"<ok{i}@x>"), env=env).code == 0
    assert len(titres(todo)) == 3


def test_expediteur_refuse_ne_cree_rien(todo):
    env = {"TODO_INBOX_ALLOWED_SENDERS": "paul@example.org,@famille.fr"}
    for de in ("pirate@evil.org", "paul@example.org.evil.org", "x@sousfamille.fr", "pirate@evil.org <paul@example.org>"):
        r = todo("inbox", "mail", entree=courriel("Hameçon", de=de, mid="<h@x>"), env=env)
        assert r.code == 1 and "expéditeur non autorisé" in r.texte, de
    assert titres(todo) == []


def test_exiger_dkim(todo):
    env = {"TODO_INBOX_REQUIRE_DKIM": "1"}
    assert todo("inbox", "mail", entree=courriel("Sans", mid="<d0@x>"), env=env).code == 1
    faux = courriel("Faux", mid="<d1@x>", extra={"Authentication-Results": "mx.example.org; dkim=fail header.d=example.org"})
    assert todo("inbox", "mail", entree=faux, env=env).code == 1
    bon = courriel("Bon", mid="<d2@x>", extra={"Authentication-Results": "mx.example.org; dkim=pass header.d=example.org"})
    assert todo("inbox", "mail", entree=bon, env=env).code == 0
    assert titres(todo) == ["Bon"]


def test_message_trop_gros(todo):
    r = todo("inbox", "mail", entree=courriel("Gros", "x" * 3000), env={"TODO_INBOX_MAX_MAIL_SIZE": "1"})
    assert r.code == 1 and "trop gros" in r.texte and titres(todo) == []


def test_ce_n_est_pas_un_courriel(todo):
    for entree in ("bonjour tout le monde\n", ""):
        r = todo("inbox", "mail", entree=entree)
        assert r.code == 1 and titres(todo) == []


def test_le_contenu_n_est_jamais_execute(todo, tmp_path):
    piege = tmp_path / "piege"
    todo("inbox", "mail", entree=courriel(f"x; touch {piege}; $(touch {piege})", f"`touch {piege}`\n$(touch {piege})"))
    assert not piege.exists() and len(titres(todo)) == 1


# ------------------------------------------------------------------------------------------------ pièces jointes
def test_pieces_jointes_ignorees_par_defaut(todo):
    todo("inbox", "mail", entree=courriel("Avec pièce", pieces=[("facture.pdf", b"%PDF-1.4 test")]))
    assert "facture.pdf" not in todo("attachment", "list", seule(todo)["id"][:8]).texte


def test_pieces_jointes_activees(todo):
    env = {"TODO_INBOX_MAIL_ATTACHMENTS": "1"}
    r = todo("inbox", "mail", entree=courriel("Avec pièces", pieces=[("facture.pdf", b"%PDF-1.4 test"), ("../../evil.txt", b"x"),
                                                                       ("facture.pdf", b"autre")]), env=env)
    assert r.code == 0
    sortie = todo("attachment", "list", seule(todo)["id"][:8]).texte
    assert "facture.pdf" in sortie and "facture-2.pdf" in sortie and "evil.txt" in sortie and ".." not in sortie
    assert todo("attachment", "check").code == 0


def test_pieces_jointes_une_seule_sauvegarde_undo_annule_tout(todo):
    todo("add", "Existante")
    todo("inbox", "mail", entree=courriel("Avec pièce", pieces=[("a.bin", b"1"), ("b.bin", b"2")]), env={"TODO_INBOX_MAIL_ATTACHMENTS": "1"})
    assert len(titres(todo)) == 1
    assert todo("undo").code == 0
    assert titres(todo) == [] and todo.une("Existante")


def test_piece_trop_grosse_la_tache_est_creee_quand_meme(todo):
    env = {"TODO_INBOX_MAIL_ATTACHMENTS": "1", "TODO_ATTACHMENTS_MAX_SIZE": "1", "TODO_INBOX_MAX_MAIL_SIZE": "10000"}
    r = todo("inbox", "mail", entree=courriel("Gros fichier", pieces=[("petit.txt", b"x"), ("gros.bin", b"x" * (2 * 1024 * 1024))]), env=env)
    assert r.code == 0 and "gros.bin" in r.texte
    sortie = todo("attachment", "list", seule(todo)["id"][:8]).texte
    assert "petit.txt" in sortie and "gros.bin" not in sortie


# ------------------------------------------------------------------------------------------------ sorties et intégration
def test_dry_run_ne_modifie_rien_et_ne_retient_pas_le_message(todo):
    m = courriel("Simulé", mid="<s@x>")
    r = todo("inbox", "mail", "--dry-run", entree=m)
    assert r.code == 0 and "Simulation" in r.texte and titres(todo) == []
    assert not (todo.db_dir / "inbox_seen").exists()
    d = todo("inbox", "mail", "--dry-run", "--format", "json", entree=m).json()
    assert d["dry_run"] and d["taches"][0]["titre"] == "Simulé" and d["taches"][0]["tags"] == ["inbox", "mail"]
    assert todo("inbox", "mail", entree=m).code == 0 and titres(todo) == ["Simulé"]


def test_json_decrit_la_tache_creee(todo):
    d = todo("inbox", "mail", "--format", "json", entree=courriel("Pour jq")).json()
    assert d["ok"] and d["action"] == "add" and d["count"] == 1 and d["tasks"][0]["titre"] == "Pour jq"


def test_hook_on_add_et_undo(todo):
    journal = todo.dossier / "hook.log"
    env = {"TODO_HOOKS_ON_ADD": f"sh -c 'echo \"$TODO_EVENT|$TODO_TITLE\" >> {journal}'"}
    todo("add", "Existante")
    todo("inbox", "mail", entree=courriel("Hook"), env=env)
    assert journal.read_text().strip() == "add|Hook"
    todo("undo")
    assert titres(todo) == []


def test_projet_de_destination(todo):
    todo("project", "create", "boite")
    assert todo("inbox", "mail", entree=courriel("Rangé"), env={"TODO_INBOX_PROJECT": "boite"}).code == 0
    assert [t["titre"] for t in todo("list", "-p", "boite", "--format", "json").json()] == ["Rangé"]


def test_reglages_visibles(todo):
    assert todo("config", "get", "inbox.max_mail_size").sortie.strip() == "256"
    assert todo("config", "get", "inbox.allowed_senders").sortie.strip() == ""
    assert todo("config", "get", "inbox.mail_attachments").sortie.strip().lower() in ("false", "0", "non")
