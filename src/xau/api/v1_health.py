"""`GET /v1/health` (escopo `read`): saúde das fontes a partir de `source_status` (brief §6.1)."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from xau import __version__
from xau.auth import Principal, require_scope, scope_allows
from xau.calc.types import MISSING
from xau.collectors.alphavantage_news import ERROR_CODES
from xau.db import get_session
from xau.jsonutil import json_response
from xau.models import SourceStatus
from xau.services.price_source import configured_cloud, latest_m15_close, m15_is_stale, resolve_price_source
from xau.services.source_status import is_stale, rule_for, source_rules
from xau.settings import Settings
from xau.timeutil import MARKET_HOURS_RULE, is_market_open

router = APIRouter(prefix="/v1", tags=["health"])
log = logging.getLogger("xau.health")

@router.get("/health")
def health(
    request: Request,
    principal: Annotated[Principal, Depends(require_scope("read"))],
    session: Annotated[Session, Depends(get_session)],
) -> Response:
    settings: Settings = request.app.state.settings
    now: datetime = request.app.state.clock()
    known = source_rules(settings)
    active = resolve_price_source(session, settings, now)
    price_key = "price.xm_mt5" if active.source == "mt5_push" else f"price.{active.source}"
    known["price.xm_mt5"] = rule_for("price.xm_mt5", known, settings)
    known["quote.xm_mt5"] = rule_for("quote.xm_mt5", known, settings)
    for source in (*configured_cloud(settings), active.source):
        name = f"price.{source}"
        known[name] = rule_for(name, known, settings)
        if source == "oanda_practice":
            known["quote.oanda_practice"] = rule_for("quote.oanda_practice", known, settings)
    rows = {r.source: r for r in session.scalars(select(SourceStatus))}
    # Uma instalação antiga pode ainda receber barras com o nome padrão do endpoint.
    legacy = rows.pop("price.mt5_push", None)
    if active.source == "mt5_push" and legacy is not None:
        rows["price.xm_mt5"] = legacy
    sources: dict[str, Any] = {}
    for name in sorted((set(known) | set(rows)) - {"price.mt5_push"}):
        row = rows.get(name)
        last_ok = row.last_ok_at if row is not None else None
        sources[name] = {
            "last_ok_utc": last_ok if last_ok is not None else MISSING,
            "stale": is_stale(row, rule_for(name, known, settings), now),
            "age_s": int((now - last_ok).total_seconds()) if last_ok is not None else MISSING,
        }
        if name == "news.alphavantage" and row and row.stale and row.last_error in ERROR_CODES:
            sources[name]["error_code"] = row.last_error
    market_open = is_market_open(now)
    close = latest_m15_close(session, settings.symbol_canonical, active.source, now)
    if m15_is_stale(close, now, settings):
        sources[price_key]["stale"] = True
    price_stale = bool(sources[price_key]["stale"]) and market_open
    if price_stale:
        log.warning("price_stale", extra={"source": price_key})
    payload = {
        "status": "degraded" if price_stale else "ok",
        "time_utc": now,
        "version": __version__,
        "market_open": market_open,
        "can_read_verdicts": scope_allows(principal.scope, "verdicts"),
        "price_source": active.source,
        "price_source_is_fallback": active.is_fallback,
        "market_hours_rule": MARKET_HOURS_RULE,
        "sources": sources,
    }
    return json_response(request, payload)
