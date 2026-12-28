"""Ingestão de barras, cotações e calendário (escopo `ingest`)."""

from __future__ import annotations

import json
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy.orm import Session

from xau.api.params import _reject_bool
from xau.auth import Principal, require_scope
from xau.calc.types import Timeframe
from xau.collectors.ff_calendar import SNAPSHOT_SOURCE, ingest_ff_payload
from xau.db import get_session
from xau.jsonutil import ApiError, json_response
from xau.services import source_status
from xau.services.ingest import IncomingBar, QuoteRejected, ingest_bars, ingest_quote
from xau.settings import Settings

router = APIRouter(prefix="/v1/ingest", tags=["ingest"])

SourceName = Annotated[str, Field(pattern=r"^[a-z0-9_]{1,32}$")]
OffsetMin = Annotated[int, Field(ge=-720, le=840, multiple_of=15), BeforeValidator(_reject_bool)]
Price = Annotated[float, BeforeValidator(_reject_bool)]
Count = Annotated[int, BeforeValidator(_reject_bool)]


class BarIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    open_time_server: Annotated[str, Field(min_length=10, max_length=32)]
    o: Price
    h: Price
    l: Price  # noqa: E741
    c: Price
    tick_volume: Count = 0
    spread_points: Count | None = None


class BarsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    broker_symbol: str | None = None
    source: SourceName = "mt5_push"
    server_utc_offset_min: OffsetMin
    tf: Timeframe
    bars: Annotated[list[BarIn], Field(max_length=5000)]


class QuoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    source: SourceName = "mt5_push"
    time_server: Annotated[str, Field(min_length=10, max_length=32)]
    server_utc_offset_min: OffsetMin
    bid: Price
    ask: Price


def _check_symbol(settings: Settings, symbol: str) -> None:
    if symbol != settings.symbol_canonical:
        raise ApiError(422, "unknown_symbol", f"symbol must be {settings.symbol_canonical}")


@router.post("/bars")
def post_bars(
    body: BarsIn,
    request: Request,
    _: Annotated[Principal, Depends(require_scope("ingest"))],
    session: Annotated[Session, Depends(get_session)],
) -> Response:
    settings: Settings = request.app.state.settings
    _check_symbol(settings, body.symbol)
    t0 = time.perf_counter()
    now = request.app.state.clock()
    result = ingest_bars(
        session,
        symbol=body.symbol,
        source=body.source,
        tf=body.tf,
        server_utc_offset_min=body.server_utc_offset_min,
        bars=[IncomingBar(**b.model_dump()) for b in body.bars],
        now=now,
    )
    status_key = f"price.{body.source}"
    changed = result.accepted + result.updated
    if body.tf == Timeframe.M15 and changed > 0:
        latency = int((time.perf_counter() - t0) * 1000)
        source_status.mark_ok(session, status_key, now, changed, latency)
    elif result.valid == 0 and body.bars:
        source_status.mark_error(session, status_key, now, "all bars in batch rejected")
    session.commit()
    return json_response(request, result.as_dict())


@router.post("/quote")
def post_quote(
    body: QuoteIn,
    request: Request,
    _: Annotated[Principal, Depends(require_scope("ingest"))],
    session: Annotated[Session, Depends(get_session)],
) -> Response:
    settings: Settings = request.app.state.settings
    _check_symbol(settings, body.symbol)
    t0 = time.perf_counter()
    now = request.app.state.clock()
    try:
        res = ingest_quote(
            session,
            symbol=body.symbol,
            source=body.source,
            time_server=body.time_server,
            server_utc_offset_min=body.server_utc_offset_min,
            bid=body.bid,
            ask=body.ask,
            now=now,
        )
    except QuoteRejected as exc:
        raise ApiError(422, exc.code, str(exc)) from exc
    source_status.mark_ok(session, f"quote.{body.source}", now, 1, int((time.perf_counter() - t0) * 1000))
    session.commit()
    return json_response(request, {"stored": res.stored, "time_utc": res.time_utc, "spread": res.spread})


async def _calendar_body(request: Request) -> bytes:
    payload = await request.body()
    if payload.lstrip().startswith(b"{"):
        try:
            events = json.loads(payload).get("events")
            if not isinstance(events, list):
                raise ValueError("events must be a JSON array")
            return json.dumps(events).encode()
        except ValueError as exc:
            raise ApiError(422, "invalid_calendar_payload", str(exc)) from exc
    return payload


@router.post("/calendar")
def post_calendar(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("ingest"))],
    payload: Annotated[bytes, Depends(_calendar_body)],
    session: Annotated[Session, Depends(get_session)],
) -> Response:
    try:
        snap_id, count, now = ingest_ff_payload(session, payload, request.app.state.clock)
    except ValueError as exc:
        raise ApiError(422, "invalid_calendar_payload", str(exc)) from exc
    session.commit()
    return json_response(
        request, {"accepted": count, "snapshot_id": snap_id, "source": SNAPSHOT_SOURCE, "fetched_utc": now}
    )
