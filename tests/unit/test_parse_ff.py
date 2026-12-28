"""Critério 27 + 29 (parte FF): parse faireconomy, DST, dedupe."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from xau.calc.types import MISSING
from xau.collectors.parse_ff import parse_ff_calendar, parse_ff_event

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ff_calendar_thisweek.json"


def test_criterion_27_offset_to_utc_and_brt() -> None:
    raw = {
        "title": "Unemployment Claims",
        "country": "USD",
        "date": "2026-12-10T08:30:00-05:00",
        "impact": "High",
        "forecast": "220K",
        "previous": "210K",
    }
    ev = parse_ff_event(raw)
    assert ev is not None
    assert ev["time_utc"] == datetime(2026, 12, 10, 13, 30, tzinfo=UTC)
    assert ev["time_utc_iso"] == "2026-12-10T13:30:00Z"
    assert ev["time_brt"] == "2026-12-10T10:30:00-03:00"
    assert ev["actual"] == MISSING


def test_us_dst_week_minus_four() -> None:
    # July 2026 — US on EDT (UTC-4)
    raw = {
        "title": "CPI m/m",
        "country": "USD",
        "date": "2026-07-15T08:30:00-04:00",
        "impact": "High",
        "forecast": "0.2%",
        "previous": "0.1%",
    }
    ev = parse_ff_event(raw)
    assert ev is not None
    assert ev["time_utc_iso"] == "2026-07-15T12:30:00Z"
    assert ev["time_brt"] == "2026-07-15T09:30:00-03:00"


def test_empty_forecast_previous_missing() -> None:
    ev = parse_ff_event(
        {
            "title": "ECB Press Conference",
            "country": "EUR",
            "date": "2026-12-11T14:45:00+01:00",
            "impact": "High",
            "forecast": "",
            "previous": "",
        }
    )
    assert ev is not None
    assert ev["forecast"] == MISSING
    assert ev["previous"] == MISSING
    assert ev["actual"] == MISSING


def test_all_day_and_tentative_dropped() -> None:
    assert parse_ff_event(
        {"title": "Bank Holiday", "country": "JPY", "date": "All Day", "impact": "Holiday"}
    ) is None
    assert parse_ff_event(
        {"title": "Tentative Speech", "country": "GBP", "date": "Tentative", "impact": "Low"}
    ) is None


def test_fixture_dedupe_and_parse() -> None:
    events = parse_ff_calendar(FIXTURE.read_text(encoding="utf-8"))
    titles = [e["title"] for e in events]
    # Duplicate Unemployment Claims and ANZ appear once each.
    assert titles.count("Unemployment Claims") == 1
    assert titles.count("ANZ Commodity Prices m/m") == 1
    # All Day / Tentative discarded.
    assert "Bank Holiday" not in titles
    assert "Tentative Speech" not in titles
    # Keys unique
    keys = [e["event_key"] for e in events]
    assert len(keys) == len(set(keys))
    assert all(len(k) == 40 for k in keys)  # sha1 hex


def test_ff_required_strings_limits_and_impact() -> None:
    raw = {"title": "CPI", "currency": "usd", "impact": "High", "date": "2026-12-10T12:00:00Z"}
    for field in ("title", "country", "currency", "impact"):
        for invalid in (None, True, 1, {}, [], "  "):
            assert parse_ff_event({**raw, field: invalid}) is None
    for field, limit in (("title", 255), ("currency", 16), ("forecast", 64), ("previous", 64)):
        assert parse_ff_event({**raw, field: "x" * limit}) is not None
        assert parse_ff_event({**raw, field: "x" * (limit + 1)}) is None
    for invalid in ("null", "Unknown", "Tentative", "x" * 17):
        assert parse_ff_event({**raw, "impact": invalid}) is None
    for name in ("Low", "Medium", "High", "Holiday", "Non-Economic"):
        event = parse_ff_event({**raw, "impact": name.swapcase()})
        assert event and event["impact"] == ("Low" if name == "Non-Economic" else name)
    for field in ("title", "date", "impact"):
        event = parse_ff_event({**raw, field: raw[field] + " (Tentative)"})
        assert event and event["flags"] == ["tentative"] and event["impact"] == "High"


def test_malformed_event_invalidates_entire_batch() -> None:
    raw = {"title": "CPI", "country": "USD", "impact": "High", "date": "2026-12-10T12:00:00Z"}
    for field in ("forecast", "previous", "date", "country", "title", "impact"):
        for value in (True, [], {}, "x" * 256):
            bad = {**raw, field: value}
            assert parse_ff_event(bad) is None
            with pytest.raises(ValueError):
                parse_ff_calendar([raw, bad])
    for stamp in ("", "bad", "2026-02-30", "2026-12-10T12:00:00"):
        with pytest.raises(ValueError):
            parse_ff_calendar([raw, {**raw, "date": stamp}])
    for stamp in ("All Day", "allday", "Tentative", "2026-12-10"):
        assert len(parse_ff_calendar([raw, {**raw, "date": stamp}])) == 1
