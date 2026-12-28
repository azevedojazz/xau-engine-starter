"""Exploratory context from frozen facts only. No market or gate dependencies."""

from datetime import datetime, timedelta
from sys import float_info
from typing import Any

from xau.calc.types import MISSING, Missing, Timeframe
from xau.timeutil import bounded_utc


def _block(parent: dict[str, Any], name: str) -> dict[str, Any]:
    value = parent.get(name)
    return value if isinstance(value, dict) else {}


def _number(value: object, maximum: float = float_info.max) -> float | Missing:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return MISSING
    return value if 0 <= value <= maximum else MISSING


def _strength(block: dict[str, Any], close: Any, asof: Any, tf: Timeframe) -> dict[str, Any]:
    """Never project an old or still forming candle onto the decision."""
    missing = dict.fromkeys(("close_utc", "adx", "plus_di", "minus_di", "direction"), MISSING)
    if not isinstance(close, str) or not isinstance(asof, str):
        return {**missing, "status": "unavailable"}
    try:
        age = bounded_utc(datetime.fromisoformat(asof)) - bounded_utc(datetime.fromisoformat(close))
    except (ValueError, OverflowError):
        return {**missing, "status": "unavailable"}
    if age < timedelta(0):
        return {**missing, "status": "unavailable"}
    if age >= tf.delta:
        return {**missing, "close_utc": close, "status": "stale"}
    adx, plus, minus = (_number(block.get(k), 100) for k in ("adx_14", "plus_di", "minus_di"))
    if adx == MISSING or plus == MISSING or minus == MISSING:
        return {**missing, "close_utc": close, "status": "unavailable"}
    return {
        "status": "ok",
        "close_utc": close,
        "adx": adx,
        "plus_di": plus,
        "minus_di": minus,
        "direction": "buy" if plus > minus else "sell" if minus > plus else "neutral",
    }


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
    strength = {}
    alignment: dict[str, bool | Missing] = {}
    for period in (Timeframe.M15, Timeframe.H1, Timeframe.H4):
        key = period.value.lower()
        parent = _block(payload, "flow") if key == "m15" else _block(trend, key)
        timing = _block(payload, "price") if key == "m15" else parent
        reading = _strength(
            _block(parent, "adx"), timing.get("last_bar_close_utc"), payload.get("asof_utc"), period
        )
        strength[key] = reading
        alignment[f"di_{key}"] = (
            reading["direction"] == side if reading["status"] == "ok" and side in ("buy", "sell") else MISSING
        )
    a, b = alignment["di_h1"], alignment["di_h4"]
    alignment["di_h1_h4"] = a and b if MISSING not in (a, b) else MISSING
    if strength["h1"]["status"] == "stale":
        direction = MISSING
    result = {
        "strength": strength,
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
            **alignment,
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
