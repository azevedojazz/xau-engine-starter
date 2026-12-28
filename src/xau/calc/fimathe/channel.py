"""Canal de referência, escala de preços e diagnóstico de bordas."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from xau.calc.types import MISSING, Bar, Missing, Timeframe

from .params import CRMode, PriceBasis
from .result import JsonObject, rounded

type Side = Literal["buy", "sell"]
type SideRequest = Literal["buy", "sell", "auto"]
type TrendState = Literal["up", "down", "range"]


@dataclass(frozen=True, slots=True)
class CRInput:
    """Marcação manual ou canal de abertura, inclusive a partir de um plano salvo.

    `bars` permite fornecer barras separadas de `cr_tf` para o canal de abertura.
    `server_utc_offsets` é indexado pelo horário UTC de abertura de cada barra.
    """

    cr_mode: CRMode | Missing = MISSING
    cr_high: float | Missing = MISSING
    cr_low: float | Missing = MISSING
    cr_tf: Timeframe | Missing = MISSING
    cr_price_basis: PriceBasis | Missing = MISSING
    note: str = MISSING
    plan_id: str = MISSING
    cr_start: datetime | Missing = MISSING
    cr_candles: int | Missing = MISSING
    bars: Sequence[Bar] | Missing = MISSING
    server_utc_offsets: Mapping[datetime, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PriceScale:
    point: Decimal
    digits: int

    def snap(self, value: Decimal) -> Decimal:
        ticks = (value / self.point).to_integral_value(rounding=ROUND_HALF_UP)
        return ticks * self.point

    def display_price(self, value: Decimal) -> Decimal:
        return value.quantize(Decimal(1).scaleb(-self.digits), rounding=ROUND_HALF_UP)

    def read(self, value: float | Missing) -> Decimal | Missing:
        if value == MISSING:
            return MISSING
        price = Decimal(str(value))
        return self.snap(price) if price.is_finite() and price.copy_abs() <= Decimal("1e12") else MISSING

    def output(self, value: Decimal | Missing) -> float | Missing:
        return rounded(value, self.digits)


@dataclass(frozen=True, slots=True)
class Channel:
    low: Decimal
    high: Decimal

    @property
    def size(self) -> Decimal:
        return self.high - self.low

    @property
    def mid(self) -> Decimal:
        return (self.high + self.low) / 2

    def contains(self, price: Decimal) -> bool:
        return self.low <= price <= self.high


@dataclass(frozen=True, slots=True)
class PriceBar:
    bar: Bar
    o: Decimal
    h: Decimal
    l: Decimal  # noqa: E741
    c: Decimal

    def to_dict(self, scale: PriceScale) -> JsonObject:
        return {
            "o": scale.output(self.o),
            "h": scale.output(self.h),
            "l": scale.output(self.l),
            "c": scale.output(self.c),
        }


def prepare_bars(bars: Sequence[Bar], tf: Timeframe, asof: datetime, scale: PriceScale) -> list[PriceBar]:
    eligible = sorted(
        (bar for bar in bars if bar.tf == tf and bar.close_time_utc <= asof),
        key=lambda bar: bar.open_time_utc,
    )
    prepared = []
    for bar in eligible:
        opening, high, low, close = (scale.read(price) for price in (bar.o, bar.h, bar.l, bar.c))
        if opening != MISSING and high != MISSING and low != MISSING and close != MISSING:
            prepared.append(PriceBar(bar, opening, high, low, close))
    return prepared


def build_channel(low: Decimal | Missing, high: Decimal | Missing) -> Channel | Missing:
    if low == MISSING or high == MISSING or low <= 0 or high <= low:
        return MISSING
    return Channel(low, high)


def resolve_side(requested: SideRequest, midpoint: Decimal, close: Decimal | Missing) -> Side | Missing:
    if requested != "auto":
        return requested
    if close == MISSING:
        return MISSING
    if close == midpoint:
        return MISSING
    return "buy" if close > midpoint else "sell"


def touches(
    bars: Sequence[PriceBar],
    channel: Channel,
    tolerance: Decimal,
    asof: datetime,
    lookback_days: int,
) -> tuple[int, int]:
    start = asof - timedelta(days=lookback_days)
    highs = lows = 0
    previous_high = previous_low = start - 2 * Timeframe.M15.delta
    for row in bars:
        time = row.bar.close_time_utc
        if time < start:
            continue
        if abs(row.h - channel.high) <= tolerance and channel.low <= row.c < channel.high:
            highs += time - previous_high != Timeframe.M15.delta
            previous_high = time
        if abs(row.l - channel.low) <= tolerance and channel.low < row.c <= channel.high:
            lows += time - previous_low != Timeframe.M15.delta
            previous_low = time
    return highs, lows


def h1_alignment(side: Side | Missing, trend: TrendState | Missing) -> str:
    if side == MISSING or trend == MISSING:
        return MISSING
    if trend == "range":
        return "neutral"
    return "aligned" if (side == "buy") == (trend == "up") else "against"
