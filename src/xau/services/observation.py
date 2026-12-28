"""Exploratory context from frozen facts only. No market or gate dependencies."""

from sys import float_info
from typing import Any

from xau.calc.types import MISSING, Missing


def _block(parent: dict[str, Any], name: str) -> dict[str, Any]:
    value = parent.get(name)
    return value if isinstance(value, dict) else {}


def _number(value: object, maximum: float = float_info.max) -> float | Missing:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return MISSING
    return value if 0 <= value <= maximum else MISSING


def observation(payload: dict[str, Any], side: str | None = None) -> dict[str, Any]:
    vol = _block(payload, "volatility")
    atr = _number(vol.get("atr_ratio_20"), 20)
    rvol = _number(_block(payload, "volume").get("rvol_20"), 20)
    atr_ok = 0.8 <= atr <= 1.4 if atr != MISSING else MISSING
    rvol_ok = rvol >= 0.8 if rvol != MISSING else MISSING
    side = side or _block(payload, "fimathe").get("side_resolved")
    trend = _block(payload, "trend")
    h1 = _block(trend, "h1")
    direction = h1.get("double_ema_direction")
    count = h1.get("bars_available")
    if direction not in ("buy", "sell", "mixed") or not isinstance(count, int) or count < 200:
        direction = MISSING
    source = vol.get("body_source")
    result = {
        "asof_utc": payload.get("asof_utc") or MISSING,
        "atr": atr,
        "rvol": rvol,
        "rvol_alert": rvol > 1.8 if rvol != MISSING else MISSING,
        "adx": _number(_block(_block(payload, "flow"), "adx").get("adx_14"), 100),
        "body_atr": _number(vol.get("trigger_body_to_atr")),
        "body_source": source if source in ("trigger", "last") else MISSING,
        "h1_direction": direction,
        "h1_close_utc": h1.get("last_bar_close_utc") or MISSING,
        "filters": {
            "atr": atr_ok,
            "rvol": rvol_ok,
            "atr_rvol": atr_ok and rvol_ok if MISSING not in (atr_ok, rvol_ok) else MISSING,
            "h1": direction == side if direction != MISSING and side in ("buy", "sell") else MISSING,
        },
    }
    for tf in ("d1", "h4"):
        macro = _block(trend, tf)
        up = macro.get("ema50_gt_ema200")
        n = macro.get("bars_available")
        fast, slow = _number(macro.get("ema50")), _number(macro.get("ema200"))
        result[tf] = (
            ("buy" if up else "sell")
            if isinstance(up, bool)
            and isinstance(n, int)
            and n >= 200
            and fast != MISSING
            and slow != MISSING
            and fast != slow
            and up == (fast > slow)
            else MISSING
        )
    return result
