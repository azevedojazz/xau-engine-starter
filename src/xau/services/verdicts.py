"""Registro de vereditos (brief §6.9): validação, coerência com o dossiê guardado e persistência append-only.

- O dossiê referenciado é lido de `dossiers` (404 `dossier_not_found` se não existir); a coerência é checada
  contra o `payload_json` **guardado** (o que o Trader viu), e o `payload_sha256` vai junto no veredito.
- O gate enviado é gravado como veio (o servidor nunca recalcula nem altera).
- `PATCH` só mexe nos campos de resultado real; correção de respostas = novo veredito com `supersedes`.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from xau.calc.types import MISSING
from xau.db import VERDICT_WRITE_ADVISORY_LOCK_KEY, acquire_write_lock
from xau.models import VERDICT_MUTABLE_COLUMNS, DossierRow, VerdictRow
from xau.services.gate import Answers, CoherenceError, GateConfig, GateIn, check_coherence

Price = float | Literal["missing"] | None


class CrIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    high: float = Field(allow_inf_nan=False)
    low: float = Field(allow_inf_nan=False)


class VerdictIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dossier_id: str = Field(min_length=1, max_length=96)
    side: Literal["buy", "sell"]
    cr: CrIn | None = None
    zn_outer_edge: Price = None
    entry: Price = None
    stop: Price = None
    target: Price = None
    target_label: Literal["T1", "T2", "other", "missing"] = "missing"
    answers: Answers
    gate: GateIn
    executed: bool = False
    notes: str = Field(default="", max_length=4000)
    override: bool = False
    supersedes: str | None = Field(default=None, max_length=32)

    @field_validator("zn_outer_edge", "entry", "stop", "target")
    @classmethod
    def _finite(cls, v: Price) -> Price:
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            raise ValueError("must be finite")
        return v


class VerdictPatch(BaseModel):
    """Só o resultado real do Vision (brief §6.9)."""

    model_config = ConfigDict(extra="forbid")
    executed: bool | None = None
    fill_price: float | None = Field(default=None, allow_inf_nan=False)
    close_price: float | None = Field(default=None, allow_inf_nan=False)
    closed_at: datetime | None = None
    manual_result_r: float | None = Field(default=None, allow_inf_nan=False)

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

    row = VerdictRow(
        verdict_id=_next_id(session),
        created_at=now,
        dossier_id=dossier.dossier_id,
        answers_json=body.answers.normalized(),
        gate_json=body.gate.model_dump(),
        gate_version=body.gate.version,
        action=body.answers.action.answer,
        side=body.side,
        entry=_price(body.entry),
        stop=_price(body.stop),
        target=_price(body.target),
        notes=body.notes,
        supersedes=body.supersedes,
        dossier_sha256=dossier.payload_sha256,
        target_label=body.target_label,
        override=body.override,
        override_rules=overridden,
        request_json=body.model_dump(mode="json"),
        created_by=created_by,
        executed=body.executed,
    )
    session.add(row)
    session.commit()
    return row


def patch_verdict(session: Session, verdict_id: str, patch: VerdictPatch) -> VerdictRow:
    row = session.get(VerdictRow, verdict_id)
    if row is None:
        raise VerdictError(404, "verdict_not_found", f"verdict {verdict_id!r} not found")
    for name, value in patch.model_dump(exclude_unset=True).items():
        if value is None:
            raise VerdictError(422, "validation_error", f"{name}: null is not allowed")
        setattr(row, name, value)
    session.commit()
    return row


def list_verdicts(
    session: Session,
    start: datetime,
    end: datetime,
    action: str | None,
    limit: int,
    order: Literal["asc", "desc"] = "asc",
) -> list[VerdictRow]:
    stmt = select(VerdictRow).where(VerdictRow.created_at >= start, VerdictRow.created_at <= end)
    if action is not None:
        stmt = stmt.where(VerdictRow.action == action)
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


def _m(v: Any) -> Any:
    return MISSING if v is None else v


def verdict_out(row: VerdictRow, superseded: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "verdict_id": row.verdict_id,
        "created_at": row.created_at,
        "created_by": _m(row.created_by),
        "dossier_id": row.dossier_id,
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
