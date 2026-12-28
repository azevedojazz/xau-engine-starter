"""Leituras conhecidas no instante do dossiê, sem antecipar publicações."""

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from xau.calc.types import MISSING
from xau.models import MacroPoint
from xau.settings import Settings

FIELDS = {
    "DFII10": "real_yield_10y_dfii10",
    "DGS10": "us10y_dgs10",
    "DGS2": "us2y_dgs2",
    "T10YIE": "breakeven_10y_t10yie",
    "DTWEXBGS": "usd_broad_dtwexbgs",
    "VIXCLS": "vix",
}


def macro_facts(session: Session, settings: Settings, asof: datetime) -> dict[str, Any]:
    result: dict[str, Any] = dict.fromkeys(
        (*FIELDS.values(), "cot_gold_managed_money", "dxy_intraday", "us10y_intraday"), MISSING
    )
    for series in dict.fromkeys(settings.fred_series_list):
        points = session.scalars(
            select(MacroPoint)
            .where(
                MacroPoint.series_id == series,
                MacroPoint.fetched_at <= asof,
                MacroPoint.obs_date <= asof.date(),
            )
            .order_by(MacroPoint.obs_date.desc())
            .limit(2)
        ).all()
        if points:
            latest = points[0]
            result[FIELDS.get(series, series)] = {
                "series_id": series,
                "value": latest.value,
                "obs_date": latest.obs_date.isoformat(),
                "change": round(latest.value - points[1].value, 8) if len(points) > 1 else MISSING,
            }
    return result
