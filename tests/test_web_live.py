"""Interface web : signal « liste modifiée ailleurs » par flux d'événements (SSE) de session."""
import re

from test_web import web, JETON  # noqa: F401
from todo_cli import serveur


def test_page_liste_contient_le_bandeau_et_le_flux(web):
    page = web.get("/").text
    assert 'id="live"' in page and 'data-events="/events"' in page and "Actualiser" in page
    assert re.search(r'id="live"[^>]*class="[^"]*d-none|class="[^"]*d-none[^"]*"[^>]*id="live"', page)      # caché tant que rien n'a changé
    assert "EventSource" in web.get("/static/app.js").text


def test_evenements_exige_la_session(web):
    anonyme = serveur.creer_application(token=JETON).test_client()
    r = anonyme.get("/events")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_evenements_flux_sse_et_compteur_libere(web, monkeypatch):
    monkeypatch.setenv("TODO_SERVER_CHANGES_MAX_STREAMS", "1")
    r = web.get("/events", buffered=False)
    try:
        assert r.status_code == 200 and r.headers["Content-Type"].startswith("text/event-stream")
        assert next(iter(r.response)).decode().startswith("retry: 3000")
        r_refuse = web.get("/events", buffered=False)                            # 2e flux : refusé, la page d'erreur de l'interface
        assert r_refuse.status_code == 503
        r_refuse.close()
    finally:
        r.close()
    r2 = web.get("/events", buffered=False)                                      # fermé : la place est libre
    try:
        assert r2.status_code == 200
    finally:
        r2.close()


def test_csp_autorise_le_flux_du_meme_site(web):
    assert "connect-src 'self'" in web.get("/").headers["Content-Security-Policy"]
