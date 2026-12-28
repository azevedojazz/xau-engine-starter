from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.foundation.conftest import FakeClock, hdr
from xau.models import QuoteRow, SourceStatus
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
    assert client.post("/v1/ingest/quote", headers=hdr("ingest"), json=Q).json()["stored"]
    clock.advance(days=8)
    fresh = {**Q, "time_server": "2026-12-18 22:41:05"}
    assert client.post("/v1/ingest/quote", headers=hdr("ingest"), json=fresh).json()["stored"]
    with app.state.sessionmaker() as s:
        assert s.scalars(select(QuoteRow.time_utc)).all() == [datetime(2026, 12, 18, 20, 41, 5, tzinfo=UTC)]


def test_quote_older_than_retention_rejected(client: TestClient, app: FastAPI) -> None:
    old = {**Q, "time_server": "2026-11-30 22:41:05"}
    response = client.post("/v1/ingest/quote", headers=hdr("ingest"), json=old)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "quote_too_old"
    with app.state.sessionmaker() as s:
        assert s.scalar(select(QuoteRow)) is None
        status = s.get(SourceStatus, "quote.mt5_push")
        assert status is None or status.last_ok_at is None
