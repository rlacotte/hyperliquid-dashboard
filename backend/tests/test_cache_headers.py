"""En-têtes de cache CDN : présents sur les lectures, absents où ils nuiraient."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import db


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(db, "init_db", lambda: None)
    import app.config as _config
    monkeypatch.setattr(_config, "RUN_POLLER", False)
    monkeypatch.setattr(db, "get_global_metrics_history", lambda metric, since_ms, bucket_ms: [])
    monkeypatch.setattr(db, "get_alerts", lambda **kw: [])

    from app.main import app

    with TestClient(app) as c:
        yield c


def test_les_lectures_sont_cacheables(client):
    resp = client.get("/api/global-metrics/history?metric=fear_greed")
    assert resp.status_code == 200
    assert "s-maxage=60" in resp.headers.get("cache-control", "")


def test_l_historique_est_reduit_a_300_points(client, monkeypatch):
    asked = []
    monkeypatch.setattr(db, "get_global_metrics_history", lambda metric, since_ms, bucket_ms: asked.append(bucket_ms) or [])
    client.get("/api/global-metrics/history?metric=fear_greed&hours=720")
    client.get("/api/global-metrics/history?metric=fear_greed&hours=1")
    assert asked == [720 * 3600_000 // 300, 60_000]            # jamais plus fin que la collecte


def test_les_alertes_ne_sont_pas_cachees(client):
    """L'acquittement d'une alerte doit se refléter immédiatement dans l'UI."""
    resp = client.get("/api/alerts")
    assert resp.status_code == 200
    assert "s-maxage" not in resp.headers.get("cache-control", "")


def test_le_cron_n_est_jamais_cache(client, monkeypatch):
    """Un cache sur /api/cron/poll servirait une réponse au lieu de déclencher
    la collecte : le pinger croirait collecter alors que rien ne tourne."""
    import app.config as config
    import app.poller as poller

    async def fake_poll():
        return {"ok": True}

    monkeypatch.setattr(poller, "poll_once", fake_poll)
    monkeypatch.setattr(config, "CRON_SECRET", "")  # route ouverte pour le test
    monkeypatch.setattr(db, "try_claim", lambda *a: True)
    resp = client.get("/api/cron/poll")
    assert resp.status_code == 200
    assert "s-maxage" not in resp.headers.get("cache-control", "")


def test_une_erreur_n_est_pas_cachee(client):
    """Un 4xx/5xx mis en cache resterait servi après correction."""
    resp = client.get("/api/global-metrics/history")  # metric manquant -> 422
    assert resp.status_code == 422
    assert "s-maxage" not in resp.headers.get("cache-control", "")


def test_recalcul_du_risque_de_mouvement_protege(monkeypatch):
    from app import config
    from app.main import app
    from fastapi.testclient import TestClient

    monkeypatch.setattr(config, "CRON_SECRET", "s3cret")
    assert TestClient(app).post("/api/move-risk/refresh").status_code == 401
