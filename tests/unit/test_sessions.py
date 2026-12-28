"""Sessões Asia/London/NY + overlap; DST EUA/UE; pausa diária do CFD; fim de semana."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from xau.calc.sessions import SessionParams, session_state
from xau.calc.types import MISSING


def _utc(y: int, m: int, d: int, hh: int, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=UTC)


def test_london_open_local() -> None:
    # 2026-03-10: UK still on GMT (DST starts Mar 29 2026); US already on EDT (from Mar 8).
    # London 08:00 GMT = 08:00 UTC → london session.
    st = session_state(_utc(2026, 3, 10, 8, 5))
    assert st["name"] == "london"


def test_ny_open_during_us_eu_dst_mismatch() -> None:
    # Same week: NY 08:00 EDT = 12:00 UTC; London still open until 16:30 GMT = 16:30 UTC
    # → overlap.
    st = session_state(_utc(2026, 3, 10, 12, 5))
    assert st["name"] == "london_ny_overlap"


def test_ny_afternoon_after_london_close() -> None:
    # London closed 16:30 GMT; NY still open until 17:00 EDT = 21:00 UTC
    st = session_state(_utc(2026, 3, 10, 17, 0))
    assert st["name"] == "ny_afternoon"


def test_asia_tokyo_morning() -> None:
    # Tokyo 09:30 JST = 00:30 UTC
    st = session_state(_utc(2026, 3, 10, 0, 30))
    assert st["name"] == "asia"


def test_minutes_to_next_session_open() -> None:
    # Just after Tokyo open 09:00 JST = 00:00 UTC on 2026-03-10.
    # Next open is London 08:00 GMT = 08:00 UTC → 8h = 480 min from 00:00.
    st = session_state(_utc(2026, 3, 10, 0, 0))
    assert st["minutes_to_next_session_open"] == 480


def test_daily_pause_missing_without_server_offset() -> None:
    st = session_state(_utc(2026, 3, 14, 12, 0))  # Saturday
    assert st["daily_pause_in_minutes"] == MISSING
    st_wd = session_state(_utc(2026, 3, 10, 12, 0))
    assert st_wd["daily_pause_in_minutes"] == MISSING


def test_weekend_saturday_market_closed_points_to_monday_tokyo() -> None:
    # Saturday 2026-03-14 12:00 UTC → market_closed; next open Mon 2026-03-16 00:00 UTC (09:00 JST).
    now = _utc(2026, 3, 14, 12, 0)
    st = session_state(now)
    assert st["name"] == "market_closed"
    monday_tokyo = datetime(2026, 3, 16, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo")).astimezone(UTC)
    assert st["minutes_to_next_session_open"] == int((monday_tokyo - now).total_seconds() // 60)


def test_weekend_sunday_20utc_market_closed() -> None:
    # Sunday 2026-03-15 20:00 UTC → market_closed; next open Mon Tokyo 09:00 JST = 00:00 UTC.
    now = _utc(2026, 3, 15, 20, 0)
    st = session_state(now)
    assert st["name"] == "market_closed"
    assert st["minutes_to_next_session_open"] == 4 * 60  # 20:00 → 00:00 = 240 min


def test_friday_after_ny_close_to_monday_tokyo() -> None:
    # Friday 2026-03-13: NY closes 17:00 EDT = 21:00 UTC. At 22:00 UTC → market_closed.
    now = _utc(2026, 3, 13, 22, 0)
    st = session_state(now)
    assert st["name"] == st["liquidity_session"] == "market_closed"
    monday_tokyo = datetime(2026, 3, 16, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo")).astimezone(UTC)
    assert st["minutes_to_next_session_open"] == int((monday_tokyo - now).total_seconds() // 60)


def test_daily_pause_offset_120_just_before_and_inside() -> None:
    # Real XM server UTC+2: pause 00:00 server = 22:00 UTC → 01:00 server = 23:00 UTC.
    params = SessionParams()
    # Tuesday 2026-03-10 21:50 UTC = 23:50 server → 10 min to pause start (Wed 00:00 server).
    before = session_state(
        _utc(2026, 3, 10, 21, 50),
        server_utc_offset_min=120,
        params=params,
    )
    assert before["daily_pause_in_minutes"] == 10

    # Inside pause: 22:00 UTC = 00:00 server Wednesday.
    inside = session_state(
        _utc(2026, 3, 10, 22, 0),
        server_utc_offset_min=120,
        params=params,
    )
    assert inside["daily_pause_in_minutes"] == 0

    # Just after pause ends: 23:00 UTC = 01:00 server Wednesday → 23h = 1380 min to Thu 00:00 server.
    after = session_state(
        _utc(2026, 3, 10, 23, 0),
        server_utc_offset_min=120,
        params=params,
    )
    assert after["daily_pause_in_minutes"] == 23 * 60


def test_daily_pause_offset_180() -> None:
    # Real XM server UTC+3: pause 00:00 server = 21:00 UTC → 01:00 server = 22:00 UTC.
    params = SessionParams()
    before = session_state(
        _utc(2026, 3, 10, 20, 50),
        server_utc_offset_min=180,
        params=params,
    )
    assert before["daily_pause_in_minutes"] == 10

    inside = session_state(
        _utc(2026, 3, 10, 21, 0),
        server_utc_offset_min=180,
        params=params,
    )
    assert inside["daily_pause_in_minutes"] == 0

    # After pause ends (22:10 UTC = 01:10 server): minutes to next day's 21:00 UTC start.
    after = session_state(
        _utc(2026, 3, 10, 22, 10),
        server_utc_offset_min=180,
        params=params,
    )
    next_start = _utc(2026, 3, 11, 21, 0)
    expected = int((next_start - _utc(2026, 3, 10, 22, 10)).total_seconds() // 60)
    assert after["daily_pause_in_minutes"] == expected


def test_daily_pause_offset_missing_explicit() -> None:
    st = session_state(_utc(2026, 3, 10, 21, 40), server_utc_offset_min=MISSING)
    assert st["daily_pause_in_minutes"] == MISSING


def test_autumn_dst_mismatch_eu_still_bst_us_est() -> None:
    # US leaves DST 2026-11-01; UK leaves 2026-10-25. Pick 2026-10-28 (EU on GMT, US still EDT).
    # NY open 08:00 EDT = 12:00 UTC; London open 08:00 GMT = 08:00 UTC.
    st = session_state(_utc(2026, 10, 28, 12, 5))
    assert st["name"] == "london_ny_overlap"
    london = datetime(2026, 10, 28, 8, 0, tzinfo=ZoneInfo("Europe/London"))
    ny = datetime(2026, 10, 28, 8, 0, tzinfo=ZoneInfo("America/New_York"))
    assert london.astimezone(UTC).hour == 8
    assert ny.astimezone(UTC).hour == 12


def test_weekday_off_hours_between_ny_and_tokyo() -> None:
    # Tue 2026-03-10 22:00 UTC: NY closed (EDT), Tokyo not yet — off_hours, next=Tokyo Wed 00:00 UTC.
    st = session_state(_utc(2026, 3, 10, 22, 0))
    assert st["name"] == "off_hours"
    assert st["minutes_to_next_session_open"] == 2 * 60


def test_friday_weekend_close_counts_as_inside_daily_pause() -> None:
    # Fri 2026-03-13 21:50 UTC (+120) → server Fri 23:50 (10 min left).
    # Fri 2026-03-13 22:00 UTC (+120) → server Sat 00:00 (inside weekend pause).
    assert session_state(_utc(2026, 3, 13, 21, 50), server_utc_offset_min=120)["daily_pause_in_minutes"] == 10
    assert session_state(_utc(2026, 3, 13, 22, 0), server_utc_offset_min=120)["daily_pause_in_minutes"] == 0


def test_monday_before_server_reopen() -> None:
    before = session_state(_utc(2026, 12, 13, 22, 30), server_utc_offset_min=120)
    after = session_state(_utc(2026, 12, 13, 23, 30), server_utc_offset_min=120)
    assert before["daily_pause_in_minutes"] == 0
    assert after["daily_pause_in_minutes"] == 1350


def test_overnight_pause_window_supported() -> None:
    overnight = SessionParams(daily_pause_start_server="23:50", daily_pause_end_server="01:05")
    assert (
        session_state(_utc(2026, 12, 13, 22, 30), server_utc_offset_min=120, params=overnight)[
            "daily_pause_in_minutes"
        ]
        == 0
    )
    assert (
        session_state(_utc(2026, 12, 13, 23, 30), server_utc_offset_min=120, params=overnight)[
            "daily_pause_in_minutes"
        ]
        == 1340
    )


def test_weekend_boundaries_in_new_york() -> None:
    friday = session_state(_utc(2026, 12, 11, 22, 30))
    assert friday["name"] == friday["liquidity_session"] == "market_closed"
    state = session_state(_utc(2026, 12, 13, 23, 30))
    assert state["name"] == "off_hours"
    assert state["liquidity_session"] == "asia"
    assert session_state(_utc(2026, 12, 13, 22, 30))["liquidity_session"] == "market_closed"


def test_estimated_ny_pause_without_server_offset() -> None:
    for month, day, hour, minute, next_day, next_hour, remaining in [
        (1, 5, 21, 30, 5, 22, 30),
        (7, 6, 20, 30, 6, 21, 30),
        (3, 10, 20, 59, 10, 21, 1),
        (3, 10, 21, 15, 11, 21, 0),
        (3, 10, 22, 0, 11, 21, 1380),
        (3, 6, 22, 0, 9, 21, 0),
        (3, 7, 13, 0, 9, 21, 0),
        (3, 8, 21, 59, 9, 21, 0),
        (3, 8, 22, 0, 9, 21, 1380),
    ]:
        result = session_state(_utc(2026, month, day, hour, minute))
        assert result["daily_pause_in_minutes"] == MISSING
        assert result["ny_daily_pause_in_minutes"] == remaining
        assert result["next_daily_pause_utc"] == _utc(2026, month, next_day, next_hour)
        assert result["daily_pause_basis"] == "ny_1700_estimated"
