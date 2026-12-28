"""Casos de borda extras para cobertura dos módulos da fatia C."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from xau.calc.atr import atr, atr_at
from xau.calc.event_risk import CalendarEventRef, load_event_risk_params, score_event_risk
from xau.calc.sessions import SessionParams, session_state
from xau.calc.symbols import broker_aliases, resolve_symbol
from xau.calc.trend import ema, find_swing_pivots, h1_alignment, trend_state
from xau.calc.types import MISSING, Bar, Timeframe, utc
from xau.collectors.parse_ff import parse_ff_calendar, parse_ff_event
from xau.collectors.parse_rss import (
    compile_keywords,
    match_tags,
    parse_rss_feed,
    parse_rss_feeds,
)

ROOT = Path(__file__).resolve().parents[2]


def test_atr_period_and_index_errors() -> None:
    bars = [Bar(utc(2026, 1, 1, 0, 0), 1, 2, 0.5, 1.5, Timeframe.M15)]
    with pytest.raises(ValueError):
        atr(bars, period=0)
    with pytest.raises(IndexError):
        atr_at(bars, 5)


def test_ema_and_pivots_validation() -> None:
    with pytest.raises(ValueError):
        ema([1.0, 2.0], 0)
    assert ema([1.0, 2.0], 3) == [None, None]
    bars = [Bar(utc(2026, 1, 1, i), 1, 2, 0.5, 1, Timeframe.H1) for i in range(3)]
    with pytest.raises(ValueError):
        find_swing_pivots(bars, left=0, right=2)
    assert find_swing_pivots([], asof_index=0) == []


def test_sessions_naive_rejected_and_off_hours() -> None:
    with pytest.raises(ValueError):
        session_state(datetime(2026, 3, 10, 12, 0))  # noqa: DTZ001
    st = session_state(datetime(2026, 3, 10, 22, 0, tzinfo=UTC))
    assert st["name"] == "off_hours"
    assert isinstance(st["minutes_to_next_session_open"], int)
    assert st["daily_pause_in_minutes"] == MISSING


def test_sessions_daily_pause_with_offset() -> None:
    st = session_state(datetime(2026, 3, 11, 0, 0, tzinfo=UTC))  # Tokyo open exactly
    assert st["name"] == "asia"
    pause_st = session_state(
        datetime(2026, 3, 10, 22, 5, tzinfo=UTC),
        server_utc_offset_min=120,
    )
    assert pause_st["daily_pause_in_minutes"] == 0
    with pytest.raises(ValueError):
        session_state(
            datetime(2026, 3, 10, 12, 0, tzinfo=UTC),
            server_utc_offset_min=120,
            params=SessionParams(daily_pause_start_server="bad"),
        )
    params = SessionParams(daily_pause_start_server="23:45", daily_pause_end_server="01:00")
    custom = session_state(
        datetime(2026, 3, 10, 21, 40, tzinfo=UTC),
        server_utc_offset_min=120,
        params=params,
    )
    # 21:40 UTC = 23:40 server; start 23:45 → 5 minutes.
    assert custom["daily_pause_in_minutes"] == 5


def test_event_risk_defaults_and_unknown_impact() -> None:
    params = load_event_risk_params({})
    assert params.version == "event_risk.v1"
    asof = utc(2026, 1, 1, 12, 0)
    junk = CalendarEventRef("USD", "Mega", asof, "x")
    out = score_event_risk([junk], asof)
    assert out["score_1_5"] == 1


def test_symbols_flat_mapping() -> None:
    flat = {"GOLD": "XAUUSD", "XAUUSD": "XAUUSD"}
    assert resolve_symbol("GOLD", flat) == "XAUUSD"
    assert broker_aliases(flat) == ["GOLD", "XAUUSD"]


def test_parse_ff_edge_cases() -> None:
    assert parse_ff_event({"title": "", "country": "USD", "date": "2026-01-01T00:00:00Z"}) is None
    assert parse_ff_event({"title": "X", "country": "USD", "date": None}) is None
    assert parse_ff_event({"title": "X", "country": "USD", "date": "2026-01-01"}) is None
    assert parse_ff_event({"title": "X", "country": "USD", "date": "not-a-date"}) is None
    # Naive ISO rejected.
    assert parse_ff_event({"title": "X", "country": "USD", "date": "2026-01-01T12:00:00"}) is None
    # Tentative flag via title, parseable stamp.
    ev = parse_ff_event(
        {
            "title": "Tentative Speech",
            "country": "USD",
            "date": "2026-01-01T12:00:00Z",
            "impact": "Low",
        }
    )
    assert ev is not None
    assert "tentative" in ev["flags"]
    with pytest.raises(ValueError):
        parse_ff_calendar('{"not":"array"}')
    with pytest.raises(ValueError):
        parse_ff_calendar('["bad"]')
    out = parse_ff_calendar(
        [
            {
                "title": "A",
                "country": "USD",
                "date": "2026-01-01T12:00:00Z",
                "impact": "Low",
                "forecast": None,
                "previous": "null",
            },
        ]
    )
    assert len(out) == 1
    assert out[0]["forecast"] == MISSING
    assert out[0]["previous"] == MISSING


def test_parse_rss_edges() -> None:
    keywords = yaml.safe_load((ROOT / "config" / "keywords.yaml").read_text(encoding="utf-8"))
    # Mapping-style keywords
    assert match_tags("Gold and CPI", {"gold": "gold", "cpi": "cpi"}) == ["gold", "cpi"]
    # patterns key + skip bad items + empty pattern
    rules = compile_keywords(
        {
            "patterns": [
                {"pattern": "gold", "tag": "gold"},
                {"pattern": "", "tag": "x"},
                {"pattern": "cpi", "tag": ""},
                "skip-me",
                {"pattern": "nfp*", "tag": "nfp"},
            ]
        }
    )
    assert len(rules) == 2
    empty = parse_rss_feed(
        b"""<?xml version='1.0'?><rss version='2.0'><channel>
        <item><title></title><pubDate>Wed, 10 Dec 2026 20:12:00 GMT</pubDate></item>
        </channel></rss>""",
        source="x",
        keywords_cfg=keywords,
    )
    assert empty == []
    # ISO published date fallback + missing link → MISSING
    iso_feed = b"""<?xml version='1.0'?><rss version='2.0'><channel>
      <item><title>Gold rises</title>
      <pubDate>2026-12-10T20:12:00+00:00</pubDate></item>
      </channel></rss>"""
    items = parse_rss_feeds([("s", iso_feed)], keywords_cfg=keywords)
    assert len(items) == 1
    assert items[0]["url"] == MISSING
    # updated_parsed path / RFC822 / filter off keeps non-gold
    rfc = b"""<?xml version='1.0'?><rss version='2.0'><channel>
      <item><title>Oil only headline</title><link>http://o</link>
      <pubDate>Wed, 10 Dec 2026 18:00:00 GMT</pubDate></item>
      <item><title>Gold and war risks</title><link></link>
      <updated>Thu, 11 Dec 2026 10:00:00 GMT</updated></item>
      </channel></rss>"""
    kept = parse_rss_feed(rfc, source="t", keywords_cfg=keywords, apply_gold_filter=False)
    assert len(kept) == 2
    filtered = parse_rss_feed(rfc, source="t", keywords_cfg=keywords, apply_gold_filter=True)
    assert len(filtered) == 1
    assert "geopolitics" in filtered[0]["tags"]
    # Garbage / undated items dropped
    bad = b"""<?xml version='1.0'?><rss version='2.0'><channel>
      <item><title>Gold b</title><pubDate>not-a-date</pubDate></item>
      <item><title>Gold c</title></item>
      </channel></rss>"""
    assert parse_rss_feed(bad, source="t", keywords_cfg=None, apply_gold_filter=False) == []
    # Mid-word glob and multi-token glob coverage
    mid = compile_keywords({"keywords": [{"pattern": "geo*litic*", "tag": "g"}]})
    assert mid[0][0].search("geopolitical")
    phrase = compile_keywords({"keywords": [{"pattern": "federal* reserve", "tag": "fed"}]})
    assert phrase[0][0].search("Federalesque reserve")


def test_trend_h1_sell_paths() -> None:
    assert h1_alignment("sell", "up") == "against"
    assert h1_alignment("short", "range") == "neutral"
    # atr shorter than bars → missing
    t0 = utc(2026, 1, 1, 0, 0)
    bars = [
        Bar(t0 + timedelta(hours=i), 1, 2, 0.5, 1.5, Timeframe.H1) for i in range(60)
    ]
    assert trend_state(bars, [1.0] * 10)["state"] == MISSING
