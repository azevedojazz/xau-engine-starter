"""Composição do bloco Fimathe a partir de dados fornecidos pelo chamador."""

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal

from xau.calc.types import MISSING, Bar, Missing, Timeframe

from .channel import (
    Channel,
    CRInput,
    PriceBar,
    PriceScale,
    Side,
    SideRequest,
    TrendState,
    build_channel,
    h1_alignment,
    prepare_bars,
    resolve_side,
    touches,
)
from .expansions import ReferenceEntry, Stop, Take, build_takes, compare_user_plan, suggest_stop
from .opening_channel import OpeningChannel, marking, opening_channel
from .params import STATUS_ORDER, FimatheParams
from .result import FimatheResult, JsonObject, JsonValue, aware_utc, missing_paths, rounded
from .slices import last_close_vs_50, levels, slice_channel
from .state import evaluate
from .trigger import Trigger, consumed, trigger_dict
from .zone import Grid, box_dict, build_grid, last_close_vs_zn, zone_dict


def _nonnegative(value: float | Missing) -> Decimal | Missing:
    if value == MISSING:
        return MISSING
    number = Decimal(str(value))
    return number if number.is_finite() and number >= 0 else MISSING


def _atr(value: float | Missing) -> Decimal | Missing:
    number = _nonnegative(value)
    return MISSING if number == 0 else number


def _ratio(value: Decimal | Missing, atr: Decimal | Missing) -> float | Missing:
    return MISSING if value == MISSING or atr == MISSING else rounded(value / atr)


def _mark_channel(
    cr_input: CRInput,
    bars: Sequence[Bar],
    params: FimatheParams,
    asof: datetime,
    scale: PriceScale,
    used: set[str],
    warnings: list[str],
) -> tuple[Channel | Missing, JsonObject, datetime | Missing]:
    mode = params.cr_mode if cr_input.cr_mode == MISSING else cr_input.cr_mode
    tf = params.cr_tf if cr_input.cr_tf == MISSING else cr_input.cr_tf
    basis = cr_input.cr_price_basis
    opening = OpeningChannel()
    if mode == "manual":
        if basis == MISSING:
            basis = params.manual_price_basis
        channel = build_channel(scale.read(cr_input.cr_low), scale.read(cr_input.cr_high))
    else:
        if basis == MISSING:
            basis = params.opening_price_basis
        if basis == "manual":
            raise ValueError("opening_channel needs wick or body price basis")
        start = params.cr_start if cr_input.cr_start == MISSING else cr_input.cr_start
        count = params.cr_candles if cr_input.cr_candles == MISSING else cr_input.cr_candles
        cr_bars = bars if cr_input.bars == MISSING else cr_input.bars
        opening = opening_channel(
            cr_bars,
            start=start,
            tf=tf,
            count=count,
            basis=basis,
            offsets=cr_input.server_utc_offsets,
            asof=asof,
            scale=scale,
        )
        used.add("cr_start")
        if start != MISSING:
            used.add("cr_candles")
        if opening.available_at == MISSING:
            warnings.append("opening_channel_incomplete")
        channel = opening.channel
    mark = marking(
        opening,
        tf=tf,
        basis=basis,
        mode=mode,
        note=cr_input.note,
        plan_id=cr_input.plan_id,
    )
    return channel, mark, opening.available_at


def _cr_dict(
    channel: Channel | Missing,
    grid: Grid | Missing,
    bars: Sequence[PriceBar],
    asof: datetime,
    side: Side | Missing,
    trend: TrendState | Missing,
    atr: Decimal | Missing,
    stop: Stop,
    params: FimatheParams,
    scale: PriceScale,
    used: set[str],
    warnings: list[str],
) -> JsonObject:
    high: Decimal | Missing = MISSING
    low: Decimal | Missing = MISSING
    size: Decimal | Missing = MISSING
    package: Decimal | Missing = MISSING
    distance: Decimal | Missing = MISSING
    trigger_distance: Decimal | Missing = MISSING
    high_count: int | Missing = MISSING
    low_count: int | Missing = MISSING
    soft_bounds: bool | Missing = MISSING
    cr_warnings: list[JsonValue] = []
    if channel != MISSING:
        high, low, size = channel.high, channel.low, channel.size
        package = size + max(scale.point, scale.snap(size * params.zn_size))
        used.add("zn_size")
        if grid != MISSING and stop.price != MISSING:
            distance = abs(grid.outer - stop.price)
            trigger_distance = abs(grid.trigger_level - stop.price)
        if atr != MISSING:
            used.update(("cr_size_soft_bounds", "touch_tolerance_atr", "touch_lookback_days"))
            soft_bounds = params.cr_size_soft_bounds[0] <= size / atr <= params.cr_size_soft_bounds[1]
            if not soft_bounds:
                cr_warnings.append("cr_size_outside_soft_bounds")
                warnings.append("cr_size_outside_soft_bounds")
            high_count, low_count = touches(
                bars,
                channel,
                params.touch_tolerance_atr * atr,
                asof,
                params.touch_lookback_days,
            )
    return {
        "cr_high": scale.output(high),
        "cr_low": scale.output(low),
        "cr_size": scale.output(size),
        "cr_size_atr_m15": _ratio(size, atr),
        "touches_high": {
            "count": high_count,
            "lookback_days": params.touch_lookback_days,
            "rule": "m15 high within tol of cr_high then close back below",
        },
        "touches_low": {
            "count": low_count,
            "lookback_days": params.touch_lookback_days,
            "rule": "m15 low within tol of cr_low then close back above",
        },
        "checks": {
            "high_gt_low": channel != MISSING,
            "size_in_soft_bounds": soft_bounds,
            "package_size": scale.output(package),
            "package_size_atr_m15": _ratio(package, atr),
            "stop_distance_from_zn_outer_atr_m15": _ratio(distance, atr),
            **(
                {
                    "stop_distance_from_trigger": scale.output(trigger_distance),
                    "stop_distance_from_trigger_atr_m15": _ratio(trigger_distance, atr),
                }
                if params.zn_side_mode == "zn_behind_cr" else {}
            ),
            "h1_alignment": h1_alignment(side, trend),
            "warnings": cr_warnings,
        },
    }


def _param_status(params: FimatheParams, cr_input: CRInput, used: set[str]) -> JsonObject:
    statuses: JsonObject = {key: params.parameters[key].status for key in STATUS_ORDER if key in used}
    if params.zn_side_mode != "zn_on_breakout_side":
        statuses["zn_side_mode"] = params.parameters["entry_trigger_alt"].status
        statuses["entry_trigger"] = params.parameters["entry_trigger_alt"].status
    if (params.cr_tf if cr_input.cr_tf == MISSING else cr_input.cr_tf) != Timeframe.M15:
        statuses["cr_tf"] = "decisao_de_projeto"
    count = params.cr_candles if cr_input.cr_candles == MISSING else cr_input.cr_candles
    if "cr_candles" in used and count != 4:
        statuses["cr_candles"] = "decisao_de_projeto"
    for name, default in (("zn_size", 1), ("targets", (1, 2)), ("slices", (25, 50, 75))):
        if name in used and getattr(params, name) != default:
            statuses[name] = "decisao_de_projeto"
    return statuses


def _trigger_atr(
    trigger: Trigger | Missing,
    bars: Sequence[PriceBar],
    atr: Decimal | Missing,
    atr_by_close: Mapping[datetime, float],
) -> Decimal | Missing:
    if trigger == MISSING:
        return MISSING
    time = trigger.bar.bar.close_time_utc
    if time in atr_by_close:
        return _atr(atr_by_close[time])
    return atr if time == bars[-1].bar.close_time_utc else MISSING


def compute_fimathe(
    *,
    bars_m15: Sequence[Bar],
    params: FimatheParams,
    asof_utc: datetime,
    cr_input: CRInput | Missing = MISSING,
    side: SideRequest = "auto",
    plan_start_utc: datetime | Missing = MISSING,
    spread: float | Missing = MISSING,
    atr_m15: float | Missing = MISSING,
    h1_trend_state: TrendState | Missing = MISSING,
    user_stop: float | Missing = MISSING,
    user_target: float | Missing = MISSING,
    reference_entry: ReferenceEntry | float | Missing = MISSING,
    atr_m15_by_close: Mapping[datetime, float] | Missing = MISSING,
    trigger_spread_lookup: Callable[[datetime], float | Missing] | None = None,
) -> FimatheResult:
    """Calcula o bloco a partir de barras fechadas até `asof_utc`.

    `atr_m15` é a leitura no último fechamento. `atr_m15_by_close` permite
    informar também a leitura no instante de um gatilho anterior. O chamador
    seleciona planos, cotações e dados que já estavam disponíveis no replay.
    """
    asof = aware_utc(asof_utc)
    if cr_input == MISSING:
        cr_input = CRInput()
    scale = PriceScale(params.point, params.digits)
    used = {"cr_tf", "entry_trigger", "zn_side_mode", "cr_price_basis", "cr_mode", "point", "digits"}
    if params.entry_trigger == "close_beyond_cr_edge":
        used.add("entry_trigger_alt")
    warnings: list[str] = []
    channel, mark, available_at = _mark_channel(cr_input, bars_m15, params, asof, scale, used, warnings)
    if plan_start_utc != MISSING:
        plan_start_utc = aware_utc(plan_start_utc)
    starts = [instant for instant in (plan_start_utc, available_at) if instant != MISSING]
    start: datetime | Missing = max(starts) if starts else MISSING
    bars = prepare_bars(bars_m15, Timeframe.M15, asof, scale)
    close: Decimal | Missing = bars[-1].c if bars else MISSING
    resolved: Side | Missing = MISSING if side == "auto" else side
    if channel != MISSING:
        resolved = resolve_side(side, scale.display_price(channel.mid), close)
    channel, slicing = slice_channel(channel, resolved, params.slicing_threshold_usd, scale)
    if channel != MISSING:
        used.update(("slices", "slicing_mode"))
        if params.slicing_threshold_usd != MISSING:
            used.add("slicing_threshold_usd")
        if close != MISSING:
            used.add("slice_50_filter")

    ref_input = reference_entry
    if ref_input != MISSING and not isinstance(ref_input, ReferenceEntry):
        ref_input = ReferenceEntry(ref_input)
    ref = MISSING if ref_input == MISSING else scale.read(ref_input.price)
    if ref != MISSING and ref <= 0:
        ref = MISSING
    manual_stop, manual_target = scale.read(user_stop), scale.read(user_target)
    given_spread, atr = _nonnegative(spread), _atr(atr_m15)
    if channel != MISSING and given_spread != MISSING:
        used.add("spread_warn_pct")
        if given_spread / channel.size * 100 > params.spread_warn_pct:
            warnings.append("spread_warn")
    grid: Grid | Missing = MISSING
    stop = Stop()
    takes: tuple[Take, ...] = ()
    if channel != MISSING and resolved != MISSING:
        grid = build_grid(channel, resolved, params, scale)
        stop = suggest_stop(grid, params, scale, given_spread, manual_stop)
        takes = build_takes(grid, params, ref, scale)
        used.update(("stop_rule", "targets_origin"))
        if takes:
            used.update(("targets", "take_offset", "preferred_target"))

    def freeze_stop(row: PriceBar, active_grid: Grid) -> Stop:
        if params.stop_rule == "manual":
            return stop
        if row.bar.spread_points is not None:
            return suggest_stop(
                active_grid,
                params,
                scale,
                Decimal(row.bar.spread_points) * params.point,
                manual_stop,
                frozen=True,
            )
        if trigger_spread_lookup is not None:
            looked = _nonnegative(trigger_spread_lookup(row.bar.close_time_utc))
            return suggest_stop(active_grid, params, scale, looked, manual_stop, frozen=looked != MISSING)
        return stop

    history = evaluate(
        bars,
        grid,
        stop,
        takes,
        start=start,
        valid_cr=channel != MISSING,
        invalidate_on_return=params.invalidate_on_back_inside_zn and params.zn_side_mode != "zn_behind_cr",
        stop_on_trigger=freeze_stop,
    )
    if history.stop != MISSING:
        stop = history.stop
    if grid != MISSING and params.stop_rule != "manual":
        if stop.buffer_rule.startswith("buffer_fallback"):
            used.add("buffer_fallback")
            warnings.append("stop_buffer_fallback")
        else:
            used.add("stop_buffer")
    if history.since != MISSING and history.since > asof:
        history.since = MISSING
    if history.gap:
        warnings.append("gap_through_zn")
    atr_history = {} if atr_m15_by_close == MISSING else atr_m15_by_close
    trigger_atr = _trigger_atr(history.trigger, bars, atr, atr_history)
    close_vs_zn = last_close_vs_zn(channel, grid, close, scale)
    if history.state in ("buy_triggered", "sell_triggered") and close_vs_zn not in (
        "beyond_zn_outer_edge",
        "above_cr_high_zn_below",
        "below_cr_low_zn_above",
    ):
        if params.zn_side_mode == "zn_behind_cr" and close_vs_zn.startswith("inside_cr"):
            warnings.append("returned_inside_cr_after_trigger")
        else:
            warnings.append("returned_inside_zn_after_trigger")
    consumption, late_atr = consumed(grid, history.trigger, close, trigger_atr, params, scale)
    if history.trigger != MISSING:
        used.add("late_threshold_pct")
        if history.return_rule_used:
            used.add("invalidate_on_back_inside_zn")
        if trigger_atr != MISSING:
            used.add("late_flag_atr")
    if late_atr:
        warnings.append("late_atr")
    cr = _cr_dict(
        channel,
        grid,
        bars,
        asof,
        resolved,
        h1_trend_state,
        atr,
        stop,
        params,
        scale,
        used,
        warnings,
    )
    expansions: list[JsonValue] = []
    targets: list[JsonValue] = []
    if grid != MISSING:
        expansions = [take.expansion_dict(grid, scale) for take in takes]
        targets = [take.target_dict(grid, stop, ref, scale) for take in takes]
    block: JsonObject = {
        "rules_version": params.rules_version,
        "geometry_mode": params.zn_side_mode,
        "entry_trigger_mode": params.entry_trigger,
        "param_status": _param_status(params, cr_input, used),
        "side_requested": side,
        "side_resolved": resolved,
        "marking": mark,
        "cr": cr,
        "slices": levels(channel, params.slices, scale),
        "slice_50": MISSING if channel == MISSING else scale.output(channel.mid),
        "slicing": slicing,
        "zn": zone_dict(grid, scale),
        "trigger_level": {
            "price": MISSING if grid == MISSING else scale.output(grid.trigger_level),
            "rule": MISSING if grid == MISSING else grid.trigger_rule,
        },
        "box": box_dict(grid, scale),
        "expansions": expansions,
        "last_close_vs_zn": close_vs_zn,
        "last_close_vs_50": last_close_vs_50(
            channel,
            resolved,
            close,
            scale,
            enabled=params.slice_50_filter == "informational",
        ),
        "trigger": trigger_dict(grid, history.trigger, trigger_atr, scale),
        "armed": history.armed(),
        "consumed": consumption,
        "stop_suggestion": stop.to_dict(grid, ref, scale),
        "targets": targets,
        "preferred_target": params.preferred_target if targets else MISSING,
        "reference_entry": {
            "price": scale.output(ref),
            "basis": MISSING if ref_input == MISSING or ref == MISSING else ref_input.basis,
        },
        "state": history.state,
        "state_detail": history.state_detail(),
        "reversal_after_stop": MISSING,
        "user_plan_compare": compare_user_plan(manual_stop, manual_target, stop, takes, scale),
    }
    return FimatheResult(block, warnings, missing_paths(block))
