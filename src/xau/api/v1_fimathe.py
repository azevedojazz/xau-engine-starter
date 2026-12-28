"""Planos e cálculo isolado do canal (brief §6.12 e §6.13)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from xau.api.fimathe_inputs import ChannelQuery, DbSession, IsoDatetime, MarkingInput, request_time
from xau.auth import Principal, require_scope
from xau.calc.fimathe.result import missing_paths
from xau.calc.symbols import resolve_symbol
from xau.calc.types import MISSING
from xau.jsonutil import ApiError, json_response
from xau.services.channel import ChannelRequest, ChannelRules, with_geometry
from xau.services.dossier import build_dossier, resolve_channel
from xau.services.fimathe_plans import (
    CloseReason,
    active_plan,
    close_plan,
    create_plan,
    get_plan,
    list_plans,
    lock_plan_and_verdict_writes,
    lock_plan_writes,
    plan_payload,
)
from xau.services.sync import sync_components
from xau.services.verdicts import open_verdict_ids_for_plan
from xau.timeutil import ensure_utc

router = APIRouter(prefix="/v1/fimathe", tags=["fimathe"])


class PlanInput(MarkingInput):
    expected_open_verdict_ids: list[str] | None = None
    expected_active_plan_id: Annotated[str, Field(max_length=32)] | None = None
    symbol: str | None = None
    note: str | None = None
    created_from: Annotated[str, Field(max_length=255)] | None = None
    valid_until: IsoDatetime | None = None


class CloseInput(BaseModel):
    expected_open_verdict_ids: list[str] | None = None
    model_config = ConfigDict(extra="forbid")

    reason: CloseReason


def _symbol(request: Request, raw: str | None) -> str:
    canonical: str = request.app.state.settings.symbol_canonical
    if raw is None or raw == canonical or resolve_symbol(raw, request.app.state.symbols) == canonical:
        return canonical
    raise ApiError(422, "unknown_symbol", f"symbol must map to {canonical}")


@router.get("/channel")
def get_channel(
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("read"))],
    session: DbSession,
    query: Annotated[ChannelQuery, Query()],
) -> Response:
    state = request.app.state
    rules: ChannelRules = state.channel_rules
    _, asof = request_time(request, query.asof)
    _, _, channel, _, _ = resolve_channel(session, state.settings, rules, query.channel_request(rules), asof)
    return json_response(request, {"asof_utc": asof, **channel})


@router.get("/management")
def get_management(
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("read"))],
    query: Annotated[ChannelQuery, Query()],
) -> Response:
    state = request.app.state
    if query.asof is None and state.settings.lazy_sync_on:
        sync_components(state.sessionmaker, state.settings, state.clock, lazy=True)
    _, asof = request_time(request, query.asof)
    with state.sessionmaker() as session:
        if query.plan_id is None and not any(field.startswith("cr_") for field in query.model_fields_set):
            side = query.side if query.side in ("buy", "sell") else None
            plan = active_plan(session, state.settings.symbol_canonical, asof, side)["plan"]
            if isinstance(plan, dict):
                query = query.model_copy(update={"plan_id": plan["plan_id"]})
        dossier = build_dossier(
            session,
            settings=state.settings,
            rules=state.channel_rules,
            request=query.channel_request(state.channel_rules),
            asof=asof,
            persist=False,
            calendar_provider=state.calendar_provider,
            news_provider=state.news_provider,
        )
    payload = {
        key: dossier[key]
        for key in ("asof_utc", "price_source", "management", "volume", "volatility", "flow")
    }
    payload.update(
        state=dossier["fimathe"]["state"],
        plan_id=query.plan_id or MISSING,
        warnings=dossier["data_quality"]["warnings"],
    )
    payload["missing"] = sorted(missing_paths(payload))
    return json_response(request, payload)


@router.post("/plans", status_code=201)
def post_plan(
    body: PlanInput,
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("verdicts"))],
    session: DbSession,
) -> Response:
    state = request.app.state
    _symbol(request, body.symbol)
    if body.expected_open_verdict_ids is not None:
        lock_plan_and_verdict_writes(session)
    else:
        lock_plan_writes(session)
    now, _ = request_time(request)
    rules: ChannelRules = state.channel_rules
    params = with_geometry(rules.params, body.geometry_mode)
    cr = body.cr_input(body.note)
    mode = params.cr_mode if cr.cr_mode == MISSING else cr.cr_mode
    opening_start = params.cr_start if cr.cr_start == MISSING else cr.cr_start
    channel = ChannelRequest(cr, params, body.side, start=now if mode == "manual" else opening_start)
    valid_until = ensure_utc(body.valid_until) if body.valid_until is not None else None
    plan = create_plan(
        session,
        state.settings,
        channel,
        now,
        valid_until=valid_until,
        created_from=body.created_from,
        expected_open_verdict_ids=body.expected_open_verdict_ids,
        expected_active_plan_id=body.expected_active_plan_id,
    )
    payload = plan_payload(session, plan, now)
    session.commit()
    return json_response(request, payload, status_code=201)


@router.get("/plans/active")
def get_active_plan(
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("read"))],
    session: DbSession,
    symbol: str | None = None,
) -> Response:
    now, _ = request_time(request)
    return json_response(request, active_plan(session, _symbol(request, symbol), now))


@router.get("/plans/{plan_id}/open-verdicts")
def get_open_verdicts(
    plan_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("verdicts"))],
    session: DbSession,
) -> Response:
    ids = open_verdict_ids_for_plan(session, plan_id)
    return json_response(request, {"plan_id": plan_id, "count": len(ids), "verdict_ids": ids})


@router.get("/plans/{plan_id}")
def get_plan_by_id(
    plan_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("read"))],
    session: DbSession,
) -> Response:
    now, _ = request_time(request)
    return json_response(request, plan_payload(session, get_plan(session, plan_id, now), now))


@router.get("/plans")
def get_plans(
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("read"))],
    session: DbSession,
    start: Annotated[IsoDatetime | None, Query(alias="from")] = None,
    end: Annotated[IsoDatetime | None, Query(alias="to")] = None,
) -> Response:
    if start is not None and end is not None and start > end:
        raise ApiError(422, "validation_error", "from must be at or before to")
    now, _ = request_time(request)
    return json_response(request, {"plans": list_plans(session, now, start, end)})


@router.post("/plans/{plan_id}/close")
def post_close_plan(
    plan_id: str,
    body: CloseInput,
    request: Request,
    _principal: Annotated[Principal, Depends(require_scope("verdicts"))],
    session: DbSession,
) -> Response:
    if body.expected_open_verdict_ids is not None:
        lock_plan_and_verdict_writes(session)
    else:
        lock_plan_writes(session)
    now, _ = request_time(request)
    plan = close_plan(
        session, plan_id, body.reason, now, expected_open_verdict_ids=body.expected_open_verdict_ids
    )
    payload = plan_payload(session, plan, now)
    session.commit()
    return json_response(request, payload)
