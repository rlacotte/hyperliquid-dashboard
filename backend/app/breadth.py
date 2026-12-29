"""Variation sur 24 h de chaque crypto au fil du temps.

La barre du haut résume le marché par une part de cryptos en hausse ; ce module
garde de quoi dire LESQUELLES montaient ou baissaient à chaque instant du
graphique. Une ligne par relevé, la variation étant celle qu'affiche la tuile :

- toutes les 10 min, gardées 26 h (graphique 24 h) ;
- puis une par heure, gardée 31 jours (graphiques 7 et 30 jours).

Les prix de `snapshots` ne suffisent pas : ils sont effacés après 7 jours, et une
variation sur 24 h en consomme déjà un.
"""
from __future__ import annotations

import asyncio
import logging

from . import db
from .models import AssetMarket

logger = logging.getLogger(__name__)

MINUTE_MS = 60_000
HOUR_MS = 60 * MINUTE_MS
DAY_MS = 24 * HOUR_MS
STEP_MS = 10 * MINUTE_MS
FINE_KEEP_MS = 26 * HOUR_MS
KEEP_MS = 31 * DAY_MS
# Un relevé pris plus tard que ça dans sa tranche serait mal daté.
SAMPLE_WINDOW_MS = 3 * MINUTE_MS
# Sans échange récent, le dernier prix reste valable, mais pas indéfiniment.
STALE_MS = 6 * HOUR_MS


def basis_points(change: float) -> int:
    """Centièmes de pour cent. Un mouvement infime garde son signe : la part en
    hausse recalculée doit être exactement celle de la tuile."""
    return round(change * 1e4) or (change > 0) - (change < 0)


def sample(crypto: list[AssetMarket], now_ms: int) -> bool:
    """Relève les variations du moment, au début de chaque tranche de 10 min."""
    if not crypto or now_ms % STEP_MS >= SAMPLE_WINDOW_MS:
        return False
    db.breadth_put([(now_ms // STEP_MS * STEP_MS, {a.coin: basis_points(a.change_24h_pct) for a in crypto})])
    db.breadth_trim(now_ms - FINE_KEEP_MS, now_ms - KEEP_MS)
    return True


def step_for(hours: int) -> int:
    """Pas entre deux points : 24 h → 10 min, 7 jours → 1 h, 30 jours → 3 h."""
    if hours * HOUR_MS <= FINE_KEEP_MS:
        return STEP_MS
    return HOUR_MS if hours <= 168 else 3 * HOUR_MS


def history(hours: int, now_ms: int) -> dict:
    """{coins, points: [[date, [variation de chaque coin, ou null]]]}. Les noms ne
    sont écrits qu'une fois : 240 dates × 180 cryptos pèseraient sinon le double."""
    rows = db.breadth_rows(now_ms - hours * HOUR_MS, step_for(hours))
    coins = sorted({c for r in rows for c in r["changes"]})
    return {"coins": coins, "points": [[r["ts"], [r["changes"].get(c) for c in coins]] for r in rows]}


# --- Reconstitution du passé -------------------------------------------------------
def changes_from_closes(closes: list[tuple[int, float]], step_ms: int, since_ms: int, until_ms: int) -> dict[int, int]:
    """{date: variation sur 24 h} à partir de clôtures (fin de bougie, prix) triées."""
    prices: dict[int, float] = {}
    i, last = 0, None
    for t in range(-(-(since_ms - DAY_MS) // step_ms) * step_ms, until_ms + 1, step_ms):
        while i < len(closes) and closes[i][0] <= t:
            last = closes[i]
            i += 1
        if last and t - last[0] <= STALE_MS:
            prices[t] = last[1]
    return {
        t: basis_points(px / prices[t - DAY_MS] - 1)
        for t, px in prices.items()
        if t >= since_ms and prices.get(t - DAY_MS)
    }


async def backfill(client, coins: list[str], now_ms: int) -> dict:
    """Reconstitue 30 jours à l'heure et 26 h à 10 min pour quelques cryptos.

    Les relevés déjà enregistrés l'emportent (cf. `db.breadth_put`) : relancer
    est sans danger. Deux requêtes de bougies par crypto (~65 de poids).
    """
    plans = [("1h", HOUR_MS, HOUR_MS, KEEP_MS), ("5m", 5 * MINUTE_MS, STEP_MS, FINE_KEEP_MS)]
    jobs = [(coin, plan) for coin in coins for plan in plans]
    results = await asyncio.gather(
        *(client.get_candles(coin, p[0], now_ms - p[3] - DAY_MS - STALE_MS, now_ms) for coin, p in jobs),
        return_exceptions=True,
    )
    rows: dict[int, dict[str, int]] = {}
    failed = set()
    for (coin, (_, length, step, span)), raw in zip(jobs, results):
        if isinstance(raw, BaseException):
            logger.warning("Bougies de %s indisponibles : %s", coin, raw)
            failed.add(coin)
            continue
        closes = sorted((int(c["t"]) + length, float(c["c"])) for c in raw if c.get("c") is not None)
        for t, bp in changes_from_closes(closes, step, now_ms - span, now_ms).items():
            rows.setdefault(t, {})[coin] = bp
    db.breadth_put(sorted(rows.items()))
    return {"coins": len(coins) - len(failed), "failed": sorted(failed), "rows": len(rows)}
