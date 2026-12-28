
import pytest
from sqlalchemy import select

from tests.foundation.test_dossier import DOSSIER, M15, MANUAL, _leaves, _plan, _row, _seed
from tests.slice_e.conftest import dossier_payload, hdr, insert_dossier
from tests.slice_e.test_calibration import PATH, START
from tests.slice_e.test_verdicts import DOS, body, post
from xau.calc.types import MISSING
from xau.models import DossierRow, NewsItem

MANAGEMENT = "/v1/fimathe/management"


def read(client, path, **params):
    response = client.get(path, headers=hdr("read"), params=params)
    assert response.status_code == 200, response.text
    data = response.json()
    assert all(value is not None for _, value in _leaves(data))
    return data


def test_dossier_and_management(app, client, clock, factory):
    clock.now = START
    plan = _plan(client, **MANUAL)
    rows = [dict(_row(START - i * M15, 4066), h=4086, l=4046) for i in range(45, 15, -1)]
    rows.extend(_row(START - i * M15, 4066) for i in range(15, 0, -1))
    rows.extend(
        [
            dict(_row(START, 4079), o=4078),
            dict(_row(START + M15, 4080), tick_volume=1),
            _row(START + 2 * M15, 4050),
        ]
    )
    _seed(app, *rows)
    at = START + 2 * M15
    with factory() as session:
        for i, (published, seen) in enumerate(
            [(START, START), (START + M15, at), (at, at + M15), (at + M15, at)]
        ):
            session.add(
                NewsItem(
                    title=str(i),
                    title_hash=str(i),
                    source="rss",
                    url="",
                    raw={},
                    published_at_utc=published,
                    first_seen_at=seen,
                )
            )
        session.commit()
    clock.advance(hours=2)
    replay = {"asof": at.isoformat()}
    dossier = read(client, DOSSIER, plan_id=plan["plan_id"], persist=False, **replay)
    management = read(client, MANAGEMENT, **replay)
    assert management["plan_id"] == plan["plan_id"]
    assert management["state"] == "buy_triggered"
    for key in ("management", "flow", "volume", "volatility", "price_source"):
        assert management[key] == dossier[key]
    assert management["management"]["new_headlines_since_entry"] == 1
    assert management["management"]["status"] == "protect_be"
    assert management["volume"]["volume_regime"] == "low"
    assert management["volatility"]["volatility_regime"] == "compressed"
    assert management["volatility"]["atr_ratio_20"] < 0.8
    assert management["volatility"]["trigger_body_to_atr"] > 0
    assert management["flow"]["adx"]["adx_14"] != MISSING
    assert management["flow"]["vwap"]["value"] != MISSING
    assert {"low_relative_volume_on_breakout", "compressed_volatility_session"} <= set(management["warnings"])
    assert management["warnings"] == dossier["data_quality"]["warnings"]
    assert read(client, MANAGEMENT, **MANUAL, **replay)["plan_id"] == MISSING
    assert read(client, MANAGEMENT, asof=(START - M15).isoformat())["plan_id"] == MISSING
    with factory() as session:
        assert session.scalar(select(DossierRow)) is None
    bars = read(client, "/v1/bars/xauusd", limit=2, to=at.isoformat())
    assert [b["rvol_20"] for b in bars["bars"]] == [1, round(20 / 191, 4)]
    assert (
        read(client, "/v1/bars/xauusd", limit=1, to=(START - 44 * M15).isoformat())["bars"][0]["rvol_20"]
        == MISSING
    )


def test_calibration_feeds(app, client, clock, factory):
    clock.now = START
    for i, (source, volume, volatility, price) in enumerate(
        [("xm_mt5", "low", "compressed", 4086), ("oanda_practice", "high", "expanding", 4060)]
    ):
        payload = dossier_payload()
        if i:
            payload["instrument"] = {"price_source": source}
        else:
            payload["price_source"] = source
        payload["volume"] = {"volume_regime": volume}
        payload["volatility"] = {"volatility_regime": volatility}
        key = DOS[:-1] + str(i)
        insert_dossier(factory, key, payload)
        response = post(client, body(dossier_id=key))
        assert response.status_code == 201, response.text
        _seed(app, *(dict(_row(START + i * M15, price), source=source) for i in range(4)))
    clock.advance(hours=2)
    params = {"week": "2026-W50", "horizon_h": 1}
    report = read(client, PATH, **params)
    assert report["gate_version"] == "gate.fimathe.v2"
    assert report["enter_all"]["n"] == 2
    for group, win, loss in [("volume", "low", "high"), ("volatility", "compressed", "expanding")]:
        data = report[f"enter_by_{group}_regime"]
        assert data[win]["green_rate"] == 1 and data[loss]["green_rate"] == 0 and data["normal"]["n"] == 0
    md = client.get(PATH + ".md", headers=hdr("read"), params=params).text
    assert "Volume - low | 1 | 1" in md and "Volatilidade - expanding | 1 | 0" in md


@pytest.mark.parametrize("ending", ["closed", "superseded", "expired"])
def test_management_side_lifecycle_and_replay(app, client, clock, ending):
    clock.now = START
    plan = _plan(client, **MANUAL, valid_until=(START + 2 * M15).isoformat())
    plan_id = plan["plan_id"]
    other = _plan(client, **dict(MANUAL, side="sell"))
    _seed(app, _row(START, 4079))
    clock.now = START + M15
    assert read(client, MANAGEMENT, side="buy")["plan_id"] == plan_id
    assert read(client, MANAGEMENT, side="sell")["plan_id"] == other["plan_id"]
    before = read(client, MANAGEMENT, plan_id=plan_id)
    assert before["management"]["active"]
    clock.advance(minutes=1)
    if ending == "closed":
        response = client.post(
            f"/v1/fimathe/plans/{plan_id}/close", headers=hdr("verdicts"), json={"reason": "manual"}
        )
        assert response.status_code == 200
    elif ending == "superseded":
        _plan(client, **MANUAL)
    else:
        clock.now = START + 2 * M15
    inactive = read(client, MANAGEMENT, plan_id=plan_id)["management"]
    assert not inactive["active"] and inactive["status"] == MISSING
    assert inactive["reasons"] == ["plan_not_active"]
    dossier = read(client, DOSSIER, plan_id=plan_id)
    assert dossier["management"] == inactive
    assert dossier["fimathe"]["state"] == before["state"]
    replay = read(client, DOSSIER, plan_id=plan_id, asof=before["asof_utc"])
    assert replay["management"] == before["management"]
    assert inactive["distance_to_t1_usd"] == MISSING
    assert inactive["new_headlines_since_entry"] == MISSING
    assert inactive.keys() == before["management"].keys()
    assert read(client, MANAGEMENT, plan_id=plan_id, asof=before["asof_utc"]) == before
