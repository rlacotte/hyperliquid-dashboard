"""Open interest, volume et funding par crypto au fil du temps (by_coin.py)."""
from __future__ import annotations

import asyncio

import pytest

from app import by_coin as b, db
from tests.test_breadth import T0, asset

H = b.HOUR_MS


@pytest.fixture
def puts(monkeypatch):
    out: dict[int, dict] = {}
    monkeypatch.setattr(db, "by_coin_put", lambda rows: out.update(rows))
    monkeypatch.setattr(db, "by_coin_trim", lambda fine, old: 0)
    return out


def test_releve(puts):
    a = asset("BTC", 0).model_copy(update={"open_interest_usd": 2.5e9, "day_ntl_vlm": 1.2e6, "funding": -1.25e-5})
    assert b.sample([a], T0 + 1000)
    assert not b.sample([a], T0 + 5 * 60_000)
    assert puts == {T0: {"oi": {"BTC": 2_500_000}, "vol": {"BTC": 1200}, "funding": {"BTC": -1250}}}


def test_historique_sans_les_dates_vides(monkeypatch):
    rows = [{"ts": T0, "values": {}}, {"ts": T0 + H, "values": {"A": 1}}, {"ts": T0 + 2 * H, "values": {"B": 2}}]
    monkeypatch.setattr(db, "by_coin_rows", lambda *a: rows)
    assert b.history("oi", 168, T0 + 3 * H) == {"coins": ["A", "B"], "points": [[T0 + H, [1, None]], [T0 + 2 * H, [None, 2]]]}


def test_volume_glissant_sur_24_h():
    candles = [{"t": T0 + i * H, "v": "1000", "o": "1", "c": "3"} for i in range(30)]   # 2 000 $ par heure
    out = b.rolling_volume(candles, T0, T0 + 30 * H)
    assert T0 not in out and out[T0 + H] == 2 and out[T0 + 24 * H] == out[T0 + 30 * H] == 48
    assert b.rolling_volume([], T0, T0 + H) == {}


def test_backfill_pagine_le_funding_et_signale_les_echecs(puts):
    class Client:
        async def get_candles(self, coin, interval, start, end):
            if coin == "KO":
                raise RuntimeError("429")
            return [{"t": T0 - 20 * b.DAY_MS, "v": "1000", "o": "1", "c": "1"}]

        async def get_funding_history(self, coin, start, end):
            first = -(-start // H) * H
            return [{"time": t + 37, "fundingRate": "0.0000125"} for t in range(first, end, H)][:500]

    out = asyncio.run(b.backfill(Client(), ["BTC", "KO"], T0))
    assert out["failed"] == ["KO"]
    funded = [t for t, r in puts.items() if "BTC" in r.get("funding", {})]
    assert len(funded) > 570 and max(funded) >= T0 - 7 * b.DAY_MS     # au-delà d'une page de 500
    assert puts[T0 - 20 * b.DAY_MS + H]["vol"] == {"BTC": 1}
