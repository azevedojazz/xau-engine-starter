from collections.abc import Sequence
from itertools import pairwise
from math import fsum

from xau.calc.types import MISSING, Bar


def session_vwap(bars: Sequence[Bar]) -> dict[str, object]:
    missing: dict[str, object] = {"value": MISSING, "price_vs_vwap": MISSING}
    if not bars:
        return missing
    last = bars[-1]
    day = last.open_time_utc.date()
    session = [b for b in bars if b.open_time_utc.date() == day]
    total = sum(b.tick_volume for b in session)
    if total <= 0:
        return missing
    value = fsum((b.h + b.l + b.c) * b.tick_volume for b in session) / (3 * total)
    relation = "above" if last.c > value else "below" if last.c < value else "at"
    return {"value": round(value, 2), "price_vs_vwap": relation}


def adx_state(bars: Sequence[Bar], period: int = 14) -> dict[str, object]:
    if period < 1:
        raise ValueError("period must be positive")
    missing: dict[str, object] = dict.fromkeys(("adx_14", "adx_regime", "plus_di", "minus_di"), MISSING)
    if len(bars) < 2 * period:
        return missing
    tr = plus = minus = adx = plus_di = minus_di = 0.0
    for i, (prev, bar) in enumerate(pairwise(bars), 1):
        up, down = bar.h - prev.h, prev.l - bar.l
        # Seed with period sums, then apply Wilder smoothing to each series.
        if i > period:
            tr -= tr / period
            plus -= plus / period
            minus -= minus / period
        tr += max(bar.h, prev.c) - min(bar.l, prev.c)
        plus += up if up > max(down, 0) else 0
        minus += down if down > max(up, 0) else 0
        if i < period:
            continue
        plus_di = 100 * plus / tr if tr else 0.0
        minus_di = 100 * minus / tr if tr else 0.0
        dx = 100 * abs(plus - minus) / (plus + minus) if plus + minus else 0.0
        if i < 2 * period:
            adx += dx / period
        else:
            adx += (dx - adx) / period
    if not tr:
        return missing
    return {
        "adx_14": round(adx, 2),
        "adx_regime": "weak" if adx < 20 else "strong" if adx > 30 else "moderate",
        "plus_di": round(plus_di, 2),
        "minus_di": round(minus_di, 2),
    }
