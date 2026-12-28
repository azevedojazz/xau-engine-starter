"""Registro de vereditos (brief §6.9): validação, coerência com o dossiê guardado e persistência append-only.

- O dossiê referenciado é lido de `dossiers` (404 `dossier_not_found` se não existir); a coerência é checada
  contra o `payload_json` **guardado** (o que o Trader viu), e o `payload_sha256` vai junto no veredito.
- O gate enviado é gravado como veio (o servidor nunca recalcula nem altera).
- `PATCH` só mexe nos campos de resultado real; correção de respostas = novo veredito com `supersedes`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.orm import Session, aliased

from xau.calc.types import MISSING
from xau.db import VERDICT_WRITE_ADVISORY_LOCK_KEY, acquire_write_lock
from xau.models import VERDICT_MUTABLE_COLUMNS, DossierRow, VerdictRow
from xau.services.gate import Answers, CoherenceError, GateConfig, GateIn, check_coherence
from xau.services.outcomes import resolve_enter_levels
from xau.timeutil import ensure_utc

Price = float | Literal["missing"] | None


def _reject_bool(v: Any) -> Any:
    if isinstance(v, bool):
        raise ValueError("boolean is not a valid number")
    return v


class CrIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    high: float = Field(allow_inf_nan=False)
    low: float = Field(allow_inf_nan=False)

    @field_validator("high", "low", mode="before")
    @classmethod
    def _no_bool(cls, v: Any) -> Any:
        return _reject_bool(v)


class VerdictIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dossier_id: str = Field(min_length=1, max_length=96)
    side: Literal["buy", "sell"]
    cr: CrIn | None = None
    zn_outer_edge: Price = None
    entry: Price = None
    stop: Price = None
    target: Price = None
    fill_price: Price = None
    target_label: Literal["T1", "T2", "other", "missing"] = "missing"
    answers: Answers
    gate: GateIn
    executed: bool = False
    notes: str = Field(default="", max_length=4000)
    override: bool = False
    supersedes: str | None = Field(default=None, max_length=32)

    @field_validator("zn_outer_edge", "entry", "stop", "target", "fill_price", mode="before")
    @classmethod
    def _no_bool(cls, v: Any) -> Any:
        return _reject_bool(v)

    @field_validator("zn_outer_edge", "entry", "stop", "target", "fill_price")
    @classmethod
    def _finite(cls, v: Price) -> Price:
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            raise ValueError("must be finite")
        return v


class VerdictPatch(BaseModel):
    """Só o resultado real do Vision (brief §6.9)."""

    model_config = ConfigDict(extra="forbid")
    executed: bool | None = None
    fill_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    close_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    closed_at: datetime | None = None
    manual_result_r: float | None = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)

    @field_validator("fill_price", "close_price", "manual_result_r", mode="before")
    @classmethod
    def _no_bool(cls, v: Any) -> Any:
        return _reject_bool(v)

    @field_validator("closed_at")
    @classmethod
    def _aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and (v.tzinfo is None or v.utcoffset() is None):
            raise ValueError("timezone offset required")
        return v


PATCHABLE_FIELDS: frozenset[str] = frozenset(VerdictPatch.model_fields)
assert frozenset(VERDICT_MUTABLE_COLUMNS) == PATCHABLE_FIELDS


class VerdictError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _price(v: Price) -> float | None:
    return v if isinstance(v, float | int) and not isinstance(v, bool) else None


def _next_id(session: Session) -> str:
    n = session.scalar(select(func.count()).select_from(VerdictRow)) or 0
    return f"ver_{n + 1:06d}"


def create_verdict(
    session: Session,
    body: VerdictIn,
    cfg: GateConfig,
    now: datetime,
    created_by: str,
) -> VerdictRow:
    acquire_write_lock(session, VERDICT_WRITE_ADVISORY_LOCK_KEY)
    dossier = session.get(DossierRow, body.dossier_id)
    if dossier is None:
        raise VerdictError(404, "dossier_not_found", f"dossier {body.dossier_id!r} not found")
    if body.supersedes is not None:
        if session.get(VerdictRow, body.supersedes) is None:
            raise VerdictError(422, "supersedes_not_found", f"verdict {body.supersedes!r} not found")
        if session.scalar(select(VerdictRow.verdict_id).where(VerdictRow.supersedes == body.supersedes)):
            raise VerdictError(409, "verdict_already_superseded", "verdict already superseded")
    try:
        overridden = check_coherence(
            answers=body.answers,
            gate=body.gate,
            side=body.side,
            override=body.override,
            notes=body.notes,
            payload=dossier.payload_json,
            cfg=cfg,
        )
    except CoherenceError as exc:
        raise VerdictError(422, exc.code, str(exc)) from exc

    entry_p, stop_p = _price(body.entry), _price(body.stop)
    fill_p = _price(body.fill_price)
    if fill_p is not None and (fill_p <= 0 or body.executed is not True):
        raise VerdictError(422, "validation_error", "fill_price must be positive and requires executed=true")
    target_p = _price(body.target)
    label: str = body.target_label
    if body.answers.action.answer == "enter":
        if (entry_p is not None and entry_p <= 0) or (stop_p is not None and stop_p <= 0):
            raise VerdictError(422, "invalid_risk", "entry and stop must be positive")
        if target_p is not None and target_p <= 0:
            raise VerdictError(422, "invalid_target", "target must be positive")
        entry_p, stop_p, target_p, label = resolve_enter_levels(
            dossier.payload_json,
            body.side,
            entry=entry_p,
            stop=stop_p,
            target=target_p,
            target_label=body.target_label,
        )
        direction = 1 if body.side == "buy" else -1
        if entry_p is None or stop_p is None or direction * (entry_p - stop_p) <= 0:
            raise VerdictError(
                422, "invalid_risk", "entry must have positive directional risk relative to stop"
            )
        if target_p is None or direction * (target_p - entry_p) <= 0:
            raise VerdictError(422, "invalid_target", "enter target must be strictly ahead of entry")

    row = VerdictRow(
        verdict_id=_next_id(session),
        created_at=now,
        dossier_id=dossier.dossier_id,
        answers_json=body.answers.normalized(),
        gate_json=body.gate.model_dump(),
        gate_version=body.gate.version,
        action=body.answers.action.answer,
        side=body.side,
        entry=entry_p,
        stop=stop_p,
        target=target_p,
        notes=body.notes,
        supersedes=body.supersedes,
        dossier_sha256=dossier.payload_sha256,
        target_label=label,
        override=body.override,
        override_rules=overridden,
        request_json=body.model_dump(mode="json"),
        created_by=created_by,
        executed=body.executed,
        fill_price=fill_p,
    )
    session.add(row)
    session.commit()
    return row


def patch_verdict(
    session: Session, verdict_id: str, patch: VerdictPatch, now: datetime | None = None
) -> VerdictRow:
    acquire_write_lock(session, VERDICT_WRITE_ADVISORY_LOCK_KEY)
    row = session.get(VerdictRow, verdict_id)
    if row is None:
        raise VerdictError(404, "verdict_not_found", f"verdict {verdict_id!r} not found")
    if session.scalar(select(VerdictRow.verdict_id).where(VerdictRow.supersedes == verdict_id)):
        raise VerdictError(409, "verdict_superseded", "cannot patch a superseded verdict")
    changes = patch.model_dump(exclude_unset=True)
    for name, value in changes.items():
        if value is None:
            raise VerdictError(422, "validation_error", f"{name}: null is not allowed")
    if patch.closed_at is not None:
        origin = row
        seen = {verdict_id}
        while origin.supersedes and origin.supersedes not in seen:
            seen.add(origin.supersedes)
            parent = session.get(VerdictRow, origin.supersedes)
            if parent is None:
                break
            origin = parent
        if not ensure_utc(origin.created_at) <= patch.closed_at <= ensure_utc(now or datetime.now(UTC)):
            raise VerdictError(422, "validation_error", "closed_at must be between original creation and now")
    fields = ("fill_price", "close_price", "closed_at", "manual_result_r")
    if changes.get("executed", row.executed) is not True and any(
        changes.get(name, getattr(row, name)) is not None for name in fields
    ):
        raise VerdictError(
            422,
            "validation_error",
            "executed must be true when fill_price, close_price, closed_at, or manual_result_r is set",
        )
    for name, value in changes.items():
        setattr(row, name, value)
    session.commit()
    return row


def _open_execution() -> ColumnElement[bool]:
    correction = aliased(VerdictRow)
    return and_(
        VerdictRow.action == "enter",
        VerdictRow.executed.is_(True),
        VerdictRow.closed_at.is_(None),
        VerdictRow.close_price.is_(None),
        VerdictRow.manual_result_r.is_(None),
        ~select(correction.verdict_id).where(correction.supersedes == VerdictRow.verdict_id).exists(),
    )


def open_verdict_ids_for_plan(session: Session, plan_id: str) -> list[str]:
    rows = session.execute(
        select(VerdictRow.verdict_id, DossierRow.payload_json)
        .join(DossierRow, VerdictRow.dossier_id == DossierRow.dossier_id)
        .where(_open_execution())
    )
    return sorted(vid for vid, payload in rows if _plan_id(payload) == plan_id)


def list_verdicts(
    session: Session,
    start: datetime | None,
    end: datetime,
    action: str | None,
    limit: int,
    order: Literal["asc", "desc"] = "asc",
    open_only: bool = False,
) -> list[VerdictRow]:
    stmt = select(VerdictRow).where(VerdictRow.created_at <= end)
    if start is not None:
        stmt = stmt.where(VerdictRow.created_at >= start)
    if action is not None:
        stmt = stmt.where(VerdictRow.action == action)
    if open_only:
        stmt = stmt.where(_open_execution())
    if order == "desc":
        stmt = stmt.order_by(VerdictRow.created_at.desc(), VerdictRow.verdict_id.desc())
    else:
        stmt = stmt.order_by(VerdictRow.created_at, VerdictRow.verdict_id)
    return list(session.scalars(stmt.limit(limit)))


def superseded_by(session: Session, ids: Sequence[str]) -> dict[str, list[str]]:
    if not ids:
        return {}
    out: dict[str, list[str]] = {}
    rows = session.execute(
        select(VerdictRow.supersedes, VerdictRow.verdict_id)
        .where(VerdictRow.supersedes.in_(list(ids)))
        .order_by(VerdictRow.verdict_id)
    )
    for old, new in rows:
        out.setdefault(str(old), []).append(str(new))
    return out


def _plan_id(payload: dict[str, Any]) -> str:
    fimathe = payload.get("fimathe")
    marking = fimathe.get("marking") if isinstance(fimathe, dict) else None
    plan_id = marking.get("plan_id") if isinstance(marking, dict) else None
    return plan_id if isinstance(plan_id, str) and plan_id else MISSING


def _price_source(payload: dict[str, Any]) -> str:
    instrument = payload.get("instrument")
    source = payload.get("price_source") or (
        instrument.get("price_source") if isinstance(instrument, dict) else None
    )
    return source if isinstance(source, str) and source.strip() else MISSING


def plan_ids_by_dossier(session: Session, dossier_ids: Sequence[str]) -> dict[str, Any]:
    return _dossier_fields(session, dossier_ids, _plan_id)


def price_sources_by_dossier(session: Session, dossier_ids: Sequence[str]) -> dict[str, Any]:
    return _dossier_fields(session, dossier_ids, _price_source)


def _dossier_fields(
    session: Session, dossier_ids: Sequence[str], extract: Callable[[dict[str, Any]], str]
) -> dict[str, Any]:
    if not dossier_ids:
        return {}
    rows = session.execute(
        select(DossierRow.dossier_id, DossierRow.payload_json).where(
            DossierRow.dossier_id.in_(list(dict.fromkeys(dossier_ids)))
        )
    )
    return {dossier_id: extract(payload) for dossier_id, payload in rows}


def _m(v: Any) -> Any:
    return MISSING if v is None else v


def verdict_out(
    row: VerdictRow, superseded: Sequence[str] = (), plan_id: Any = MISSING, price_source: Any = MISSING
) -> dict[str, Any]:
    return {
        "verdict_id": row.verdict_id,
        "created_at": row.created_at,
        "created_by": _m(row.created_by),
        "dossier_id": row.dossier_id,
        "plan_id": _m(plan_id),
        "price_source": _m(price_source),
        "dossier_sha256": _m(row.dossier_sha256),
        "side": _m(row.side),
        "action": row.action,
        "answers": row.answers_json,
        "gate": row.gate_json,
        "gate_version": row.gate_version,
        "entry": _m(row.entry),
        "stop": _m(row.stop),
        "target": _m(row.target),
        "target_label": _m(row.target_label),
        "notes": row.notes or "",
        "override": bool(row.override),
        "override_rules": list(row.override_rules or []),
        "supersedes": _m(row.supersedes),
        "superseded_by": list(superseded),
        "executed": _m(row.executed),
        "fill_price": _m(row.fill_price),
        "close_price": _m(row.close_price),
        "closed_at": _m(row.closed_at),
        "manual_result_r": _m(row.manual_result_r),
    }
