from dataclasses import replace
from datetime import timedelta

import pytest

from xau.calc.flow import adx_state, session_vwap
from xau.calc.management import evaluate_management, inactive_management
from xau.calc.sessions import session_state
from xau.calc.types import MISSING, Bar, utc
from xau.calc.volatility import atr_ratio_20, trigger_body_to_atr, volatility_regime
from xau.calc.volume import rvol_series, volume_regime, volume_state

BAR = Bar(utc(2026, 12, 10), 100, 103, 99, 101, tick_volume=10)


def test_relative_volume():
    zero = replace(BAR, tick_volume=0)
    assert set(volume_state([]).values()) == {MISSING}
    assert volume_state([BAR])["tick_volume"] == 10
    assert volume_state([zero] * 20) == dict(
        tick_volume=0, sma_20=MISSING, rvol_20=MISSING, volume_regime=MISSING
    )
    assert rvol_series([BAR, zero, BAR, BAR], 2) == [None, 0, 2, 1]
    assert volume_state([BAR] * 19 + [zero]) == dict(
        tick_volume=0, sma_20=9.5, rvol_20=0, volume_regime="low"
    )
    assert [volume_regime(x) for x in (MISSING, 0.74, 0.75, 1.3, 1.31)] == [
        MISSING,
        "low",
        "normal",
        "normal",
        "high",
    ]


def test_volatility():
    for values in ([], [1] * 19, [1] * 20 + [None], [0] * 20):
        assert atr_ratio_20(values) == MISSING
    assert atr_ratio_20([100, 1, None, 2], 2) == 1.3333
    assert [volatility_regime(x) for x in (MISSING, 0.79, 0.8, 1.25, 1.26)] == [
        MISSING,
        "compressed",
        "normal",
        "normal",
        "expanding",
    ]
    assert trigger_body_to_atr(BAR, 3) == 0.3333
    assert (
        trigger_body_to_atr(None, 1)
        == trigger_body_to_atr(BAR, 0)
        == trigger_body_to_atr(BAR, MISSING)
        == MISSING
    )


def test_flow():
    flat = replace(BAR, o=104, h=104, l=104, c=104, tick_volume=5)
    prior = replace(flat, open_time_utc=BAR.open_time_utc - timedelta(minutes=15))
    assert session_vwap([prior, BAR, flat]) == {"value": 102, "price_vs_vwap": "above"}
    assert session_vwap([BAR])["price_vs_vwap"] == "at"
    assert session_vwap([flat, BAR])["price_vs_vwap"] == "below"
    assert (
        session_vwap([])
        == session_vwap([replace(BAR, tick_volume=0)])
        == dict(value=MISSING, price_vs_vwap=MISSING)
    )
    assert set(adx_state([flat] * 28).values()) == set(adx_state([BAR] * 27).values()) == {MISSING}
    trend = [replace(BAR, h=103 + i, l=99 + i, c=101 + i, o=100 + i) for i in range(30)]
    assert adx_state(trend[:28]) == dict(adx_14=100, adx_regime="strong", plus_di=25, minus_di=0)
    assert adx_state(trend[::-1])["minus_di"] == 25
    assert adx_state([BAR] * 28)["adx_regime"] == "weak"
    mixed = [trend[i] for i in (0, 1, 0, 1, 0)]
    assert adx_state(mixed, 2) == dict(adx_14=25, adx_regime="moderate", plus_di=9.38, minus_di=15.62)


@pytest.mark.parametrize(
    ("day", "hour", "expected"),
    [
        (10, 2, "asia"),
        (10, 9, "london"),
        (10, 14, "ny_overlap"),
        (10, 18, "ny_late"),
        (10, 23, "ny_late"),
        (12, 14, "market_closed"),
    ],
)
def test_liquidity(day, hour, expected):
    assert session_state(utc(2026, 12, day, hour))["liquidity_session"] == expected


def test_management():
    f = {
        "state": "buy_triggered",
        "trigger": {"bar": {"c": 100}},
        "last_close_vs_zn": "beyond_zn_outer_edge",
        "targets": [{"label": "T1", "price": 110}, {"label": "T2", "price": 120}],
    }

    def assess(bar=BAR, vol="normal", risk="normal", minutes=MISSING, count=MISSING):
        return evaluate_management(
            f,
            bar,
            {"volume_regime": vol, "rvol_20": 2 if vol == "high" else 1},
            {"volatility_regime": risk},
            count,
            minutes,
        )

    assert assess()["status"] == "hold"
    assert assess(count=3)["new_headlines_since_entry"] == 3
    assert assess(risk="expanding")["volatility_signal"] == "expanding_in_favor"
    assert assess()["distance_to_t2_usd"] == 19
    for result in (
        assess(vol="low"),
        assess(risk="compressed"),
        assess(count=3),
        assess(minutes=16),
        assess(minutes=60),
        assess(replace(BAR, c=107)),
    ):
        assert result["status"] == "protect_be" and result["reasons"]
        assert result["alerts"] == [{"code": result["reasons"][0], "severity": "caution"}]
    assert assess(minutes=61)["status"] == "hold"
    f["state"] = "sell_triggered"
    assert assess()["distance_to_t1_usd"] == -9
    for result in (
        assess(vol="high"),
        assess(risk="expanding"),
        assess(minutes=0),
        assess(minutes=15, count=3),
    ):
        assert result["status"] == "reduce_or_exit" and result["reasons"]
    assert assess(vol="high")["alerts"] == [{"code": "volume_climax_against", "severity": "info"}]
    assert assess(minutes=15)["alerts"] == [{"code": "upcoming_high_impact_event", "severity": "high"}]
    f["last_close_vs_zn"] = "beyond_cr_inside_zn"
    assert assess()["reasons"] == ["returned_inside_zn"]
    assert assess()["alerts"] == [{"code": "returned_inside_zn", "severity": "caution"}]
    combined = assess(vol="high", risk="expanding", count=3, minutes=15)
    assert combined["alerts"] == [
        {"code": "volatility_expanding_against", "severity": "high"},
        {"code": "upcoming_high_impact_event", "severity": "high"},
        {"code": "returned_inside_zn", "severity": "caution"},
        {"code": "new_headlines_since_entry", "severity": "caution"},
        {"code": "volume_climax_against", "severity": "info"},
    ]
    assert "new_headlines_since_entry" not in combined["reasons"]
    for pos in ("inside_cr_above_50", "beyond_cr_opposite_side"):
        f["last_close_vs_zn"] = pos
        res = assess()
        assert res["closed_back_inside_zn"] is True
        assert res["status"] == "reduce_or_exit"
        assert res["reasons"] == ["returned_inside_zn"]
    f["state_detail"] = {"invalidated": True}
    assert not assess()["active"]
    assert assess(count=3)["new_headlines_since_entry"] == MISSING
    assert inactive_management()["new_headlines_since_entry"] == MISSING
    assert evaluate_management({}, None, {}, {}, 3, 5) == dict(
        active=False,
        status=MISSING,
        reasons=[],
        alerts=[],
        volume_signal=MISSING,
        volatility_signal=MISSING,
        closed_back_inside_zn=MISSING,
        distance_to_t1_usd=MISSING,
        distance_to_t2_usd=MISSING,
        new_headlines_since_entry=MISSING,
        next_event_minutes=5,
    )


def test_management_uses_regime_before_rvol_rounding():
    volume = volume_state([replace(BAR, tick_volume=18700)] * 19 + [replace(BAR, tick_volume=24701)])
    assert volume["volume_regime"] == "high" and volume["rvol_20"] == 1.30
    result = evaluate_management({"state": "sell_triggered"}, BAR, volume, {})
    assert result["volume_signal"] == "climax_against"
