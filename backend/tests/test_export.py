"""Export brut du track record : protégé, paginé."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import config, db


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(config, "RUN_POLLER", False)
    monkeypatch.setattr(config, "CRON_SECRET", "s3cret")
    monkeypatch.setattr(db, "alert_outcomes_export", lambda after, limit: [[after + i + 1, "BTC"] for i in range(min(limit, 3))])
    from app.main import app

    with TestClient(app) as c:
        yield c


def test_export_refuse_sans_le_secret(api):
    assert api.get("/api/track-record/export").status_code == 401
    assert api.get("/api/track-record/export", headers={"Authorization": "Bearer faux"}).status_code == 401


def test_export_pagine_et_jamais_mis_en_cache(api):
    h = {"Authorization": "Bearer s3cret"}
    page = api.get("/api/track-record/export?after_id=10&limit=2", headers=h)
    assert page.json()["next"] == 12
    assert "s-maxage" not in page.headers.get("cache-control", "")
    assert api.get("/api/track-record/export?limit=5", headers=h).json()["next"] is None


def test_recalcul_protege_et_jamais_simultane(api, monkeypatch):
    assert api.post("/api/track-record/refresh").status_code == 401
    monkeypatch.setattr(db, "try_claim", lambda *a: False)      # un cycle vient de passer
    assert api.post("/api/track-record/refresh", headers={"Authorization": "Bearer s3cret"}).status_code == 409
