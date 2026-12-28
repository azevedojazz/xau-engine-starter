"""Critério 42 (+39 para credenciais do MT5): conta não demo recusada, sem funções de ordem, offset medido."""

import importlib.util
import json
import logging
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mt5_push", ROOT / "scripts" / "mt5_push.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mt5_push"] = mod
    spec.loader.exec_module(mod)
    return mod


m = load_script()
NOW = datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC)
PASSWORD = "Sup3r-Secret-Pa55word"
INGEST_KEY = "ingest-key-for-mt5-0123456789"


def server_epoch(y: int, mo: int, d: int, h: int, mi: int) -> int:
    return int(datetime(y, mo, d, h, mi, tzinfo=UTC).timestamp())  # horário de parede do servidor "como UTC"


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2
    TIMEFRAME_M15, TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1 = 15, 16385, 16388, 16408

    def __init__(self, trade_mode: int = 0, tick_time: int | None = None, rates: dict | None = None) -> None:  # type: ignore[type-arg]
        self.connected = True
        self.trade_mode = trade_mode
        self.tick_time = tick_time if tick_time is not None else int(NOW.timestamp()) + 7200
        self.rates = rates or {}
        self.calls: list[tuple[Any, ...]] = []

    def initialize(self) -> bool:
        return True

    def login(self, login: int, password: str, server: str) -> bool:
        self.calls.append(("login", login, server))
        return True

    def last_error(self) -> tuple[int, str]:
        return (0, "ok")

    def terminal_info(self) -> Any:
        return SimpleNamespace(connected=self.connected)

    def account_info(self) -> Any:
        return SimpleNamespace(trade_mode=self.trade_mode, server="XMGlobal-MT5 10")

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        return symbol == "GOLD"

    def symbol_info(self, symbol: str) -> Any:
        return SimpleNamespace(digits=2, point=0.01, trade_mode=4)

    def symbol_info_tick(self, symbol: str) -> Any:
        return SimpleNamespace(time=self.tick_time, bid=4072.0, ask=4072.3)

    def copy_rates_from_pos(self, symbol: str, tf: int, start: int, count: int) -> Any:
        self.calls.append(("rates", tf, start, count))
        return self.rates.get(tf, [])[-count:]

    def shutdown(self) -> None:
        self.calls.append(("shutdown",))


def rate(epoch: int, o: float = 4070.0) -> dict[str, Any]:
    return {
        "time": epoch,
        "open": o,
        "high": o + 1,
        "low": o - 1,
        "close": o + 0.5,
        "tick_volume": 10,
        "spread": 30,
    }


def cfg(**kw: Any) -> Any:
    env = {
        "XAU_INGEST_KEY": INGEST_KEY,
        "XAU_API_URL": "http://api.test/",
        "MT5_LOGIN": "123456",
        "MT5_PASSWORD": PASSWORD,
        "MT5_SERVER": "XMGlobal-MT5 10",
        **kw,
    }
    return m.Config.from_env(env)


class Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/v1/ingest/bars":
            n = len(json.loads(request.content)["bars"])
            return httpx.Response(
                200, json={"accepted": n, "duplicates": 0, "updated": 0, "rejected": [], "gaps_detected": []}
            )
        return httpx.Response(200, json={"stored": True})


def api(rec: Recorder, c: Any) -> Any:
    return m.ApiClient(c, httpx.Client(transport=httpx.MockTransport(rec)))


# ---------------------------------------------------------------- critério 42


def test_refuses_real_account() -> None:
    fake = FakeMT5(trade_mode=FakeMT5.ACCOUNT_TRADE_MODE_REAL)
    rec = Recorder()
    with pytest.raises(m.RefusedAccountError):
        m.run(cfg(), fake, api(rec, cfg()), once=True, clock=lambda: NOW)
    assert rec.requests == [] and ("shutdown",) in fake.calls


def test_real_account_allowed_only_with_flag(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeMT5(trade_mode=FakeMT5.ACCOUNT_TRADE_MODE_REAL)
    rec = Recorder()
    m.run(cfg(ALLOW_REAL_ACCOUNT="true"), fake, api(rec, cfg()), once=True, backfill=False, clock=lambda: NOW)
    assert rec.requests and "NON-DEMO" in caplog.text


def test_no_order_functions_in_repo_code() -> None:
    pattern = re.compile(r"order_send|order_check|TRADE_ACTION_")
    offenders = [
        str(p.relative_to(ROOT))
        for d in ("scripts", "src")
        for p in (ROOT / d).rglob("*")
        if p.is_file() and p.suffix in {".py", ".mq5", ".mqh", ".sh"} and pattern.search(p.read_text("utf-8"))
    ]
    assert offenders == []


def test_module_imports_without_metatrader5() -> None:
    assert "MetaTrader5" not in sys.modules


# ---------------------------------------------------------------- offset do servidor


def test_measure_offset() -> None:
    assert m.measure_server_offset_min(NOW.timestamp() + 7200 + 3, NOW) == 120
    assert m.measure_server_offset_min(NOW.timestamp() + 10800 - 40, NOW) == 180
    assert m.expected_offset_min("Europe/Athens", NOW) == 120
    assert m.expected_offset_min("Europe/Athens", datetime(2026, 7, 1, tzinfo=UTC)) == 180


def test_resolve_offset(caplog: pytest.LogCaptureFixture) -> None:
    c = cfg()
    assert m.resolve_offset(int(NOW.timestamp()) + 7200, c, NOW) == 120
    delayed = int(NOW.timestamp()) + 3600
    assert m.resolve_offset(delayed, c, NOW) == 120
    assert m.resolve_offset(delayed, c, NOW, last_valid_offset=180) == 180
    assert m.resolve_offset(int(NOW.timestamp()) + 10800, c, NOW, tick_moved=True) == 180
    assert m.resolve_offset(int(NOW.timestamp()) - 86400, c, NOW) == 120  # tick velho → zona
    assert m.resolve_offset(None, c, NOW) == 120
    assert "implausible" in caplog.text


def test_split_by_offset_across_dst() -> None:
    # 24/10 (EEST, +180) até 26/10 (EET, +120); troca em 25/10 04:00 de parede
    epochs = [
        server_epoch(2026, 10, 24, 12, 0),
        server_epoch(2026, 10, 25, 2, 0),
        server_epoch(2026, 10, 25, 5, 0),
        server_epoch(2026, 10, 26, 12, 0),
    ]
    assert m.split_by_offset(epochs, "Europe/Athens", 120, NOW) == [(180, 0, 2), (120, 2, 4)]
    # servidor medido 60 min diferente da zona: tudo desloca junto
    assert m.split_by_offset(epochs, "Europe/Athens", 180, NOW) == [(240, 0, 2), (180, 2, 4)]
    assert m.split_by_offset([], "Europe/Athens", 120, NOW) == []


# ---------------------------------------------------------------- payloads e ciclo


def test_rates_to_bars_and_chunks() -> None:
    bars = m.rates_to_bars([rate(server_epoch(2026, 12, 10, 22, 15))])
    assert bars == [
        {
            "open_time_server": "2026-12-10 22:15:00",
            "o": 4070.0,
            "h": 4071.0,
            "l": 4069.0,
            "c": 4070.5,
            "tick_volume": 10,
            "spread_points": 30,
        }
    ]
    assert [len(c) for c in m.chunks(list(range(2500)), 1000)] == [1000, 1000, 500]


def test_run_once_backfill_and_live(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    m15 = [rate(server_epoch(2026, 12, 10, 22, 0) - 900 * i) for i in range(1500)][::-1]
    fake = FakeMT5(rates={FakeMT5.TIMEFRAME_M15: m15})
    rec = Recorder()
    c = cfg()
    m.run(c, fake, api(rec, c), once=True, clock=lambda: NOW, sleep=lambda s: None)
    counts = [call for call in fake.calls if call[0] == "rates"]
    assert (("rates", FakeMT5.TIMEFRAME_M15, 1, 30 * 96)) in counts  # backfill 30 dias
    assert (("rates", FakeMT5.TIMEFRAME_H1, 1, 120 * 24)) in counts
    assert (("rates", FakeMT5.TIMEFRAME_D1, 1, 365)) in counts
    assert (("rates", FakeMT5.TIMEFRAME_M15, 1, m.LIVE_BARS)) in counts  # posição 1 = última fechada
    bar_posts = [json.loads(r.content) for r in rec.requests if r.url.path == "/v1/ingest/bars"]
    assert [len(p["bars"]) for p in bar_posts] == [1000, 500, 8]
    assert all(
        p["server_utc_offset_min"] == 120 and p["symbol"] == "XAUUSD" and p["tf"] == "M15" for p in bar_posts
    )
    quote = [json.loads(r.content) for r in rec.requests if r.url.path == "/v1/ingest/quote"]
    assert quote == [
        {
            "symbol": "XAUUSD",
            "source": "mt5_push",
            "time_server": "2026-12-10 22:41:07",
            "server_utc_offset_min": 120,
            "bid": 4072.0,
            "ask": 4072.3,
        }
    ]
    for r in rec.requests:
        assert r.headers["X-API-Key"] == INGEST_KEY
        assert INGEST_KEY not in str(r.url) and PASSWORD not in r.content.decode()
    # critério 39: nem senha do MT5 nem chave aparecem em log
    assert PASSWORD not in caplog.text and INGEST_KEY not in caplog.text and "123456" not in caplog.text
    assert PASSWORD not in repr(c) and INGEST_KEY not in repr(c)


def test_api_client_retries_and_errors() -> None:
    attempts: list[int] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ConnectError("down")
        if len(attempts) == 2:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"ok": True})

    c = cfg()
    client = m.ApiClient(c, httpx.Client(transport=httpx.MockTransport(flaky)))
    assert client.post("/x", {}, sleep=lambda s: None) == {"ok": True}
    bad = m.ApiClient(
        c,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(422, json={"error": {"code": "unknown_symbol", "message": "m"}})
            )
        ),
    )
    with pytest.raises(RuntimeError, match="unknown_symbol"):
        bad.post("/x", {}, sleep=lambda s: None)
    down = m.ApiClient(
        c, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))), retries=2
    )
    with pytest.raises(RuntimeError, match="unreachable"):
        down.post("/x", {}, sleep=lambda s: None)
    weird = m.ApiClient(
        c, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, text="x")))
    )
    with pytest.raises(RuntimeError, match="unknown"):
        weird.post("/x", {}, sleep=lambda s: None)


def test_config_and_setup_errors() -> None:
    with pytest.raises(m.SetupError):
        m.Config.from_env({})
    c = m.Config.from_env({"XAU_INGEST_KEY": "k" * 20})
    assert c.mt5_login is None and c.allow_real is False and c.api_url == "http://127.0.0.1:8000"
    fake = FakeMT5()
    m.connect(fake, c)
    assert not [x for x in fake.calls if x[0] == "login"]

    class Broken(FakeMT5):
        def terminal_info(self) -> Any:
            return SimpleNamespace(connected=False)

    with pytest.raises(m.SetupError):
        m.check_environment(Broken(), c)
    with pytest.raises(m.SetupError):
        m.check_environment(
            FakeMT5(), m.Config.from_env({"XAU_INGEST_KEY": "k" * 20, "BROKER_SYMBOL": "XAU"})
        )

    class NoInit(FakeMT5):
        def initialize(self) -> bool:
            return False

    with pytest.raises(m.SetupError):
        m.connect(NoInit(), c)

    class BadLogin(FakeMT5):
        def login(self, login: int, password: str, server: str) -> bool:
            return False

    with pytest.raises(m.SetupError) as e:
        m.connect(BadLogin(), cfg())
    assert PASSWORD not in str(e.value) and "123456" not in str(e.value)


def test_stationary_tick_after_one_hour() -> None:
    fake = FakeMT5(rates={FakeMT5.TIMEFRAME_M15: [rate(server_epoch(2026, 12, 10, 22, 0))]})
    rec = Recorder()
    times = iter([NOW, NOW + timedelta(hours=1)])
    m.run(cfg(), fake, api(rec, cfg()), once=True, clock=lambda: next(times))
    assert [json.loads(r.content)["server_utc_offset_min"] for r in rec.requests] == [120, 120, 120]


def test_account_switch_before_second_cycle() -> None:
    fake = FakeMT5()
    rec = Recorder()

    def switch(_: float) -> None:
        assert fake.trade_mode == fake.ACCOUNT_TRADE_MODE_DEMO
        fake.trade_mode = fake.ACCOUNT_TRADE_MODE_REAL

    with pytest.raises(m.RefusedAccountError):
        m.run(cfg(), fake, api(rec, cfg()), backfill=False, clock=lambda: NOW, sleep=switch)
    assert len(rec.requests) == 1
    assert fake.calls[-1] == ("shutdown",)


def test_disconnected_cycle_skipped_then_resumes() -> None:
    fake = FakeMT5()
    rec = Recorder()
    connections = iter([False, True, True])
    times = iter([NOW, NOW])

    def reconnect(_: float) -> None:
        fake.connected = next(connections)
        if len(rec.requests) == 2:
            fake.trade_mode = fake.ACCOUNT_TRADE_MODE_REAL

    with pytest.raises(m.RefusedAccountError):
        m.run(cfg(), fake, api(rec, cfg()), backfill=False, clock=lambda: next(times), sleep=reconnect)
    assert len(rec.requests) == 2
    assert next(connections, None) is None


def test_reconnect_after_lost_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    fake, rec = FakeMT5(), Recorder()
    initializations = iter([True, False, True])
    terminal = iter([True, False, True, True])
    delays = []

    def sleep(delay: float) -> None:
        delays.append(delay)
        if rec.requests:
            raise StopIteration

    monkeypatch.setattr(fake, "initialize", lambda: next(initializations))
    monkeypatch.setattr(
        fake, "terminal_info", lambda: SimpleNamespace(connected=True) if next(terminal) else None
    )
    with pytest.raises(StopIteration):
        m.run(cfg(), fake, api(rec, cfg()), backfill=False, clock=lambda: NOW, sleep=sleep)
    assert delays == [1, 2, cfg().interval_s]
    assert len(rec.requests) == 1
    assert fake.calls.count(("shutdown",)) == 3


@pytest.mark.parametrize("moving,expected", [(True, 180), (False, 120)])
def test_initial_dst_backfill_samples_tick(moving: bool, expected: int) -> None:
    fake = FakeMT5(
        tick_time=int(NOW.timestamp()) + 10800,
        rates={FakeMT5.TIMEFRAME_M15: [rate(server_epoch(2026, 12, 10, 22, 0))]},
    )
    rec = Recorder()
    delays = []

    def sample(delay: float) -> None:
        assert not rec.requests
        delays.append(delay)
        if moving and len(delays) == 2:
            fake.tick_time += 1

    m.run(cfg(), fake, api(rec, cfg()), once=True, clock=lambda: NOW, sleep=sample)
    assert len(delays) == 2 and sum(delays) < 2
    assert json.loads(rec.requests[0].content)["server_utc_offset_min"] == expected


def test_initial_dst_no_sampling_when_closed() -> None:
    now = NOW + timedelta(days=2)
    fake = FakeMT5(tick_time=int(now.timestamp()) + 10800)
    offset = m.current_offset(fake, cfg(), now, m.OffsetState(), sample_sleep=lambda _: pytest.fail())
    assert offset == 120


def test_missing_account_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeMT5()
    monkeypatch.setattr(fake, "account_info", lambda: None)
    rec = Recorder()
    with pytest.raises(m.RefusedAccountError):
        m.run(cfg(), fake, api(rec, cfg()), once=True)
    assert not rec.requests


def test_retry_after_date_and_invalid_header() -> None:
    responses = iter([
        httpx.Response(429, headers={"Retry-After": "Sun, 06 Nov 1994 08:49:37 GMT"}),
        httpx.Response(503, headers={"Retry-After": "bad"}),
        httpx.Response(200, json={}),
    ])
    client = m.ApiClient(cfg(), httpx.Client(transport=httpx.MockTransport(lambda _: next(responses))))
    waits: list[float] = []
    assert client.post("/x", {}, sleep=waits.append) == {}
    assert waits == [0, 2]


@pytest.mark.parametrize("fatal", [401, 403])
def test_continuous_retries_transient_but_not_auth(fatal: int) -> None:
    fake = FakeMT5()
    responses = iter([503, 200, fatal])
    client = m.ApiClient(
        cfg(), httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
            next(responses), json={}, headers={"Retry-After": "0"}
        ))), retries=1
    )
    waits: list[float] = []
    with pytest.raises(RuntimeError, match=f"HTTP {fatal}"):
        m.run(cfg(), fake, client, backfill=False, clock=lambda: NOW, sleep=waits.append)
    assert waits == [60, 60]
    assert fake.calls[-1] == ("shutdown",)


def test_decoding_error_and_excessive_retry_after() -> None:
    waits: list[float] = []

    def respond(_: httpx.Request) -> httpx.Response:
        if not waits:
            raise httpx.DecodingError("bad gzip")
        if len(waits) == 1:
            return httpx.Response(429, headers={"Retry-After": "99999999999999999999"})
        return httpx.Response(200, json={})

    client = m.ApiClient(cfg(), httpx.Client(transport=httpx.MockTransport(respond)))
    assert client.post("/x", {}, sleep=waits.append) == {}
    assert waits == [1, 300.0]
