from collections.abc import Sequence
from typing import Literal

from xau.calc.types import MISSING, Bar, Missing


def rvol_series(bars: Sequence[Bar], period: int = 20) -> list[float | None]:
    if period < 1:
        raise ValueError("period must be positive")
    total = 0
    result: list[float | None] = []
    for i, bar in enumerate(bars):
        total += bar.tick_volume
        if i >= period:
            total -= bars[i - period].tick_volume
        result.append(bar.tick_volume / (total / period) if i + 1 >= period and total > 0 else None)
    return result


def volume_regime(value: float | Missing) -> Literal["low", "normal", "high"] | Missing:
    if value == MISSING:
        return MISSING
    if value < 0.75:
        return "low"
    return "high" if value > 1.30 else "normal"


def volume_state(bars: Sequence[Bar], period: int = 20) -> dict[str, object]:
    window = bars[-period:]
    series = rvol_series(window, period)
    ratio = series[-1] if series else None
    return {
        "tick_volume": bars[-1].tick_volume if bars else MISSING,
        "sma_20": round(sum(b.tick_volume for b in window) / period, 4) if ratio is not None else MISSING,
        "rvol_20": round(ratio, 4) if ratio is not None else MISSING,
        "volume_regime": volume_regime(ratio if ratio is not None else MISSING),
    }
