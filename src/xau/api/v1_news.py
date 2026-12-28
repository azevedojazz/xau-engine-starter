"""`GET /v1/news/gold` (escopo `read`, brief §6.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from xau.api.params import resolve_asof, split_list
from xau.auth import Principal, require_scope
from xau.configfiles import load_yaml
from xau.db import get_session
from xau.jsonutil import json_response
from xau.services.news import item_out, known_tags, news_status, tag_counts, window_items
from xau.settings import Settings

router = APIRouter(prefix="/v1/news", tags=["news"])


@router.get("/gold")
def news_gold(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("read"))],
    session: Annotated[Session, Depends(get_session)],
    hours: Annotated[int, Query(ge=1, le=168)] = 12,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    tags: Annotated[list[str] | None, Query(description="lista: fed,yields ou repetido")] = None,
    asof: Annotated[datetime | None, Query(description="ISO-8601 com fuso; padrão = agora")] = None,
) -> Response:
    settings: Settings = request.app.state.settings
    at = resolve_asof(request, asof)
    wanted = {t.lower() for t in split_list(tags)}
    items = window_items(session, at, hours)
    counts = tag_counts(items, known_tags(load_yaml(settings.keywords_config)))
    selected = [it for it in items if not wanted or wanted & set(it.tags or [])]
    out = [item_out(it) for it in selected[:limit]]
    payload = {
        "asof_utc": at,
        "window_hours": hours,
        "count": len(out),
        "total_matching": len(selected),
        "items": out,
        "tag_counts": counts,
        "source_status": {
            name: news_status(session, at, settings, f"news.{name}") for name in ("rss", "alphavantage")
        },
    }
    return json_response(request, payload)
