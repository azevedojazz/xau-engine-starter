"""Critério 24: ATR(14) sma/rma com valores de referência calculados à mão."""

from __future__ import annotations

from datetime import timedelta

import pytest

from xau.calc.atr import atr, atr_at, true_range, true_ranges
from xau.calc.types import MISSING, Bar, Timeframe, utc

# 20 barras M15 — OHLC escolhidos para TRs inteiros fáceis de conferir.
_OHLC: list[tuple[float, float, float, float]] = [
    (100, 105, 99, 104),  # TR = 6 (só h-l)
    (104, 106, 103, 105),  # max(3, 2, 1) = 3
    (105, 110, 104, 108),  # max(6, 5, 1) = 6
    (108, 109, 100, 101),  # max(9, 1, 8) = 9
    (101, 103, 98, 102),  # max(5, 2, 3) = 5
    (102, 108, 101, 107),  # max(7, 6, 1) = 7
    (107, 108, 104, 105),  # max(4, 1, 3) = 4
    (105, 112, 105, 111),  # max(7, 7, 0) = 7
    (111, 113, 109, 110),  # max(4, 2, 2) = 4
    (110, 111, 106, 107),  # max(5, 1, 4) = 5
    (107, 115, 107, 114),  # max(8, 8, 0) = 8
    (114, 116, 112, 113),  # max(4, 2, 2) = 4
    (113, 114, 108, 109),  # max(6, 1, 5) = 6
    (109, 111, 107, 110),  # max(4, 2, 3) = 4  → 1º ATR
    (110, 118, 110, 117),  # max(8, 8, 0) = 8
    (117, 119, 115, 116),  # max(4, 2, 2) = 4
    (116, 117, 112, 113),  # max(5, 1, 4) = 5
    (113, 120, 113, 119),  # max(7, 7, 0) = 7
    (119, 121, 117, 118),  # max(4, 2, 2) = 4
    (118, 122, 116, 121),  # max(6, 4, 2) = 6
]

# Soma dos 14 primeiros TRs = 78 → SMA/RMA semente = 78/14 = 39/7
_HAND_TRS = [6, 3, 6, 9, 5, 7, 4, 7, 4, 5, 8, 4, 6, 4, 8, 4, 5, 7, 4, 6]
_SEED = 78 / 14  # 5.571428571428571

# SMA manual:
# i14: (78 - 6 + 8) / 14 = 80/14
# i15: (80 - 3 + 4) / 14 = 81/14
# i16: (81 - 6 + 5) / 14 = 80/14
# i17: (80 - 9 + 7) / 14 = 78/14
# i18: (78 - 5 + 4) / 14 = 77/14
# i19: (77 - 7 + 6) / 14 = 76/14
_HAND_SMA = [
    None,
    None,
    None,
    None,
    None,
    None,
    None,
    None,
    None,
    None,
    None,
    None,
    None,
    78 / 14,
    80 / 14,
    81 / 14,
    80 / 14,
    78 / 14,
    77 / 14,
    76 / 14,
]

# RMA Wilder manual a partir da semente:
# prev' = prev*(13/14) + tr/14
_HAND_RMA: list[float | None] = [None] * 13 + [_SEED]
_r = _SEED
for _tr in _HAND_TRS[14:]:
    _r = _r * 13 / 14 + _tr / 14
    _HAND_RMA.append(_r)


def _bars() -> list[Bar]:
    t0 = utc(2026, 1, 2, 10, 0)
    out: list[Bar] = []
    for i, (o, h, low, c) in enumerate(_OHLC):
        out.append(Bar(t0 + timedelta(minutes=15 * i), o, h, low, c, Timeframe.M15))
    return out


def test_true_range_first_and_gap_not_interpolated() -> None:
    bars = _bars()
    assert true_range(bars[0], None) == 6.0
    assert true_ranges(bars) == pytest.approx(_HAND_TRS)


def test_atr_sma_golden() -> None:
    values = atr(_bars(), period=14, method="sma")
    assert len(values) == 20
    for i, expected in enumerate(_HAND_SMA):
        if expected is None:
            assert values[i] is None
        else:
            assert values[i] == pytest.approx(expected)


def test_atr_rma_golden() -> None:
    values = atr(_bars(), period=14, method="rma")
    for i, expected in enumerate(_HAND_RMA):
        if expected is None:
            assert values[i] is None
        else:
            assert values[i] == pytest.approx(expected)


def test_atr_at_missing_before_warmup() -> None:
    bars = _bars()
    assert atr_at(bars, 0) == MISSING
    assert atr_at(bars, 12) == MISSING
    assert atr_at(bars, 13, method="sma") == pytest.approx(78 / 14)
    assert atr_at(bars, 19, method="rma") == pytest.approx(_HAND_RMA[19])


def test_atr_rejects_bad_method() -> None:
    with pytest.raises(ValueError):
        atr(_bars(), method="ema")  # type: ignore[arg-type]
