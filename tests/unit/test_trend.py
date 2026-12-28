"""Critério 25: tendência up/down/range e swings com confirmed_at."""

from __future__ import annotations

from datetime import timedelta

import pytest

from xau.calc.atr import atr
from xau.calc.trend import (
    TrendParams,
    ema,
    find_swing_pivots,
    h1_alignment,
    structure_from_pivots,
    trend_state,
)
from xau.calc.types import MISSING, Bar, Timeframe, utc


def _close_bars(closes: list[float], tf: Timeframe = Timeframe.H1) -> list[Bar]:
    t0 = utc(2026, 1, 5, 0, 0)
    bars: list[Bar] = []
    for i, c in enumerate(closes):
        # Small wicks so swings follow closes roughly.
        o = c
        h = c + 0.5
        low = c - 0.5
        bars.append(Bar(t0 + tf.delta * i, o, h, low, c, tf))
    return bars


def test_ema_seed_is_sma() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    out = ema(values, 3)
    assert out[:2] == [None, None]
    assert out[2] == pytest.approx(2.0)  # (1+2+3)/3
    # EMA mult = 2/4 = 0.5 → (4-2)*0.5 + 2 = 3
    assert out[3] == pytest.approx(3.0)


def test_swing_confirmed_at_is_second_bar_close() -> None:
    # Pivot high at index 2 (price 10), needs bars 0,1 and 3,4.
    closes = [1, 2, 10, 3, 2, 4, 5]
    bars = _close_bars(closes, Timeframe.M15)
    # Make index 2 a clear high:
    bars[2] = Bar(bars[2].open_time_utc, 10, 12, 9.5, 10, Timeframe.M15)
    pivots = find_swing_pivots(bars, left=2, right=2)
    highs = [p for p in pivots if p.kind == "high"]
    assert len(highs) == 1
    assert highs[0].index == 2
    assert highs[0].confirmed_at == bars[4].close_time_utc
    # Before confirmation bar exists, pivot must not appear.
    early = find_swing_pivots(bars[:4], left=2, right=2, asof_index=3)
    assert early == []


def test_structure_hh_hl_and_lh_ll() -> None:
    bars = _close_bars([1, 2, 5, 3, 2, 4, 7, 5, 4, 6, 9, 7, 6])
    # Force swing highs/lows with distinct prices.
    # Simpler: build pivots manually via engineered bars.
    t0 = utc(2026, 2, 1, 0, 0)
    # Pattern HH+HL: lows at 1 then 3; highs at 5 then 8
    seq = [
        (2, 2.5, 1.0, 2),  #0
        (2, 3.0, 1.5, 2.5),  #1
        (2.5, 5.0, 2.0, 4.5),  #2 high candidate
        (4.5, 4.8, 3.5, 4),  #3
        (4, 4.2, 3.0, 3.2),  #4 low after first high — confirm high@2 at bar4
        (3.2, 3.5, 2.8, 3),  #5
        (3, 3.2, 1.0, 1.5),  #6 low candidate
        (1.5, 2.0, 1.2, 1.8),  #7
        (1.8, 2.2, 1.5, 2),  #8 confirm low@6
        (2, 6.0, 2.0, 5.5),  #9 high candidate
        (5.5, 5.8, 4.5, 5),  #10
        (5, 5.2, 4.0, 4.2),  #11 confirm high@9
        (4.2, 4.5, 3.0, 3.5),  #12 low candidate (HL vs 1.0)
        (3.5, 3.8, 3.2, 3.6),  #13
        (3.6, 4.0, 3.4, 3.8),  #14 confirm low@12
    ]
    bars = [
        Bar(t0 + timedelta(hours=i), o, h, low, c, Timeframe.H1)
        for i, (o, h, low, c) in enumerate(seq)
    ]
    pivots = find_swing_pivots(bars)
    assert structure_from_pivots(pivots) == "HH_HL"


def test_trend_state_missing_on_short_series() -> None:
    bars = _close_bars([100.0] * 10)
    atr_vals = atr(bars, 14)
    out = trend_state(bars, atr_vals)
    assert out["state"] == MISSING
    assert out["structure"] == MISSING


def _zigzag_bars(direction: str, n: int = 70) -> list[Bar]:
    """Onda triangular com deriva + extremos ampliados (pivôs 2+2 confirmáveis)."""
    t0 = utc(2026, 4, 1, 0, 0)
    step = 0.5 if direction == "up" else -0.5 if direction == "down" else 0.0
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    base = 100.0
    for i in range(n):
        drift = base + step * i
        phase = i % 10
        wave = phase * 1.2 if phase <= 5 else (10 - phase) * 1.2
        if direction == "down":
            wave = -wave
        elif direction == "flat":
            wave = wave * 0.2
        c = drift + wave
        closes.append(c)
        highs.append(c + 0.3)
        lows.append(c - 0.3)
    for i in range(2, n - 2):
        phase = i % 10
        if phase == 5:
            highs[i] = closes[i] + 3.0
            for j in (i - 2, i - 1, i + 1, i + 2):
                highs[j] = min(highs[j], highs[i] - 0.5)
        if phase == 0 and i > 0:
            lows[i] = closes[i] - 3.0
            for j in (i - 2, i - 1, i + 1, i + 2):
                lows[j] = max(lows[j], lows[i] + 0.5)
    return [
        Bar(t0 + timedelta(hours=i), closes[i], highs[i], lows[i], closes[i], Timeframe.H1)
        for i in range(n)
    ]


def test_trend_state_up_down_range() -> None:
    up = trend_state(_zigzag_bars("up"), atr(_zigzag_bars("up"), 14), TrendParams())
    assert up["state"] == "up"
    assert up["ema20_gt_ema50"] is True
    assert up["structure"] == "HH_HL"

    down = trend_state(_zigzag_bars("down"), atr(_zigzag_bars("down"), 14), TrendParams())
    assert down["state"] == "down"
    assert down["ema20_gt_ema50"] is False
    assert down["structure"] == "LH_LL"

    flat = trend_state(_zigzag_bars("flat"), atr(_zigzag_bars("flat"), 14), TrendParams())
    assert flat["state"] == "range"


def test_trend_up_forced_with_params() -> None:
    bars = _zigzag_bars("up")
    out = trend_state(bars, atr(bars, 14, "sma"))
    assert out["state"] == "up"
    assert out["ema20_gt_ema50"] is True
    assert isinstance(out["ema20_slope_atr"], float)
    assert out["ema20_slope_atr"] > 0.05
    assert out["structure"] == "HH_HL"


def test_equal_emas_with_negative_slope_are_range() -> None:
    bars = _zigzag_bars("down")
    out = trend_state(bars, atr(bars), TrendParams(ema_fast=20, ema_slow=20))
    assert out["structure"] == "LH_LL"
    assert isinstance(out["ema20_slope_atr"], float) and out["ema20_slope_atr"] < -0.05
    assert out["state"] == "range"


def test_trend_down_forced() -> None:
    bars = _zigzag_bars("down")
    out = trend_state(bars, atr(bars, 14, "sma"))
    assert out["state"] == "down"
    assert out["ema20_gt_ema50"] is False
    assert isinstance(out["ema20_slope_atr"], float)
    assert out["ema20_slope_atr"] < -0.05
    assert out["structure"] == "LH_LL"


def test_h1_alignment() -> None:
    assert h1_alignment("buy", "up") == "aligned"
    assert h1_alignment("buy", "down") == "against"
    assert h1_alignment("sell", "down") == "aligned"
    assert h1_alignment("long", "range") == "neutral"
    assert h1_alignment("short", MISSING) == MISSING


@pytest.mark.parametrize("count", [0, 49, 50, 199, 200, 300])
def test_macro_without_structure(count: int) -> None:
    bars = _close_bars([float(i + 1) for i in range(count)])
    result = trend_state(bars, [])
    assert result["structure"] == MISSING
    assert result["bars_available"] == count
    assert result["last_bar_close_utc"] == (bars[-1].close_time_utc if bars else MISSING)
    assert result["ema50"] == (count - 24.5 if count >= 50 else MISSING)
    assert result["ema200"] == (count - 99.5 if count >= 200 else MISSING)
    assert result["ema50_gt_ema200"] == (True if count >= 200 else MISSING)
