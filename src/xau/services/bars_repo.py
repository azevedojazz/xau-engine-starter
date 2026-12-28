"""Leitura de barras e cotações do banco, com filtro anti look-ahead, e detecção de lacunas.

- `load_closed_bars`: só barras com `open_time + tf <= asof` (a barra em formação nunca entra).
- `latest_quote`: última cotação com `time_utc <= asof` e idade ≤ `max_age`.
- `detect_gaps`: lacuna = horário esperado sem barra **em horário de mercado** (fim de semana e pausa
  diária não
  são lacunas; ver `xau.timeutil`). Feriados aparecem como lacuna (não modelados).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby, islice
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from xau.calc.types import Bar, Timeframe
from xau.models import BarRow, QuoteRow
from xau.timeutil import ensure_utc, slot_has_market

if TYPE_CHECKING:
    from xau.services.ingest import IncomingBar

DEFAULT_PRICE_SOURCE = "mt5_push"


@dataclass(frozen=True, slots=True)
class Gap:
    """Barras ausentes entre duas barras presentes (horários de abertura em UTC, inclusive)."""

    from_utc: datetime
    to_utc: datetime
    missing_bars: int

    def as_dict(self) -> dict[str, object]:
        return {"from_utc": self.from_utc, "to_utc": self.to_utc, "missing_bars": self.missing_bars}


@dataclass(frozen=True, slots=True)
class QuoteSnapshot:
    time_utc: datetime
    bid: float
    ask: float
    source: str

    @property
    def spread(self) -> float:
        return round(self.ask - self.bid, 10)


def row_to_bar(row: BarRow) -> Bar:
    return Bar(
        open_time_utc=row.open_time_utc,
        o=row.o,
        h=row.h,
        l=row.l,
        c=row.c,
        tf=Timeframe(row.tf),
        tick_volume=row.tick_volume,
        spread_points=row.spread_points,
    )


def load_closed_bars(
    session: Session,
    symbol: str,
    tf: Timeframe,
    asof_utc: datetime,
    *,
    limit: int | None = None,
    since: datetime | None = None,
    source: str = DEFAULT_PRICE_SOURCE,
) -> list[Bar]:
    """Barras fechadas até `asof_utc`, em ordem crescente.

    `limit` = as N mais recentes; `since` = abertura ≥ `since`. Os dois podem ser combinados.
    """
    return [
        row_to_bar(row)
        for row in load_closed_bar_rows(
            session, symbol, tf, asof_utc, limit=limit, since=since, source=source
        )
    ]


def _flat_price(bar: BarRow | IncomingBar) -> float | None:
    if bar.tick_volume == 0 and bar.o == bar.h == bar.l == bar.c:
        return bar.c
    return None


def drop_synthetic_flat_runs[T: (BarRow, IncomingBar)](
    bars: Iterable[T], *, presorted: bool = False
) -> Iterator[T]:
    """Ordena lotes em memória ou percorre páginas já ordenadas em qualquer direção."""
    if not presorted:
        bars = sorted(bars, key=lambda b: b.open_time_utc if isinstance(b, BarRow) else b.open_time_server)
    for price, group in groupby(bars, _flat_price):
        if price is None:
            yield from group
        else:
            sample = list(islice(group, 2))
            if len(sample) == 1:
                yield sample[0]


def load_closed_bar_rows(
    session: Session,
    symbol: str,
    tf: Timeframe,
    asof_utc: datetime,
    *,
    limit: int | None = None,
    since: datetime | None = None,
    source: str = DEFAULT_PRICE_SOURCE,
) -> list[BarRow]:
    """Mesma seleção de barras, com metadados do lote para auditoria."""
    if limit is not None and limit <= 0:
        return []
    last_open = ensure_utc(asof_utc) - tf.delta
    stmt = select(BarRow).where(
        BarRow.symbol == symbol,
        BarRow.tf == tf.value,
        BarRow.source == source,
        BarRow.open_time_utc <= last_open,
    )
    stmt = stmt.order_by(BarRow.open_time_utc.desc())
    if source == "twelvedata":
        start = ensure_utc(since) if since is not None else None
        batch_size = max((limit or 0) + 250, 500)

        def market_rows() -> Iterator[BarRow]:
            page = stmt
            while True:
                batch = list(session.scalars(page.limit(batch_size)))
                for row in batch:
                    if slot_has_market(row.open_time_utc, tf.delta):
                        yield row
                        # Uma barra anterior ao início permite detectar uma sequência cortada.
                        if start is not None and row.open_time_utc < start:
                            return
                if len(batch) < batch_size:
                    return
                cursor = batch[-1].open_time_utc
                page = stmt.where(BarRow.open_time_utc < cursor)

        filtered = drop_synthetic_flat_runs(market_rows(), presorted=True)
        rows = list(islice((r for r in filtered if start is None or r.open_time_utc >= start), limit))
    else:
        if since is not None:
            stmt = stmt.where(BarRow.open_time_utc >= ensure_utc(since))
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = list(session.scalars(stmt))
    rows.reverse()
    return rows


def latest_quote(
    session: Session,
    symbol: str,
    asof_utc: datetime,
    max_age: timedelta,
    *,
    source: str = DEFAULT_PRICE_SOURCE,
) -> QuoteSnapshot | None:
    """Cotação mais recente com `asof - max_age <= time_utc <= asof`; `None` se não houver (vira
    "missing")."""
    asof = ensure_utc(asof_utc)
    stmt = (
        select(QuoteRow)
        .where(
            QuoteRow.symbol == symbol,
            QuoteRow.source == source,
            QuoteRow.time_utc <= asof,
            QuoteRow.time_utc >= asof - max_age,
            QuoteRow.received_at <= asof,
        )
        .order_by(QuoteRow.time_utc.desc())
        .limit(1)
    )
    row = session.scalars(stmt).first()
    if row is None:
        return None
    return QuoteSnapshot(time_utc=row.time_utc, bid=row.bid, ask=row.ask, source=row.source)


def detect_gaps(bars: Sequence[Bar], tf: Timeframe) -> list[Gap]:
    """Lacunas entre barras consecutivas (ordenadas por horário), ignorando horários sem mercado."""
    gaps: list[Gap] = []
    step = tf.delta
    for prev, nxt in zip(bars, bars[1:], strict=False):
        t = prev.open_time_utc + step
        first: datetime | None = None
        last: datetime | None = None
        count = 0
        while t < nxt.open_time_utc:
            if slot_has_market(t, step):
                if first is None:
                    first = t
                last = t
                count += 1
            elif first is not None and last is not None:
                gaps.append(Gap(first, last, count))
                first, last, count = None, None, 0
            t += step
        if first is not None and last is not None:
            gaps.append(Gap(first, last, count))
    return gaps
