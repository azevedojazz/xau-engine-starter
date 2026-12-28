"""`GET /v1/calendar/next` (escopo `read`, brief §6.3)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from xau.api.params import resolve_asof, split_list
from xau.auth import Principal, require_scope
from xau.db import get_session
from xau.jsonutil import ApiError, json_response
from xau.services.calendar import event_out, filter_events, load_view, source_block
from xau.settings import Settings

router = APIRouter(prefix="/v1/calendar", tags=["calendar"])


@router.get("/next")
def calendar_next(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("read"))],
    session: Annotated[Session, Depends(get_session)],
    currency: Annotated[list[str] | None, Query(description="lista: USD,EUR ou repetido")] = None,
    impact: Literal["High", "Medium", "Low"] = "High",
    hours: Annotated[int, Query(ge=1, le=168)] = 24,
    asof: Annotated[datetime | None, Query(description="ISO-8601 com fuso; padrão = agora")] = None,
) -> Response:
    settings: Settings = request.app.state.settings
    at = resolve_asof(request, asof)
    currencies = [c.upper() for c in split_list(currency)] or ["USD"]
    if any(not (c.isalpha() and 2 <= len(c) <= 4) for c in currencies):
        raise ApiError(422, "validation_error", "query.currency: expected currency codes like USD,EUR")
    view = load_view(session, at, settings.ff_refresh_minutes)
    events = filter_events(
        view.events, currencies=currencies, min_impact=impact, start=at, end=at + timedelta(hours=hours)
    )
    payload = {
        "asof_utc": at,
        "query": {"currency": sorted(set(currencies)), "impact": impact, "hours": hours},
        "events": [event_out(e, at) for e in events],
        "source": source_block(view),
    }
    return json_response(request, payload)
