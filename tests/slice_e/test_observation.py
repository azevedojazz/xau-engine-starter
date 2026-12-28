from datetime import timedelta

import pytest
from sqlalchemy import insert

from tests.foundation.test_dossier import _row
from tests.slice_e.conftest import dossier_payload, hdr, insert_dossier
from tests.slice_e.test_calibration import PATH, START
from tests.slice_e.test_verdicts import body, post
from xau.calc.trend import double_ema_direction
from xau.calc.types import MISSING, Bar, Timeframe
from xau.models import BarRow
from xau.services.calibration import _filters
from xau.services.observation import observation


@pytest.mark.parametrize(
    "atr,rvol,a,v,alert",
    [
        (0.8, 0.8, True, True, False),
        (1.4, 1.8, True, True, False),
        (1.4001, 1.8001, False, True, True),
        (0.7999, 0.7999, False, False, False),
        (1.3, 2, True, True, True),
    ],
)
def test_thresholds(atr, rvol, a, v, alert):
    o = observation({"volatility": {"atr_ratio_20": atr}, "volume": {"rvol_20": rvol}})
    assert {k: o["filters"][k] for k in ("atr", "rvol", "atr_rvol")} == {
        "atr": a, "rvol": v, "atr_rvol": a and v
    }
    assert o["filters"]["h1"] == MISSING
    assert o["rvol_alert"] is alert


@pytest.mark.parametrize("value", [None, MISSING, True, "1", -1, float("nan"), float("inf"), 21])
def test_unavailable(value):
    flags = observation({"volume": {"rvol_20": value}, "volatility": {"atr_ratio_20": value}})["filters"]
    assert set(flags.values()) == {MISSING}
    assert observation({"volume": None, "volatility": {"atr_ratio_20": 2}})["filters"]["atr_rvol"] == MISSING


@pytest.mark.parametrize(
    "closes,direction",
    [
        (range(1, 201), "buy"),
        (range(200, 0, -1), "sell"),
        ([4] * 200, "mixed"),
        ([1] * 150 + [10] * 40 + [4] * 10, "mixed"),
        ([1] * 199, MISSING),
    ],
)
def test_direction(closes, direction):
    bars = [Bar(START + timedelta(hours=i), c, c, c, c, Timeframe.H1) for i, c in enumerate(closes)]
    assert double_ema_direction(bars) == direction
    payload = {"trend": {"h1": {"double_ema_direction": direction, "bars_available": len(bars)}}}
    assert observation(payload)["filters"]["h1"] == MISSING
    for side in ("buy", "sell"):
        expected = MISSING if direction == MISSING else side == direction
        assert observation(payload, side)["filters"]["h1"] == expected


def test_filter_denominators():
    samples = [({"atr": True}, 2.0), ({"atr": False}, -1.0), ({}, 9.0)]
    result = _filters(samples, 2)
    assert result["atr"] == {
        "n_eligible": 2,
        "n_kept": 1,
        "n_excluded": 1,
        "n_unknown": 1,
        "base_avg_r": 0.5,
        "avg_r_per_entry": 2,
        "avg_r_per_opportunity": 1,
        "status": "inconclusive",
    }
    assert result["h1"]["avg_r_per_opportunity"] == MISSING
    assert _filters(samples, 1)["atr"]["status"] == "ok"
    none = _filters(samples[1:], 1)["atr"]
    assert none["avg_r_per_entry"] == MISSING and none["avg_r_per_opportunity"] == 0


@pytest.mark.parametrize("side,aligned", [("buy", True), ("sell", False), (None, MISSING)])
def test_strength_alignment_without_adx_cutoff(side, aligned):
    close = "2026-12-10T16:00:00Z"
    adx = {"adx_14": 9, "plus_di": 15, "minus_di": 12}
    block = {"last_bar_close_utc": close, "adx": adx}
    payload = {"asof_utc": close, "price": block, "flow": block, "trend": {"h1": block, "h4": block}}
    o = observation(payload, side)
    assert {o["filters"][k] for k in ("di_m15", "di_h1", "di_h4", "di_h1_h4")} == {aligned}
    assert o["strength"]["h4"]["direction"] == "buy"
    adx["minus_di"] = 15
    assert observation(payload, "sell")["filters"]["di_h1_h4"] is False
    assert observation(payload)["strength"]["m15"]["direction"] == "neutral"
    adx["minus_di"] = 25
    assert observation(payload, "sell")["filters"]["di_h1_h4"] is True
    adx["adx_14"] = True
    assert observation(payload, "sell")["filters"]["di_h1_h4"] == MISSING


@pytest.mark.parametrize(
    "close,status",
    [
        ("2026-12-10T15:00:00Z", "stale"),
        ("2026-12-10T16:00:01Z", "unavailable"),
        ("2026-12-10T16:00:00", "unavailable"),
        (MISSING, "unavailable"),
    ],
)
def test_old_or_future_strength_excluded(close, status):
    data = {"last_bar_close_utc": close, "adx": {"adx_14": 50, "plus_di": 1, "minus_di": 10}}
    o = observation({"asof_utc": "2026-12-10T16:00:00Z", "trend": {"h1": data}}, "sell")
    assert o["strength"]["h1"]["status"] == status
    assert o["strength"]["h1"]["direction"] == MISSING
    assert o["filters"]["di_h1"] == o["filters"]["di_h1_h4"] == MISSING


def test_frozen_context_by_source(client, factory, clock):
    clock.now = START
    for source, ratio in [("mt5_push", 1.5), ("twelvedata", 1)]:
        payload = dossier_payload()
        payload.update(
            price_source=source,
            asof_utc="2026-12-10T15:45:00Z",
            volatility={"atr_ratio_20": ratio},
            volume={"rvol_20": 2},
        )
        if source == "mt5_push":
            payload["trend"] = {
                tf: {"last_bar_close_utc": "2026-12-10T15:00:00Z",
                     "adx": {"adx_14": 10, "plus_di": 30, "minus_di": 20}}
                for tf in ("h1", "h4")
            }
        insert_dossier(factory, source, payload)
        request = body(dossier_id=source, entry=4080, stop=4070)
        saved = post(client, request)
        assert saved.status_code == 201, saved.text
        with factory.begin() as session:
            session.execute(insert(BarRow), [{**_row(START, 4060), "source": source}])
        detail = client.get("/v1/verdicts/" + saved.json()["verdict_id"], headers=hdr("verdicts")).json()
        assert detail["gate"] == request["gate"]
        assert detail["observation"] == observation(payload)
    clock.advance(hours=1)
    params = {"week": "2026-W50", "horizon_h": 1}
    data = client.get(PATH, headers=hdr("read"), params=params).json()
    groups = data["enter_filters"]["by_source"]
    assert groups["mt5_push"]["atr_rvol"]["n_excluded"] == 1
    assert groups["twelvedata"]["atr_rvol"]["n_kept"] == 1
    assert groups["mt5_push"]["h1"]["n_unknown"] == 1
    assert groups["mt5_push"]["di_h1_h4"]["n_kept"] == 1
    assert groups["twelvedata"]["di_h1_h4"]["n_unknown"] == 1
    md = client.get(PATH + ".md", headers=hdr("read"), params=params).text
    assert "ATR + RVOL | 1 | 0 | 1 | 0" in md
