import json
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from hypothesis import example, given
from hypothesis import strategies as st

from xau.calc.fimathe import CRInput, compute_fimathe, load_fimathe_params
from xau.calc.types import MISSING, Bar, Timeframe, utc

DEFAULTS = load_fimathe_params(Path(__file__).resolve().parents[2] / "config/fimathe.yaml")
START = utc(2026, 12, 10, 23)


def price(ticks):
    rounded_ticks = Decimal(ticks).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return float(rounded_ticks / 100)


@given(
    low=st.integers(100_000, 800_000),
    size=st.integers(1, 50_000),
    spread=st.integers(0, 300),
    side=st.sampled_from(["buy", "sell"]),
)
@example(low=406_200, size=1, spread=30, side="buy")
@example(low=406_200, size=1, spread=0, side="sell")
def test_vision_geometry_on_tick_grid(low, size, spread, side):
    high = low + size
    result = compute_fimathe(
        bars_m15=[],
        cr_input=CRInput(cr_low=price(low), cr_high=price(high)),
        side=side,
        params=DEFAULTS,
        asof_utc=START,
        spread=price(spread),
    ).to_dict()
    assert result["cr"]["cr_size"] == result["zn"]["zn_size"] == price(size)
    assert result["slice_50"] == price(low + Decimal(size) / 2)
    assert [item["price"] for item in result["slices"]] == [
        price(low + Decimal(size) * n / 4) for n in (1, 2, 3)
    ]
    if side == "buy":
        zn_low, zn_high, outer, stop, direction = high, high + size, high + size, low - spread, 1
    else:
        zn_low, zn_high, outer, stop, direction = low - size, low, low - size, high + spread, -1
    assert result["zn"]["zn_low"] == price(zn_low)
    assert result["zn"]["zn_high"] == price(zn_high)
    assert result["trigger_level"]["price"] == result["zn"]["zn_outer_edge"] == price(outer)
    assert result["box"]["size"] == price(2 * size)
    assert result["stop_suggestion"]["price"] == price(stop)
    assert result["stop_suggestion"]["distance_from_zn_outer_edge"] == price(2 * size + spread)
    assert [item["price"] for item in result["targets"]] == [
        price(outer + direction * n * size) for n in (1, 2)
    ]


@given(
    candles=st.lists(
        st.tuples(st.integers(404_800, 408_700), st.integers(0, 400), st.integers(0, 400)),
        max_size=25,
    ),
    cutoff=st.integers(0, 25 * 15),
    side=st.sampled_from(["buy", "sell", "auto"]),
    mode=st.sampled_from(["manual", "opening_channel"]),
    spread=st.one_of(st.just(MISSING), st.integers(0, 300).map(price)),
)
def test_replay_matches_live_bytes_and_has_no_null(candles, cutoff, side, mode, spread):
    bars = []
    prev = 406_600
    for index, (close, up, down) in enumerate(candles):
        bars.append(
            Bar(
                START + index * Timeframe.M15.delta,
                price(prev),
                price(max(prev, close) + up),
                price(min(prev, close) - down),
                price(close),
            )
        )
        prev = close
    asof = START + timedelta(minutes=cutoff)
    live = [bar for bar in bars if bar.close_time_utc <= asof]
    cr = CRInput(cr_mode=mode, cr_high=4070, cr_low=4062, cr_start=START)
    kwargs = {"params": DEFAULTS, "asof_utc": asof, "cr_input": cr, "side": side, "spread": spread}
    replay_result = compute_fimathe(bars_m15=list(reversed(bars)), **kwargs)
    live_result = compute_fimathe(bars_m15=live, **kwargs)
    replay = json.dumps(replay_result.to_dict(), allow_nan=False)
    assert replay == json.dumps(live_result.to_dict(), allow_nan=False)
    assert replay_result.warnings == live_result.warnings
    assert replay_result.missing_paths == live_result.missing_paths

    def absent_paths(value, path=""):
        assert value is not None
        if value == MISSING:
            yield path
        elif isinstance(value, dict):
            for key, item in value.items():
                yield from absent_paths(item, ".".join(filter(None, (path, key))))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield from absent_paths(item, f"{path}[{index}]")

    assert replay_result.missing_paths == list(absent_paths(replay_result.to_dict()))
