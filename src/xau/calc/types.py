"""Tipos compartilhados por todos os módulos de cálculo (contrato entre fatias).

Regras:
- Todo `datetime` é *aware* em UTC.
- `Bar` representa sempre uma barra **fechada** (o filtro por `asof` acontece antes de chegar aqui).
- Valor ausente na saída JSON é a string `MISSING` ("missing"), nunca `None`/`null`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final, Literal

MISSING: Final = "missing"
Missing = Literal["missing"]


class Timeframe(StrEnum):
    M15 = "M15"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"

    @property
    def delta(self) -> timedelta:
        return _TF_DELTA[self]


_TF_DELTA: Final[dict[Timeframe, timedelta]] = {
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
}


@dataclass(frozen=True, slots=True)
class Bar:
    """Barra OHLC fechada, horário de abertura em UTC."""

    open_time_utc: datetime
    o: float
    h: float
    l: float  # noqa: E741
    c: float
    tf: Timeframe = Timeframe.M15
    tick_volume: int = 0
    spread_points: int | None = None

    def __post_init__(self) -> None:
        if self.open_time_utc.tzinfo is None or self.open_time_utc.utcoffset() != timedelta(0):
            raise ValueError("open_time_utc must be timezone-aware UTC")

    @property
    def close_time_utc(self) -> datetime:
        return self.open_time_utc + self.tf.delta


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    """Atalho para testes: datetime aware em UTC."""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)
