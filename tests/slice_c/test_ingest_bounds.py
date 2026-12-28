from tests.foundation.conftest import hdr
from tests.foundation.test_ingest_bars import bar, batch, post
from tests.foundation.test_ingest_quote import Q

TIME = "2026-12-10 22:00:00"


def test_bool_before_numeric_conversion(client):
    for field in ("o", "h", "l", "c", "tick_volume", "spread_points", "server_utc_offset_min"):
        body = batch([bar(TIME)])
        (body if field == "server_utc_offset_min" else body["bars"][0])[field] = False
        r = client.post("/v1/ingest/bars", headers=hdr("ingest"), json=body)
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    for field in ("bid", "ask", "server_utc_offset_min"):
        r = client.post("/v1/ingest/quote", headers=hdr("ingest"), json={**Q, field: False})
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_price_volume_and_time_bounds(client):
    for field, value, code in [
        ("h", 1e308, "invalid_price"),
        ("spread_points", 2**31, "invalid_volume_or_spread"),
        ("tick_volume", 2**31, "invalid_volume_or_spread"),
    ]:
        assert post(client, batch([{**bar(TIME), field: value}]))["rejected"][0]["reason"] == code
    for time in ("0001-01-01 00:00:00", "9999-12-31 23:00:00", "1970-01-01 00:00:00"):
        assert post(client, batch([bar(time)]))["rejected"][0]["reason"] == "invalid_time"
        r = client.post("/v1/ingest/quote", headers=hdr("ingest"), json={**Q, "time_server": time})
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_time"
    r = client.post("/v1/ingest/quote", headers=hdr("ingest"), json={**Q, "ask": 1e308})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_price"


def test_half_tick_minimum(client):
    for field in ("o", "h", "l", "c"):
        result = post(client, batch([{**bar(TIME), field: 0.0049}]))
        assert result["rejected"][0]["reason"] == "non_positive_price"
    for field in ("bid", "ask"):
        r = client.post("/v1/ingest/quote", headers=hdr("ingest"), json={**Q, field: 0.0049})
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_price"
    quote = {**Q, "bid": 0.005, "ask": 0.005}
    assert client.post("/v1/ingest/quote", headers=hdr("ingest"), json=quote).is_success
