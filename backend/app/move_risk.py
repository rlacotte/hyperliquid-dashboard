"""Risque de mouvement violent sur BTC et ETH dans les 7 prochains jours.

Le SENS d'un mouvement ne se prévoit pas ; son AMPLEUR, en partie. Le meilleur
indice public est la volatilité implicite des options : le DVOL de Deribit,
volatilité annualisée attendue sur 30 jours.

Plutôt que de convertir le DVOL en probabilité par une loi normale (les cryptos
ont des queues épaisses), on regarde ce qui s'est réellement passé, depuis
avril 2021, les jours où le DVOL était proche de sa valeur actuelle (±5 points,
élargi tant qu'il y a moins de 150 jours comparables) :
- au moins une journée à ±5 % (clôture à clôture, jours UTC) dans les 7 jours ;
- le prix touche +10 % ou −10 % de son niveau de départ dans les 7 jours.

Validé « en marche avant » en décembre 2026 : chaque jour depuis 2023, une
estimation faite avec le seul passé connu. Score de Brier meilleur de 20 % que
la fréquence moyenne pour une journée à ±5 % sur le BTC (8 % pour ±10 %), quand
la volatilité réalisée sur 7 jours ne fait gagner que 6 %. Tend à surestimer de
quelques points quand le risque est élevé. Pondérer les années récentes
n'améliore rien.

Coût : 12 requêtes Deribit toutes les 30 min et ~2 000 jours à parcourir.
"""
from __future__ import annotations

import asyncio
import logging
import math

import httpx

from . import config, db

logger = logging.getLogger(__name__)

DAY_MS = 86_400_000
START_MS = 1_617_235_200_000  # 1er avril 2021 : le DVOL n'existe que depuis mars 2021
HORIZON_D = 7
DAY_MOVE = 0.05
TOUCH = 0.10
BANDWIDTH = 5.0  # points de DVOL
MAX_BANDWIDTH = 60.0
MIN_SIMILAR = 150
MIN_USABLE = 30
PAGE_DAYS = 900  # Deribit plafonne le nombre de points par réponse
HISTORY_DAYS = 30
CURRENCIES = ("BTC", "ETH")
REFRESH_MS = 30 * 60_000
RETRY_MS = 5 * 60_000
VERSION = 1
_KV_KEY = "move_risk"
_ATTEMPT_KEY = "move_risk_attempt"

Candle = tuple[float, float, float]  # clôture, plus haut, plus bas


def outcomes(px: dict[int, Candle], last_day: int) -> dict[int, tuple[bool, bool]]:
    """Pour chaque jour dont les 7 jours suivants sont connus ET terminés :
    (au moins une journée à ±5 %, prix touché à ±10 %).

    `last_day` est le dernier jour UTC complet : une fenêtre qui inclut la
    journée en cours serait comptée « sans mouvement » à tort.
    """
    out: dict[int, tuple[bool, bool]] = {}
    for d, (close, _hi, _lo) in px.items():
        if d + HORIZON_D > last_day or close <= 0:
            continue
        nxt = [px.get(d + k) for k in range(1, HORIZON_D + 1)]
        if any(c is None for c in nxt):
            continue
        closes = [close] + [c[0] for c in nxt]
        big_day = any(b > 0 and a > 0 and abs(b / a - 1) >= DAY_MOVE for a, b in zip(closes, closes[1:]))
        touched = max(c[1] for c in nxt) >= close * (1 + TOUCH) or min(c[2] for c in nxt) <= close * (1 - TOUCH)
        out[d] = (big_day, touched)
    return out


def similar_days(pairs: list[tuple[float, tuple[bool, bool]]], x: float) -> tuple[list[tuple[bool, bool]], float]:
    """Jours dont le DVOL était à ±`bw` points de `x`, `bw` élargi au besoin."""
    bw = BANDWIDTH
    while True:
        near = [o for v, o in pairs if abs(v - x) <= bw]
        if len(near) >= MIN_SIMILAR or bw >= MAX_BANDWIDTH:
            return near, bw
        bw *= 1.5


def _share(items: list[tuple[bool, bool]], i: int) -> float:
    return round(sum(1 for o in items if o[i]) / len(items), 3)


def assess(dvol: dict[int, float], px: dict[int, Candle], today: int) -> dict | None:
    """Estimation pour un actif ; None si l'historique ne suffit pas."""
    if not dvol:
        return None
    cur_day = max(dvol)
    x = dvol[cur_day]
    out = outcomes(px, today - 1)
    pairs = [(dvol[d], o) for d, o in out.items() if d in dvol]
    near, bw = similar_days(pairs, x)
    if len(near) < MIN_USABLE:
        return None
    all_o = [o for _, o in pairs]
    year = [v for d, v in dvol.items() if cur_day - 365 < d <= cur_day]
    return {
        "dvol": round(x, 2),
        "dvol_ts": cur_day * DAY_MS,
        # Part des jours de l'an dernier où le DVOL était plus bas qu'aujourd'hui.
        "dvol_pct_1y": round(sum(1 for v in year if v < x) / len(year), 3),
        # Mouvement « typique » (un écart-type) implicite dans le DVOL.
        "sigma_day": round(x / 100 / math.sqrt(365), 4),
        "sigma_week": round(x / 100 * math.sqrt(HORIZON_D / 365), 4),
        "p_day": _share(near, 0),
        "p_touch": _share(near, 1),
        "base_day": _share(all_o, 0),
        "base_touch": _share(all_o, 1),
        "similar_days": len(near),
        "bandwidth": round(bw, 1),
        "days": len(pairs),
        "since": min(d for d in out if d in dvol) * DAY_MS,
        "history": [round(dvol[d], 1) for d in sorted(dvol)[-HISTORY_DAYS:]],
    }


async def _get(http: httpx.AsyncClient, method: str, params: dict) -> dict:
    resp = await http.get(f"{config.DERIBIT_BASE_URL}/{method}", params=params, timeout=15.0)
    resp.raise_for_status()
    return resp.json()["result"]


async def fetch_series(http: httpx.AsyncClient, currency: str, now_ms: int) -> tuple[dict[int, float], dict[int, Candle]]:
    """DVOL et bougies journalières du perpétuel Deribit, depuis avril 2021."""
    dvol: dict[int, float] = {}
    px: dict[int, Candle] = {}
    a = START_MS
    while a < now_ms:
        b = min(a + PAGE_DAYS * DAY_MS, now_ms)
        window = {"start_timestamp": a, "end_timestamp": b, "resolution": "1D"}
        vol, chart = await asyncio.gather(
            _get(http, "get_volatility_index_data", {"currency": currency, **window}),
            _get(http, "get_tradingview_chart_data", {"instrument_name": f"{currency}-PERPETUAL", **window}),
        )
        for t, _o, _h, _l, close in vol.get("data", []):
            dvol[int(t) // DAY_MS] = float(close)
        for t, close, hi, lo in zip(chart.get("ticks", []), chart.get("close", []), chart.get("high", []), chart.get("low", [])):
            px[int(t) // DAY_MS] = (float(close), float(hi), float(lo))
        a = b
    return dvol, px


async def refresh(http: httpx.AsyncClient, now_ms: int) -> dict:
    stored = db.kv_get(_KV_KEY)
    previous = stored[1].get("assets", {}) if stored and stored[1].get("version") == VERSION else {}
    assets: dict[str, dict] = {}
    errors: dict[str, str] = {}
    for cur in CURRENCIES:
        try:
            dvol, px = await fetch_series(http, cur, now_ms)
            result = assess(dvol, px, now_ms // DAY_MS)
            if result is None:
                errors[cur] = f"historique insuffisant ({len(dvol)} jours de DVOL, {len(px)} de cours)"
        except Exception as exc:  # une source externe ne doit jamais casser le cycle
            logger.warning("Risque de mouvement : Deribit indisponible pour %s", cur, exc_info=True)
            result, errors[cur] = None, f"{type(exc).__name__}: {exc}"[:200]
        # Une panne passagère garde la dernière estimation connue (son horodatage le dit).
        if result is None and cur in previous:
            result = previous[cur]
        if result is not None:
            assets[cur] = result
    if assets:
        db.kv_set(_KV_KEY, now_ms, {"version": VERSION, "ts": now_ms, "assets": assets})
    return {"assets": {c: a["p_day"] for c, a in assets.items()}, "errors": errors}


async def maybe_refresh(http: httpx.AsyncClient, now_ms: int) -> dict | None:
    stored = db.kv_get(_KV_KEY)
    if stored and now_ms - stored[0] < REFRESH_MS:
        return None
    if not db.try_claim(_ATTEMPT_KEY, now_ms, RETRY_MS):
        return None
    return await refresh(http, now_ms)


def current() -> dict | None:
    stored = db.kv_get(_KV_KEY)
    if not stored or stored[1].get("version") != VERSION:
        return None
    return stored[1]

