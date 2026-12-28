"""Atualização interna para ambientes sem scheduler residente."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from xau.auth import Principal, require_scope
from xau.collectors.alphavantage_news import ERROR_CODES, SOURCE
from xau.jsonutil import json_response
from xau.models import SourceStatus
from xau.services.sync import Component, sync_components

router = APIRouter(prefix="/v1/internal", tags=["internal"])


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False
    components: list[Component] | None = None


@router.post("/sync")
def sync(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("ingest"))],
    body: SyncRequest | None = None,
) -> Response:
    state = request.app.state
    options = body or SyncRequest()
    results = sync_components(
        state.sessionmaker, state.settings, state.clock, components=options.components, force=options.force
    )
    payload = {"components": results}
    if results.get("alphavantage") in ("error", "skipped_cooldown"):
        with state.sessionmaker() as session:
            row = session.get(SourceStatus, SOURCE)
            if row and row.stale and row.last_error in ERROR_CODES:
                payload["errors"] = {"alphavantage": row.last_error}
    return json_response(request, payload)
