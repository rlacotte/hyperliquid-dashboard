"""Route : track record public des alertes."""
from __future__ import annotations

import time

from fastapi import APIRouter, Header, HTTPException, Query

from .. import db, track_record
from ..hyperliquid_client import fresh_client
from .cron import _authorized

router = APIRouter(prefix="/api", tags=["signals"])


@router.get("/track-record")
async def get_track_record():
    """Ce qui a suivi chaque type d'alerte, par sens et par horizon.

    Mis en cache 5 min au CDN : les résultats ne changent qu'au rythme des
    horizons qui arrivent à maturité.
    """
    return track_record.summary()


@router.get("/track-record/export")
async def export_outcomes(
    after_id: int = Query(0, ge=0),
    limit: int = Query(8000, ge=1, le=10000),
    authorization: str | None = Header(default=None),
):
    """Résultats bruts pour analyse hors ligne (lecture seule, CRON_SECRET).

    Les agrégats publics ne permettent pas de regrouper par jour ; or les coins
    alertés le même jour bougent ensemble. Page suivante : `after_id` = `next`.
    """
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="Non autorisé")
    rows = db.alert_outcomes_export(after_id, limit)
    return {
        "columns": db.OUTCOME_EXPORT_COLUMNS,
        "rows": rows,
        "next": rows[-1][0] if len(rows) == limit else None,
    }


@router.post("/track-record/refresh")
async def refresh_track_record(
    batch: int = Query(12, ge=1, le=20),
    funding: int = Query(0, ge=0, le=20),
    authorization: str | None = Header(default=None),
):
    """Avance l'indice du marché d'un gros lot (`batch` marchés), le funding payé
    (`funding` pages de 45 de poids) et recalcule le résumé, sans attendre le rythme normal des cycles (protégé par CRON_SECRET)."""
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="Non autorisé")
    now_ms = int(time.time() * 1000)
    # Même verrou que le cycle : deux passes simultanées ajouteraient les mêmes heures.
    if not db.try_claim(track_record._PASS_KEY, now_ms, 20_000):
        raise HTTPException(status_code=409, detail="Passe en cours, réessayez dans 20 s")
    async with fresh_client() as hl:
        info = await track_record.refresh_index(hl, now_ms, batch)
        if funding:
            info.update(await track_record.refresh_funding(hl, now_ms, funding))
    track_record.store_summary(now_ms)
    return info or {"done": True}
