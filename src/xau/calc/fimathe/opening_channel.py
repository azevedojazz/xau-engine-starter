"""Canal de abertura com auditoria do offset medido de cada vela."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal

from xau.calc.types import MISSING, Bar, Missing, Timeframe

from .channel import Channel, PriceScale, build_channel, prepare_bars
from .result import JsonObject, JsonValue, aware_utc, utc_text

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class StartNotAligned(ValueError):
    """O instante informado fica entre duas aberturas do timeframe."""


@dataclass(frozen=True, slots=True)
class OpeningChannel:
    channel: Channel | Missing = MISSING
    start: datetime | Missing = MISSING
    start_server_time: str = MISSING
    available_at: datetime | Missing = MISSING
    candles_used: tuple[JsonObject, ...] = ()


def _server_time(open_utc: datetime, offsets: Mapping[datetime, int]) -> str:
    if open_utc not in offsets:
        return MISSING
    tz = timezone(timedelta(minutes=offsets[open_utc]))
    return open_utc.astimezone(tz).isoformat()


def opening_channel(
    bars: Sequence[Bar],
    *,
    start: datetime | Missing,
    tf: Timeframe,
    count: int,
    basis: Literal["wick", "body"],
    offsets: Mapping[datetime, int],
    asof: datetime,
    scale: PriceScale,
) -> OpeningChannel:
    if start == MISSING:
        return OpeningChannel()
    start = aware_utc(start)
    if (start - _EPOCH + timedelta(minutes=offsets.get(start, 0))) % tf.delta:
        raise StartNotAligned("start_not_aligned")
    if count < 1:
        raise ValueError("cr_candles must be positive")

    end = start + count * tf.delta
    relevant = [bar for bar in bars if start <= bar.open_time_utc < end]
    by_open = {row.bar.open_time_utc: row for row in prepare_bars(relevant, tf, asof, scale)}
    start_server_time = _server_time(start, offsets) if start in by_open else MISSING
    expected = [start + index * tf.delta for index in range(count)]
    rows = [by_open[instant] for instant in expected if instant in by_open]
    candles = tuple(
        {
            "open_utc": utc_text(row.bar.open_time_utc),
            "open_server_time": _server_time(row.bar.open_time_utc, offsets),
            **row.to_dict(scale),
        }
        for row in rows
    )
    if len(rows) != count:
        return OpeningChannel(start=start, start_server_time=start_server_time, candles_used=candles)
    if basis == "wick":
        channel = build_channel(min(row.l for row in rows), max(row.h for row in rows))
    else:
        channel = build_channel(
            min(min(row.o, row.c) for row in rows),
            max(max(row.o, row.c) for row in rows),
        )
    return OpeningChannel(channel, start, start_server_time, end, candles)


def marking(
    opening: OpeningChannel,
    *,
    tf: Timeframe,
    basis: str,
    mode: str,
    note: str,
    plan_id: str,
) -> JsonObject:
    candles: list[JsonValue] = list(opening.candles_used)
    return {
        "mode": mode,
        "cr_tf": tf.value,
        "price_basis": basis,
        "source": "vision_input" if mode == "manual" else "opening_channel",
        "plan_id": plan_id,
        "start_utc": utc_text(opening.start),
        "start_server_time": opening.start_server_time,
        "candles_used": candles,
        "notes": note,
    }
