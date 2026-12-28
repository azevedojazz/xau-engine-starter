"""Critério 1 (com TestClient no lugar do docker) + regra de `stale` (§6.1)."""

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.foundation.conftest import FakeClock, hdr
from xau.models import SourceStatus


def health(client: TestClient) -> dict:  # type: ignore[type-arg]
    r = client.get("/v1/health", headers=hdr("read"))
    assert r.status_code == 200
    return r.json()


def push_bar(client: TestClient, opened: str = "2026-12-10 22:15:00") -> None:
    r = client.post(
        "/v1/ingest/bars",
        headers=hdr("ingest"),
        json={
            "symbol": "XAUUSD",
            "server_utc_offset_min": 120,
            "tf": "M15",
            "bars": [{"open_time_server": opened, "o": 1, "h": 2, "l": 0.5, "c": 1.5}],
        },
    )
    assert r.status_code == 200 and r.json()["accepted"] + r.json()["duplicates"] == 1


def test_criterion_1(client: TestClient) -> None:
    read_health = client.get("/v1/health", headers=hdr("read"))
    assert read_health.status_code == 200
    assert read_health.json()["can_read_verdicts"] is False
    assert client.get("/v1/health", headers=hdr("verdicts")).json()["can_read_verdicts"] is True
    assert client.get("/v1/health", headers=hdr("admin")).json()["can_read_verdicts"] is True
    assert client.get("/v1/health").status_code == 401
    assert client.get("/v1/health", headers=hdr("ingest")).status_code == 403


def test_initial_state_all_missing(client: TestClient) -> None:
    body = health(client)
    assert body["time_utc"] == "2026-12-10T20:41:07Z" and body["version"] == "0.1.0"
    assert body["market_open"] is True and body["status"] == "degraded"
    assert "price.mt5_push" not in body["sources"]
    assert set(body["sources"]) == {
        "price.xm_mt5",
        "quote.xm_mt5",
        "calendar.ff",
        "news.rss",
        "news.alphavantage",
        "macro.fred",
    }
    for src in body["sources"].values():
        assert src == {"last_ok_utc": "missing", "stale": True, "age_s": "missing"}


def test_price_stale_after_20_market_minutes(client: TestClient, clock: FakeClock) -> None:
    clock.now = clock.now.replace(minute=30, second=0)
    push_bar(client)
    body = health(client)
    assert body["status"] == "ok"
    assert body["sources"]["price.xm_mt5"] == {
        "last_ok_utc": "2026-12-10T20:30:00Z",
        "stale": False,
        "age_s": 0,
    }
    clock.advance(minutes=20)
    assert health(client)["sources"]["price.xm_mt5"]["stale"] is False
    clock.advance(seconds=1)
    body = health(client)
    assert body["sources"]["price.xm_mt5"]["stale"] is True and body["status"] == "degraded"
    assert body["sources"]["price.xm_mt5"]["age_s"] == 20 * 60 + 1


def test_price_not_stale_over_weekend(client: TestClient, clock: FakeClock) -> None:
    clock.now = datetime(2026, 12, 11, 21, 45, tzinfo=UTC)  # sexta, 15 min antes do fechamento
    push_bar(client, "2026-12-11 23:30:00")
    clock.now = datetime(2026, 12, 13, 12, tzinfo=UTC)  # domingo, mercado fechado
    body = health(client)
    assert body["market_open"] is False and body["status"] == "ok"
    assert body["sources"]["price.xm_mt5"]["stale"] is False
    clock.now = datetime(2026, 12, 13, 23, 5, tzinfo=UTC)  # 15 + 5 min de mercado
    assert health(client)["sources"]["price.xm_mt5"]["stale"] is False
    clock.now = datetime(2026, 12, 13, 23, 6, tzinfo=UTC)
    assert health(client)["sources"]["price.xm_mt5"]["stale"] is True


def test_other_sources_rules(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    with app.state.sessionmaker() as s:
        s.add(SourceStatus(source="calendar.ff", last_ok_at=clock.now - timedelta(minutes=719), stale=False))
        s.add(SourceStatus(source="news.rss", last_ok_at=clock.now - timedelta(minutes=31), stale=False))
        s.add(SourceStatus(source="macro.fred", last_ok_at=clock.now - timedelta(hours=1), stale=True))
        s.add(SourceStatus(source="cot.cftc", last_ok_at=clock.now - timedelta(hours=1), stale=False))
        s.add(
            SourceStatus(source="price.twelvedata", last_ok_at=clock.now - timedelta(minutes=5), stale=False)
        )
        s.commit()
    src = health(client)["sources"]
    assert src["calendar.ff"]["stale"] is False and src["calendar.ff"]["age_s"] == 719 * 60
    assert src["news.rss"]["stale"] is True
    assert src["macro.fred"]["stale"] is True  # marcado pelo coletor (payload vazio etc.)
    assert src["cot.cftc"]["stale"] is False  # fonte extra com regra padrão (3 × 60 min)
    assert src["price.twelvedata"]["stale"] is False
    clock.advance(minutes=2)
    assert health(client)["sources"]["calendar.ff"]["stale"] is True


def test_duplicate_m15_does_not_refresh_price(client: TestClient, clock: FakeClock) -> None:
    push_bar(client)
    clock.advance(minutes=21)
    push_bar(client)
    body = health(client)
    assert body["status"] == "degraded"
    assert body["sources"]["price.xm_mt5"]["stale"] is True
    assert body["sources"]["price.xm_mt5"]["age_s"] == 21 * 60
