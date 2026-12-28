from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Event
from unittest.mock import Mock

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from tests.foundation.conftest import hdr
from tests.foundation.test_mt5_push import NOW, FakeMT5, m, rate, server_epoch
from xau.collectors.http import FetchError, HttpFetcher
from xau.collectors.oanda import collect_oanda
from xau.collectors.twelvedata import collect_twelvedata
from xau.models import BarRow, QuoteRow, SourceStatus
from xau.scheduler import Lease
from xau.services import sync
from xau.services.bars_repo import latest_quote
from xau.services.price_source import resolve_price_source
from xau.settings import Settings

SYNC = "/v1/internal/sync"
DOSSIER = "/v1/dossier/xauusd"
BARS = "/v1/bars/xauusd"
SECRET = "never-print-this-secret"


def get(client, path, **params):
    r = client.get(path, headers=hdr("read"), params=params)
    assert r.status_code == 200 and "null" not in r.text
    return r.json()


def push(client, source, time, value, day="2026-12-10"):
    r = client.post(
        "/v1/ingest/bars",
        headers=hdr("ingest"),
        json={
            "symbol": "XAUUSD",
            "source": source,
            "server_utc_offset_min": 0,
            "tf": "M15",
            "bars": [
                {"open_time_server": day + " " + time, "o": value, "h": value, "l": value, "c": value}
            ],
        },
    )
    assert r.json()["accepted"] == 1


def configure(settings):
    settings.oanda_account_id = "abc"
    settings.oanda_api_token = SecretStr(SECRET)
    settings.twelvedata_api_key = SecretStr(SECRET)


def twelve():
    return {
        "values": [
            {"datetime": t, "open": "10", "high": "12", "low": "9", "close": "11"}
            for t in ("2026-12-10 20:30:00", "2026-12-10 20:15:00", "2026-12-09 00:00:00")
        ]
    }


@pytest.mark.parametrize("env,host", [("practice", "api-fxpractice"), ("live", "api-fxtrade")])
def test_oanda(factory, settings, clock, env, host, client):
    configure(settings)
    settings.oanda_env = env
    push(client, "xm_mt5", "20:15:00", 99)
    seen = []

    def reply(request):
        seen.append(request)
        if request.url.path.endswith("/pricing"):
            return httpx.Response(
                200,
                json={
                    "prices": [
                        {
                            "time": "2026-12-10T20:41:06.123456789Z",
                            "bids": [{"price": "10.1"}],
                            "asks": [{"price": "10.4"}],
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "candles": [
                    {
                        "complete": ok,
                        "time": t,
                        "volume": 21,
                        "mid": {"o": "10", "h": "12", "l": "9", "c": "11"},
                    }
                    for ok, t in [
                        (False, "2026-12-10T20:00:00Z"),
                        (True, "2026-12-10T21:15:00+01:00"),
                        (True, "2026-12-09T00:00:00Z"),
                    ]
                ]
            },
        )

    assert collect_oanda(factory, HttpFetcher(transport=httpx.MockTransport(reply)), settings, clock)
    assert all(
        r.headers["Authorization"] == f"Bearer {SECRET}" and r.url.host == host + ".oanda.com" for r in seen
    )
    assert all(
        r.url.path == "/v3/instruments/XAU_USD/candles" and r.url.params["price"] == "M" for r in seen[:-1]
    )
    assert [r.url.params["granularity"] for r in seen[:-1]] == ["M15", "H1", "H4", "D"]
    assert seen[-1].url.path == "/v3/accounts/abc/pricing" and seen[-1].url.params["instruments"] == "XAU_USD"
    with factory() as s:
        q = s.scalar(select(QuoteRow))
        assert (q.source, q.bid, q.ask, q.server_offset_min) == ("oanda_practice", 10.1, 10.4, 0)
        assert q.time_utc == clock() - timedelta(seconds=1)
        for key in ("price.oanda_practice", "quote.oanda_practice"):
            assert s.get(SourceStatus, key).last_ok_at == clock()
    bars = get(client, BARS, source="oanda_practice")["bars"]
    assert len(bars) == 2 and bars[-1]["tick_volume"] == 21 and bars[-1]["c"] == 11
    assert get(client, BARS)["bars"][0]["c"] == 99


def test_twelve_and_errors(factory, settings, clock, caplog):
    configure(settings)
    seen = []

    def reply(request):
        seen.append(request)
        return httpx.Response(200, json=twelve())

    fetcher = HttpFetcher(transport=httpx.MockTransport(reply))
    assert collect_twelvedata(factory, fetcher, settings, clock)
    assert [r.url.params["interval"] for r in seen] == ["15min", "1h", "4h", "1day"]
    assert all(
        r.url.params["symbol"] == "XAU/USD"
        and r.url.params["timezone"] == "UTC"
        and r.url.params["apikey"] == SECRET
        for r in seen
    )
    with factory() as s:
        bars = list(s.scalars(select(BarRow).where(BarRow.tf == "M15").order_by(BarRow.open_time_utc)))
        assert len(bars) == 2 and bars[-1].tick_volume == 0 and bars[-1].source == "twelvedata"
        assert bars[-1].open_time_utc.minute == 15
    fetcher.transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"status": "error", "message": SECRET})
    )
    assert not collect_twelvedata(factory, fetcher, settings, clock)
    fetcher.transport = httpx.MockTransport(lambda r: httpx.Response(401, text=SECRET))
    assert not collect_oanda(factory, fetcher, settings, clock)
    with pytest.raises(FetchError) as error:
        fetcher.get("https://example.org/?apikey=" + SECRET)
    assert str(error.value) == "http 401" and SECRET not in caplog.text
    with factory() as s:
        for key in ("price.oanda_practice", "quote.oanda_practice", "price.twelvedata"):
            row = s.get(SourceStatus, key)
            assert row.stale and row.last_error and SECRET not in row.last_error


@pytest.mark.parametrize("interval,tf", [("1h", "H1"), ("4h", "H4"), ("1day", "D1")])
def test_cloud_reports_partial_failure(factory, settings, clock, interval, tf):
    configure(settings)

    def reply(request):
        payload = {"status": "error"} if request.url.params["interval"] == interval else twelve()
        return httpx.Response(200, json=payload)

    assert not collect_twelvedata(factory, HttpFetcher(transport=httpx.MockTransport(reply)), settings, clock)
    with factory() as session:
        status = session.get(SourceStatus, "price.twelvedata")
        assert status.last_ok_at == clock() and status.last_error == f"{tf} unavailable"


@pytest.mark.parametrize("prices", [[], [{"bids": [], "asks": []}], [{"tradeable": False}]])
def test_oanda_closed_without_active_quote(factory, settings, clock, prices, monkeypatch):
    configure(settings)
    clock.advance(days=2)
    monkeypatch.setattr("xau.collectors.oanda.collect_bars", lambda *args: True)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"prices": prices}))
    fetcher = HttpFetcher(transport=transport)
    assert collect_oanda(factory, fetcher, settings, clock)
    with factory() as session:
        assert session.get(SourceStatus, "quote.oanda_practice") is None
        assert session.scalar(select(QuoteRow)) is None


def test_twelve_filters_flat_runs_before_ingest(factory, settings, clock):
    configure(settings)
    payload = twelve()
    for minute, price, volume in [(15, 10, 0), (30, 11, 0), (0, 10, 0), (45, 11, 3)]:
        payload["values"].append({
            "datetime": f"2026-12-10 19:{minute:02d}:00",
            "open": price, "high": price, "low": price, "close": price, "volume": volume,
        })
    fetcher = HttpFetcher(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    assert collect_twelvedata(factory, fetcher, settings, clock)
    with factory() as session:
        rows = session.scalars(select(BarRow).where(BarRow.tf == "M15").order_by(BarRow.open_time_utc))
        assert [(r.open_time_utc.minute, r.tick_volume) for r in rows] == [(0, 0), (30, 0), (45, 3), (15, 0)]


def test_hybrid(client, clock, settings):
    configure(settings)
    assert {"price.oanda_practice", "price.twelvedata"} <= get(client, "/v1/health")["sources"].keys()
    push(client, "xm_mt5", "19:00:00", 101)
    push(client, "twelvedata", "20:00:00", 202)
    assert get(client, BARS)["price_source"] == "twelvedata"
    push(client, "oanda_practice", "20:15:00", 303)
    health = get(client, "/v1/health")
    assert health["price_source_is_fallback"] and health["status"] == "ok"
    dossier = get(client, DOSSIER)
    assert (
        dossier["price_source"]
        == health["price_source"]
        == dossier["instrument"]["price_source"]
        == "oanda_practice"
    )
    assert "price_source_cloud_fallback_not_xm" in dossier["data_quality"]["warnings"]
    assert dossier["price"]["last_close_m15"] == 303
    assert get(client, BARS, source="xm_mt5")["bars"][0]["c"] == 101
    assert get(client, BARS, to="2026-12-10T20:29:59Z")["source"] == "twelvedata"
    assert get(client, DOSSIER, asof="2026-12-10T19:20:00Z")["price_source"] == "xm_mt5"
    push(client, "mt5_push", "20:15:00", 404)
    assert get(client, BARS)["price_source"] == "mt5_push"
    assert not get(client, "/v1/health")["price_source_is_fallback"]
    clock.advance(days=2)
    assert get(client, DOSSIER)["price_source"] == "oanda_practice"


def test_quote_cutoff(client, clock, settings):
    settings.quote_max_age_s = 300
    push(client, "twelvedata", "20:15:00", 202)
    r = client.post(
        "/v1/ingest/quote",
        headers=hdr("ingest"),
        json={
            "symbol": "XAUUSD",
            "source": "xm_mt5",
            "time_server": "2026-12-10 20:41:07",
            "server_utc_offset_min": 0,
            "bid": 1,
            "ask": 2,
        },
    )
    assert r.status_code == 200
    assert get(client, BARS, to="2026-12-10T20:41:06Z")["source"] == "twelvedata"
    clock.advance(seconds=120)
    assert get(client, BARS)["source"] == "xm_mt5"
    clock.advance(seconds=1)
    assert get(client, BARS)["source"] == "twelvedata"


def test_internal(client, settings, clock, factory, monkeypatch):
    assert client.post(SYNC).status_code == 401
    assert client.post(SYNC, headers=hdr("read")).status_code == 403
    assert client.post(SYNC, headers=hdr("ingest"), json={"other": 1}).status_code == 422
    calls = []

    def fetch(self, url, **kwargs):
        calls.append(url)
        return httpx.Response(401) if "oanda" in url else httpx.Response(200, json=twelve())

    monkeypatch.setattr(HttpFetcher, "get", fetch)

    def price(force=False):
        r = client.post(SYNC, headers=hdr("ingest"), json={"components": ["price"], "force": force})
        assert r.status_code == 200 and "null" not in r.text
        return r.json()["components"]["price"]

    assert price() == "unconfigured"
    configure(settings)
    assert price() == "synced" and "oanda" in calls[0] and "twelvedata" in calls[-1]
    count = len(calls)
    assert price() == "skipped_cooldown" and len(calls) == count
    clock.advance(seconds=120)
    assert price() == "synced"
    push(client, "xm_mt5", "20:15:00", 33)
    assert price() == "skipped_xm_active"
    assert price(True) == "synced"
    lease = Lease(factory, timedelta(minutes=1), clock, name="sync.price")
    assert lease.acquire()
    assert price(True) == "skipped_locked"


def test_calendar_cooldown_default(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SYNC_CALENDAR_COOLDOWN_MINUTES", raising=False)
    assert Settings().sync_calendar_cooldown_minutes == 360


@pytest.mark.parametrize(
    ("lazy", "stale", "age_minutes", "force", "expected"),
    [
        (True, False, 365, False, "skipped_fresh"),
        (False, False, 365, False, "error"),
        (True, True, 365, False, "error"),
        (True, False, 721, False, "error"),
        (True, False, 5, True, "error"),
        (True, True, 5, False, "skipped_cooldown"),
    ],
)
def test_calendar_sync_freshness(
    settings, factory, clock, monkeypatch, lazy, stale, age_minutes, force, expected
):
    with factory() as session:
        last_ok = clock() - timedelta(minutes=age_minutes)
        session.add(SourceStatus(source="calendar.ff", last_ok_at=last_ok, stale=stale))
        session.commit()
    fetch = Mock(side_effect=FetchError("offline"))
    monkeypatch.setattr(HttpFetcher, "get", fetch)

    result = sync.sync_components(factory, settings, clock, components=["calendar"], lazy=lazy, force=force)
    assert result == {"calendar": expected}
    if expected == "error":
        fetch.assert_called_once_with(settings.ff_calendar_url, headers={"Accept": "application/json"})
    else:
        fetch.assert_not_called()
        with factory() as session:
            assert session.get(SourceStatus, "calendar.ff").stale is stale


@pytest.mark.parametrize(
    "module,path", [("v1_dossier", DOSSIER), ("v1_fimathe", "/v1/fimathe/management")]
)
def test_lazy_before_endpoint_session(app, factory, client, settings, monkeypatch, module, path):
    settings.lazy_sync_enabled = True
    events = []

    def sessionmaker():
        events.append("open")
        return factory()

    def lazy_sync(*args, lazy):
        assert lazy
        events.append("sync")

    monkeypatch.setattr(app.state, "sessionmaker", sessionmaker)
    monkeypatch.setattr(f"xau.api.{module}.sync_components", lazy_sync)
    get(client, path)
    assert events == ["sync", "open"]


def test_lazy_shares_component_in_flight(settings, factory, clock, monkeypatch):
    release, joined = Event(), Event()
    original = sync._lazy_component
    futures = []

    def slow(*args):
        assert release.wait(3)
        return {"calendar": "synced"}

    def observe(*args):
        future = original(*args)
        futures.append(future)
        if len(futures) == 2:
            joined.set()
        return future

    def request():
        return sync.sync_components(factory, settings, clock, components=["calendar"], lazy=True)

    monkeypatch.setattr(sync, "_sync_selected", slow)
    monkeypatch.setattr(sync, "_lazy_component", observe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(request), pool.submit(request)
        try:
            assert joined.wait(2)
            assert futures[0] is futures[1]
        finally:
            release.set()
        assert first.result() == second.result() == {"calendar": "synced"}
    assert request() == {"calendar": "synced"} and futures[-1] is not futures[0]


def test_lazy_and_defaults(client, settings, monkeypatch, clock):
    calls = []

    def offline(self, url, **kwargs):
        calls.append(url)
        raise FetchError("offline")

    monkeypatch.setattr(HttpFetcher, "get", offline)
    get(client, DOSSIER)
    settings.lazy_sync_enabled = True
    get(client, DOSSIER, asof=clock().isoformat())
    assert not calls
    get(client, DOSSIER)
    assert len(calls) == 1 + len(settings.rss_feed_list)
    for body in (None, {}):
        r = client.post(SYNC, headers=hdr("ingest"), json=body)
        assert r.status_code == 200 and "null" not in r.text
        assert r.json()["components"] == {
            "price": "unconfigured",
            "calendar": "skipped_cooldown",
            "news": "skipped_cooldown",
        }
    clock.advance(minutes=5)
    assert client.post(SYNC, headers=hdr("ingest")).json()["components"]["news"] == "error"


def test_mt5_source():
    env = {"XAU_INGEST_KEY": "test"}
    assert m.Config.from_env(env).source == "mt5_push"
    with pytest.raises(m.SetupError):
        m.Config.from_env({**env, "MT5_SOURCE": "bad-value"})
    cfg = m.Config.from_env({**env, "MT5_SOURCE": "xm_mt5"})
    fake = FakeMT5(rates={15: [rate(server_epoch(2026, 12, 10, 22, 15))]})
    api = Mock()
    api.post.return_value = {}
    m.push_timeframe(fake, api, cfg, "M15", 1, 120, NOW)
    m.push_quote(fake, api, cfg, 120)
    assert [call.args[1]["source"] for call in api.post.call_args_list] == ["xm_mt5", "xm_mt5"]


@pytest.mark.parametrize("source", ["oanda_practice", "twelvedata"])
def test_mt5_rejects_cloud_source(source):
    with pytest.raises(m.SetupError, match="MT5_SOURCE"):
        m.Config.from_env({"XAU_INGEST_KEY": "test", "MT5_SOURCE": source})


def test_stale_cloud_falls_through_and_records_http_receipt(client, settings, factory, clock, monkeypatch):
    configure(settings)
    started = clock()

    def fetch(self, url, **kwargs):
        clock.advance(seconds=1)
        if "twelvedata" in url:
            return httpx.Response(200, json=twelve())
        if url.endswith("/pricing"):
            price = {
                "time": started.isoformat(),
                "bids": [{"price": "10"}],
                "asks": [{"price": "11"}],
            }
            return httpx.Response(200, json={"prices": [price]})
        old = {
            "time": "2026-12-10T18:00:00Z",
            "complete": True,
            "volume": 10,
            "mid": {"o": "10", "h": "11", "l": "9", "c": "10"},
        }
        return httpx.Response(200, json={"candles": [old]})

    monkeypatch.setattr(HttpFetcher, "get", fetch)
    assert sync.sync_components(factory, settings, clock, components=["price"]) == {"price": "synced"}
    assert get(client, DOSSIER)["price_source"] == "twelvedata"
    with factory() as session:
        error = session.get(SourceStatus, "price.oanda_practice")
        assert error.stale and error.last_error_at == started + timedelta(seconds=1)
        assert session.scalar(select(QuoteRow)).received_at == started + timedelta(seconds=2)
        assert session.get(SourceStatus, "quote.oanda_practice").last_ok_at == started + timedelta(seconds=2)
        assert latest_quote(
            session, "XAUUSD", started + timedelta(seconds=1), timedelta(minutes=1), source="oanda_practice"
        ) is None
        assert session.get(SourceStatus, "price.twelvedata").last_ok_at == started + timedelta(seconds=3)
        for bar in session.scalars(select(BarRow).where(BarRow.tf == "M15")):
            assert bar.ingested_at == started + timedelta(seconds=3 if bar.source == "twelvedata" else 1)
        clock.advance(minutes=20)
        active = resolve_price_source(session, settings, clock())
        assert active.source == "twelvedata" and active.fallback_stale


def test_xm_uses_latest_alias_and_health_checks_m15_age(client, settings, clock):
    settings.price_stale_minutes = 30
    push(client, "mt5_push", "20:00:00", 100)
    push(client, "xm_mt5", "20:15:00", 101)
    assert get(client, BARS)["source"] == "xm_mt5"
    for source in ("xm_mt5", "mt5_push"):
        clock.advance(seconds=1)
        result = client.post(
            "/v1/ingest/quote",
            headers=hdr("ingest"),
            json={
                "symbol": "XAUUSD",
                "source": source,
                "time_server": clock().strftime("%Y-%m-%d %H:%M:%S"),
                "server_utc_offset_min": 0,
                "bid": 10,
                "ask": 11,
            },
        )
        assert result.status_code == 200
        assert get(client, BARS)["source"] == source
    settings.price_stale_minutes = 20
    health = get(client, "/v1/health")
    assert health["status"] == "degraded" and health["sources"]["price.mt5_push"]["stale"]
    assert "price.mt5_push" in get(client, DOSSIER)["data_quality"]["stale_sources"]


def test_lazy_sync_global_budget_and_per_request_timeout(settings, factory, clock, monkeypatch):
    now = [100.0]
    calls = []

    def offline(self, url, **kwargs):
        calls.append((self.timeout_s, self.max_attempts, self.deadline))
        now[0] += 6
        raise FetchError("timeout")

    monkeypatch.setattr(sync, "monotonic", lambda: now[0])
    with monkeypatch.context() as patch:
        patch.setattr(HttpFetcher, "get", offline)
        results = sync.sync_components(factory, settings, clock, components=["calendar", "news"], lazy=True)
    assert results == {"calendar": "error"}
    assert calls == [(3.0, 1, 106.0)]
    seen = []

    def reply(request):
        seen.append(request.extensions["timeout"]["read"])
        return httpx.Response(200)

    fetcher = HttpFetcher(transport=httpx.MockTransport(reply), deadline=107.0)
    monkeypatch.setattr("xau.collectors.http.time.monotonic", lambda: now[0])
    fetcher.get("https://example.org")
    now[0] += 1
    with pytest.raises(FetchError, match="deadline"):
        fetcher.get("https://example.org")
    assert seen == [1.0]


def test_lazy_request_stops_waiting_for_slow_collector(settings, factory, clock, monkeypatch):
    release, finished = Event(), Event()

    def slow(*args):
        try:
            release.wait(timeout=3)
            return {"price": "synced"}
        finally:
            finished.set()

    monkeypatch.setattr(sync, "_sync_selected", slow)
    monkeypatch.setattr(sync, "_LAZY_BUDGET_S", 0.1)
    try:
        assert sync.sync_components(factory, settings, clock, lazy=True) == {}
        assert not finished.is_set()
    finally:
        release.set()
        assert finished.wait(timeout=2)


def test_weekend_fallback_and_friday_close(client, clock):
    push(client, "xm_mt5", "20:15:00", 100)
    clock.advance(days=2)
    for source in ("twelvedata", "xm_mt5"):
        push(client, source, "21:45:00", 110, day="2026-12-11")
        assert get(client, DOSSIER)["price_source"] == source


def test_lazy_warm_skips_leases(client, settings, factory, clock, monkeypatch):
    push(client, "xm_mt5", "20:15:00", 100)
    with factory.begin() as session:
        for name in ("calendar.ff", "news.rss"):
            session.add(SourceStatus(source=name, last_ok_at=clock()))
    lease = Mock()
    monkeypatch.setattr(sync, "component_lease", lease)
    assert sync.sync_components(factory, settings, clock, lazy=True) == {
        "price": "skipped_xm_active", "calendar": "skipped_fresh", "news": "skipped_cooldown"
    }
    lease.assert_not_called()


def test_lazy_rechecks_after_lease(settings, factory, clock, monkeypatch):
    @contextmanager
    def lease(*args):
        with factory.begin() as session:
            session.add(SourceStatus(source="calendar.ff", last_ok_at=clock()))
        yield True

    monkeypatch.setattr(sync, "component_lease", lease)
    fetch = Mock()
    monkeypatch.setattr(sync, "collect_ff", fetch)
    result = sync.sync_components(factory, settings, clock, components=["calendar"], lazy=True)
    assert result == {"calendar": "skipped_fresh"}
    fetch.assert_not_called()


def test_twelvedata_skips_closed_market_bars(factory, settings, clock):
    from datetime import UTC, datetime

    from xau.calc.types import Timeframe
    from xau.services.bars_repo import load_closed_bars

    configure(settings)
    clock.now = datetime(2026, 12, 13, 16, 0, tzinfo=UTC)
    payload = {
        "values": [
            {"datetime": "2026-12-13 15:30:00", "open": "10", "high": "10.2", "low": "9.9", "close": "10"},
            {"datetime": "2026-12-12 12:00:00", "open": "10", "high": "10.2", "low": "9.9", "close": "10"},
            {"datetime": "2026-12-11 21:45:00", "open": "10", "high": "11", "low": "9", "close": "10.5"},
        ]
    }
    fetcher = HttpFetcher(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    assert collect_twelvedata(factory, fetcher, settings, clock)
    with factory() as session:
        td_bars = load_closed_bars(session, "XAUUSD", Timeframe.M15, clock(), source="twelvedata")
        assert [b.open_time_utc for b in td_bars] == [datetime(2026, 12, 11, 21, 45, tzinfo=UTC)]

    # Pre-existing closed-market rows already stored in DB are filtered for twelvedata, not xm_mt5.
    with factory.begin() as session:
        for src in ("twelvedata", "xm_mt5"):
            session.add(
                BarRow(
                    symbol="XAUUSD",
                    source=src,
                    tf="M15",
                    open_time_utc=datetime(2026, 12, 12, 12, 0, tzinfo=UTC),
                    server_offset_min=0,
                    o=10,
                    h=10.1,
                    l=9.9,
                    c=10,
                    tick_volume=0,
                    ingested_at=clock(),
                )
            )
    with factory() as session:
        td_limited = load_closed_bars(
            session, "XAUUSD", Timeframe.M15, clock(), limit=10, source="twelvedata"
        )
        assert [b.open_time_utc for b in td_limited] == [datetime(2026, 12, 11, 21, 45, tzinfo=UTC)]
        xm_limited = load_closed_bars(session, "XAUUSD", Timeframe.M15, clock(), limit=10, source="xm_mt5")
        assert len(xm_limited) == 1

    # Saturday empty-after-filter preserves freshness when a valid Friday close exists.
    sat_payload = {
        "values": [
            {"datetime": "2026-12-12 15:00:00", "open": "10", "high": "10.1", "low": "9.9", "close": "10"},
        ]
    }
    sat_fetcher = HttpFetcher(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=sat_payload)))
    assert collect_twelvedata(factory, sat_fetcher, settings, clock)
    with factory() as session:
        status = session.get(SourceStatus, "price.twelvedata")
        assert status is not None and status.stale is False and status.last_ok_at == clock()


def test_twelvedata_weekend_empty_without_prior_close_marks_stale(factory, settings, clock):
    from datetime import UTC, datetime

    configure(settings)
    clock.now = datetime(2026, 12, 13, 16, 0, tzinfo=UTC)
    sat_payload = {
        "values": [
            {"datetime": "2026-12-12 15:00:00", "open": "10", "high": "10.1", "low": "9.9", "close": "10"},
        ]
    }
    sat_fetcher = HttpFetcher(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=sat_payload)))
    assert not collect_twelvedata(factory, sat_fetcher, settings, clock)
    with factory() as session:
        status = session.get(SourceStatus, "price.twelvedata")
        assert status is not None and status.stale is True


def test_twelve_flat_run_spans_pages_and_since(factory, clock):
    from xau.calc.types import Timeframe
    from xau.services.bars_repo import load_closed_bars
    from xau.timeutil import is_market_open

    tf = Timeframe.M15
    times = []
    dt = clock().replace(minute=15, second=0)
    with factory.begin() as session:
        # As posições 499 e 500 ficam em páginas diferentes e têm o mesmo preço.
        for price in [12] * 499 + [11, 11, 10, 9]:
            while not is_market_open(dt):
                dt -= tf.delta
            times.append(dt)
            session.add(BarRow(
                symbol="XAUUSD", source="twelvedata", tf=tf.value, open_time_utc=dt,
                server_offset_min=0, o=price, h=price, l=price, c=price, tick_volume=0, ingested_at=clock(),
            ))
            dt -= tf.delta
    with factory() as session:
        def load(**kwargs):
            return load_closed_bars(session, "XAUUSD", tf, clock(), source="twelvedata", **kwargs)

        assert [bar.c for bar in load(limit=1)] == [10]
        assert [bar.c for bar in load()] == [9, 10]
        assert not load(since=times[499])


def test_twelvedata_keyset_pagination(factory, clock):
    from datetime import UTC, datetime

    from xau.calc.types import Timeframe
    from xau.services.bars_repo import load_closed_bars

    clock.now = datetime(2027, 1, 3, 20, 0, tzinfo=UTC)
    with factory.begin() as session:
        # Two valid Friday bars older than 640 closed-market rows across four weekends (>500 page).
        for minute in (30, 45):
            dt = datetime(2026, 12, 11, 21, minute, tzinfo=UTC)
            session.add(
                BarRow(
                    symbol="XAUUSD",
                    source="twelvedata",
                    tf="M15",
                    open_time_utc=dt,
                    server_offset_min=0,
                    o=10,
                    h=11,
                    l=9,
                    c=10.5,
                    tick_volume=0,
                    ingested_at=clock(),
                )
            )
        for day in (12, 19, 26, 33):
            base = datetime(2026, 12, 1, 0, 0, tzinfo=UTC) + timedelta(days=day - 1)
            for i in range(160):
                dt = base + timedelta(minutes=15 * i)
                session.add(
                    BarRow(
                        symbol="XAUUSD",
                        source="twelvedata",
                        tf="M15",
                        open_time_utc=dt,
                        server_offset_min=0,
                        o=10,
                        h=10.1,
                        l=9.9,
                        c=10,
                        tick_volume=0,
                        ingested_at=clock(),
                    )
                )
    with factory() as session:
        bars = load_closed_bars(session, "XAUUSD", Timeframe.M15, clock(), limit=2, source="twelvedata")
        assert [b.open_time_utc for b in bars] == [
            datetime(2026, 12, 11, 21, 30, tzinfo=UTC),
            datetime(2026, 12, 11, 21, 45, tzinfo=UTC),
        ]
