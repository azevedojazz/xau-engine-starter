"""Parâmetros de query comuns (fatia E)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from fastapi import Request

from xau.jsonutil import ApiError
from xau.timeutil import bounded_utc


def _reject_bool(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("boolean is not a valid number")
    return value


def checked_time(dt: datetime) -> datetime:
    try:
        return bounded_utc(dt)
    except ValueError as exc:
        raise ApiError(422, "validation_error", str(exc)) from exc


def resolve_asof(request: Request, asof: datetime | None, name: str = "asof") -> datetime:
    """`asof` com fuso obrigatório; ausente = agora; no futuro = agora (não existe dado do futuro)."""
    now: datetime = request.app.state.clock()
    if asof is None:
        return now
    if asof.tzinfo is None or asof.utcoffset() is None:
        raise ApiError(
            422, "validation_error", f"query.{name}: timezone offset required (e.g. 2026-12-10T20:00:00Z)"
        )
    return min(checked_time(asof), now)


def split_list(values: Sequence[str] | None) -> list[str]:
    """Aceita `?x=a&x=b` e `?x=a,b`."""
    out: list[str] = []
    for v in values or []:
        out.extend(p.strip() for p in v.split(",") if p.strip())
    return out
