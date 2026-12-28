"""Dossiê de XAUUSD (brief §6.2)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from xau.api.fimathe_inputs import ChannelQuery, request_time
from xau.auth import Principal, require_scope
from xau.jsonutil import json_response
from xau.services.channel import ChannelRules
from xau.services.dossier import build_dossier
from xau.services.sync import sync_components

router = APIRouter(prefix="/v1/dossier", tags=["dossier"])


class DossierQuery(ChannelQuery):
    persist: bool = True


@router.get("/xauusd")
def get_dossier(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("read"))],
    query: Annotated[DossierQuery, Query()],
) -> Response:
    state = request.app.state
    rules: ChannelRules = state.channel_rules
    if query.asof is None and state.settings.lazy_sync_on:
        sync_components(state.sessionmaker, state.settings, state.clock, lazy=True)
    now, asof = request_time(request, query.asof)
    with state.sessionmaker() as session:
        dossier = build_dossier(
            session,
            settings=state.settings,
            rules=rules,
            request=query.channel_request(rules),
            asof=asof,
            created_at=now,
            persist=query.persist,
            calendar_provider=state.calendar_provider,
            news_provider=state.news_provider,
        )
        if query.persist:
            session.commit()
    return json_response(request, dossier)
