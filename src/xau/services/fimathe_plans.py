"""Planos Fimathe imutáveis e seus eventos de ciclo de vida."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from xau.calc.fimathe import CRInput, Side, load_fimathe_params
from xau.calc.fimathe.params import CRMode, GeometryMode, PriceBasis
from xau.calc.fimathe.result import JsonObject, JsonValue
from xau.calc.types import MISSING, Timeframe
from xau.db import (
    PLAN_WRITE_ADVISORY_LOCK_KEY,
    VERDICT_WRITE_ADVISORY_LOCK_KEY,
    acquire_write_lock,
    dialect_name,
)
from xau.jsonutil import ApiError, to_jsonable
from xau.models import FimathePlan, FimathePlanEvent
from xau.services.channel import (
    ChannelRequest,
    calculate_channel,
    load_market,
    opening_from_snapshot,
    prepare_opening,
    snapshot_params,
    with_geometry,
)
from xau.services.price_source import resolve_price_source
from xau.services.verdicts import open_verdict_ids_for_plan
from xau.settings import Settings
from xau.timeutil import ET

type CloseReason = Literal["tp1", "tp2", "stop", "manual", "new_week"]
_GEOMETRY_FIELDS = ("cr", "zn", "slices", "expansions", "marking")


def trading_week_end(at: datetime) -> datetime:
    """Próximo fechamento semanal de negociação, sexta 17h de Nova York (confirmado pelo usuário)."""
    local = at.astimezone(ET)
    days_until_friday = (4 - local.weekday()) % 7
    end = (local + timedelta(days=days_until_friday)).replace(hour=17, minute=0, second=0, microsecond=0)
    if end <= local:
        end += timedelta(days=7)
    return end.astimezone(UTC)


def lock_plan_writes(session: Session) -> None:
    """Serializa a leitura do relógio, a seleção do plano e a gravação entre escritores."""
    acquire_write_lock(session, PLAN_WRITE_ADVISORY_LOCK_KEY)


def lock_plan_and_verdict_writes(session: Session) -> None:
    lock_plan_writes(session)
    if dialect_name(session) == "postgresql":
        acquire_write_lock(session, VERDICT_WRITE_ADVISORY_LOCK_KEY)


def get_plan(session: Session, plan_id: str, asof: datetime) -> FimathePlan:
    plan = session.get(FimathePlan, plan_id)
    if plan is None or plan.created_at > asof:
        raise ApiError(404, "plan_not_found", "plan was not found at the requested time")
    return plan


def channel_from_plan(plan: FimathePlan, request: ChannelRequest) -> ChannelRequest:
    snapshot = plan.params_snapshot_json
    params = (
        load_fimathe_params(snapshot["rules"])
        if "rules" in snapshot
        else with_geometry(request.params, cast(GeometryMode, plan.geometry_mode or "zn_on_breakout_side"))
    )
    cr = CRInput(
        cr_mode=cast(CRMode, plan.cr_mode),
        cr_tf=Timeframe(plan.cr_tf),
        cr_price_basis=cast(PriceBasis, plan.cr_price_basis),
        cr_low=plan.cr_low,
        cr_high=plan.cr_high,
        cr_start=plan.cr_start_utc if plan.cr_start_utc is not None else MISSING,
        cr_candles=plan.cr_candles if plan.cr_candles is not None else MISSING,
        note=plan.note if plan.note is not None else MISSING,
        plan_id=plan.plan_id,
    )
    if cr.cr_mode == "opening_channel" and "geometry" in snapshot:
        cr = opening_from_snapshot(cr, snapshot["geometry"]["marking"])
    return replace(
        request,
        cr=cr,
        params=params,
        side=cast(Side, plan.side),
        default_manual_start=False,
        plan_source=snapshot.get("price_source", MISSING),
        plan_source_unpinned="price_source" not in snapshot,
        start=plan.cr_start_utc if plan.cr_start_utc is not None else plan.created_at,
    )


def _events(session: Session, plan_id: str, asof: datetime) -> list[FimathePlanEvent]:
    return list(
        session.scalars(
            select(FimathePlanEvent)
            .where(FimathePlanEvent.plan_id == plan_id, FimathePlanEvent.created_at <= asof)
            .order_by(FimathePlanEvent.created_at, FimathePlanEvent.id)
        )
    )


def _current_active(
    session: Session, symbol: str, asof: datetime, side: Side | None = None
) -> list[FimathePlan]:
    event = FimathePlanEvent
    latest_event_id = (
        select(event.id)
        .where(event.plan_id == FimathePlan.plan_id, event.created_at <= asof)
        .order_by(event.created_at.desc(), event.id.desc())
        .limit(1)
        .correlate(FimathePlan)
        .scalar_subquery()
    )
    stmt = (
        select(FimathePlan)
        .outerjoin(event, event.id == latest_event_id)
        .where(
            FimathePlan.symbol == symbol,
            FimathePlan.created_at <= asof,
            or_(FimathePlan.valid_until.is_(None), FimathePlan.valid_until > asof),
            (event.status == "active") | (event.id.is_(None) & (FimathePlan.status == "active")),
        )
        .order_by(FimathePlan.created_at.desc(), event.id.desc(), FimathePlan.plan_id.desc())
    )
    if side is not None:
        stmt = stmt.where(FimathePlan.side == side)
    return list(session.scalars(stmt))


def plan_payload(
    session: Session, plan: FimathePlan, asof: datetime, *, events: Sequence[FimathePlanEvent] | None = None
) -> dict[str, Any]:
    if events is None:
        events = _events(session, plan.plan_id, asof)
    return {
        "plan_id": plan.plan_id,
        "symbol": plan.symbol,
        "price_source": plan.params_snapshot_json.get("price_source", MISSING),
        "side": plan.side,
        "status": events[-1].status if events else plan.status,
        "created_at": plan.created_at,
        "valid_until": plan.valid_until if plan.valid_until is not None else MISSING,
        "created_from": plan.created_from if plan.created_from is not None else MISSING,
        "geometry_mode": plan.geometry_mode or "zn_on_breakout_side",
        "entry_trigger_mode": plan.entry_trigger_mode,
        **plan.params_snapshot_json.get("geometry", dict.fromkeys(_GEOMETRY_FIELDS, MISSING)),
        "events": [
            {
                "created_at": event.created_at,
                "status": event.status,
                "reason": event.reason if event.reason is not None else MISSING,
                "related_plan_id": event.related_plan_id if event.related_plan_id is not None else MISSING,
            }
            for event in events
        ],
    }


def plan_is_active_at(session: Session, plan: FimathePlan, asof: datetime) -> bool:
    if plan.created_at > asof or (plan.valid_until is not None and plan.valid_until <= asof):
        return False
    events = _events(session, plan.plan_id, asof)
    return (events[-1].status if events else plan.status) == "active"


def active_plan(session: Session, symbol: str, asof: datetime, side: Side | None = None) -> dict[str, Any]:
    plans = _current_active(session, symbol, asof, side)
    return {"plan": plan_payload(session, plans[0], asof) if plans else MISSING}


def list_plans(
    session: Session, asof: datetime, start: datetime | None, end: datetime | None
) -> list[dict[str, Any]]:
    stmt = select(FimathePlan).where(FimathePlan.created_at <= min(asof, end or asof))
    if start is not None:
        stmt = stmt.where(FimathePlan.created_at >= start)
    plans = session.scalars(stmt.order_by(FimathePlan.created_at, FimathePlan.plan_id)).all()
    grouped: dict[str, list[FimathePlanEvent]] = {plan.plan_id: [] for plan in plans}
    ids = list(grouped)
    for i in range(0, len(ids), 500):
        events = (
            select(FimathePlanEvent)
            .where(FimathePlanEvent.plan_id.in_(ids[i : i + 500]), FimathePlanEvent.created_at <= asof)
            .order_by(FimathePlanEvent.created_at, FimathePlanEvent.id)
        )
        for event in session.scalars(events):
            grouped[event.plan_id].append(event)
    return [plan_payload(session, plan, asof, events=grouped[plan.plan_id]) for plan in plans]


def _check_expected_open_verdicts(
    session: Session, plan_id: str | None, expected: Sequence[str] | None
) -> None:
    if expected is None:
        return
    # Both endpoints already hold the plan lock. Always lock PLAN before VERDICT.
    # SQLite already serializes all writers with the plan lock (BEGIN IMMEDIATE).
    if dialect_name(session) == "postgresql":
        acquire_write_lock(session, VERDICT_WRITE_ADVISORY_LOCK_KEY)
    actual = open_verdict_ids_for_plan(session, plan_id) if plan_id is not None else []
    if sorted(actual) != sorted(set(expected)):
        raise ApiError(
            409, "open_verdicts_changed", "open executions on this plan changed; review before proceeding"
        )


def create_plan(
    session: Session,
    settings: Settings,
    request: ChannelRequest,
    now: datetime,
    *,
    valid_until: datetime | None,
    created_from: str | None,
    expected_open_verdict_ids: Sequence[str] | None = None,
    expected_active_plan_id: str | None = None,
) -> FimathePlan:
    valid_until = valid_until if valid_until is not None else trading_week_end(now)
    if valid_until <= now:
        raise ApiError(422, "validation_error", "valid_until must be after creation")

    plan_id = f"pln_{uuid4().hex[:28]}"
    request = replace(request, cr=replace(request.cr, plan_id=plan_id))
    active = resolve_price_source(session, settings, now)
    cr = prepare_opening(session, settings, request, now, source=active.source)
    market = load_market(session, settings, request, now, active=active)
    block, _ = calculate_channel(request, cr, market, now)
    if block["state"] == "no_cr":
        raise ApiError(422, "invalid_cr", "plan requires a valid reference channel")
    if block["side_resolved"] == MISSING:
        raise ApiError(422, "side_ambiguous", "plan needs a buy or sell side")

    side = cast(Side, block["side_resolved"])
    marking = cast(JsonObject, block["marking"])
    bounds = cast(JsonObject, block["cr"])
    manual = marking["mode"] == "manual"
    previous = _current_active(session, settings.symbol_canonical, now, side)
    if expected_active_plan_id is not None:
        current = previous[0].plan_id if previous else ""
        if current != expected_active_plan_id:
            raise ApiError(
                409, "active_plan_changed", "active plan on this side changed; review before replacing"
            )
    _check_expected_open_verdicts(
        session, previous[0].plan_id if previous else None, expected_open_verdict_ids
    )
    plan = FimathePlan(
        plan_id=plan_id,
        created_at=now,
        symbol=settings.symbol_canonical,
        side=side,
        cr_mode=marking["mode"],
        cr_tf=marking["cr_tf"],
        cr_price_basis=marking["price_basis"],
        cr_high=cr.cr_high if manual else bounds["cr_high"],
        cr_low=cr.cr_low if manual else bounds["cr_low"],
        cr_start_utc=None if manual else datetime.fromisoformat(cast(str, marking["start_utc"])),
        cr_candles=None if manual else len(cast(list[JsonValue], marking["candles_used"])),
        status="active",
        valid_until=valid_until,
        note=None if cr.note == MISSING else cr.note,
        created_from=created_from,
        geometry_mode=request.params.zn_side_mode,
        entry_trigger_mode=request.params.entry_trigger,
        params_snapshot_json=to_jsonable(
            {
                "price_source": active.source,
                "rules": snapshot_params(request.params),
                "geometry": {key: block[key] for key in _GEOMETRY_FIELDS},
            }
        ),
    )
    session.add(plan)
    session.flush()
    session.add(FimathePlanEvent(plan_id=plan_id, created_at=now, status="active"))
    for old in previous:
        session.add(
            FimathePlanEvent(
                plan_id=old.plan_id,
                created_at=now,
                status="superseded",
                related_plan_id=plan_id,
            )
        )
    session.flush()
    return plan


def close_plan(
    session: Session,
    plan_id: str,
    reason: CloseReason,
    now: datetime,
    *,
    expected_open_verdict_ids: Sequence[str] | None = None,
) -> FimathePlan:
    plan = get_plan(session, plan_id, now)
    events = _events(session, plan_id, now)
    status = events[-1].status if events else plan.status
    if status != "active":
        if status == "closed" and events and events[-1].reason == reason:
            return plan
        raise ApiError(409, "plan_not_active", "plan already has a final status")
    _check_expected_open_verdicts(session, plan_id, expected_open_verdict_ids)
    session.add(FimathePlanEvent(plan_id=plan_id, created_at=now, status="closed", reason=reason))
    session.flush()
    return plan
