"""Contrato HTTP do dossiê, replay, planos e latência com SQLite local."""

import re
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter
from typing import Any

import pytest
import time_machine
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import event, func, insert, select

from tests.foundation.conftest import FakeClock, hdr, make_settings
from xau.calc.types import MISSING, Timeframe
from xau.jsonutil import dumps
from xau.main import create_app
from xau.models import BarRow, DossierRow, FimathePlan, QuoteRow, SourceStatus, VerdictRow
from xau.services.fimathe_plans import list_plans
from xau.services.source_status import mark_error, mark_ok
from xau.timeutil import utc_to_server, utcnow

DOSSIER = "/v1/dossier/xauusd"
CHANNEL = "/v1/fimathe/channel"
PLANS = "/v1/fimathe/plans"
MANUAL = {"cr_low": 4062, "cr_high": 4070, "side": "buy"}
AT = datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC)
M15 = Timeframe.M15.delta
STATUSES = {
    "confirmado",
    "confirmado_pelo_usuario",
    "decisao_de_projeto",
    "lacuna",
    "removido_confirmado_pelo_usuario",
}


def _row(opened: datetime, c: float, tf: str = "M15", offset: int = 120) -> dict[str, Any]:
    return {
        "symbol": "XAUUSD",
        "source": "mt5_push",
        "tf": tf,
        "open_time_utc": opened,
        "o": c,
        "h": c + 1,
        "l": c - 1,
        "c": c,
        "tick_volume": 10,
        "server_offset_min": offset,
        "ingested_at": opened + Timeframe(tf).delta,
    }


def _seed(app: FastAPI, *rows: dict[str, Any]) -> None:
    with app.state.sessionmaker() as session:
        session.execute(insert(BarRow), list(rows))
        session.commit()


def _ingest(client: TestClient, bars: list[dict[str, Any]], offset: int = 120, tf: str = "M15") -> None:
    body = {
        "tf": tf,
        "symbol": "XAUUSD",
        "server_utc_offset_min": offset,
        "bars": [
            {
                "open_time_server": utc_to_server(row["open_time_utc"], offset).isoformat(),
                **{key: row[key] for key in ("o", "h", "l", "c")},
            }
            for row in bars
        ],
    }
    result = client.post("/v1/ingest/bars", headers=hdr("ingest"), json=body)
    assert result.status_code == 200, result.text
    assert not result.json()["rejected"]


def _quote(client: TestClient, time: datetime, bid: float = 4079.5, ask: float = 4079.8) -> None:
    result = client.post(
        "/v1/ingest/quote",
        headers=hdr("ingest"),
        json={
            "symbol": "XAUUSD",
            "time_server": utc_to_server(time, 120).isoformat(),
            "server_utc_offset_min": 120,
            "bid": bid,
            "ask": ask,
        },
    )
    assert result.status_code == 200, result.text


def _dossier(client: TestClient, **params: object) -> dict[str, Any]:
    response = client.get(DOSSIER, headers=hdr("read"), params={"persist": False, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _plan(client: TestClient, **body: object) -> dict[str, Any]:
    response = client.post(PLANS, headers=hdr("verdicts"), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _leaves(value: object, path: str = "") -> Iterator[tuple[str, object]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _leaves(item, f"{path}[{index}]")
    else:
        yield path, value


@given(
    low=st.integers(4050, 4090) | st.none(),
    high=st.integers(4050, 4090) | st.none(),
    side=st.sampled_from(["buy", "sell", "auto"]),
    geometry=st.sampled_from(["zn_on_breakout_side", "opposite_to_breakout"]),
)
@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_property_missing_exact_and_no_null(client: TestClient, low, high, side, geometry) -> None:
    optional = {k: v for k, v in (("cr_low", low), ("cr_high", high)) if v is not None}
    if low is not None and high is not None and high <= low:
        response = client.get(DOSSIER, headers=hdr("read"), params=optional)
        assert response.status_code == 422
        return
    dossier = _dossier(client, side=side, geometry_mode=geometry, **optional)
    leaves = dict(_leaves(dossier))
    assert all(value is not None for value in leaves.values())
    assert dossier["missing"] == sorted(path for path, value in leaves.items() if value == MISSING)
    param_status = dossier["fimathe"]["param_status"]
    assert set(param_status.values()) <= STATUSES
    assert param_status["manual_cr_lookback_hours"] == "decisao_de_projeto"
    assert "cr_candles" not in param_status and "cr_start" not in param_status
    for path, value in leaves.items():
        if value != MISSING and path.endswith("_utc"):
            assert value.endswith("Z")
        if value != MISSING and path.endswith("_brt"):
            assert value.endswith("-03:00")


def test_example_geometry_metrics_and_persistence(client: TestClient, app: FastAPI) -> None:
    first = datetime(2026, 12, 10, 16, tzinfo=UTC)
    rows = [_row(first + i * M15, 4065) for i in range(15)]
    rows += [_row(first + 15 * M15, 4072), _row(first + 17 * M15, 4079.5)]
    _ingest(client, rows)
    _quote(client, AT - timedelta(seconds=10))
    for tf in (Timeframe.H1, Timeframe.H4, Timeframe.D1):
        _seed(
            app,
            *[
                _row((AT - tf.delta * (60 - i)).replace(minute=0, second=0), 4065 + i % 5, tf.value)
                for i in range(60)
            ],
        )
    body = _dossier(client, **MANUAL)
    assert body["asof_brt"] == "2026-12-10T17:41:07-03:00"
    assert body["price"] == {
        "last_close_m15": 4079.5,
        "last_bar_close_utc": "2026-12-10T20:30:00Z",
        "bid": 4079.5,
        "ask": 4079.8,
        "quote_age_s": 10,
        "quote_time_utc": "2026-12-10T20:40:57Z",
        "trigger_bar_min_spread": MISSING,
        "trigger_bar_spread_source": MISSING,
        "spread": 0.3,
        "spread_vs_cr_size_pct": 3.75,
        "spread_vs_zn_size_pct": 3.75,
        "data_age_s": 667,
        "basis_vs_reference": MISSING,
    }
    f = body["fimathe"]
    assert f["state"] == "buy_triggered" and f["trigger"]["level"] == 4078
    assert body["execution"] == {
        "estimated_r_t1": round(6.2 / 17.81, 4),
        "estimated_r_t2": round(14.2 / 17.81, 4),
        "spread_to_risk_pct": round(30 / 17.81, 2),
        "cost_basis": "live_quote_spread_only",
    }
    assert f["reference_entry"] == {"price": 4079.8, "basis": "ask_at_asof"}
    assert f["stop_suggestion"]["price"] == 4061.99
    assert "stop_buffer_fallback" in body["data_quality"]["warnings"]
    assert [t["price"] for t in f["targets"]] == [4086, 4094]
    assert f["marking"]["start_utc"] == "2026-12-09T20:30:00Z"
    assert f["marking"]["start_server_time"] == "2026-12-09T22:30:00+02:00"
    assert body["instrument"]["server_utc_offset_min"] == 120
    assert body["observation"]["body_source"] == "trigger"
    assert body["volatility"]["atr14_h1"] > 0
    assert body["volatility"]["atr_vs_30d_median_m15"] > 1
    assert all(body["trend"][tf]["state"] != MISSING for tf in ("h1", "h4", "d1"))
    assert body["data_quality"]["bar_gaps_m15_last_24h"] == 1
    assert "bar_gaps_m15" in body["data_quality"]["warnings"]
    # sem calendário/notícias coletados até asof: os provedores reais devolvem "missing", não listas vazias
    assert body["calendar"]["events_next_4h"] == body["news"]["headlines"] == MISSING
    assert body["calendar"]["news_risk"]["score_1_5"] == MISSING
    assert re.fullmatch(r"dos_20261210T204107Z_cr4062-4070_buy_[0-9a-f]{6}", body["dossier_id"])
    with app.state.sessionmaker() as session:
        assert session.scalar(select(func.count()).select_from(DossierRow)) == 0
    first_response = client.get(DOSSIER, headers=hdr("read"), params=MANUAL)
    second_response = client.get(DOSSIER, headers=hdr("verdicts"), params=MANUAL)
    assert first_response.content == second_response.content == dumps(body)
    with app.state.sessionmaker() as session:
        row = session.scalars(select(DossierRow)).one()
        assert row.created_at == AT and row.asof_utc == AT
        assert row.payload_json == body and row.params_json["cr_high"] == 4070
        assert row.payload_sha256 == sha256(first_response.content).hexdigest()
    before_id = {k: v for k, v in body.items() if k != "dossier_id"}
    assert body["dossier_id"].endswith(sha256(dumps(before_id)).hexdigest()[:6])


def test_forming_bar_ignored_and_explicit_manual_start(client: TestClient, app: FastAPI) -> None:
    tenth = AT.replace(hour=20, minute=0, second=0)
    _seed(app, _row(tenth - timedelta(days=2), 4080), _row(tenth, 4071), _row(tenth + 2 * M15, 4089))
    request = _dossier(client, **MANUAL)
    assert request["fimathe"]["state"] == "buy_armed"
    assert not request["fimathe"]["trigger"]["occurred"]
    assert request["price"]["last_close_m15"] == 4071
    assert "quote_missing_or_stale" in request["data_quality"]["warnings"]
    earlier = _dossier(client, **MANUAL, cr_since="2026-12-08T16:00:00-03:00")
    assert earlier["fimathe"]["trigger"]["bar_open_utc"] == "2026-12-08T20:00:00Z"
    assert earlier["fimathe"]["marking"]["start_utc"] == "2026-12-08T19:00:00Z"
    assert "manual_cr_lookback_hours" not in earlier["fimathe"]["param_status"]


def test_channel_projection_only_and_injected_providers(client: TestClient, app: FastAPI) -> None:
    calls = []

    def calendar(session, asof):
        calls.append((session.get_bind(), asof))
        return {
            "events_next_4h": [],
            "events_last_2h": [{"time_utc": asof, "time_brt": asof, "actual": MISSING}],
        }

    def news(session, asof, window_hours):
        calls.append((session.get_bind(), asof, window_hours))
        return {"headlines": [MISSING]}

    app.state.calendar_provider = calendar
    app.state.news_provider = news
    _seed(app, _row(AT.replace(minute=15, second=0), 4065))
    _quote(client, AT, bid=4055, ask=4057)
    query = {"cr_high": 4070, "cr_low": 4062, "stop": 4071, "target": 4046}
    response = client.get(CHANNEL, headers=hdr("read"), params=query)
    assert response.status_code == 200 and calls == []
    channel = response.json()
    assert channel.pop("asof_utc") == "2026-12-10T20:41:07Z"
    dossier = _dossier(client, **query)
    assert channel == dossier["fimathe"]
    assert channel["side_resolved"] == "sell"
    assert channel["reference_entry"] == {"price": 4055.0, "basis": "bid_at_asof"}
    assert channel["user_plan_compare"]["stop"]["price"] == 4071
    assert "spread_warn" in dossier["data_quality"]["warnings"]
    assert calls == [(app.state.engine, AT), (app.state.engine, AT, 6)]
    assert dossier["calendar"]["events_next_4h"] == []
    assert dossier["calendar"]["events_last_2h"][0]["time_brt"] == "2026-12-10T17:41:07-03:00"
    assert "calendar.events_last_2h[0].actual" in dossier["missing"]
    assert "news.headlines[0]" in dossier["missing"]
    with app.state.sessionmaker() as session:
        assert session.scalar(select(func.count()).select_from(DossierRow)) == 0


@pytest.mark.parametrize(
    "query,code",
    [
        ({"tf": "H1"}, "validation_error"),
        ({"cr_mode": "pcm"}, "validation_error"),
        ({"cr_high": "nan"}, "validation_error"),
        ({"cr_candles": 0}, "validation_error"),
        ({"asof": "2026-12-10T20:00:00"}, "validation_error"),
        ({"asof": "1765368000"}, "validation_error"),
        ({"cr_since": "2026-12-10T20:00:00"}, "validation_error"),
        ({"asof": "2026-12-10T21:00:00Z"}, "asof_in_future"),
        ({"plan_id": "pln_absent"}, "plan_not_found"),
        ({"cr_since": "2026-12-10T21:00:00Z"}, "validation_error"),
        ({"cr_mode": "opening_channel", "cr_price_basis": "manual"}, "validation_error"),
        ({"cr_mode": "opening_channel", "cr_start": "2026-12-10T19:17:00Z"}, "start_not_aligned"),
    ],
)
def test_dossier_validation(client: TestClient, query, code) -> None:
    for path in (DOSSIER, CHANNEL):
        response = client.get(path, params=query, headers=hdr("read"))
        assert response.status_code == (404 if code == "plan_not_found" else 422), response.text
        assert response.json()["error"]["code"] == code


@pytest.mark.parametrize("offset", [120, 180])
def test_opening_channel_api_offsets(client: TestClient, clock: FakeClock, offset: int) -> None:
    opened = datetime(2026, 12, 10, 23, tzinfo=UTC)
    clock.now = opened + timedelta(hours=1)
    rows = [_row(opened + i * M15, 4064 + i) for i in range(4)]
    _ingest(client, rows[:3], offset)
    query = {"cr_mode": "opening_channel", "cr_start": "2026-12-10T20:00:00-03:00", "side": "buy"}
    incomplete = _dossier(client, **query)
    assert incomplete["fimathe"]["state"] == "no_cr"
    assert "opening_channel_incomplete" in incomplete["data_quality"]["warnings"]
    _ingest(client, rows[3:], offset)
    body = _dossier(client, **query)
    f = body["fimathe"]
    assert (f["cr"]["cr_low"], f["cr"]["cr_high"]) == (4063, 4068)
    assert body["instrument"]["server_utc_offset_min"] == offset
    candles = f["marking"]["candles_used"]
    assert [c["open_utc"] for c in candles] == [f"2026-12-10T23:{i:02}:00Z" for i in (0, 15, 30, 45)]
    assert candles[0]["open_server_time"] == f"2026-12-11T0{offset // 60 - 1}:00:00+0{offset // 60}:00"
    body_basis = _dossier(client, **query, cr_price_basis="body")["fimathe"]["cr"]
    assert (body_basis["cr_low"], body_basis["cr_high"]) == (4064, 4067)


def test_saved_h4_opening_uses_broker_grid_and_original_candles(client: TestClient, clock: FakeClock) -> None:
    opened = datetime(2026, 12, 10, 14, tzinfo=UTC)  # 16:00 no servidor UTC+2
    query = {
        "cr_mode": "opening_channel",
        "cr_start": opened.isoformat(),
        "cr_tf": "H4",
        "cr_candles": 1,
        "side": "buy",
    }
    clock.now = opened + timedelta(hours=4, minutes=1)
    _ingest(client, [_row(opened, 4065, "H4")], tf="H4")
    invalid = client.get(CHANNEL, headers=hdr("read"), params={**query, "cr_start": "2026-12-10T12:00:00Z"})
    assert invalid.status_code == 422
    plan = _plan(client, **query)
    assert plan["marking"]["candles_used"][0]["open_server_time"] == "2026-12-10T16:00:00+02:00"
    _ingest(client, [_row(opened, 4090, "H4")], tf="H4")
    assert _dossier(client, **query)["fimathe"]["cr"]["cr_high"] == 4091
    saved = _dossier(client, plan_id=plan["plan_id"])["fimathe"]
    assert saved["marking"] == plan["marking"]
    assert saved["cr"]["cr_high"] == plan["cr"]["cr_high"] == 4066


@given(
    closes=st.lists(st.integers(4050, 4090), min_size=16, max_size=24), side=st.sampled_from(["buy", "sell"])
)
@settings(max_examples=12, deadline=None)
def test_live_equals_replay_after_future_ingestion(
    migrated_template: Path, closes: list[int], side: str
) -> None:
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "test.db"
        shutil.copy(migrated_template, db)
        clock = FakeClock(AT)
        app = create_app(make_settings(db), clock=clock)
        try:
            with TestClient(app) as client:
                open_last = AT.replace(minute=15, second=0)
                _ingest(client, [_row(open_last - i * M15, c) for i, c in reversed(list(enumerate(closes)))])
                _quote(client, AT - timedelta(minutes=1))
                plan = _plan(client, **{**MANUAL, "side": side})
                pid = plan["plan_id"]
                with app.state.sessionmaker() as session:
                    mark_ok(session, "calendar.ff", AT, 1, 10)
                    session.commit()
                query = {**MANUAL, "side": side, "persist": False}
                live = client.get(DOSSIER, headers=hdr("read"), params=query)
                live_plan = client.get(
                    DOSSIER, headers=hdr("read"), params={"plan_id": pid, "persist": False}
                )
                assert live.status_code == live_plan.status_code == 200
                clock.advance(hours=1)
                _ingest(client, [_row(open_last + M15, 4090, offset=180)], 180)
                _seed(app, _row(open_last + M15, 5000, "D1"))
                _quote(client, clock.now)
                # Cotação de timestamp antigo entregue só depois do instante de replay.
                _quote(client, AT - timedelta(seconds=1), bid=4089, ask=4090)
                future_plan = _plan(client, **{**MANUAL, "side": side})
                with app.state.sessionmaker() as session:
                    mark_error(session, "calendar.ff", clock.now, "offline", stale=True)
                    session.commit()
                replay = client.get(DOSSIER, headers=hdr("read"), params={**query, "asof": AT.isoformat()})
                replay_plan = client.get(
                    DOSSIER,
                    headers=hdr("read"),
                    params={
                        "plan_id": pid,
                        "asof": AT.isoformat(),
                        "persist": False,
                    },
                )
                assert replay.content == live.content
                assert replay_plan.content == live_plan.content
                too_early = client.get(
                    DOSSIER,
                    headers=hdr("read"),
                    params={
                        "asof": AT.isoformat(),
                        "plan_id": future_plan["plan_id"],
                    },
                )
                assert too_early.status_code == 404
        finally:
            app.state.engine.dispose()


@pytest.mark.parametrize("future", [False, True])
def test_open_plan_check_without_page_or_clock_cutoff(client: TestClient, app: FastAPI, future: bool) -> None:
    from tests.slice_e.conftest import dossier_payload, insert_dossier
    from tests.slice_e.test_verdicts import body

    pid = _plan(client, **MANUAL)["plan_id"]
    factory = app.state.sessionmaker
    headers = hdr("verdicts")
    insert_dossier(factory, "linked", dossier_payload(marking={"plan_id": pid}))
    insert_dossier(factory, "other", dossier_payload(marking={"plan_id": "other"}))
    saved = client.post("/v1/verdicts", headers=headers, json=body(dossier_id="other", executed=True))
    assert saved.status_code == 201
    with factory() as session:
        template = session.execute(select(VerdictRow.__table__)).mappings().one()
        if not future:
            session.execute(
                insert(VerdictRow), [dict(template, verdict_id=f"ver_z{i}") for i in range(1000)]
            )
        created = template["created_at"] + timedelta(milliseconds=1 if future else -1)
        session.execute(
            insert(VerdictRow),
            [dict(template, verdict_id="ver_linked", dossier_id="linked", created_at=created)],
        )
        session.commit()
    conflict = client.post(
        f"{PLANS}/{pid}/close", headers=headers, json={"reason": "manual", "expected_open_verdict_ids": []}
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "open_verdicts_changed"


@pytest.mark.parametrize("close", [True, False])
def test_expected_open_verdict_ids(client: TestClient, app: FastAPI, close: bool) -> None:
    from tests.slice_e.conftest import dossier_payload, insert_dossier
    from tests.slice_e.test_verdicts import body

    headers = hdr("verdicts")
    first = _plan(client, **MANUAL, expected_open_verdict_ids=[])
    pid = first["plan_id"]
    insert_dossier(app.state.sessionmaker, "linked", dossier_payload(marking={"plan_id": pid}))
    saved = client.post("/v1/verdicts", headers=headers, json=body(dossier_id="linked", executed=True))
    assert saved.status_code == 201, saved.text
    vid = saved.json()["verdict_id"]
    path = f"{PLANS}/{pid}/close" if close else PLANS
    payload = {"reason": "manual"} if close else {**MANUAL, "expected_active_plan_id": pid}
    conflict = client.post(path, headers=headers, json={**payload, "expected_open_verdict_ids": []})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "open_verdicts_changed"
    ok = client.post(path, headers=headers, json={**payload, "expected_open_verdict_ids": [vid, vid]})
    assert ok.status_code == (200 if close else 201), ok.text


def test_expected_active_plan_id(client: TestClient) -> None:
    first = _plan(client, **MANUAL, expected_active_plan_id="")
    second = _plan(client, **MANUAL, expected_active_plan_id=first["plan_id"])
    for stale in ("", first["plan_id"]):
        response = client.post(
            PLANS, headers=hdr("verdicts"), json={**MANUAL, "expected_active_plan_id": stale}
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "active_plan_changed"
    active = client.get(f"{PLANS}/active", headers=hdr("read")).json()["plan"]
    assert active["plan_id"] == second["plan_id"]
    _plan(client, **MANUAL)


def test_plan_lifecycle_and_saved_settings(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    assert client.get(f"{PLANS}/active", headers=hdr("read")).json() == {"plan": MISSING}
    assert client.post(PLANS, headers=hdr("read"), json=MANUAL).status_code == 403
    assert client.get(DOSSIER, headers=hdr("ingest")).status_code == 403
    assert client.get(CHANNEL).status_code == 401
    old = _plan(client, **MANUAL, note="Original", created_from="chart.png")
    old_id = old["plan_id"]
    assert old["valid_until"] == "2026-12-11T22:00:00Z"
    assert old["expansions"][1]["to"] == 4094 and old["zn"]["zn_outer_edge"] == 4078
    clock.advance(minutes=1)
    sell = _plan(client, **{**MANUAL, "side": "sell"})
    clock.advance(minutes=1)
    buy = _plan(client, **{**MANUAL, "cr_high": 4072}, symbol="GOLD", geometry_mode="opposite_to_breakout")
    buy_id = buy["plan_id"]
    old_view = client.get(f"{PLANS}/{old_id}", headers=hdr("read")).json()
    assert old_view["status"] == "superseded" and old_view["created_from"] == "chart.png"
    assert old_view["cr"] == old["cr"]
    assert [e["status"] for e in old_view["events"]] == ["active", "superseded"]
    assert old_view["events"][-1]["related_plan_id"] == buy_id
    with app.state.sessionmaker() as session:
        assert session.get(FimathePlan, old_id).status == "active"
    saved = _dossier(client, plan_id=buy_id, cr_high=4150, side="sell", geometry_mode="zn_on_breakout_side")
    assert saved["fimathe"]["marking"]["plan_id"] == buy_id
    assert saved["fimathe"]["cr"]["cr_high"] == 4072
    assert saved["fimathe"]["geometry_mode"] == "opposite_to_breakout"
    assert saved["fimathe"]["side_requested"] == "buy"
    active = client.get(f"{PLANS}/active", params={"symbol": "XAU/USD"}, headers=hdr("read")).json()
    assert active["plan"]["plan_id"] == buy_id
    history = client.get(
        PLANS,
        headers=hdr("read"),
        params={
            "from": "2026-12-10T17:42:07-03:00",
            "to": clock.now.isoformat(),
        },
    ).json()["plans"]
    assert [p["plan_id"] for p in history] == [sell["plan_id"], buy_id]
    assert (
        client.post(f"{PLANS}/{old_id}/close", headers=hdr("verdicts"), json={"reason": "manual"}).status_code
        == 409
    )
    assert (
        client.post(f"{PLANS}/{buy_id}/close", headers=hdr("read"), json={"reason": "tp1"}).status_code == 403
    )
    close_path = f"{PLANS}/{buy_id}/close"
    for _ in range(2):
        closed = client.post(close_path, headers=hdr("verdicts"), json={"reason": "tp1"}).json()
        assert closed["status"] == "closed" and len(closed["events"]) == 2
        assert closed["events"][-1]["reason"] == "tp1"
    clock.now = datetime.fromisoformat(sell["valid_until"])
    assert client.get(f"{PLANS}/active", headers=hdr("read")).json() == {"plan": MISSING}
    assert client.get(f"{PLANS}/{sell['plan_id']}", headers=hdr("read")).json()["status"] == "active"


@pytest.mark.parametrize(
    "body,status",
    [
        ({"symbol": "EURUSD", **MANUAL}, 422),
        ({"cr_high": 1, "cr_low": 2, "side": "buy"}, 422),
        ({"valid_until": AT.isoformat(), **MANUAL}, 422),
        ({"valid_until": "2026-12-10T23:00:00", **MANUAL}, 422),
        ({"cr_mode": "opening_channel", "side": "buy"}, 422),
        ({"cr_high": 4070, "cr_low": 4062}, 422),
        ({"valid_until": "2026-12-11T05:00:00-03:00", **MANUAL}, 201),
    ],
)
def test_plan_validation(client: TestClient, body, status: int) -> None:
    r = client.post(PLANS, headers=hdr("verdicts"), json=body)
    assert r.status_code == status, r.text
    if status == 201:
        assert r.json()["valid_until"] == "2026-12-11T08:00:00Z"


def test_trading_week_end_boundaries() -> None:
    from xau.services.fimathe_plans import trading_week_end

    # Dec 2026 is EST (UTC-5): Fri 17:00 ET = Fri 22:00 UTC
    cases = [
        # Thu
        (datetime(2026, 12, 10, 20, 0, tzinfo=UTC), datetime(2026, 12, 11, 22, 0, tzinfo=UTC)),
        # Fri 16:59 ET
        (datetime(2026, 12, 11, 21, 59, tzinfo=UTC), datetime(2026, 12, 11, 22, 0, tzinfo=UTC)),
        # Fri 17:00 ET
        (datetime(2026, 12, 11, 22, 0, tzinfo=UTC), datetime(2026, 12, 18, 22, 0, tzinfo=UTC)),
        # Sat
        (datetime(2026, 12, 12, 12, 0, tzinfo=UTC), datetime(2026, 12, 18, 22, 0, tzinfo=UTC)),
        # Sun 18:00 ET
        (datetime(2026, 12, 13, 23, 0, tzinfo=UTC), datetime(2026, 12, 18, 22, 0, tzinfo=UTC)),
    ]
    for at, expected in cases:
        assert trading_week_end(at) == expected


def test_bad_plan_filters_and_close_reason(client: TestClient) -> None:
    invalid = client.get(
        PLANS,
        headers=hdr("read"),
        params={
            "from": "2026-12-10T20:00:00Z",
            "to": "2026-12-10T19:00:00Z",
        },
    )
    assert invalid.status_code == 422
    assert client.get(f"{PLANS}/pln_missing", headers=hdr("read")).status_code == 404
    for reason, code in (("unknown", 422), ("stop", 404)):
        response = client.post(f"{PLANS}/pln_missing/close", json={"reason": reason}, headers=hdr("verdicts"))
        assert response.status_code == code


def test_concurrent_same_side_plans_have_one_active(client: TestClient, app: FastAPI) -> None:
    ready = Barrier(2)

    def submit(high: int) -> str:
        with TestClient(app) as writer:
            ready.wait(timeout=5)
            return _plan(writer, **{**MANUAL, "cr_high": high})["plan_id"]

    with ThreadPoolExecutor(max_workers=2) as writers:
        ids = set(writers.map(submit, (4070, 4072)))
    plans = client.get(PLANS, headers=hdr("read")).json()["plans"]
    assert {plan["plan_id"] for plan in plans} == ids
    by_status = {plan["status"]: plan for plan in plans}
    assert set(by_status) == {"active", "superseded"}
    assert by_status["superseded"]["events"][-1]["related_plan_id"] == by_status["active"]["plan_id"]


def test_configured_lookback_atr_and_broker_metadata(db_path: Path, tmp_path: Path) -> None:
    config = tmp_path / "fimathe.yaml"
    data = yaml.safe_load(Path("config/fimathe.yaml").read_text(encoding="utf-8"))
    data["manual_cr_lookback_hours"]["value"] = 2
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    app = create_app(
        make_settings(
            db_path,
            fimathe_config=str(config),
            broker_server="XMGlobal-MT5 10",
            account_type="demo-hedge",
            atr_method="rma",
            atr_period=3,
            spread_warn_pct=1,
        ),
        clock=FakeClock(AT),
    )
    try:
        with TestClient(app) as client:
            last = AT.replace(minute=15, second=0)
            _seed(app, *[_row(last - i * M15, 4067) for i in range(6)])
            _quote(client, AT, bid=4067, ask=4067.20)
            body = _dossier(client, **MANUAL)
            assert body["fimathe"]["marking"]["start_utc"] == "2026-12-10T18:30:00Z"
            assert body["instrument"]["broker_server"] == "XMGlobal-MT5 10"
            assert body["instrument"]["account_type"] == "demo-hedge"
            assert body["volatility"] == {
                "atr_method": "rma",
                "atr_period": 3,
                "atr14_m15": 2.0,
                "atr14_h1": MISSING,
                "atr_vs_30d_median_m15": 1.0,
                "current_bar_range_vs_atr": 1.0,
                "atr_ratio_20": MISSING,
                "volatility_regime": MISSING,
                "trigger_body_to_atr": 0.0,
                "body_source": "last",
            }
            assert "spread_warn" in body["data_quality"]["warnings"]
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize("high", [4062, 4061])
def test_invalid_cr_bounds(client: TestClient, high: int) -> None:
    params = {**MANUAL, "cr_high": high}
    for response in (
        client.get(DOSSIER, headers=hdr("read"), params=params),
        client.get(CHANNEL, headers=hdr("read"), params=params),
        client.post(PLANS, headers=hdr("verdicts"), json=params),
    ):
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "validation_error"
        assert "cr_high must be greater than cr_low" in error["message"]


@pytest.mark.parametrize("side", ["buy", "auto"])
def test_weekend_and_historical_price_without_observations(
    client: TestClient, app: FastAPI, clock: FakeClock, side: str
) -> None:
    clock.now = AT + timedelta(days=5)
    params = {**MANUAL, "side": side}
    weekend = "2026-12-12T15:00:00Z"
    empty = _dossier(client, **params, asof=weekend)
    assert "price.mt5_push" in empty["data_quality"]["stale_sources"]
    assert "m15_bars_missing" in empty["data_quality"]["warnings"]
    assert empty["fimathe"]["marking"]["start_utc"] == "2026-12-11T15:00:00Z"
    last = AT.replace(minute=0, second=0)
    _seed(app, _row(last - M15, 4079), _row(last, 4076), _row(last + timedelta(days=4), 4050))
    replay = _dossier(client, **params, asof="2026-12-10T20:15:00Z")
    assert replay["price"]["data_age_s"] == 0
    weekend_body = _dossier(client, **params, asof=weekend)
    assert "price.mt5_push" not in replay["data_quality"]["stale_sources"]
    assert "price.mt5_push" in weekend_body["data_quality"]["stale_sources"]
    for body in (replay, weekend_body):
        assert "quote_missing_or_stale" in body["data_quality"]["warnings"]
        assert "returned_inside_zn_after_trigger" in body["data_quality"]["warnings"]
        f = body["fimathe"]
        assert f["state"] == "buy_triggered"
        assert f["marking"]["start_utc"] == "2026-12-09T20:15:00Z"
        assert f["reference_entry"] == {"price": 4076, "basis": "last_close_m15_fallback"}
        assert f["stop_suggestion"]["distance_from_ref"] > 0
        assert f["targets"][0]["distance_from_ref"] == 10
        assert f["targets"][0]["rr_from_ref"] > 0


def test_stale_quote_and_stale_bar_are_independent(
    client: TestClient, app: FastAPI, clock: FakeClock
) -> None:
    last = AT.replace(minute=0, second=0) - M15
    _seed(app, _row(last, 4065))
    with app.state.sessionmaker() as session:
        session.add(
            QuoteRow(
                symbol="XAUUSD",
                source="mt5_push",
                time_utc=AT - timedelta(seconds=121),
                bid=4064,
                ask=4065,
                server_offset_min=120,
                received_at=AT,
            )
        )
        session.add(SourceStatus(source="price.mt5_push", last_ok_at=clock.now, stale=False))
        session.commit()
    result = _dossier(client, **MANUAL)
    assert set(result["execution"].values()) == {MISSING}
    assert result["price"]["spread"] == MISSING and result["price"]["last_close_m15"] == 4065
    assert "price.mt5_push" in result["data_quality"]["stale_sources"]


@pytest.mark.perf
def test_dossier_p95_on_30_days_of_m15(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    last = AT.replace(minute=15, second=0)
    _seed(app, *[_row(last - i * M15, 4060 + i % 17) for i in range(30 * 24 * 4)])
    _quote(client, AT)
    latencies = []
    for _ in range(100):
        clock.advance(milliseconds=1)
        before = perf_counter()
        result = client.get(DOSSIER, headers=hdr("read"), params=MANUAL)
        latencies.append(perf_counter() - before)
        assert result.status_code == 200, result.text
    p95_ms = sorted(latencies)[94] * 1_000
    print(f"100 sequential dossiers, p95={p95_ms:.1f} ms")
    assert p95_ms < 500
    with app.state.sessionmaker() as session:
        assert session.scalar(select(func.count()).select_from(DossierRow)) == 100


def test_trigger_spread_ignores_late_quotes(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    closed = AT.replace(minute=30, second=0)
    _seed(app, _row(closed - M15, 4079))
    clock.now = closed
    _quote(client, closed - timedelta(seconds=5), ask=4079.60)
    clock.now = AT
    _quote(client, closed, ask=4080.00)
    _quote(client, AT, ask=4080.50)
    body = _dossier(client, **MANUAL)
    assert body["price"]["spread"] == 1
    assert body["fimathe"]["stop_suggestion"]["price"] == 4061.90


def test_plan_pins_cloud_feed_and_warns_on_legacy(client: TestClient, app: FastAPI, clock: FakeClock):
    closed = AT.replace(minute=30, second=0)
    _seed(app, dict(_row(closed - M15, 4065, offset=0), source="oanda_practice"))
    saved = _plan(client, **MANUAL)
    assert saved["price_source"] == "oanda_practice"
    plan_id = saved["plan_id"]
    with app.state.sessionmaker.begin() as session:
        plan = session.get(FimathePlan, plan_id)
        assert plan.params_snapshot_json["price_source"] == "oanda_practice"
        legacy = {c.name: getattr(plan, c.name) for c in FimathePlan.__table__.columns}
        legacy.update(plan_id="legacy", params_snapshot_json={})
        session.add(FimathePlan(**legacy))
    clock.advance(minutes=15)
    _seed(app, _row(closed, 4079))
    pinned = _dossier(client, plan_id=plan_id)
    assert pinned["price_source"] == "oanda_practice"
    assert pinned["price"]["last_close_m15"] == 4065
    assert pinned["session"]["daily_pause_in_minutes"] == MISSING
    assert "price.oanda_practice" in pinned["data_quality"]["stale_sources"]
    assert "plan_source_unpinned" not in pinned["data_quality"]["warnings"]
    assert client.get(f"{PLANS}/legacy", headers=hdr("read")).json()["price_source"] == MISSING
    unpinned = _dossier(client, plan_id="legacy")
    assert unpinned["price_source"] == "mt5_push"
    assert "plan_source_unpinned" in unpinned["data_quality"]["warnings"]


def test_plan_without_bars_does_not_switch_to_cloud(client: TestClient, app: FastAPI):
    plan_id = _plan(client, **MANUAL)["plan_id"]
    _seed(app, dict(_row(AT.replace(minute=15, second=0), 4079), source="twelvedata"))
    body = _dossier(client, plan_id=plan_id)
    assert body["price_source"] == "mt5_push"
    assert "m15_bars_missing" in body["data_quality"]["warnings"]
    assert "price.mt5_push" in body["data_quality"]["stale_sources"]


@pytest.mark.parametrize("micros", [523, 123456])
def test_replay_plan_at_serialized_creation(app: FastAPI, client: TestClient, micros: int) -> None:
    app.state.clock = utcnow
    with time_machine.travel(AT.replace(microsecond=micros), tick=False):
        plan = _plan(client, **MANUAL)
        live = _dossier(client, plan_id=plan["plan_id"])
        replay = _dossier(client, plan_id=plan["plan_id"], asof=plan["created_at"])
        assert live["asof_utc"] == plan["created_at"]
        assert live["dossier_id"] == replay["dossier_id"]


@pytest.mark.parametrize("size", [11, 50])
def test_list_plans_batch_query_count(app: FastAPI, client: TestClient, clock: FakeClock, size: int) -> None:
    for _ in range(size):
        _plan(client, **MANUAL)
    with app.state.sessionmaker() as session:
        queries: list[str] = []
        event.listen(session.connection(), "before_cursor_execute", lambda *args: queries.append(args[2]))
        plans = list_plans(session, clock(), None, None)
        assert len(plans) == size and all(plan["events"] for plan in plans)
        assert len(queries) == 2


def test_execution_sell_and_closed_htf_only(client: TestClient, app: FastAPI) -> None:
    opened = AT.replace(minute=15, second=0)
    _seed(app, dict(_row(opened, 4053), spread_points=17))
    end = AT.replace(minute=0, second=0)
    _seed(app, *[_row(end - i * timedelta(hours=4), 4100 + i, "H4") for i in range(302)])
    _quote(client, AT, bid=4045, ask=4045.2)
    data = _dossier(client, cr_low=4062, cr_high=4070, side="sell")
    assert data["price"]["trigger_bar_min_spread"] == 0.17
    assert data["price"]["trigger_bar_spread_source"] == "trigger_bar_min_spread"
    assert data["execution"]["estimated_r_t1"] == MISSING
    risk = data["fimathe"]["stop_suggestion"]["price"] - 4045
    assert data["execution"]["estimated_r_t2"] == round(7 / risk, 4)
    trend = data["trend"]["h4"]
    assert trend["bars_available"] == 300
    assert trend["last_bar_close_utc"] == "2026-12-10T20:00:00Z"
    assert trend["ema50_gt_ema200"] is False
    assert trend["ema200"] == 4200.5
    invalid = _dossier(client, **MANUAL)
    assert set(invalid["execution"].values()) == {MISSING}


def test_double_h1_closed_asof_and_source(client: TestClient, app: FastAPI) -> None:
    end = AT.replace(minute=0, second=0)
    rows = [_row(end - timedelta(hours=200 - i), 4000 + i, "H1") for i in range(200)]
    _seed(app, _row(end, 100, "H1"), *rows[1:], {**rows[0], "source": "twelvedata"})
    before = _dossier(client, **MANUAL)
    assert before["observation"]["h1_direction"] == MISSING
    _seed(app, rows[0])
    after = _dossier(client, **MANUAL)
    assert after["observation"]["h1_direction"] == "buy"
    assert after["observation"]["h1_close_utc"] == end.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert after["observation"]["strength"]["h1"]["direction"] == "buy"
    assert after["observation"]["filters"]["h1"] is True
    assert after["trend"]["h1"]["state"] == MISSING
    assert before["fimathe"] == after["fimathe"]


def test_strength_h4_only_uses_closed_bars_from_selected_feed(client: TestClient, app: FastAPI) -> None:
    end = AT.replace(minute=0, second=0)
    bars = [_row(end - timedelta(hours=4 * (28 - i)), 4100 - i, "H4") for i in range(28)]
    _seed(app, *bars[1:], {**bars[0], "source": "twelvedata"}, _row(end, 5000, "H4"))
    assert _dossier(client, **MANUAL)["observation"]["strength"]["h4"]["status"] == "unavailable"
    _seed(app, bars[0])
    obs = _dossier(client, **MANUAL)["observation"]
    assert obs["strength"]["h4"]["direction"] == "sell"
    assert obs["strength"]["h4"]["adx"] == 100
    assert obs["filters"]["di_h4"] is False
    assert obs["filters"]["di_h1_h4"] == MISSING


def test_trend_plan_round_trip(client: TestClient) -> None:
    plan = _plan(client, cr_mode="manual", cr_low=3583.77, cr_high=3598.89,
                 side="sell", geometry_mode="zn_behind_cr")
    assert plan["geometry_mode"] == "zn_behind_cr"
    saved = _dossier(client, plan_id=plan["plan_id"], geometry_mode="zn_on_breakout_side")["fimathe"]
    assert saved["geometry_mode"] == "zn_behind_cr"
    assert saved["slice_50"] == 3591.33
    assert saved["zn"]["zn_low"] == 3598.89 and saved["zn"]["zn_high"] == 3614.01
    assert saved["trigger_level"]["price"] == 3583.77
    assert [t["price"] for t in saved["targets"]] == [3568.65, 3553.53]
