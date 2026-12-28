from tests.foundation.conftest import hdr
from tests.foundation.test_dossier import MANUAL, PLANS


def test_marking_bounds(client):
    for field in ("cr_low", "cr_high", "cr_candles"):
        r = client.post(PLANS, headers=hdr("verdicts"), json={**MANUAL, field: True})
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = client.post(PLANS, headers=hdr("verdicts"), json={**MANUAL, "cr_low": 0.001})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_cr", r.text
    assert client.get("/v1/fimathe/channel", headers=hdr("read"), params=MANUAL).is_success


def test_dates_outside_utc_range(client):
    for value in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-12:00"):
        for path, name in (("/v1/fimathe/channel", "asof"), ("/v1/verdicts", "to")):
            r = client.get(path, headers=hdr("verdicts"), params={name: value})
            assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error", r.text
