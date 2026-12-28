"""Ingestão de barras e cotações (brief §6.8 e §6.8b).

O cliente manda o horário **do servidor** da corretora e o `server_utc_offset_min` medido **por lote**; aqui o
horário vira UTC e o offset fica gravado em cada barra. Só barras fechadas entram (relógio injetável).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from xau.calc.types import Timeframe
from xau.db import INGEST_WRITE_ADVISORY_LOCK_KEY, acquire_write_lock
from xau.models import BarRow, QuoteRow
from xau.services.bars_repo import Gap, detect_gaps, load_closed_bars
from xau.timeutil import MAX_UTC, MIN_UTC, server_to_utc

MIN_PRICE = 0.005
MAX_PRICE = 1e12
MAX_INT32 = 2_147_483_647
QUOTE_RETENTION = timedelta(days=7)
QUOTE_MAX_FUTURE = timedelta(seconds=60)

# alinhamento no horário do servidor (as barras do MT5 abrem em múltiplos do tf no relógio do servidor)
_ALIGN: dict[Timeframe, tuple[int, int]] = {
    Timeframe.M15: (1, 15),  # (passo em horas, passo em minutos)
    Timeframe.H1: (1, 60),
    Timeframe.H4: (4, 60),
    Timeframe.D1: (24, 60),
}


@dataclass(frozen=True, slots=True)
class IncomingBar:
    open_time_server: str
    o: float
    h: float
    l: float  # noqa: E741
    c: float
    tick_volume: int = 0
    spread_points: int | None = None


@dataclass(slots=True)
class IngestResult:
    accepted: int = 0
    updated: int = 0
    duplicates: int = 0
    rejected: list[dict[str, Any]] = field(default_factory=list)
    gaps_detected: list[Gap] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "updated": self.updated,
            "duplicates": self.duplicates,
            "rejected": self.rejected,
            "gaps_detected": [g.as_dict() for g in self.gaps_detected],
        }

    @property
    def valid(self) -> int:
        return self.accepted + self.updated + self.duplicates


def parse_server_time(raw: str) -> datetime:
    """`"2026-12-10 22:30:00"` (ou com `T`) → datetime ingênuo do servidor. Offset no texto é recusado."""
    dt = datetime.fromisoformat(raw.strip())
    if dt.tzinfo is not None:
        raise ValueError("server time must not carry an offset; send server_utc_offset_min")
    # O limite exato é aplicado por server_to_utc após descontar o offset do lote.
    earliest = MIN_UTC.replace(tzinfo=None) - timedelta(hours=12)
    latest = MAX_UTC.replace(tzinfo=None) + timedelta(hours=14)
    if not earliest <= dt <= latest:
        raise ValueError("invalid server time")
    return dt


def is_aligned(server_dt: datetime, tf: Timeframe) -> bool:
    hours_step, minutes_step = _ALIGN[tf]
    if server_dt.second or server_dt.microsecond:
        return False
    if minutes_step < 60:
        return server_dt.minute % minutes_step == 0
    return server_dt.minute == 0 and server_dt.hour % hours_step == 0


def validate_ohlc(b: IncomingBar) -> str | None:
    prices = (b.o, b.h, b.l, b.c)
    if any(not math.isfinite(p) or p > MAX_PRICE for p in prices):
        return "invalid_price"
    if any(p < MIN_PRICE for p in prices):
        return "non_positive_price"
    if b.h < max(b.o, b.c) or b.l > min(b.o, b.c) or b.h < b.l:
        return "invalid_ohlc"
    if not 0 <= b.tick_volume <= MAX_INT32 or (
        b.spread_points is not None and not 0 <= b.spread_points <= MAX_INT32
    ):
        return "invalid_volume_or_spread"
    return None


def ingest_bars(
    session: Session,
    *,
    symbol: str,
    source: str,
    tf: Timeframe,
    server_utc_offset_min: int,
    bars: Sequence[IncomingBar],
    now: datetime,
) -> IngestResult:
    """Valida, converte para UTC e faz upsert idempotente. Não faz commit."""
    result = IngestResult()
    valid: list[tuple[datetime, IncomingBar]] = []
    prev_utc: datetime | None = None
    for i, b in enumerate(bars):
        try:
            server_dt = parse_server_time(b.open_time_server)
            open_utc = server_to_utc(server_dt, server_utc_offset_min)
        except ValueError:
            result.rejected.append({"index": i, "reason": "invalid_time"})
            continue
        if not is_aligned(server_dt, tf):
            result.rejected.append({"index": i, "reason": "misaligned_time"})
            continue
        if prev_utc is not None and open_utc <= prev_utc:
            result.rejected.append({"index": i, "reason": "non_monotonic"})
            continue
        prev_utc = open_utc
        reason = validate_ohlc(b)
        if reason is None and open_utc + tf.delta > now:
            reason = "bar_not_closed"
        if reason is not None:
            result.rejected.append({"index": i, "reason": reason})
            continue
        valid.append((open_utc, b))

    if not valid:
        return result

    acquire_write_lock(session, INGEST_WRITE_ADVISORY_LOCK_KEY)
    first, last = valid[0][0], valid[-1][0]
    existing = {
        r.open_time_utc: r
        for r in session.scalars(
            select(BarRow).where(
                BarRow.symbol == symbol,
                BarRow.tf == tf.value,
                BarRow.source == source,
                BarRow.open_time_utc >= first,
                BarRow.open_time_utc <= last,
            )
        )
    }
    for open_utc, b in valid:
        row = existing.get(open_utc)
        values = {
            "o": b.o,
            "h": b.h,
            "l": b.l,
            "c": b.c,
            "tick_volume": b.tick_volume,
            "spread_points": b.spread_points,
            "server_offset_min": server_utc_offset_min,
        }
        if row is None:
            session.add(
                BarRow(
                    symbol=symbol,
                    tf=tf.value,
                    open_time_utc=open_utc,
                    source=source,
                    ingested_at=now,
                    **values,
                )
            )
            result.accepted += 1
        elif all(getattr(row, k) == v for k, v in values.items()):
            result.duplicates += 1
        else:
            for k, v in values.items():
                setattr(row, k, v)
            row.ingested_at = now
            result.updated += 1
    session.flush()

    stored = load_closed_bars(session, symbol, tf, last + tf.delta, since=first, source=source)
    result.gaps_detected = detect_gaps(stored, tf)
    return result


@dataclass(frozen=True, slots=True)
class QuoteResult:
    stored: bool
    time_utc: datetime
    spread: float


class QuoteRejected(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ingest_quote(
    session: Session,
    *,
    symbol: str,
    source: str,
    time_server: str,
    server_utc_offset_min: int,
    bid: float,
    ask: float,
    now: datetime,
) -> QuoteResult:
    """Grava uma cotação (idempotente por `(symbol, source, time_utc)`) e poda as antigas. Não faz commit."""
    try:
        time_utc = server_to_utc(parse_server_time(time_server), server_utc_offset_min)
    except ValueError as exc:
        raise QuoteRejected(
            "invalid_time", "time_server must be 'YYYY-MM-DD HH:MM:SS' (server clock)"
        ) from exc
    if not (math.isfinite(bid) and math.isfinite(ask)) or bid < MIN_PRICE or ask < MIN_PRICE:
        raise QuoteRejected("invalid_price", f"bid and ask must be finite and >= {MIN_PRICE}")
    if bid > MAX_PRICE or ask > MAX_PRICE:
        raise QuoteRejected("invalid_price", "price exceeds operational limit")
    if ask < bid:
        raise QuoteRejected("invalid_price", "ask must be >= bid")
    if time_utc > now + QUOTE_MAX_FUTURE:
        raise QuoteRejected("quote_in_future", "quote time is in the future; check server_utc_offset_min")
    if time_utc < now - QUOTE_RETENTION:
        raise QuoteRejected("quote_too_old", "quote time is older than retention window")

    acquire_write_lock(session, INGEST_WRITE_ADVISORY_LOCK_KEY)
    exists = session.scalars(
        select(QuoteRow.id).where(
            QuoteRow.symbol == symbol, QuoteRow.source == source, QuoteRow.time_utc == time_utc
        )
    ).first()
    if exists is None:
        session.add(
            QuoteRow(
                symbol=symbol,
                source=source,
                time_utc=time_utc,
                bid=bid,
                ask=ask,
                server_offset_min=server_utc_offset_min,
                received_at=now,
            )
        )
    session.execute(
        delete(QuoteRow).where(QuoteRow.symbol == symbol, QuoteRow.time_utc < now - QUOTE_RETENTION)
    )
    session.flush()
    return QuoteResult(stored=exists is None, time_utc=time_utc, spread=round(ask - bid, 10))
