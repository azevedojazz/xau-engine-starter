from collections.abc import Sequence
from itertools import islice
from statistics import fmean
from typing import Literal

from xau.calc.types import MISSING, Bar, Missing


def atr_ratio_20(atr_values: Sequence[float | None], period: int = 20) -> float | Missing:
    if period < 1:
        raise ValueError("period must be positive")
    if not atr_values or atr_values[-1] is None:
        return MISSING
    window = list(islice((v for v in reversed(atr_values) if v is not None), period))
    if len(window) < period:
        return MISSING
    mean = fmean(window)
    return round(window[0] / mean, 4) if mean > 0 else MISSING


def volatility_regime(ratio: float | Missing) -> Literal["compressed", "normal", "expanding"] | Missing:
    if ratio == MISSING:
        return MISSING
    if ratio < 0.80:
        return "compressed"
    return "expanding" if ratio > 1.25 else "normal"


def trigger_body_to_atr(bar: Bar | None, atr_value: float | Missing) -> float | Missing:
    if bar is None or atr_value == MISSING or atr_value <= 0:
        return MISSING
    return round(abs(bar.c - bar.o) / atr_value, 4)
