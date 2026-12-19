"""Critères masqués : écartés de la liste, et jamais acquittés à l'insu de l'utilisateur."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import config, db


def test_exclusion_transmise_et_filtree(monkeypatch):
    seen = {}
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(config, "RUN_POLLER", False)
    monkeypatch.setattr(db, "get_alerts", lambda **kw: seen.__setitem__("list", kw["exclude"]) or [])
    monkeypatch.setattr(db, "acknowledge_all", lambda exclude=None: seen.__setitem__("ack", exclude) or 0)
    from app.main import app

    with TestClient(app) as c:
        assert c.get("/api/alerts?exclude=open_interest,volume,nimporte").status_code == 200
        assert c.post("/api/alerts/ack-all?exclude=volume").status_code == 200
        assert seen == {"list": ["open_interest", "volume"], "ack": ["volume"]}
        c.get("/api/alerts"), c.post("/api/alerts/ack-all")
        assert seen == {"list": [], "ack": []}
