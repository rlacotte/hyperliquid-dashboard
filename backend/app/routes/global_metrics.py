"""Routes API : métriques globales de marché."""
from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Header, HTTPException, Query

from .. import cache, db, move_risk
from ..hyperliquid_client import get_client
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
