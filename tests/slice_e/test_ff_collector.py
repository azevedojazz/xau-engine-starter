"""Coletor FF com persistência: snapshots, histórico por snapshot, retries/429/timeout/lixo (critério 28)
e dedupe (critério 29)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import httpx
import pytest
import respx
from sqlalchemy import func, select

from tests.slice_e.conftest import FF_URL, hdr
from xau.collectors.ff_calendar import collect_ff, parse_payload
from xau.collectors.http import FetchError, HttpFetcher, parse_retry_after
from xau.models import CalendarEvent, CalendarSnapshot, SourceStatus


def _count(factory, model) -> int:
    with factory() as s:
        return int(s.scalar(select(func.count()).select_from(model)) or 0)


@respx.mock
def test_ff_success_persists_snapshot_events_and_status(factory, fetcher, clock, fixture_bytes) -> None:
    body = fixture_bytes("ff_calendar_thisweek.json")
    route = respx.get(FF_URL).mock(return_value=httpx.Response(200, content=body))
    res = collect_ff(factory, fetcher, FF_URL, clock)
    assert res.ok and res.items == 5  # duplicatas do fixture contam 1; All Day/Tentative sem hora descartados
    assert route.call_count == 1
    assert route.calls[0].request.headers["Accept"] == "application/json"
    ua = route.calls[0].request.headers["User-Agent"]
    assert ua.startswith("xau-engine/") and "@" not in ua
    with factory() as s:
        snap = s.scalars(select(CalendarSnapshot)).one()
        assert snap.payload_hash == hashlib.sha256(body).hexdigest()
        assert snap.fetched_at == clock.now
        events = s.scalars(select(CalendarEvent)).all()
        titles = sorted(e.title for e in events)
        assert titles.count("Unemployment Claims") == 1
        claims = next(e for e in events if e.title == "Unemployment Claims")
        assert claims.time_utc == datetime(2026, 12, 10, 13, 30, tzinfo=UTC)
        assert claims.first_seen_at == claims.last_seen_at == clock.now
        assert claims.actual is None and claims.forecast == "220K"
        st = s.get(SourceStatus, "calendar.ff")
        assert st is not None and st.stale is False and st.items_last_run == 5 and st.last_ok_at == clock.now


@respx.mock
def test_ff_history_per_snapshot_keeps_first_seen(factory, fetcher, clock, fixture_bytes) -> None:
    body = fixture_bytes("ff_calendar_thisweek.json")
    respx.get(FF_URL).mock(return_value=httpx.Response(200, content=body))
    t0 = clock.now
    collect_ff(factory, fetcher, FF_URL, clock)
    clock.advance(hours=1)
    collect_ff(factory, fetcher, FF_URL, clock)
    assert _count(factory, CalendarSnapshot) == 2
    assert _count(factory, CalendarEvent) == 10  # append-only: uma linha por (evento, snapshot)
    with factory() as s:
        rows = s.scalars(select(CalendarEvent).where(CalendarEvent.title == "Retail Sales m/m")).all()
        assert len(rows) == 2
        assert all(r.first_seen_at == t0 for r in rows)
        assert sorted(r.last_seen_at for r in rows) == [t0, clock.now]


@respx.mock
def test_ff_429_retries_honour_retry_after_keeps_fresh_snapshot(
    factory, clock, fixture_bytes, client
) -> None:
    waits: list[float] = []
    fetcher = HttpFetcher(sleep=waits.append)
    route = respx.get(FF_URL)
    route.mock(return_value=httpx.Response(200, content=fixture_bytes("ff_calendar_thisweek.json")))
    assert collect_ff(factory, fetcher, FF_URL, clock).ok
    clock.advance(hours=1)
    route.mock(return_value=httpx.Response(429, headers={"Retry-After": "2"}))
    res = collect_ff(factory, fetcher, FF_URL, clock)
    assert not res.ok and res.error == "http 429 after 3 attempts"
    assert route.call_count == 4  # 1 ok + 3 tentativas
    assert waits == [2.0, 2.0]
    assert _count(factory, CalendarSnapshot) == 1  # snapshot anterior mantido
    with factory() as s:
        st = s.get(SourceStatus, "calendar.ff")
        assert st is not None and st.stale is False and st.last_error == "http 429 after 3 attempts"
        assert st.last_error_at == clock.now
    r = client.get("/v1/calendar/next", params={"hours": 48}, headers=hdr("read"))
    assert r.status_code == 200
    data = r.json()
    assert data["source"]["stale"] is False
    assert [e["title"] for e in data["events"]] == ["Retail Sales m/m"]


@respx.mock
def test_ff_429_then_ok_recovers(factory, clock, fixture_bytes) -> None:
    waits: list[float] = []
    fetcher = HttpFetcher(sleep=waits.append)
    respx.get(FF_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(503),
            httpx.Response(200, content=fixture_bytes("ff_calendar_thisweek.json")),
        ]
    )
    assert collect_ff(factory, fetcher, FF_URL, clock).ok
    assert waits == [3.0, 2.0]  # Retry-After, depois backoff exponencial (1, 2, ...)


@respx.mock
def test_ff_timeout_marks_stale(factory, clock) -> None:
    fetcher = HttpFetcher(sleep=lambda _s: None)
    respx.get(FF_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    res = collect_ff(factory, fetcher, FF_URL, clock)
    assert not res.ok and res.error == "timeout after 3 attempts"
    with factory() as s:
        st = s.get(SourceStatus, "calendar.ff")
        assert st is not None and st.stale is True and st.last_ok_at is None


@respx.mock
def test_ff_connect_error_and_http_404(factory, clock) -> None:
    fetcher = HttpFetcher(sleep=lambda _s: None)
    respx.get(FF_URL).mock(side_effect=httpx.ConnectError("down"))
    assert (
        collect_ff(factory, fetcher, FF_URL, clock).error == "transport error: ConnectError after 3 attempts"
    )
    respx.get(FF_URL).mock(return_value=httpx.Response(404))
    res = collect_ff(factory, fetcher, FF_URL, clock)
    assert res.error == "http 404"


@respx.mock
def test_ff_retry_after_too_long_gives_up_immediately(clock) -> None:
    waits: list[float] = []
    fetcher = HttpFetcher(sleep=waits.append)
    route = respx.get(FF_URL).mock(return_value=httpx.Response(429, headers={"Retry-After": "3600"}))
    with pytest.raises(FetchError, match="retry-after 3600s too long"):
        fetcher.get(FF_URL)
    assert route.call_count == 1 and waits == []


@pytest.mark.parametrize("body", [b"", b"   ", b"<html>garbage</html>", b"[]", b'{"a": 1}', b'[{"x": 1}]'])
@respx.mock
def test_ff_garbage_or_empty_keeps_previous_snapshot(
    factory, fetcher, clock, fixture_bytes, client, body
) -> None:
    route = respx.get(FF_URL)
    route.mock(return_value=httpx.Response(200, content=fixture_bytes("ff_calendar_thisweek.json")))
    collect_ff(factory, fetcher, FF_URL, clock)
    clock.advance(minutes=60)
    route.mock(return_value=httpx.Response(200, content=body))
    res = collect_ff(factory, fetcher, FF_URL, clock)
    assert not res.ok and res.error.startswith("invalid payload")
    assert _count(factory, CalendarSnapshot) == 1
    r = client.get("/v1/calendar/next", headers=hdr("read"))
    assert r.status_code == 200 and r.json()["source"]["stale"] is True


def test_parse_payload_errors() -> None:
    with pytest.raises(ValueError, match="out of range"):
        parse_payload(b'[{"title":"A","country":"USD","date":"0001-01-01T00:00:00+01:00"}]')
    with pytest.raises(ValueError, match="empty"):
        parse_payload(b"")
    with pytest.raises(ValueError, match="invalid JSON"):
        parse_payload(b"\xff\xfe{")


def test_parse_retry_after_variants() -> None:
    now = datetime(2026, 12, 10, 20, 0, tzinfo=UTC)
    assert parse_retry_after(None) is None
    assert parse_retry_after("  ") is None
    assert parse_retry_after("7") == 7.0
    assert parse_retry_after("Thu, 10 Dec 2026 20:00:30 GMT", now) == 30.0
    assert parse_retry_after("Thu, 10 Dec 2026 19:00:00 GMT", now) == 0.0
    assert parse_retry_after("not a date") is None


@pytest.mark.parametrize("failure", [429, "timeout", 503, "transport"])
@pytest.mark.parametrize("age", [None, 720, 721])
@respx.mock
def test_ff_transient_failure_ttl(factory, fetcher, clock, fixture_bytes, failure, age):
    route = respx.get(FF_URL)
    if age is not None:
        route.mock(return_value=httpx.Response(200, content=fixture_bytes("ff_calendar_thisweek.json")))
        assert collect_ff(factory, fetcher, FF_URL, clock).ok
        clock.advance(minutes=age)
    if failure == "timeout":
        route.mock(side_effect=httpx.ReadTimeout("slow"))
    elif failure == "transport":
        route.mock(side_effect=httpx.ConnectError("offline"))
    else:
        route.mock(return_value=httpx.Response(failure))
    result = collect_ff(factory, fetcher, FF_URL, clock)
    assert not result.ok
    assert _count(factory, CalendarSnapshot) == (0 if age is None else 1)
    assert _count(factory, CalendarEvent) == (0 if age is None else 5)
    with factory() as session:
        st = session.get(SourceStatus, "calendar.ff")
        assert st.stale is (age != 720)
        assert st.last_error == result.error and st.last_error_at == clock.now


@respx.mock
def test_ff_transient_failure_requires_matching_snapshot(factory, fetcher, clock):
    with factory() as session:
        session.add(SourceStatus(source="calendar.ff", last_ok_at=clock.now, stale=False))
        session.commit()
    respx.get(FF_URL).mock(return_value=httpx.Response(429))
    assert not collect_ff(factory, fetcher, FF_URL, clock).ok
    with factory() as session:
        assert session.get(SourceStatus, "calendar.ff").stale is True
