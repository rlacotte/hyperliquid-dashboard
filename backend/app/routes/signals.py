"""Route : track record public des alertes."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Query

from .. import db, track_record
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
    baseline: bool = Query(False, description="Joindre les jours témoins"),
    authorization: str | None = Header(default=None),
):
    """Résultats bruts pour analyse hors ligne (lecture seule, CRON_SECRET).

    Les agrégats publics ne permettent pas de regrouper par jour ; or les coins
    alertés le même jour bougent ensemble. Page suivante : `after_id` = `next`.
    """
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="Non autorisé")
    rows = db.alert_outcomes_export(after_id, limit)
    out: dict = {
        "columns": db.OUTCOME_EXPORT_COLUMNS,
        "rows": rows,
        "next": rows[-1][0] if len(rows) == limit else None,
    }
    if baseline:
        out["baseline"] = [[b["coin"], b["day"], round(b["excess_24h"], 6)] for b in db.baseline_rows(0)]
    return out
