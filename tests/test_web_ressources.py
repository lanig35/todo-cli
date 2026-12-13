"""Interface web sans Internet (4.37.0) : Bootstrap et polices servis par le serveur (static/vendor/), CSP limitée à 'self',
cache long pour les dossiers versionnés, licences fournies, fichiers inclus dans le paquet."""
import re
import tomllib

from outils import RACINE
from test_web import web  # noqa: F401  (fixture partagée)

VENDOR = RACINE / "todo_cli" / "static" / "vendor"


def test_aucune_ressource_exterieure(web):
    for page in ("/", "/board", "/login"):
        html = web.get(page).text
        externes = re.findall(r'(?:href|src)="(https?://[^"]+)"', html)
        assert externes == [], (page, externes)


def test_ressources_servies_avec_cache_long(web):
    page = web.get("/").text
    chemins = re.findall(r'(?:href|src)="(/static/vendor/[^"]+)"', page)
    assert len(chemins) == 3
    for chemin in chemins:
        r = web.get(chemin)
        assert r.status_code == 200 and len(r.data) > 1000, chemin
        assert r.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert "max-age" not in web.get("/static/app.css").headers.get("Cache-Control", "")      # le nôtre change à chaque version


def test_polices_referencees_presentes(web):
    css = web.get("/static/vendor/atkinson-hyperlegible-5.3.1/fonts.css").text
    fichiers = re.findall(r"url\(\./([^)]+)\)", css)
    assert len(fichiers) == 10 and all(f.endswith(".woff2") for f in fichiers)
    for f in fichiers:
        r = web.get(f"/static/vendor/atkinson-hyperlegible-5.3.1/{f}")
        assert r.status_code == 200 and r.data[:4] == b"wOF2", f
    for poids in (400, 600, 700, 800):
        assert f"font-weight: {poids};" in css


def test_csp_self_seulement(web):
    csp = web.get("/").headers["Content-Security-Policy"]
    for directive in ("style-src 'self';", "script-src 'self';", "font-src 'self';"):
        assert directive in csp
    assert "jsdelivr" not in csp


def test_licences_et_paquet():
    assert "MIT License" in (VENDOR / "bootstrap-5.3.3" / "LICENSE").read_text()
    assert "SIL OPEN FONT LICENSE" in (VENDOR / "atkinson-hyperlegible-5.3.1" / "OFL.txt").read_text().upper()
    donnees = tomllib.loads((RACINE / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["todo_cli"]
    assert "static/vendor/*/*" in donnees
    assert not any("sourceMappingURL" in p.read_text(errors="ignore") for p in (VENDOR / "bootstrap-5.3.3").glob("*.min.*"))
