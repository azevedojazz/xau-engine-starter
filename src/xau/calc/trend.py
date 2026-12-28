"""Tendência (EMA, swings, estrutura HH/HL) — funções puras.

Regras (brief §6.2.5):
- ``up`` se EMA20 > EMA50 **e** inclinação EMA20 (últimas 5 barras / ATR) > +0.05
  **e** estrutura ``HH_HL``;
- ``down`` simétrico (EMA20 < EMA50, slope < −0.05, ``LH_LL``);
- senão ``range``;
- dados insuficientes → campos de estrutura e tendência ``\"missing\"``.

Pivôs: 2 barras de cada lado; ``confirmed_at`` = close time da 2ª barra **após**
o pivô (nunca utilizável antes disso).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Literal

from xau.calc.types import MISSING, Bar, Missing

TrendStateName = Literal["up", "down", "range"]
StructureName = Literal["HH_HL", "LH_LL", "mixed"]
Side = Literal["buy", "sell", "long", "short"]
Alignment = Literal["aligned", "against", "neutral"]


@dataclass(frozen=True, slots=True)
class TrendParams:
    """Parâmetros de tendência (defaults do brief)."""

    ema_fast: int = 20
    ema_slow: int = 50
    slope_lookback: int = 5
    slope_threshold: float = 0.05
    pivot_left: int = 2
    pivot_right: int = 2


@dataclass(frozen=True, slots=True)
class SwingPivot:
    """Pivô de swing confirmado."""

    index: int
    price: float
    kind: Literal["high", "low"]
    pivot_time_utc: datetime
    confirmed_at: datetime


def ema(values: Sequence[float], period: int) -> list[float | None]:
    """EMA com semente = SMA dos primeiros ``period`` valores."""
    if period < 1:
        raise ValueError("period must be >= 1")
    n = len(values)
    out: list[float | None] = [None] * n
    if n < period:
        return out

    seed = sum(values[:period]) / period
    out[period - 1] = seed
    mult = 2.0 / (period + 1)
    prev = seed
    for i in range(period, n):
        prev = (values[i] - prev) * mult + prev
        out[i] = prev
    return out


def find_swing_pivots(
    bars: Sequence[Bar],
    *,
    left: int = 2,
    right: int = 2,
    asof_index: int | None = None,
) -> list[SwingPivot]:
    """Pivôs com ``left``/``right`` barras de cada lado.

    ``confirmed_at`` = ``close_time_utc`` da barra em ``pivot_index + right``.
    Só retorna pivôs cuja confirmação já ocorreu até ``asof_index`` (inclusive).
    """
    if left < 1 or right < 1:
        raise ValueError("left and right must be >= 1")
    end = len(bars) - 1 if asof_index is None else asof_index
    if end < 0 or not bars:
        return []

    pivots: list[SwingPivot] = []
    # Candidate pivot i needs bars i-left .. i+right inclusive.
    last_candidate = end - right
    for i in range(left, last_candidate + 1):
        confirm_idx = i + right
        if confirm_idx > end:
            break
        hi = bars[i].h
        lo = bars[i].l
        is_high = all(hi > bars[j].h for j in range(i - left, i)) and all(
            hi > bars[j].h for j in range(i + 1, i + right + 1)
        )
        is_low = all(lo < bars[j].l for j in range(i - left, i)) and all(
            lo < bars[j].l for j in range(i + 1, i + right + 1)
        )
        if is_high:
            pivots.append(
                SwingPivot(
                    index=i,
                    price=hi,
                    kind="high",
                    pivot_time_utc=bars[i].open_time_utc,
                    confirmed_at=bars[confirm_idx].close_time_utc,
                )
            )
        if is_low:
            pivots.append(
                SwingPivot(
                    index=i,
                    price=lo,
                    kind="low",
                    pivot_time_utc=bars[i].open_time_utc,
                    confirmed_at=bars[confirm_idx].close_time_utc,
                )
            )
    return pivots


def structure_from_pivots(pivots: Sequence[SwingPivot]) -> StructureName | Missing:
    """Estrutura a partir dos dois últimos highs e dois últimos lows confirmados."""
    highs = [p for p in pivots if p.kind == "high"]
    lows = [p for p in pivots if p.kind == "low"]
    if len(highs) < 2 or len(lows) < 2:
        return MISSING

    h1, h2 = highs[-2], highs[-1]
    l1, l2 = lows[-2], lows[-1]
    hh = h2.price > h1.price
    hl = l2.price > l1.price
    lh = h2.price < h1.price
    ll = l2.price < l1.price
    if hh and hl:
        return "HH_HL"
    if lh and ll:
        return "LH_LL"
    return "mixed"


def _slope_over_atr(
    ema_values: Sequence[float | None],
    atr_values: Sequence[float | None],
    lookback: int,
) -> float | Missing:
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    if len(ema_values) < lookback + 1:
        return MISSING
    i = len(ema_values) - 1
    j = i - lookback
    cur = ema_values[i]
    past = ema_values[j]
    atr_now = atr_values[i] if i < len(atr_values) else None
    if cur is None or past is None or atr_now is None or atr_now == 0.0:
        return MISSING
    return (cur - past) / atr_now


def double_ema_direction(bars: Sequence[Bar]) -> str:
    """Strict H1 ordering, independent of pivots and rounded display values."""
    closes = [b.c for b in bars]
    if len(closes) < 200 or not all(isfinite(c) and c > 0 for c in closes):
        return MISSING
    fast, mid, slow = (ema(closes, period)[-1] for period in (20, 50, 200))
    if fast is None or mid is None or slow is None or not all(map(isfinite, (fast, mid, slow))):
        return MISSING
    return "buy" if fast > mid > slow else "sell" if fast < mid < slow else "mixed"


def htf_macro_state(bars: Sequence[Bar]) -> dict[str, object]:
    closes = [bar.c for bar in bars]
    fast = ema(closes, 50)[-1] if len(bars) >= 50 else None
    slow = ema(closes, 200)[-1] if len(bars) >= 200 else None
    return {
        "bars_available": len(bars),
        "last_bar_close_utc": bars[-1].close_time_utc if bars else MISSING,
        "ema50": round(fast, 4) if fast is not None else MISSING,
        "ema200": round(slow, 4) if slow is not None else MISSING,
        "ema50_gt_ema200": fast > slow if fast is not None and slow is not None else MISSING,
    }


def trend_state(
    bars: Sequence[Bar],
    atr_values: Sequence[float | None],
    params: TrendParams | None = None,
) -> dict[str, object]:
    """Estado de tendência. Macro independente da confirmação dos pivôs."""
    p = params or TrendParams()
    macro = htf_macro_state(bars)
    missing_out: dict[str, object] = {
        **macro,
        "state": MISSING,
        "ema20_gt_ema50": MISSING,
        "ema20_slope_atr": MISSING,
        "structure": MISSING,
    }
    need = max(p.ema_slow, p.ema_fast + p.slope_lookback, p.pivot_left + p.pivot_right + 1)
    if len(bars) < need or len(atr_values) < len(bars):
        return missing_out

    closes = [b.c for b in bars]
    ema_fast = ema(closes, p.ema_fast)
    ema_slow = ema(closes, p.ema_slow)
    fast_now = ema_fast[-1]
    slow_now = ema_slow[-1]
    if fast_now is None or slow_now is None:
        return missing_out

    slope = _slope_over_atr(ema_fast, atr_values, p.slope_lookback)
    if slope is MISSING:
        return missing_out

    pivots = find_swing_pivots(
        bars,
        left=p.pivot_left,
        right=p.pivot_right,
        asof_index=len(bars) - 1,
    )
    structure = structure_from_pivots(pivots)
    if structure is MISSING:
        return missing_out

    ema20_gt_ema50 = fast_now > slow_now
    thr = p.slope_threshold
    # slope is float here: MISSING already returned above.
    slope_f = float(slope)
    state: TrendStateName
    if ema20_gt_ema50 and slope_f > thr and structure == "HH_HL":
        state = "up"
    elif fast_now < slow_now and slope_f < -thr and structure == "LH_LL":
        state = "down"
    else:
        state = "range"

    return {
        **macro,
        "state": state,
        "ema20_gt_ema50": ema20_gt_ema50,
        "ema20_slope_atr": slope_f,
        "structure": structure,
    }


def h1_alignment(side: Side, h1_state: TrendStateName | Missing) -> Alignment | Missing:
    """Alinhamento do lado da operação com a tendência H1 (informação, não regra)."""
    if h1_state is MISSING or h1_state == MISSING:
        return MISSING
    is_buy = side in ("buy", "long")
    if h1_state == "range":
        return "neutral"
    if is_buy:
        if h1_state == "up":
            return "aligned"
        if h1_state == "down":
            return "against"
    else:
        if h1_state == "down":
            return "aligned"
        if h1_state == "up":
            return "against"
    return MISSING
