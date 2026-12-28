"""`GET /v1/bars/xauusd` (escopo `read`): só barras fechadas + lacunas."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from xau.auth import Principal, require_scope
from xau.calc.types import MISSING, Timeframe
from xau.calc.volume import rvol_series
from xau.db import get_session
from xau.jsonutil import ApiError, json_response
from xau.services.bars_repo import detect_gaps, load_closed_bars
from xau.services.price_source import resolve_price_source
from xau.settings import Settings

router = APIRouter(prefix="/v1/bars", tags=["bars"])


@router.get("/xauusd")
def get_bars(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("read"))],
    session: Annotated[Session, Depends(get_session)],
    source: Annotated[str | None, Query(pattern=r"^[a-z0-9_]{1,32}$")] = None,
    tf: Timeframe = Timeframe.M15,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    to: Annotated[datetime | None, Query(description="ISO-8601 com fuso; padrão = agora")] = None,
) -> Response:
    settings: Settings = request.app.state.settings
    now: datetime = request.app.state.clock()
    if to is not None and (to.tzinfo is None or to.utcoffset() is None):
        raise ApiError(
            422, "validation_error", "query.to: timezone offset required (e.g. 2026-12-10T20:00:00Z)"
        )
    asof = min(to, now) if to is not None else now
    source = source or resolve_price_source(session, settings, asof).source
    bars = load_closed_bars(session, settings.symbol_canonical, tf, asof, limit=limit + 19, source=source)
    ratios = rvol_series(bars)[-limit:]
    bars = bars[-limit:]
    payload = {
        "symbol": settings.symbol_canonical,
        "tf": tf.value,
        "source": source,
        "price_source": source,
        "to_utc": asof,
        "count": len(bars),
        "bars": [
            {
                "open_utc": b.open_time_utc,
                "o": b.o,
                "h": b.h,
                "l": b.l,
                "c": b.c,
                "tick_volume": b.tick_volume,
                "rvol_20": round(ratio, 4) if ratio is not None else MISSING,
                "spread_points": b.spread_points if b.spread_points is not None else MISSING,
            }
            for b, ratio in zip(bars, ratios, strict=True)
        ],
        "gaps": [g.as_dict() for g in detect_gaps(bars, tf)],
    }
    return json_response(request, payload)
