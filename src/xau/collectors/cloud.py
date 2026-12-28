"""Persistência comum dos feeds de preço, sem manter transações durante o HTTP."""

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from time import perf_counter

from sqlalchemy.orm import Session, sessionmaker

from xau.calc.types import Timeframe
from xau.services.ingest import IncomingBar, ingest_bars
from xau.services.price_source import latest_m15_close, m15_is_stale
from xau.services.source_status import mark_error, mark_ok
from xau.settings import Settings
from xau.timeutil import is_market_open

type Factory = sessionmaker[Session]
type Clock = Callable[[], datetime]


def record_failure(factory: Factory, key: str, now: datetime) -> None:
    # Nunca propague texto de exceções, inclusive erros de validação do provedor.
    with suppress(Exception), factory.begin() as session:
        mark_error(session, key, now, "provider request or data error", stale=True)


def collect_bars(
    factory: Factory,
    settings: Settings,
    clock: Clock,
    source: str,
    fetch: Callable[[Timeframe, datetime], list[IncomingBar]],
) -> bool:
    key = f"price.{source}"
    started = perf_counter()
    ok = True
    for tf in (Timeframe.M15, Timeframe.H1, Timeframe.H4, Timeframe.D1):
        req_at = clock()
        try:
            try:
                bars = fetch(tf, req_at)
            finally:
                received_at = clock()
            bars.sort(key=lambda bar: bar.open_time_server)
            with factory.begin() as session:
                result = ingest_bars(
                    session,
                    symbol=settings.symbol_canonical,
                    source=source,
                    tf=tf,
                    server_utc_offset_min=0,
                    bars=bars,
                    now=received_at,
                )
                if not result.valid:
                    if not is_market_open(received_at):
                        if tf == Timeframe.M15:
                            close = latest_m15_close(session, settings.symbol_canonical, source, received_at)
                            if not m15_is_stale(close, received_at, settings):
                                latency = int((perf_counter() - started) * 1000)
                                mark_ok(session, key, received_at, 0, latency)
                                continue
                        else:
                            continue
                    raise ValueError("no closed bars")
                if tf == Timeframe.M15:
                    close = latest_m15_close(session, settings.symbol_canonical, source, received_at)
                    if m15_is_stale(close, received_at, settings):
                        mark_error(session, key, received_at, "stale M15 bars", stale=True)
                        return False
                    latency = int((perf_counter() - started) * 1000)
                    mark_ok(session, key, received_at, result.valid, latency)
        except Exception:
            if tf == Timeframe.M15:
                record_failure(factory, key, received_at)
                return False
            ok = False
            with suppress(Exception), factory.begin() as session:
                mark_error(session, key, received_at, f"{tf.value} unavailable")
    return ok
