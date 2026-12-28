"""Critério 6 (parte de /v1/bars) + repositório: só barras fechadas, lacunas cientes do horário de mercado."""

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.foundation.conftest import FakeClock, hdr
from xau.calc.types import Bar, Timeframe
from xau.models import BarRow
from xau.services.bars_repo import Gap, detect_gaps, load_closed_bars


def u(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)  # type: ignore[misc]


def mk(t: datetime, tf: Timeframe = Timeframe.M15) -> Bar:
    return Bar(t, 1.0, 2.0, 0.5, 1.5, tf=tf)


def seed(app: FastAPI, times: list[datetime], tf: str = "M15", source: str = "mt5_push") -> None:
    with app.state.sessionmaker() as s:
        for t in times:
            s.add(
                BarRow(
                    symbol="XAUUSD",
                    tf=tf,
                    open_time_utc=t,
                    source=source,
                    o=1,
                    h=2,
                    l=0.5,
                    c=1.5,
                    tick_volume=1,
                    spread_points=None,
                    server_offset_min=120,
                    ingested_at=t,
                )
            )
        s.commit()


def series(start: datetime, n: int, step: timedelta = timedelta(minutes=15)) -> list[datetime]:
    return [start + i * step for i in range(n)]


def test_load_closed_bars_excludes_forming_bar(app: FastAPI) -> None:
    seed(app, series(u(2026, 12, 10, 19, 0), 8))  # 19:00 ... 20:45
    seed(app, [u(2026, 12, 10, 20, 0)], source="other")
    with app.state.sessionmaker() as s:
        bars = load_closed_bars(s, "XAUUSD", Timeframe.M15, u(2026, 12, 10, 20, 41, 7))
        assert bars[-1].open_time_utc == u(2026, 12, 10, 20, 15)  # 20:30 ainda em formação
        assert len(bars) == 6 and all(b.tf is Timeframe.M15 for b in bars)
        assert bars == sorted(bars, key=lambda b: b.open_time_utc)
        exact = load_closed_bars(s, "XAUUSD", Timeframe.M15, u(2026, 12, 10, 20, 45))
        assert exact[-1].open_time_utc == u(2026, 12, 10, 20, 30)
        last2 = load_closed_bars(s, "XAUUSD", Timeframe.M15, u(2026, 12, 10, 21), limit=2)
        assert [b.open_time_utc for b in last2] == [u(2026, 12, 10, 20, 30), u(2026, 12, 10, 20, 45)]
        since = load_closed_bars(
            s, "XAUUSD", Timeframe.M15, u(2026, 12, 10, 21), since=u(2026, 12, 10, 20, 15)
        )
        assert len(since) == 3
        assert load_closed_bars(s, "XAUUSD", Timeframe.M15, u(2026, 12, 10, 21), limit=0) == []
        assert len(load_closed_bars(s, "XAUUSD", Timeframe.M15, u(2026, 12, 10, 21), source="other")) == 1
        assert load_closed_bars(s, "XAUUSD", Timeframe.H1, u(2026, 12, 10, 21)) == []


def test_detect_gaps_market_aware() -> None:
    m15 = Timeframe.M15
    assert detect_gaps([], m15) == [] and detect_gaps([mk(u(2026, 12, 10, 10))], m15) == []
    # lacuna real
    assert detect_gaps([mk(u(2026, 12, 10, 10)), mk(u(2026, 12, 10, 11))], m15) == [
        Gap(u(2026, 12, 10, 10, 15), u(2026, 12, 10, 10, 45), 3)
    ]
    # pausa diária (22:00-23:00 UTC no inverno) não é lacuna
    assert detect_gaps([mk(u(2026, 12, 9, 21, 45)), mk(u(2026, 12, 9, 23))], m15) == []
    # lacuna dos dois lados da pausa vira duas lacunas
    assert detect_gaps([mk(u(2026, 12, 9, 21, 15)), mk(u(2026, 12, 9, 23, 30))], m15) == [
        Gap(u(2026, 12, 9, 21, 30), u(2026, 12, 9, 21, 45), 2),
        Gap(u(2026, 12, 9, 23, 0), u(2026, 12, 9, 23, 15), 2),
    ]
    # fim de semana não é lacuna (M15 e D1)
    assert detect_gaps([mk(u(2026, 12, 11, 21, 45)), mk(u(2026, 12, 13, 23))], m15) == []
    d1 = Timeframe.D1
    assert detect_gaps([mk(u(2026, 12, 10, 22), d1), mk(u(2026, 12, 13, 22), d1)], d1) == []
    assert detect_gaps([mk(u(2026, 12, 8, 22), d1), mk(u(2026, 12, 10, 22), d1)], d1) == [
        Gap(u(2026, 12, 9, 22), u(2026, 12, 9, 22), 1)
    ]


def test_get_bars_endpoint(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    times = series(u(2026, 12, 10, 19, 0), 8)
    del times[2]  # lacuna em 19:30
    seed(app, times)
    r = client.get("/v1/bars/xauusd", headers=hdr("read"))
    assert r.status_code == 200
    body = r.json()
    assert body["tf"] == "M15" and body["symbol"] == "XAUUSD" and body["to_utc"] == "2026-12-10T20:41:07Z"
    assert [b["open_utc"] for b in body["bars"]][-1] == "2026-12-10T20:15:00Z"  # 20:30 em formação
    assert body["bars"][0] == {
        "open_utc": "2026-12-10T19:00:00Z",
        "o": 1.0,
        "h": 2.0,
        "l": 0.5,
        "c": 1.5,
        "tick_volume": 1,
        "rvol_20": "missing",
        "spread_points": "missing",
    }
    assert body["gaps"] == [
        {"from_utc": "2026-12-10T19:30:00Z", "to_utc": "2026-12-10T19:30:00Z", "missing_bars": 1}
    ]
    r = client.get(
        "/v1/bars/xauusd", headers=hdr("read"), params={"limit": 2, "to": "2026-12-10T17:00:00-03:00"}
    )
    assert [b["open_utc"] for b in r.json()["bars"]] == ["2026-12-10T19:15:00Z", "2026-12-10T19:45:00Z"]
    assert r.json()["gaps"] == [
        {"from_utc": "2026-12-10T19:30:00Z", "to_utc": "2026-12-10T19:30:00Z", "missing_bars": 1}
    ]
    # `to` no futuro é limitado a agora
    future = client.get("/v1/bars/xauusd", headers=hdr("read"), params={"to": "2027-01-01T00:00:00Z"}).json()
    assert future["to_utc"] == "2026-12-10T20:41:07Z"


def test_get_bars_validation(client: TestClient) -> None:
    assert client.get("/v1/bars/xauusd", headers=hdr("read"), params={"limit": 1001}).status_code == 422
    assert client.get("/v1/bars/xauusd", headers=hdr("read"), params={"tf": "M1"}).status_code == 422
    r = client.get("/v1/bars/xauusd", headers=hdr("read"), params={"to": "2026-12-10T10:00:00"})
    assert r.status_code == 422 and "offset" in r.json()["error"]["message"]
    assert client.get("/v1/bars/xauusd", headers=hdr("ingest")).status_code == 403
    assert client.get("/v1/bars/xauusd").status_code == 401


def test_extreme_to(client: TestClient) -> None:
    for year in ("0001", "1969", "9999"):
        params = {"to": year + "-01-01T00:00:00Z"}
        r = client.get("/v1/bars/xauusd", headers=hdr("read"), params=params)
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
