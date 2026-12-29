"""Cryptos en hausse et en baisse au fil du temps (breadth.py)."""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import breadth as b, cache, config, db, global_metrics
from app.models import AssetMarket

H = b.HOUR_MS
T0 = 20_000 * b.DAY_MS


def asset(coin: str, change: float) -> AssetMarket:
    return AssetMarket(
        coin=coin, sz_decimals=0, max_leverage=1, mark_px=1, oracle_px=1, mid_px=1, funding=0, open_interest=1,
        open_interest_usd=1, prev_day_px=1, day_ntl_vlm=1, day_base_vlm=1, change_24h_pct=change,
    )


@pytest.fixture
def table(monkeypatch):
    rows: dict[int, dict] = {}

    def put(new):
        for ts, changes in new:
            rows[ts] = {**changes, **rows.get(ts, {})}

    monkeypatch.setattr(db, "breadth_put", put)
    monkeypatch.setattr(db, "breadth_trim", lambda fine, old: 0)
    monkeypatch.setattr(
        db, "breadth_rows", lambda since, step: [{"ts": t, "changes": c} for t, c in sorted(rows.items()) if t >= since and t % step == 0]
    )
    return rows


def test_releve_au_debut_de_chaque_tranche(table):
    assets = [asset("BTC", 0.0123), asset("ETH", -0.05)]
    assert b.sample(assets, T0 + 70_000)
    assert not b.sample(assets, T0 + 5 * b.MINUTE_MS)      # trop tard : le relevé serait mal daté
    assert not b.sample([], T0)
    assert table == {T0: {"BTC": 123, "ETH": -500}}


def test_meme_part_en_hausse_que_la_tuile(table):
    """Un mouvement infime ne doit pas devenir nul en s'arrondissant."""
    assets = [asset("A", 0.00001), asset("B", -0.00001), asset("C", 0.0), asset("D", 0.2)]
    b.sample(assets, T0)
    bps = table[T0].values()
    hl = global_metrics.compute_hl_aggregates(assets)
    assert (sum(v > 0 for v in bps), sum(v < 0 for v in bps)) == (hl["hl_advance_count"], hl["hl_decline_count"]) == (2, 1)


def test_pas_adapte_a_la_periode():
    assert [b.step_for(h) for h in (24, 168, 720)] == [b.STEP_MS, H, 3 * H]


def test_historique_compact_et_trous_visibles(table):
    table[T0] = {"BTC": 10, "ETH": -5}
    table[T0 + H] = {"BTC": 12, "NEUF": 300}                # coté entre-temps ; ETH retiré
    out = b.history(168, T0 + 2 * H)
    assert out == {"coins": ["BTC", "ETH", "NEUF"], "points": [[T0, [10, -5, None]], [T0 + H, [12, None, 300]]]}


def test_reconstitution_depuis_les_clotures():
    closes = [(T0 + i * H, 100 + i) for i in range(49)]
    out = b.changes_from_closes(closes, H, T0 + 24 * H, T0 + 48 * H)
    assert min(out) == T0 + 24 * H and max(out) == T0 + 48 * H and len(out) == 25
    assert out[T0 + 24 * H] == 2400                         # 124 / 100
    assert out[T0 + 48 * H] == round((148 / 124 - 1) * 1e4)


def test_reconstitution_sans_prix_24_h_avant_ou_perime():
    # Coté depuis 10 h seulement : aucune variation sur 24 h ne s'invente.
    assert b.changes_from_closes([(T0 + i * H, 1.0) for i in range(10)], H, T0, T0 + 9 * H) == {}
    # Un prix vieux de plus de 6 h ne compte plus.
    gap = [(T0, 100.0), (T0 + 24 * H, 110.0)]
    out = b.changes_from_closes(gap, H, T0 + 24 * H, T0 + 40 * H)
    assert out == {T0 + (24 + i) * H: 1000 for i in range(7)}


def test_backfill_garde_les_releves_en_direct_et_signale_les_echecs(table):
    now = T0 + 5 * b.MINUTE_MS
    table[T0] = {"BTC": 777}

    class Client:
        async def get_candles(self, coin, interval, start, end):
            if coin == "KO":
                raise RuntimeError("429")
            step = {"1h": H, "5m": 5 * b.MINUTE_MS}[interval]
            return [{"t": t, "c": "100"} for t in range(start // step * step, end, step)]

    out = asyncio.run(b.backfill(Client(), ["BTC", "ETH", "KO"], now))
    assert out["failed"] == ["KO"] and out["coins"] == 2
    assert table[T0] == {"BTC": 777, "ETH": 0}
    assert T0 - 30 * b.DAY_MS in table and T0 - 10 * b.MINUTE_MS in table
    assert T0 - 27 * H - 10 * b.MINUTE_MS not in table      # au-delà de 26 h : à l'heure seulement


def test_routes(table, monkeypatch):
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(config, "RUN_POLLER", False)
    monkeypatch.setattr(config, "CRON_SECRET", "s")
    monkeypatch.setattr(cache, "get_latest_market_snapshot", lambda: (T0, [asset(c, 0) for c in ("C", "A", "xyz:TSLA", "B")]))
    seen = []

    async def fake(client, coins, now_ms):
        seen.append(coins)
        return {"coins": len(coins), "failed": [], "rows": 0}

    monkeypatch.setattr(b, "backfill", fake)
    from app.main import app

    with TestClient(app) as c:
        r = c.get("/api/global-metrics/breadth?hours=24")
        assert r.json() == {"coins": [], "points": []} and "s-maxage=120" in r.headers["cache-control"]
        assert c.get("/api/global-metrics/breadth?hours=9999").status_code == 422
        url = "/api/global-metrics/breadth/backfill?batch=2"
        assert c.post(url).status_code == 401
        h = {"Authorization": "Bearer s"}
        assert c.post(url, headers=h).json()["next"] == 2
        assert c.post(url + "&offset=2", headers=h).json()["next"] is None
    assert seen == [["A", "B"], ["C"]]                      # HIP-3 exclu, comme la tuile
