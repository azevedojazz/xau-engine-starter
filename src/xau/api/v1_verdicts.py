"""`POST/GET/PATCH /v1/verdicts` (escopo `verdicts`, brief §6.9)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from xau.api.params import resolve_asof
from xau.auth import Principal, require_scope
from xau.calc.fimathe.result import missing_paths
from xau.calc.types import MISSING
from xau.db import get_session
from xau.jsonutil import ApiError, json_response
from xau.models import VerdictRow
from xau.services.gate import GateConfig, load_gate_config
from xau.services.verdicts import (
    PATCHABLE_FIELDS,
    VerdictError,
    VerdictIn,
    VerdictPatch,
    create_verdict,
    list_verdicts,
    patch_verdict,
    plan_ids_by_dossier,
    price_sources_by_dossier,
    superseded_by,
    verdict_out,
)
from xau.settings import Settings

router = APIRouter(prefix="/v1/verdicts", tags=["verdicts"])


def _gate_cfg(request: Request) -> GateConfig:
    settings: Settings = request.app.state.settings
    return load_gate_config(settings.gate_config)


def _raise(exc: VerdictError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


@router.post("", status_code=201)
def post_verdict(
    request: Request,
    principal: Annotated[Principal, Depends(require_scope("verdicts"))],
    session: Annotated[Session, Depends(get_session)],
    body: VerdictIn,
) -> Response:
    now: datetime = request.app.state.clock()
    try:
        row = create_verdict(session, body, _gate_cfg(request), now, created_by=principal.label)
    except VerdictError as exc:
        raise _raise(exc) from exc
    payload = {
        "verdict_id": row.verdict_id,
        "created_at": row.created_at,
        "dossier_sha256": row.dossier_sha256,
    }
    return json_response(request, payload, status_code=201)


@router.get("")
def get_verdicts(
    request: Request,
    _: Annotated[Principal, Depends(require_scope("verdicts"))],
    session: Annotated[Session, Depends(get_session)],
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    action: Literal["enter", "wait_retest", "pass"] | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    order: Literal["asc", "desc"] = "asc",
    open_only: bool = False,
) -> Response:
    end = resolve_asof(request, to, "to")
    start = resolve_asof(request, from_, "from") if from_ is not None else None
    if start is None and not open_only:
        start = end - timedelta(days=7)
    if start is not None and start > end:
        raise ApiError(422, "validation_error", "query.from must be <= query.to")
    rows = list_verdicts(session, start, end, action, limit, order, open_only=open_only)
    sup = superseded_by(session, [r.verdict_id for r in rows])
    ids = [r.dossier_id for r in rows]
    plans = plan_ids_by_dossier(session, ids)
    sources = price_sources_by_dossier(session, ids)
    payload = {
        "from_utc": start if start is not None else MISSING,
        "to_utc": end,
        "count": len(rows),
        "verdicts": [
            verdict_out(
                r,
                sup.get(r.verdict_id, []),
                plan_id=plans.get(r.dossier_id, MISSING),
                price_source=sources.get(r.dossier_id, MISSING),
            )
            for r in rows
        ],
    }
    return json_response(request, payload)


@router.get("/{verdict_id}")
def get_verdict(
    request: Request,
    verdict_id: str,
    _: Annotated[Principal, Depends(require_scope("verdicts"))],
    session: Annotated[Session, Depends(get_session)],
) -> Response:
    row = session.get(VerdictRow, verdict_id)
    if row is None:
        raise ApiError(404, "verdict_not_found", f"verdict {verdict_id!r} not found")
    plans = plan_ids_by_dossier(session, [row.dossier_id])
    sources = price_sources_by_dossier(session, [row.dossier_id])
    payload = verdict_out(
        row,
        superseded_by(session, [verdict_id]).get(verdict_id, []),
        plan_id=plans.get(row.dossier_id, MISSING),
        price_source=sources.get(row.dossier_id, MISSING),
    )
    payload["missing"] = sorted(missing_paths(payload))
    return json_response(request, payload)


@router.patch("/{verdict_id}")
def patch_verdict_result(
    request: Request,
    verdict_id: str,
    _: Annotated[Principal, Depends(require_scope("verdicts"))],
    session: Annotated[Session, Depends(get_session)],
    body: Annotated[dict[str, Any], Body()],
) -> Response:
    extra = sorted(set(body) - PATCHABLE_FIELDS)
    if extra:
        raise ApiError(
            422,
            "immutable_field",
            f"only {sorted(PATCHABLE_FIELDS)} can be patched; got {extra} "
            "(corrections are new verdicts with `supersedes`)",
        )
    if not body:
        raise ApiError(422, "validation_error", "empty patch")
    try:
        patch = VerdictPatch.model_validate(body)
    except ValidationError as exc:
        msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:10])
        raise ApiError(422, "validation_error", msg) from exc
    try:
        row = patch_verdict(session, verdict_id, patch, now=request.app.state.clock())
    except VerdictError as exc:
        raise _raise(exc) from exc
    sup = superseded_by(session, [row.verdict_id])
    plans = plan_ids_by_dossier(session, [row.dossier_id])
    sources = price_sources_by_dossier(session, [row.dossier_id])
    payload = verdict_out(
        row,
        sup.get(row.verdict_id, []),
        plan_id=plans.get(row.dossier_id, MISSING),
        price_source=sources.get(row.dossier_id, MISSING),
    )
    return json_response(request, payload)
