"""Routes API : métriques globales de marché."""
from __future__ import annotations

import logging
import time
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query

from .. import breadth, by_coin, cache, db, move_risk
from ..hyperliquid_client import fresh_client, get_client
from .cron import _authorized

logger = logging.getLogger(__name__)

# Résolution d'un graphique : au-delà, les points se superposent à l'écran.
HISTORY_POINTS = 300

router = APIRouter(prefix="/api", tags=["global-metrics"])


@router.get("/global-metrics")
async def get_global_metrics():
    """Toutes les métriques globales actuelles (HL agrégats + FNG + CoinGecko).

    Les agrégats HL viennent du cache marché (calcul instantané, 0 appel réseau).
    Les sources externes sont cache-ées côté backend (FNG 1h, CoinGecko 60s).
    Si une source externe est indisponible, sa section vaut null.
    """
    from .. import global_metrics

    ts, assets = cache.get_latest_market_snapshot()
    if assets is None:
        raise HTTPException(status_code=503, detail="Données marché pas encore disponibles")

    client = get_client()
    # Le snapshot inclut les marchés HIP-3 ; les agrégats restent ceux du DEX
    # principal (cf. poller : OI totale ou funding moyen mêlant actions et
    # cryptos perdraient leur sens).
    crypto = [a for a in assets if ":" not in a.coin]
    metrics = await global_metrics.collect_all(crypto, client._client)

    metrics["coingecko"] = global_metrics.marketcap_change_24h(metrics["coingecko"], metrics["ts"])

    # Deltas vs valeurs précédentes (pour afficher la variation).
    # Attention : les métriques CoinGecko sont imbriquées sous metrics["coingecko"],
    # pas à la racine — on teste donc la présence de la section, pas de la clé.
    prev: dict[str, float | None] = {}
    hl_keys = ["hl_open_interest_usd", "hl_volume_24h_usd", "hl_avg_funding"]
    cg_keys = ["total_marketcap_usd", "btc_dominance"] if metrics.get("coingecko") else []
    for metric_key in hl_keys + cg_keys:
        latest = db.get_latest_global_metrics(metric_key)
        prev[metric_key] = latest["value"] if latest else None

    return {**metrics, "prev": prev, "move_risk": _move_risk()}


def _move_risk() -> dict | None:
    # Indicateur secondaire : son absence ne doit pas priver la barre du reste.
    try:
        return move_risk.current()
    except Exception:
        logger.exception("Lecture du risque de mouvement")
        return None


@router.post("/move-risk/refresh")
async def refresh_move_risk(authorization: str | None = Header(default=None)):
    """Recalcule le risque de mouvement sans attendre le cycle (CRON_SECRET).
    Renvoie aussi les erreurs Deribit, pour diagnostiquer depuis l'extérieur."""
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="Non autorisé")
    return await move_risk.refresh(get_client()._client, int(time.time() * 1000))


@router.get("/global-metrics/history")
async def get_history(
    metric: str = Query(..., description="fear_greed | total_marketcap_usd | btc_dominance | hl_open_interest_usd | hl_volume_24h_usd | hl_avg_funding | hl_advance_ratio"),
    hours: int = Query(24, ge=1, le=720),
):
    """Série temporelle d'une métrique pour sparkline (dernières N heures)."""
    span_ms = hours * 3600 * 1000
    rows = db.get_global_metrics_history(metric, int(time.time() * 1000) - span_ms, max(60_000, span_ms // HISTORY_POINTS))
    return {"metric": metric, "points": [{"t": r["ts"], "v": r["value"]} for r in rows]}


@router.get("/global-metrics/breadth")
async def get_breadth(hours: int = Query(24, ge=1, le=720)):
    """Variation sur 24 h de chaque crypto à chaque point du graphique, en
    centièmes de pour cent."""
    return breadth.history(hours, int(time.time() * 1000))


@router.post("/global-metrics/breadth/backfill")
async def backfill_breadth(
    offset: int = Query(0, ge=0),
    batch: int = Query(10, ge=1, le=15),
    authorization: str | None = Header(default=None),
):
    """Reconstitue l'historique de `batch` cryptos à partir de `offset`
    (CRON_SECRET). `next` : décalage du lot suivant, null à la fin."""
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="Non autorisé")
    _, assets = cache.get_latest_market_snapshot()
    coins = sorted(a.coin for a in assets or [] if ":" not in a.coin)
    async with fresh_client() as client:
        done = await breadth.backfill(client, coins[offset : offset + batch], int(time.time() * 1000))
    return {**done, "next": offset + batch if offset + batch < len(coins) else None}


@router.get("/global-metrics/by-coin")
async def get_by_coin(field: Literal["oi", "vol", "funding"], hours: int = Query(24, ge=1, le=720)):
    """Open interest ou volume (milliers de dollars), ou funding horaire (× 1e8),
    de chaque crypto à chaque point du graphique."""
    return by_coin.history(field, hours, int(time.time() * 1000))


@router.post("/global-metrics/by-coin/backfill")
async def backfill_by_coin(
    offset: int = Query(0, ge=0),
    batch: int = Query(8, ge=1, le=10),
    authorization: str | None = Header(default=None),
):
    """Reconstitue l'historique (CRON_SECRET) : les clichés au premier lot, puis
    volume et funding plus anciens de `batch` cryptos. `next` : null à la fin."""
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="Non autorisé")
    now_ms = int(time.time() * 1000)
    _, assets = cache.get_latest_market_snapshot()
    coins = sorted(a.coin for a in assets or [] if ":" not in a.coin)
    copied = db.by_coin_from_snapshots(now_ms - breadth.FINE_KEEP_MS) if offset == 0 else 0
    async with fresh_client() as client:
        done = await by_coin.backfill(client, coins[offset : offset + batch], now_ms)
    return {**done, "copied": copied, "next": offset + batch if offset + batch < len(coins) else None}
