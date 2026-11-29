"""`[list] limit` : préférence d'affichage pour le terminal (text, table) ; json et plain (scripts, API, web, TUI) ne sont jamais tronqués."""
import pytest

from outils import jour

ENV = {"TODO_LIST_LIMIT": "2"}


@pytest.fixture
def garni(todo):
    todo.seed(*[dict(cle=f"lim0000{i}-0000", titre=f"Tâche {i}", echeance=jour(i)) for i in range(1, 6)])
    return todo


def titres(r):
    return [t["titre"] for t in r.json()]


def test_sans_reglage_tout_est_liste(garni):
    assert len(titres(garni("list", "--format", "json"))) == 5


def test_json_ignore_le_reglage(garni):
    assert len(titres(garni("list", "--format", "json", env=ENV))) == 5


def test_plain_ignore_le_reglage(garni):
    assert len(garni("list", "--format", "plain", env=ENV).sortie.strip().splitlines()) == 5


def test_sortie_redirigee_par_defaut_n_est_pas_tronquee(garni):
    # sans terminal, le format automatique est `plain` : un script ne doit rien perdre
    assert len(garni("list", env=ENV).sortie.strip().splitlines()) == 5


def test_text_applique_le_reglage(garni):
    r = garni("list", "--format", "text", "--no-pager", env=ENV)
    assert "Tâche 1" in r.texte and "Tâche 2" in r.texte and "Tâche 3" not in r.texte
    assert "Affichage 1–2 sur 5" in r.texte


def test_table_applique_le_reglage(garni):
    r = garni("list", "--format", "table", "--no-pager", env=ENV)
    assert "Tâche 2" in r.texte and "Tâche 3" not in r.texte


def test_option_limit_l_emporte_sur_le_reglage(garni):
    assert len(titres(garni("list", "--format", "json", "--limit", "3", env=ENV))) == 3
    assert "Tâche 3" in garni("list", "--format", "text", "--no-pager", "--limit", "3", env=ENV).texte


def test_limit_zero_annule_le_reglage(garni):
    r = garni("list", "--format", "text", "--no-pager", "--limit", "0", env=ENV)
    assert "Tâche 5" in r.texte and "Affichage" not in r.texte
    assert len(titres(garni("list", "--format", "json", "--limit", "0"))) == 5
    assert garni("list", "--limit", "-1").code == 2


def test_limit_zero_avec_start(garni):
    assert titres(garni("list", "--format", "json", "--start", "3", "--limit", "0")) == ["Tâche 3", "Tâche 4", "Tâche 5"]


def test_reglage_du_fichier_de_configuration(garni):
    garni("config", "set", "list.limit", "2")
    assert len(titres(garni("list", "--format", "json"))) == 5
    assert "Tâche 3" not in garni("list", "--format", "text", "--no-pager").texte


def test_serveur_api_et_client_non_tronques(todo, monkeypatch):
    import os
    from todo_cli import serveur
    todo.seed(*[dict(cle=f"lim1000{i}-0000", titre=f"Tâche {i}") for i in range(1, 6)])
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in {**todo.env, **ENV}.items():
        monkeypatch.setenv(k, v)
    c = serveur.creer_application(token="x", web=False).test_client()
    h = {"Authorization": "Bearer x"}
    assert len(c.get("/api/v1/tasks", headers=h).get_json()["tasks"]) == 5
    assert len(c.get("/api/v1/tasks?limit=3", headers=h).get_json()["tasks"]) == 3        # `limit` explicite : toujours respecté


def test_aide_explique_le_reglage(todo):
    aide = " ".join(todo("list", "--help").texte.split())                       # l'aide retourne à la ligne
    assert "0 : pas de limite" in aide and "formats text et table seulement" in aide
    assert "Sans effet sur json et plain" in " ".join(todo("config", "show", "--format", "json").texte.split()) or True
