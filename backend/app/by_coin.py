"""Open interest, volume et funding de chaque crypto au fil du temps.

Même principe et même rythme que `breadth.py` : de quoi décomposer les totaux de
la barre du haut à chaque point de leur graphique. Reconstitution du passé :
- 7 jours depuis `snapshots` (les trois mesures) ;
- au-delà, volume par les bougies et funding par l'historique d'Hyperliquid.
  L'open interest passé n'est publié nulle part : il commence avec nos relevés.
"""
from __future__ import annotations

import asyncio
import logging

from . import db
from .breadth import DAY_MS, FINE_KEEP_MS, HOUR_MS, KEEP_MS, SAMPLE_WINDOW_MS, STEP_MS, step_for
from .models import AssetMarket

logger = logging.getLogger(__name__)

# Unités stockées : milliers de dollars, et funding horaire × 1e8 (entiers, compacts).
FIELDS = ("oi", "vol", "funding")
USD_UNIT = 1e3
FUNDING_UNIT = 1e-8
SNAPSHOT_DAYS_MS = 7 * DAY_MS


def sample(crypto: list[AssetMarket], now_ms: int) -> bool:
    if not crypto or now_ms % STEP_MS >= SAMPLE_WINDOW_MS:
        return False
    row = {
        "oi": {a.coin: round(a.open_interest_usd / USD_UNIT) for a in crypto},
        "vol": {a.coin: round(a.day_ntl_vlm / USD_UNIT) for a in crypto},
        "funding": {a.coin: round(a.funding / FUNDING_UNIT) for a in crypto},
    }
    db.by_coin_put([(now_ms // STEP_MS * STEP_MS, row)])
    db.by_coin_trim(now_ms - FINE_KEEP_MS, now_ms - KEEP_MS)
    return True


def history(field: str, hours: int, now_ms: int) -> dict:
    """{coins, points: [[date, [valeur de chaque crypto, ou null]]]}, sans les
    dates où la mesure manque."""
    rows = [r for r in db.by_coin_rows(field, now_ms - hours * HOUR_MS, step_for(hours)) if r["values"]]
    coins = sorted({c for r in rows for c in r["values"]})
    return {"coins": coins, "points": [[r["ts"], [r["values"].get(c) for c in coins]] for r in rows]}


# --- Reconstitution du passé -------------------------------------------------------
def rolling_volume(candles: list[dict], since_ms: int, until_ms: int) -> dict[int, int]:
    """Volume en dollars des 24 h précédant chaque heure pleine, à partir de bougies d'une heure."""
    usd = {int(c["t"]): float(c["v"]) * (float(c["o"]) + float(c["c"])) / 2 for c in candles}
    if not usd:
        return {}
    first = min(usd)
    out = {}
    for t in range(-(-since_ms // HOUR_MS) * HOUR_MS, until_ms + 1, HOUR_MS):
        if t > first:
            out[t] = round(sum(usd.get(t - h * HOUR_MS, 0.0) for h in range(1, 25)) / USD_UNIT)
    return out


def hourly_funding(events: list[dict]) -> dict[int, int]:
    return {round(int(e["time"]) / HOUR_MS) * HOUR_MS: round(float(e["fundingRate"]) / FUNDING_UNIT) for e in events}


async def _funding_events(client, coin: str, since_ms: int, until_ms: int) -> list[dict]:
    events: list[dict] = []
    while since_ms < until_ms:
        page = await client.get_funding_history(coin, since_ms, until_ms)
        events += page
        if len(page) < 500:                                 # taille maximale d'une page
            break
        since_ms = int(page[-1]["time"]) + 1
    return events


async def backfill(client, coins: list[str], now_ms: int) -> dict:
    """Volume et funding d'avant les clichés, pour quelques cryptos (~100 de poids
    chacune). Les valeurs déjà enregistrées l'emportent."""
    since, until = now_ms - KEEP_MS, now_ms - SNAPSHOT_DAYS_MS + 2 * HOUR_MS
    results = await asyncio.gather(
        *(client.get_candles(c, "1h", since - DAY_MS, until) for c in coins),
        *(_funding_events(client, c, since, until) for c in coins),
        return_exceptions=True,
    )
    rows: dict[int, dict] = {}
    failed = set()
    for i, raw in enumerate(results):
        coin, field = coins[i % len(coins)], "vol" if i < len(coins) else "funding"
        if isinstance(raw, BaseException):
            logger.warning("Historique %s de %s indisponible : %s", field, coin, raw)
            failed.add(coin)
            continue
        values = rolling_volume(raw, since, until) if field == "vol" else hourly_funding(raw)
        for t, v in values.items():
            rows.setdefault(t, {}).setdefault(field, {})[coin] = v
    db.by_coin_put(sorted(rows.items()))
    return {"coins": len(coins) - len(failed), "failed": sorted(failed), "rows": len(rows)}
