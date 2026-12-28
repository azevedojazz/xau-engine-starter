"""Gatilho por fechamento e estatísticas observadas a partir do gatilho."""

from dataclasses import dataclass
from decimal import Decimal

from xau.calc.types import MISSING, Missing

from .channel import PriceBar, PriceScale
from .params import FimatheParams
from .result import JsonObject, rounded, utc_text
from .zone import Grid


@dataclass(slots=True)
class Trigger:
    bar: PriceBar
    beyond: Decimal
    extreme: Decimal
    retest_distance: Decimal
    closes_beyond_since: int = 1
    bars_since_trigger: int = 0
    returned_inside_zn: bool = False
    returned_inside_cr: bool = False
    retested: bool = False


def trigger_dict(
    grid: Grid | Missing,
    trigger: Trigger | Missing,
    atr: Decimal | Missing,
    scale: PriceScale,
) -> JsonObject:
    return {
        "rule": MISSING if grid == MISSING else f"m15_close_beyond_{grid.trigger_rule}",
        "level": MISSING if grid == MISSING else scale.output(grid.trigger_level),
        "occurred": trigger != MISSING,
        "bar_open_utc": MISSING if trigger == MISSING else utc_text(trigger.bar.bar.open_time_utc),
        "bar": MISSING if trigger == MISSING else trigger.bar.to_dict(scale),
        "close_beyond_level": MISSING if trigger == MISSING else scale.output(trigger.beyond),
        "close_beyond_level_atr_m15": MISSING
        if trigger == MISSING or atr == MISSING
        else rounded(trigger.beyond / atr),
        "closes_beyond_since": MISSING if trigger == MISSING else trigger.closes_beyond_since,
        "bars_since_trigger": MISSING if trigger == MISSING else trigger.bars_since_trigger,
        "returned_inside_zn": MISSING if trigger == MISSING else trigger.returned_inside_zn,
        "returned_inside_cr": MISSING if trigger == MISSING else trigger.returned_inside_cr,
        "retest": {
            "occurred": trigger != MISSING and trigger.retested,
            "min_distance_to_level_since": MISSING
            if trigger == MISSING
            else scale.output(trigger.retest_distance),
        },
    }


def consumed(
    grid: Grid | Missing,
    trigger: Trigger | Missing,
    close: Decimal | Missing,
    atr: Decimal | Missing,
    params: FimatheParams,
    scale: PriceScale,
) -> tuple[JsonObject, bool]:
    if grid == MISSING or trigger == MISSING or close == MISSING:
        return dict.fromkeys(
            (
                "from_level",
                "extreme_since_trigger",
                "trigger_close_consumed_pct",
                "expansion1_consumed_pct",
                "current_expansion1_consumed_pct",
                "late_threshold_pct",
                "late_flag",
                "distance_since_trigger_atr_m15",
            ),
            MISSING,
        ), False
    distance = grid.direction * (trigger.extreme - grid.trigger_level)
    pct = distance / grid.channel.size * 100
    current = grid.direction * (close - grid.trigger_level)
    distance_atr: Decimal | Missing = MISSING if atr == MISSING else distance / atr
    return {
        "from_level": scale.output(grid.trigger_level),
        "extreme_since_trigger": scale.output(trigger.extreme),
        "trigger_close_consumed_pct": rounded(trigger.beyond / grid.channel.size * 100),
        "expansion1_consumed_pct": rounded(pct),
        "current_expansion1_consumed_pct": rounded(current / grid.channel.size * 100),
        "late_threshold_pct": rounded(params.late_threshold_pct),
        "late_flag": pct > params.late_threshold_pct,
        "distance_since_trigger_atr_m15": rounded(distance_atr),
    }, distance_atr != MISSING and distance_atr > params.late_flag_atr
