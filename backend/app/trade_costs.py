"""Coût d'un trade sur chaque marché : frais d'un ordre au marché et glissement.

- Frais : barème officiel au palier de base (0,045 %). Les marchés HIP-3 y
  ajoutent la part de leur déployeur, et le « growth mode » divise le tout par
  dix (documentation Hyperliquid, « Fees »).
- Glissement : `impactPxs`, publié par Hyperliquid à chaque relevé, donne les
  prix moyens d'exécution d'un ordre d'environ 6 000 $ (20 000 $ sur BTC et ETH).
  L'écart entre les deux est le coût d'un aller-retour. Vérifié contre les
  carnets le 27/12/2026 : au plus 0,03 point d'écart.

Le glissement est noté au moment de chaque alerte (cf. alert_engine) : c'est là
que les carnets se vident. Pour les alertes antérieures, faute de mieux, on
prend la valeur habituelle du marché, donc un coût plutôt sous-estimé.
"""
from __future__ import annotations

from . import db
from .models import TAKER_FEE, AssetMarket

SAMPLE_EVERY_MS = 30 * 60_000
# Moyenne simple sur les 100 premiers relevés (~2 jours), glissante ensuite.
MEMORY = 100
_KV_KEY = "trade_costs"
_CLAIM = "trade_costs_claim"


def taker_fee(meta: dict, coin: str) -> float:
    """Frais d'un ordre au marché, en fraction du montant."""
    if ":" not in coin:
        return TAKER_FEE
    share = float(meta.get("deployerFeeScale") or 1.0)
    scale = share + 1 if share < 1 else share * 2
    return TAKER_FEE * scale * (0.1 if meta.get("growthMode") == "enabled" else 1.0)


def round_trip_impact(ctx: dict) -> float | None:
    """Coût d'un achat puis d'une vente immédiate, en fraction du montant."""
    px = ctx.get("impactPxs")
    if not px or len(px) != 2:
        return None
    bid, ask = float(px[0]), float(px[1])
    return (ask - bid) / ((ask + bid) / 2) if 0 < bid <= ask else None


def sample(assets: list[AssetMarket], now_ms: int) -> bool:
    """Met à jour le coût habituel de chaque marché, toutes les 30 min."""
    if not db.try_claim(_CLAIM, now_ms, SAMPLE_EVERY_MS):
        return False
    table = dict(current())
    for a in assets:
        _, mean, n = table.get(a.coin, (0.0, None, 0))
        if a.impact is not None:
            n = min(n + 1, MEMORY)
            mean = a.impact if mean is None else mean + (a.impact - mean) / n
        table[a.coin] = [round(a.taker_fee, 8), None if mean is None else round(mean, 7), n]
    db.kv_set(_KV_KEY, now_ms, table)
    return True


def current() -> dict[str, list]:
    """{marché: [frais, aller-retour habituel, nombre de relevés]}. Un marché
    retiré garde ses dernières valeurs : ses alertes passées comptent toujours."""
    stored = db.kv_get(_KV_KEY)
    return stored[1] if stored else {}
