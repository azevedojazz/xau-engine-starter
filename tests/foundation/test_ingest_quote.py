from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.foundation.conftest import FakeClock, hdr
from xau.services.bars_repo import latest_quote

Q = {
    "symbol": "XAUUSD",
    "source": "mt5_push",
    "time_server": "2026-12-10 22:41:05",
    "server_utc_offset_min": 120,
    "bid": 4072.00,
    "ask": 4072.30,
}


def test_quote_store_and_latest(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    r = client.post("/v1/ingest/quote", headers=hdr("ingest"), json=Q)
    assert r.status_code == 200
    assert r.json() == {"stored": True, "time_utc": "2026-12-10T20:41:05Z", "spread": 0.3}
    assert client.post("/v1/ingest/quote", headers=hdr("ingest"), json=Q).json()["stored"] is False
    with app.state.sessionmaker() as s:
        q = latest_quote(s, "XAUUSD", clock.now, timedelta(minutes=2))
        assert (
            q is not None and q.spread == 0.3 and q.time_utc == datetime(2026, 12, 10, 20, 41, 5, tzinfo=UTC)
        )
        assert latest_quote(s, "XAUUSD", clock.now + timedelta(minutes=3), timedelta(minutes=2)) is None
        # anti look-ahead: asof antes da cotação
        assert latest_quote(s, "XAUUSD", clock.now - timedelta(minutes=1), timedelta(minutes=2)) is None
    r = client.get("/v1/health", headers=hdr("read")).json()
    assert r["sources"]["quote.mt5_push"]["stale"] is False


def test_quote_rejections(client: TestClient) -> None:
    def err(**kw: object) -> str:
        r = client.post("/v1/ingest/quote", headers=hdr("ingest"), json={**Q, **kw})
        assert r.status_code == 422
        return r.json()["error"]["code"]

    assert err(ask=4071.0) == "invalid_price"
    assert err(bid=0) == "invalid_price"
    assert err(time_server="2026-12-10 23:45:00") == "quote_in_future"
    assert err(time_server="yesterday-ish") == "invalid_time"
    assert err(symbol="XAGUSD") == "unknown_symbol"


def test_old_quotes_pruned(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    client.post("/v1/ingest/quote", headers=hdr("ingest"), json={**Q, "time_server": "2026-12-01 10:00:00"})
    client.post("/v1/ingest/quote", headers=hdr("ingest"), json=Q)
    with app.state.sessionmaker() as s:
        assert (
            latest_quote(s, "XAUUSD", datetime(2026, 12, 1, 8, 5, tzinfo=UTC), timedelta(minutes=10)) is None
        )
