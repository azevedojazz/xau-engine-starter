from collections.abc import Mapping

from xau.calc.fimathe.result import JsonObject
from xau.calc.types import MISSING, Bar, Missing


def inactive_management(next_event_minutes: int | Missing = MISSING) -> dict[str, object]:
    return {
        "active": False,
        "status": MISSING,
        "reasons": [],
        "alerts": [],
        "volume_signal": MISSING,
        "volatility_signal": MISSING,
        "closed_back_inside_zn": MISSING,
        "distance_to_t1_usd": MISSING,
        "distance_to_t2_usd": MISSING,
        "new_headlines_since_entry": MISSING,
        "next_event_minutes": next_event_minutes,
    }


def evaluate_management(
    fimathe: JsonObject,
    bar: Bar | None,
    volume: Mapping[str, object],
    volatility: Mapping[str, object],
    new_headlines_since_entry: int | Missing = MISSING,
    next_event_minutes: int | Missing = MISSING,
) -> dict[str, object]:
    result = inactive_management(next_event_minutes)
    state = fimathe.get("state")
    detail = fimathe.get("state_detail")
    if state not in ("buy_triggered", "sell_triggered") or (
        isinstance(detail, dict) and detail.get("invalidated") is True
    ):
        return result
    result["active"] = True
    result["new_headlines_since_entry"] = new_headlines_since_entry
    direction = 1 if state == "buy_triggered" else -1
    move = direction * (bar.c - bar.o) if bar else 0
    regime = volume.get("volume_regime")
    if move < 0 and regime == "high":
        result["volume_signal"] = "climax_against"
    elif regime == "low":
        result["volume_signal"] = "drying_up"
    elif regime in ("normal", "high"):
        result["volume_signal"] = "supportive"

    volatility_regime = volatility.get("volatility_regime")
    if volatility_regime == "compressed":
        result["volatility_signal"] = "losing_strength"
    elif volatility_regime == "expanding" and move:
        result["volatility_signal"] = "expanding_against" if move < 0 else "expanding_in_favor"
    elif volatility_regime == "normal" or (volatility_regime == "expanding" and bar):
        result["volatility_signal"] = "normal"

    position = fimathe.get("last_close_vs_zn", MISSING)
    if isinstance(position, str) and position != MISSING:
        if fimathe.get("geometry_mode") == "zn_behind_cr":
            result["closed_back_inside_zn"] = position == "inside_zn"
        else:
            result["closed_back_inside_zn"] = position not in (
                "beyond_zn_outer_edge",
                "above_cr_high_zn_below",
                "below_cr_low_zn_above",
            )
    trigger = fimathe.get("trigger")
    candle = trigger.get("bar") if isinstance(trigger, dict) else None
    entry = candle.get("c") if isinstance(candle, dict) else None
    targets = fimathe.get("targets")
    near_t1 = False
    if bar and isinstance(targets, list):
        for target in targets:
            if not isinstance(target, dict):
                continue
            label, price = target.get("label"), target.get("price")
            if label not in ("T1", "T2") or not isinstance(price, (float, int)):
                continue
            distance = direction * (price - bar.c)
            result["distance_to_t1_usd" if label == "T1" else "distance_to_t2_usd"] = round(distance, 2)
            if label == "T1" and isinstance(entry, (float, int)):
                span = direction * (price - entry)
                near_t1 = span > 0 and distance <= 0.3 * span + 1e-10

    urgent = []
    protect: list[str] = []
    if result["closed_back_inside_zn"] is True:
        urgent.append("returned_inside_zn")
    if result["volume_signal"] == "climax_against":
        urgent.append("volume_climax_against")
    if result["volatility_signal"] == "expanding_against":
        urgent.append("volatility_expanding_against")
    if isinstance(next_event_minutes, int) and 0 <= next_event_minutes <= 60:
        (urgent if next_event_minutes <= 15 else protect).append("upcoming_high_impact_event")
    if result["volume_signal"] == "drying_up":
        protect.append("volume_drying_up")
    if result["volatility_signal"] == "losing_strength":
        protect.append("volatility_losing_strength")
    if isinstance(new_headlines_since_entry, int) and new_headlines_since_entry >= 3:
        protect.append("new_headlines_since_entry")
    if near_t1:
        protect.append("t1_progress_70_pct")
    high = {"volatility_expanding_against", "upcoming_high_impact_event"}
    alerts = [
        {
            "code": code,
            "severity": "high" if code in high else "info" if code == "volume_climax_against" else "caution",
        }
        for code in urgent
    ]
    alerts.extend({"code": code, "severity": "caution"} for code in protect)
    rank = {"high": 0, "caution": 1, "info": 2}
    result["alerts"] = sorted(alerts, key=lambda alert: rank[alert["severity"]])
    result["status"] = "reduce_or_exit" if urgent else "protect_be" if protect else "hold"
    result["reasons"] = urgent or protect or ["no_exit_or_protection_signal"]
    return result
