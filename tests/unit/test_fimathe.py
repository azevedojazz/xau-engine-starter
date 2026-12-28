import json
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from xau.calc.fimathe import (
    CRInput,
    ReferenceEntry,
    StartNotAligned,
    apply_overrides,
    compute_fimathe,
    load_fimathe_params,
)
from xau.calc.fimathe.channel import Channel, PriceScale
from xau.calc.fimathe.zone import last_close_vs_zn
from xau.calc.types import MISSING, Bar, Timeframe, utc

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config/fimathe.yaml"
START = utc(2026, 12, 10, 23)
CR = CRInput(cr_low=4062, cr_high=4070)
CASES = [
    case
    for path in sorted((ROOT / "tests/fimathe_cases").glob("*.yaml"))
    for case in yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
]


@pytest.fixture(scope="module")
def config():
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def defaults():
    return load_fimathe_params(CONFIG)


def lookup(value, path):
    for part in path.split("."):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_fimathe_case(case, config):
    raw = deepcopy(config)
    for name, value in case.get("params", {}).items():
        raw[name]["value"] = value
    params = load_fimathe_params(raw)
    rows = case.get("bars", [])
    minutes = case.get("bar_minutes", [index * 15 for index in range(len(rows))])
    bars = [
        Bar(START + timedelta(minutes=minute), *values) for minute, values in zip(minutes, rows, strict=True)
    ]
    offsets = {
        bar.open_time_utc: offset
        for bar, offset in zip(bars, case.get("offsets", [MISSING] * len(bars)), strict=True)
        if offset != MISSING
    }
    cr_kwargs = {"cr_low": 4062, "cr_high": 4070, **case.get("cr", {}), "server_utc_offsets": offsets}
    if "cr_start" in cr_kwargs:
        cr_kwargs["cr_start"] = datetime.fromisoformat(cr_kwargs["cr_start"])
    kwargs = {
        "bars_m15": bars,
        "cr_input": CRInput(**cr_kwargs),
        "side": case.get("side", "auto"),
        "params": params,
        "asof_utc": datetime.fromisoformat(case["asof"]) if "asof" in case else utc(2026, 12, 11, 3),
        "atr_m15_by_close": {datetime.fromisoformat(k): v for k, v in case.get("atr_by_close", {}).items()},
        "spread": 0.30,
        **case.get("inputs", {}),
    }
    if case.get("raises") == "StartNotAligned":
        with pytest.raises(StartNotAligned, match="start_not_aligned"):
            compute_fimathe(**kwargs)
        return
    result = compute_fimathe(**kwargs)
    assert result.warnings == case.get("warnings", [])
    payload = result.to_dict()
    for path, expected in case["expected"].items():
        actual = (
            [event["type"] for event in payload["state_detail"]["events"]]
            if path == "events"
            else lookup(payload, path)
        )
        assert actual == expected, path


def test_ordered_brief_shape_and_missing_paths(defaults):
    brief = (ROOT / "docs/brief.md").read_text(encoding="utf-8")
    start = brief.index('{\n  "schema_version": "3.0"')
    example, _ = json.JSONDecoder().raw_decode(brief[start:])
    bars = [
        Bar(START, 4069, 4074, 4069, 4073),
        Bar(START + timedelta(minutes=15), 4073, 4079.5, 4073, 4079.5),
    ]
    result = compute_fimathe(
        bars_m15=bars,
        cr_input=CR,
        side="buy",
        params=defaults,
        asof_utc=bars[-1].close_time_utc,
        atr_m15=7.9,
        spread=0.3,
        reference_entry=ReferenceEntry(4079.8, "ask_at_asof"),
    )
    payload = result.to_dict()

    def assert_order(sample, actual):
        if isinstance(sample, dict):
            assert list(actual) == list(sample)
            for key in sample.keys() - {"param_status"}:
                assert_order(sample[key], actual[key])
        elif isinstance(sample, list):
            for expected, entry in zip(sample, actual, strict=bool(sample)):
                assert_order(expected, entry)

    assert_order(example["fimathe"], payload)
    assert payload["consumed"]["current_expansion1_consumed_pct"] == 18.75
    assert result.missing_paths == [
        "marking.plan_id",
        "marking.start_utc",
        "marking.start_server_time",
        "marking.notes",
        "cr.checks.h1_alignment",
        "reversal_after_stop",
        "user_plan_compare.stop",
        "user_plan_compare.target",
    ]
    assert payload["preferred_target"] == "T1"
    assert payload["reference_entry"]["basis"] == "ask_at_asof"
    assert payload["state_detail"]["events"] == [
        {"type": "armed_entered_zn", "time_utc": "2026-12-10T23:15:00Z"},
        {"type": "trigger_close_beyond_zn", "time_utc": "2026-12-10T23:30:00Z"},
    ]
    assert {"entry_trigger_alt", "cr_start", "cr_candles", "buffer_fallback", "min_rr", "pcm"}.isdisjoint(
        payload["param_status"]
    )
    payload["cr"]["cr_size"] = 0
    assert result.to_dict()["cr"]["cr_size"] == 8


@pytest.mark.parametrize("side,extreme,close", [("buy", 4083, 4077), ("sell", 4049, 4055)])
def test_retest_preserves_peak_and_late_flag(defaults, side, extreme, close):
    bars = [
        Bar(START, extreme, extreme, extreme, extreme),
        Bar(START + timedelta(minutes=15), close, close, close, close),
    ]
    result = compute_fimathe(
        bars_m15=bars, cr_input=CR, side=side, params=defaults, asof_utc=bars[-1].close_time_utc
    )
    assert "returned_inside_zn_after_trigger" in result.warnings
    consumed = result.to_dict()["consumed"]
    assert consumed["trigger_close_consumed_pct"] == 62.5
    assert consumed["expansion1_consumed_pct"] == 62.5
    assert consumed["current_expansion1_consumed_pct"] == -12.5
    assert consumed["late_flag"] is True


def test_auto_without_a_closed_bar_has_no_side_or_consumption(defaults):
    result = compute_fimathe(
        bars_m15=[Bar(START, 4070, 4080, 4070, 4080)],
        cr_input=CR,
        params=defaults,
        asof_utc=START,
    )
    assert result.to_dict()["side_resolved"] == MISSING
    assert "consumed.trigger_close_consumed_pct" in result.missing_paths
    assert "consumed.current_expansion1_consumed_pct" in result.missing_paths


def test_plan_start_and_closed_bar_cutoffs(defaults):
    bars = [
        Bar(START, 4070, 4080, 4070, 4080),
        Bar(START + timedelta(minutes=15), 4080, 4080, 4079, 4079),
    ]
    kwargs = {"bars_m15": bars, "params": defaults, "cr_input": CR, "side": "buy", "spread": 0.3}
    future = compute_fimathe(**kwargs, plan_start_utc=bars[0].close_time_utc, asof_utc=START).to_dict()
    assert future["state_detail"]["since_utc"] == MISSING
    assert future["consumed"]["current_expansion1_consumed_pct"] == MISSING
    at_boundary = compute_fimathe(
        **kwargs,
        plan_start_utc=bars[0].close_time_utc,
        asof_utc=bars[0].close_time_utc,
    ).to_dict()
    assert at_boundary["state"] == "waiting"
    assert at_boundary["trigger"]["occurred"] is False
    live = compute_fimathe(**kwargs, plan_start_utc=bars[0].close_time_utc, asof_utc=bars[1].close_time_utc)
    assert live.to_dict()["trigger"]["bar_open_utc"] == "2026-12-10T23:15:00Z"
    assert "gap_through_zn" not in live.warnings


def test_opening_other_timeframe_but_only_m15_can_trigger(config):
    config = deepcopy(config)
    config["cr_mode"]["value"] = "opening_channel"
    config["cr_start"]["value"] = "2026-12-10T20:00:00-03:00"
    config["cr_candles"]["value"] = 1
    params = load_fimathe_params(config)
    higher = Bar(START, 4066, 4070, 4062, 4070, tf=Timeframe.H1)
    old = Bar(START, 4070, 4080, 4070, 4080)
    new = Bar(higher.close_time_utc, 4070, 4080, 4070, 4079)
    result = compute_fimathe(
        bars_m15=[higher, old, new],
        cr_input=CRInput(cr_tf=Timeframe.H1, bars=[higher]),
        side="buy",
        params=params,
        asof_utc=new.close_time_utc,
        spread=0.3,
    ).to_dict()
    assert result["marking"]["cr_tf"] == "H1"
    assert result["param_status"]["cr_tf"] == "decisao_de_projeto"
    assert result["trigger"]["bar_open_utc"] == "2026-12-11T00:00:00Z"


def test_overrides_are_explicit_and_preserve_metadata(defaults):
    overrides = {
        "FIMATHE_CR_TF": "H1",
        "FIMATHE_CR_CANDLES": "3",
        "FIMATHE_CR_PRICE_BASIS": "body",
        "FIMATHE_ZN_SIDE_MODE": "opposite_to_breakout",
        "FIMATHE_ENTRY_TRIGGER": "close_beyond_cr_edge",
        "FIMATHE_STOP_RULE": "inside_cr_edge",
        "FIMATHE_TARGETS_ORIGIN": "cr_edge",
        "FIMATHE_STOP_BUFFER_SPREAD_MULT": " 2.5 ",
        "FIMATHE_LATE_THRESHOLD_PCT": "80",
        "FIMATHE_INVALIDATE_ON_BACK_INSIDE_ZN": "True",
        "FIMATHE_SLICING_THRESHOLD_USD": "10",
        "SPREAD_WARN_PCT": "20",
        "LATE_FLAG_ATR": "2",
        "TOUCH_TOLERANCE_ATR": "0.5",
        "UNRELATED": "unrelated",
    }
    params = apply_overrides(defaults, overrides)
    assert (
        params.cr_tf,
        params.cr_candles,
        params.opening_price_basis,
        params.zn_side_mode,
        params.entry_trigger,
        params.stop_rule,
        params.targets_origin,
        params.stop_buffer,
        params.late_threshold_pct,
        params.invalidate_on_back_inside_zn,
        params.slicing_threshold_usd,
        params.spread_warn_pct,
        params.late_flag_atr,
        params.touch_tolerance_atr,
    ) == (
        Timeframe.H1,
        3,
        "body",
        "opposite_to_breakout",
        "close_beyond_cr_edge",
        "inside_cr_edge",
        "cr_edge",
        2.5,
        80,
        True,
        10,
        20,
        2,
        0.5,
    )
    assert params.parameters["stop_buffer"].source == defaults.parameters["stop_buffer"].source
    assert defaults.cr_tf == Timeframe.M15
    assert apply_overrides(params, {"FIMATHE_SLICING_THRESHOLD_USD": "  "}).slicing_threshold_usd == MISSING


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("entry_trigger", "close_beyond_cr_edge", "same geometry"),
        ("cr_mode", "pcm", "expected one of"),
        ("cr_price_basis", "wick", "define a basis"),
        ("point", "not-a-number", "invalid numeric"),
        ("point", "NaN", "expected a finite number"),
        ("point", 0.005, "expected a finite number"),
        ("point", 0.015, "representable"),
        ("digits", 1.5, "expected an integer"),
        ("slicing_mode", "breakout_half", "requires slicing_threshold_usd"),
        ("targets", 2, "expected a sequence"),
        ("targets", [1], "expected an increasing pair"),
        ("targets", [2, 1], "expected an increasing pair"),
        ("targets", [0, 2], "invalid ZN or target"),
        ("zn_size", 0, "invalid ZN or target"),
        ("slices", [25, 101], "invalid ZN or target"),
    ],
)
def test_invalid_parameter_values(config, key, value, error):
    raw = deepcopy(config)
    raw[key]["value"] = value
    with pytest.raises(ValueError, match=error):
        load_fimathe_params(raw)


def test_config_record_errors_and_alt_enabled(config, tmp_path):
    path = tmp_path / "invalid.yaml"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a mapping"):
        load_fimathe_params(path)
    raw = deepcopy(config)
    raw["cr_tf"] = "M15"
    with pytest.raises(ValueError, match="expected a parameter record"):
        load_fimathe_params(raw)
    raw = deepcopy(config)
    raw["entry_trigger_alt"]["enabled"] = True
    raw["zn_side_mode"]["value"] = "opposite_to_breakout"
    assert apply_overrides(load_fimathe_params(raw), {}).entry_trigger == "close_beyond_cr_edge"


@pytest.mark.parametrize(
    ("cr_input", "asof_utc", "error"),
    [
        (CR, START.replace(tzinfo=None), "timezone-aware"),
        (CRInput(cr_mode="opening_channel", cr_price_basis="manual"), START, "needs wick or body"),
        (CRInput(cr_mode="opening_channel", cr_start=START, cr_candles=0), START, "must be positive"),
    ],
)
def test_invalid_calc_request(defaults, cr_input, asof_utc, error):
    with pytest.raises(ValueError, match=error):
        compute_fimathe(bars_m15=[], params=defaults, asof_utc=asof_utc, cr_input=cr_input)


def test_missing_cr_input(defaults):
    result = compute_fimathe(bars_m15=[], params=defaults, asof_utc=START)
    assert result.to_dict()["state"] == "no_cr"
    assert result.to_dict()["side_resolved"] == MISSING
    assert result.to_dict()["preferred_target"] == MISSING


@pytest.mark.parametrize(("close", "expected"), [(4061, "below_cr_low"), (4071, "above_cr_high")])
def test_close_location_without_a_directional_grid(close, expected):
    channel = Channel(Decimal(4062), Decimal(4070))
    assert last_close_vs_zn(channel, MISSING, Decimal(close), PriceScale(Decimal("0.01"), 2)) == expected


@pytest.mark.parametrize(("side", "stop", "target"), [("buy", 4061.98, 4085.98), ("sell", 4070.02, 4046.02)])
def test_half_tick_buffer_and_take_offset_are_symmetric(config, side, stop, target):
    raw = deepcopy(config)
    raw["stop_buffer"]["value"] = 0.05
    raw["take_offset"]["value"] = 0.015
    result = compute_fimathe(
        bars_m15=[],
        cr_input=CR,
        side=side,
        params=load_fimathe_params(raw),
        asof_utc=START,
        spread=0.30,
    ).to_dict()
    assert result["stop_suggestion"]["price"] == stop
    assert result["targets"][0]["price"] == target


@pytest.mark.parametrize("asof_spread", [0.10, 0.30, MISSING])
def test_trigger_bar_spread_freezes_stop_after_spread_widens(defaults, asof_spread):
    bars = [
        Bar(START, 4070, 4079, 4070, 4079, spread_points=10),
        Bar(START + timedelta(minutes=15), 4079, 4080, 4061.80, 4079, spread_points=30),
    ]
    result = compute_fimathe(
        bars_m15=bars,
        cr_input=CR,
        side="buy",
        params=defaults,
        asof_utc=bars[-1].close_time_utc,
        spread=asof_spread,
    )
    payload = result.to_dict()
    assert payload["stop_suggestion"]["price"] == 4061.9
    assert payload["stop_suggestion"]["buffer"] == 0.1
    assert payload["stop_suggestion"]["buffer_rule"].startswith("trigger_bar_spread")
    assert payload["state"] == "invalidated"
    assert payload["state_detail"]["invalidation_reason"] == "stop_level_hit"
    assert "stop_buffer_fallback" not in result.warnings
    assert "stop_buffer" in payload["param_status"]
    assert "buffer_fallback" not in payload["param_status"]


def test_trigger_bar_without_spread_uses_asof_or_fallback(defaults):
    bars = [
        Bar(START, 4070, 4079, 4070, 4079),
        Bar(START + timedelta(minutes=15), 4079, 4080, 4061.80, 4079),
    ]
    result = compute_fimathe(
        bars_m15=bars,
        cr_input=CR,
        side="buy",
        params=defaults,
        asof_utc=bars[-1].close_time_utc,
        spread=MISSING,
    )
    payload = result.to_dict()
    assert payload["stop_suggestion"]["price"] == 4061.99
    assert "stop_buffer_fallback" in result.warnings
    assert "buffer_fallback" in payload["param_status"]


@pytest.mark.parametrize(("looked", "expected"), [(MISSING, 4061.99), (0.1, 4061.90)])
def test_stop_uses_only_spread_known_at_trigger(defaults, looked, expected):
    trigger = Bar(START, 4070, 4079, 4070, 4079)
    calls = []

    def lookup_spread(at):
        calls.append(at)
        return looked

    result = compute_fimathe(
        bars_m15=[trigger, Bar(trigger.close_time_utc, 4079, 4080, 4061.80, 4079)],
        params=defaults,
        asof_utc=START + timedelta(minutes=30),
        cr_input=CR,
        side="buy",
        spread=0.8,
        trigger_spread_lookup=lookup_spread,
    )
    assert calls == [trigger.close_time_utc]
    assert result.to_dict()["stop_suggestion"]["price"] == expected
    assert ("stop_buffer_fallback" in result.warnings) == (looked == MISSING)
    assert result.to_dict()["state"] == "invalidated"


def test_manual_trigger_stop_never_looks_up_spread(defaults):
    result = compute_fimathe(
        bars_m15=[Bar(START, 4070, 4079, 4070, 4079)],
        params=apply_overrides(defaults, {"FIMATHE_STOP_RULE": "manual"}),
        asof_utc=START + timedelta(minutes=15),
        cr_input=CR,
        side="buy",
        user_stop=4060,
        trigger_spread_lookup=lambda _: pytest.fail("manual stop requested a quote"),
    )
    assert result.to_dict()["stop_suggestion"]["price"] == 4060


@pytest.mark.parametrize("side,close", [("buy", 4082), ("sell", 4050)])
def test_consumption_at_trigger_close(defaults, side, close):
    bar = Bar(START, close, close + 1, close - 1, close)
    result = compute_fimathe(
        bars_m15=[bar], cr_input=CR, side=side, params=defaults, asof_utc=bar.close_time_utc
    ).to_dict()["consumed"]
    assert result["trigger_close_consumed_pct"] == 50
    assert result["expansion1_consumed_pct"] == 62.5
    assert result["late_flag"] is True


@pytest.mark.parametrize("side,direction", [("sell", -1), ("buy", 1)])
@pytest.mark.parametrize("behind", [True, False])
def test_trend_and_reversal_edges(defaults, side, direction, behind):
    params = apply_overrides(defaults, {
        "FIMATHE_ZN_SIDE_MODE": "zn_behind_cr",
        "FIMATHE_ENTRY_TRIGGER": "close_beyond_cr_edge",
    }) if behind else defaults
    entry = 4070 if side == "buy" else 4062
    edge = entry if behind else entry + direction * 8
    far = edge - direction * 16

    def run(*closes):
        bars = [Bar(START + timedelta(minutes=i*15), p, p, p, p) for i, p in enumerate(closes)]
        return compute_fimathe(
            bars_m15=bars, params=params, cr_input=CR, side=side,
            spread=0.50, atr_m15=4, asof_utc=START + timedelta(hours=3),
        ).to_dict()

    initial = run(4066, edge)
    assert initial["state"] == ("waiting" if behind else side + "_armed")
    assert initial["trigger_level"]["price"] == edge
    assert initial["zn"]["zn_outer_edge"] == (far if behind else edge)
    assert initial["stop_suggestion"]["price"] == far - direction * 0.5
    assert [t["price"] for t in initial["targets"]] == [edge + direction * n for n in (8, 16)]
    cross = edge + direction * 2
    triggered = run(edge, cross)
    assert triggered["state"] == side + "_triggered"
    assert triggered["consumed"]["trigger_close_consumed_pct"] == 25
    if behind:
        assert initial["cr"]["checks"]["stop_distance_from_trigger"] == 16.5
        assert initial["cr"]["checks"]["stop_distance_from_trigger_atr_m15"] == 4.13
        assert run(cross, far + direction, far)["state"] == side + "_triggered"
        assert run(cross, 4066)["state_detail"]["events"][-1]["type"] == "closed_back_inside_cr"
        breach = far - direction * 0.1
        for result in [run(cross, breach), run(breach, cross)]:
            assert result["state_detail"]["invalidation_reason"] == "closed_beyond_zn_outer_edge"
            assert result["state"] == "invalidated"
        assert not run(breach, cross)["trigger"]["occurred"]
