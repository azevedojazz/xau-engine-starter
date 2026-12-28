"""Atualização interna para ambientes sem scheduler residente."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict

from xau.auth import Principal, require_scope
from xau.jsonutil import json_response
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
    return json_response(request, {"components": results})
