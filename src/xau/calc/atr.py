"""ATR (Average True Range) — funções puras.

Métodos:
- ``sma``: média simples dos últimos ``period`` true ranges (estilo MetaTrader).
- ``rma``: suavização de Wilder (TradingView): semente = SMA dos primeiros
  ``period`` TRs; depois ``prev * (n-1)/n + tr/n``.

Lacunas entre barras **não** são interpoladas: cada TR usa o close da barra
anterior no array (se existir), independentemente de gaps de tempo.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from xau.calc.types import MISSING, Bar, Missing

AtrMethod = Literal["sma", "rma"]


def true_range(bar: Bar, prev_close: float | None) -> float:
    """True range de uma barra. Sem close anterior: ``high - low``."""
    hl = bar.h - bar.l
    if prev_close is None:
        return hl
    return max(hl, abs(bar.h - prev_close), abs(bar.l - prev_close))


def true_ranges(bars: Sequence[Bar]) -> list[float]:
    """Lista de TR alinhada a ``bars`` (sem interpolar gaps)."""
    out: list[float] = []
    prev_c: float | None = None
    for bar in bars:
        out.append(true_range(bar, prev_c))
        prev_c = bar.c
    return out


def atr(
    bars: Sequence[Bar],
    period: int = 14,
    method: AtrMethod = "sma",
) -> list[float | None]:
    """ATR alinhado a ``bars``. ``None`` só no aquecimento (antes de ``period`` TRs)."""
    if period < 1:
        raise ValueError("period must be >= 1")
    if method not in ("sma", "rma"):
        raise ValueError(f"unsupported atr method: {method!r}")

    trs = true_ranges(bars)
    n = len(trs)
    result: list[float | None] = [None] * n
    if n < period:
        return result

    window_sum = sum(trs[:period])
    first = window_sum / period
    result[period - 1] = first

    if method == "sma":
        running = window_sum
        for i in range(period, n):
            running += trs[i] - trs[i - period]
            result[i] = running / period
        return result

    # rma (Wilder)
    prev = first
    inv_n = 1.0 / period
    keep = 1.0 - inv_n
    for i in range(period, n):
        prev = prev * keep + trs[i] * inv_n
        result[i] = prev
    return result


def atr_at(
    bars: Sequence[Bar],
    asof_index: int,
    period: int = 14,
    method: AtrMethod = "sma",
) -> float | Missing:
    """ATR na barra ``asof_index`` (inclusiva). Sem aquecimento → ``\"missing\"``."""
    if asof_index < 0 or asof_index >= len(bars):
        raise IndexError("asof_index out of range")
    values = atr(bars[: asof_index + 1], period=period, method=method)
    value = values[asof_index]
    if value is None:
        return MISSING
    return value
