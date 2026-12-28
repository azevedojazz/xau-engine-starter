"""Critério 26: news_risk.score_1_5 — bordas da tabela §6.2.5 (≥15 casos)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import yaml

from xau.calc.event_risk import (
    EVENT_RISK_VERSION,
    CalendarEventRef,
    load_event_risk_params,
    load_event_risk_params_from_yaml,
    news_risk_score,
)
from xau.calc.types import utc

ASOF = utc(2026, 12, 10, 12, 0)
ROOT = Path(__file__).resolve().parents[2]


def _ev(minutes: float, currency: str = "USD", impact: str = "High") -> CalendarEventRef:
    return CalendarEventRef(
        currency=currency,
        impact=impact,
        time_utc=ASOF + timedelta(minutes=minutes),
        title=f"{currency}-{impact}-{minutes}",
    )


def _score(events: list[CalendarEventRef]) -> int:
    return int(news_risk_score(events, ASOF)["score_1_5"])


def test_load_yaml_params() -> None:
    raw = yaml.safe_load((ROOT / "config" / "event_risk.yaml").read_text(encoding="utf-8"))
    params = load_event_risk_params(raw)
    assert params.version == EVENT_RISK_VERSION
    out = news_risk_score([_ev(0)], ASOF, params)
    assert out["version"] == "event_risk.v1"
    assert out["reasons"]


def test_load_event_risk_params_from_yaml() -> None:
    params = load_event_risk_params_from_yaml(ROOT / "config" / "event_risk.yaml")
    assert params.version == EVENT_RISK_VERSION
    assert params.score4_usd_high_behind == (-60, -15)
    assert params.other_high_currencies == ("EUR", "GBP", "JPY", "CNY")
    assert _score([_ev(-60)]) == 4


def test_boundaries_score5_closed() -> None:
    # -15 ≤ m ≤ +30 → 5
    assert _score([_ev(-15)]) == 5
    assert _score([_ev(0)]) == 5
    assert _score([_ev(30)]) == 5


def test_boundaries_score4_behind_and_ahead() -> None:
    # [-60, -15) → 4; -14 is inside score-5 window
    assert _score([_ev(-60)]) == 4
    assert _score([_ev(-15)]) == 5  # closed into 5
    assert _score([_ev(-14)]) == 5
    # (30, 120] → 4
    assert _score([_ev(31)]) == 4
    assert _score([_ev(120)]) == 4
    assert _score([_ev(121)]) == 3  # enters (120, 240]


def test_boundaries_score3_and_2() -> None:
    assert _score([_ev(240)]) == 3
    assert _score([_ev(241)]) == 1
    assert _score([_ev(30, impact="Medium")]) == 3
    assert _score([_ev(-15, impact="Medium")]) == 3
    assert _score([_ev(31, impact="Medium")]) == 2
    assert _score([_ev(240, impact="Medium")]) == 2
    assert _score([_ev(241, impact="Medium")]) == 1


def test_other_currency_high_in_score5_window() -> None:
    for cur in ("EUR", "GBP", "JPY", "CNY"):
        assert _score([_ev(0, currency=cur, impact="High")]) == 4
    # Outside window → 1
    assert _score([_ev(60, currency="EUR", impact="High")]) == 1


def test_usd_vs_eur_and_medium_vs_high() -> None:
    assert _score([_ev(0, currency="USD", impact="High")]) == 5
    assert _score([_ev(0, currency="EUR", impact="High")]) == 4
    assert _score([_ev(0, currency="USD", impact="Medium")]) == 3
    assert _score([_ev(0, currency="EUR", impact="Medium")]) == 1


def test_no_event_is_one_with_reason() -> None:
    out = news_risk_score([], ASOF)
    assert out["score_1_5"] == 1
    assert out["reasons"]


def test_highest_score_wins() -> None:
    # Medium far ahead (2) + High in window (5) → 5
    assert _score([_ev(100, impact="Medium"), _ev(0, impact="High")]) == 5
