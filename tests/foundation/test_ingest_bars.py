"""Critério 5 (+ parte do 6): idempotência, barra não fechada, OHLC inválido, GMT+2/GMT+3 e lacunas."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.foundation.conftest import FakeClock, hdr
from tests.foundation.test_ingest_quote import Q
from xau.models import BarRow, SourceStatus


def bar(
    t: str, o: float = 4070.1, h: float = 4071.4, l: float = 4069.8, c: float = 4070.9, **kw: object  # noqa: E741
) -> dict:  # type: ignore[type-arg]
    return {
        "open_time_server": t,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "tick_volume": 312,
        "spread_points": 32,
        **kw,
    }


def batch(bars: list, offset: int = 120, tf: str = "M15", **kw: object) -> dict:  # type: ignore[type-arg]
    return {
        "symbol": "XAUUSD",
        "broker_symbol": "GOLD",
        "source": "mt5_push",
        "server_utc_offset_min": offset,
        "tf": tf,
        "bars": bars,
        **kw,
    }


def post(client: TestClient, payload: dict) -> dict:  # type: ignore[type-arg]
    r = client.post("/v1/ingest/bars", headers=hdr("ingest"), json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def rows(app: FastAPI) -> list[BarRow]:
    with app.state.sessionmaker() as s:
        return list(s.scalars(select(BarRow).order_by(BarRow.tf, BarRow.open_time_utc)))


def test_idempotent(client: TestClient, app: FastAPI) -> None:
    payload = batch([bar("2026-12-10 20:00:00"), bar("2026-12-10 20:15:00"), bar("2026-12-10 20:30:00")])
    first = post(client, payload)
    assert first == {"accepted": 3, "duplicates": 0, "updated": 0, "rejected": [], "gaps_detected": []}
    second = post(client, payload)
    assert second["accepted"] == 0 and second["duplicates"] == 3
    assert len(rows(app)) == 3
    # revisão (tick_volume diferente) atualiza sem duplicar
    payload["bars"][0]["tick_volume"] = 999
    third = post(client, payload)
    assert third["updated"] == 1 and third["duplicates"] == 2 and len(rows(app)) == 3


def test_server_time_to_utc_and_offset_stored(client: TestClient, app: FastAPI) -> None:
    post(client, batch([bar("2026-12-10 22:15:00")], offset=120))
    (r,) = rows(app)
    assert r.open_time_utc == datetime(2026, 12, 10, 20, 15, tzinfo=UTC)
    assert r.server_offset_min == 120 and r.ingested_at.tzinfo is UTC
    assert (r.o, r.h, r.l, r.c, r.tick_volume, r.spread_points) == (4070.1, 4071.4, 4069.8, 4070.9, 312, 32)


def test_dst_switch_gmt3_then_gmt2(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    clock.now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    # sexta 23/10 (servidor em GMT+3) e segunda 26/10 (servidor em GMT+2), mesmo horário de parede
    a = post(client, batch([bar("2026-10-23 12:00:00"), bar("2026-10-23 12:15:00")], offset=180))
    b = post(client, batch([bar("2026-10-26 12:00:00"), bar("2026-10-26 12:15:00")], offset=120))
    assert a["accepted"] == b["accepted"] == 2
    got = [(r.open_time_utc, r.server_offset_min) for r in rows(app)]
    assert got == [
        (datetime(2026, 10, 23, 9, 0, tzinfo=UTC), 180),
        (datetime(2026, 10, 23, 9, 15, tzinfo=UTC), 180),
        (datetime(2026, 10, 26, 10, 0, tzinfo=UTC), 120),
        (datetime(2026, 10, 26, 10, 15, tzinfo=UTC), 120),
    ]


def test_rejects_unclosed_bar(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    # agora = 20:41:07Z → a barra 20:30Z (22:30 servidor) fecha 20:45Z: ainda aberta
    res = post(client, batch([bar("2026-12-10 22:15:00"), bar("2026-12-10 22:30:00")]))
    assert res["accepted"] == 1 and res["rejected"] == [{"index": 1, "reason": "bar_not_closed"}]
    clock.now = datetime(2026, 12, 10, 20, 45, tzinfo=UTC)  # fecha exatamente agora → aceita
    res = post(client, batch([bar("2026-12-10 22:30:00")]))
    assert res["accepted"] == 1 and len(rows(app)) == 2


def test_rejects_invalid_ohlc_and_others(client: TestClient, app: FastAPI) -> None:
    res = post(
        client,
        batch(
            [
                bar("2026-12-10 10:00:00", h=4070.0),  # h < max(o,c)
                bar("2026-12-10 10:15:00", l=4071.0),  # l > min(o,c)
                bar("2026-12-10 10:30:00", o=0, l=0),  # preço <= 0
                bar("2026-12-10 10:45:00", tick_volume=-1),
                bar("2026-12-10 10:50:00"),  # desalinhada
                bar("2026-12-10T11:00:00+02:00"),  # offset no texto
                bar("not a date"),
                bar("2026-12-10 11:15:00"),  # ok
                bar("2026-12-10 11:15:00"),  # repetida no lote
                bar("2026-12-10 11:00:00"),  # volta no tempo
            ]
        ),
    )
    assert res["accepted"] == 1
    assert res["rejected"] == [
        {"index": 0, "reason": "invalid_ohlc"},
        {"index": 1, "reason": "invalid_ohlc"},
        {"index": 2, "reason": "non_positive_price"},
        {"index": 3, "reason": "invalid_volume_or_spread"},
        {"index": 4, "reason": "misaligned_time"},
        {"index": 5, "reason": "invalid_time"},
        {"index": 6, "reason": "invalid_time"},
        {"index": 8, "reason": "non_monotonic"},
        {"index": 9, "reason": "non_monotonic"},
    ]
    assert len(rows(app)) == 1


def test_alignment_per_timeframe(client: TestClient, app: FastAPI) -> None:
    assert (
        post(client, batch([bar("2026-12-09 00:00:00"), bar("2026-12-09 01:00:00")], tf="H1"))["accepted"]
        == 2
    )
    res = post(client, batch([bar("2026-12-09 04:00:00"), bar("2026-12-09 06:00:00")], tf="H4"))
    assert res["accepted"] == 1 and res["rejected"] == [{"index": 1, "reason": "misaligned_time"}]
    res = post(client, batch([bar("2026-12-08 00:00:00"), bar("2026-12-09 12:00:00")], tf="D1"))
    assert res["accepted"] == 1 and res["rejected"][0]["reason"] == "misaligned_time"
    res = post(client, batch([bar("2026-12-09 01:30:00")], tf="H1"))
    assert res["rejected"][0]["reason"] == "misaligned_time"


def test_gaps_detected_in_batch(client: TestClient) -> None:
    res = post(client, batch([bar("2026-12-10 10:00:00"), bar("2026-12-10 11:00:00")]))
    assert res["gaps_detected"] == [
        {"from_utc": "2026-12-10T08:15:00Z", "to_utc": "2026-12-10T08:45:00Z", "missing_bars": 3}
    ]
    # preencher a lacuna depois resolve
    res = post(
        client, batch([bar("2026-12-10 10:15:00"), bar("2026-12-10 10:30:00"), bar("2026-12-10 10:45:00")])
    )
    assert res["gaps_detected"] == []


def test_weekend_is_not_a_gap(client: TestClient, clock: FakeClock) -> None:
    clock.now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    # sexta 21:45Z (23:45 servidor) e domingo 23:00Z (segunda 01:00 servidor)
    res = post(client, batch([bar("2026-12-11 23:45:00"), bar("2026-12-14 01:00:00")]))
    assert res["accepted"] == 2 and res["gaps_detected"] == []


def test_batch_validation_errors(client: TestClient) -> None:
    def code(payload: dict) -> tuple[int, str]:  # type: ignore[type-arg]
        r = client.post("/v1/ingest/bars", headers=hdr("ingest"), json=payload)
        return r.status_code, r.json()["error"]["code"]

    assert code(batch([bar("2026-12-10 10:00:00")], symbol="EURUSD")) == (422, "unknown_symbol")
    assert code(batch([], offset=125)) == (422, "validation_error")
    assert code(batch([], tf="M5")) == (422, "validation_error")
    assert code(batch([], source="Bad Source!")) == (422, "validation_error")
    assert code(batch([{**bar("2026-12-10 10:00:00"), "extra": 1}])) == (422, "validation_error")


def test_source_status_updated(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    post(client, batch([bar("2026-12-10 22:30:00")]))  # rejeitada: aberta
    with app.state.sessionmaker() as s:
        st = s.get(SourceStatus, "price.mt5_push")
        assert st is not None and st.last_ok_at is None and st.last_error == "all bars in batch rejected"
    post(client, batch([bar("2026-12-10 22:15:00")]))
    with app.state.sessionmaker() as s:
        st = s.get(SourceStatus, "price.mt5_push")
        assert st is not None and st.last_ok_at == clock.now and st.items_last_run == 1 and st.stale is False
    post(client, batch([]))  # lote vazio não muda nada


def test_duplicate_and_h1_preserve_price_status(client: TestClient, app: FastAPI, clock: FakeClock) -> None:
    bars = [bar("2026-12-10 20:00:00")]
    start = clock.now
    assert post(client, batch(bars))["accepted"] == 1
    clock.advance(minutes=21)
    assert post(client, batch(bars))["duplicates"] == 1
    assert post(client, batch(bars, tf="H1"))["accepted"] == 1
    with app.state.sessionmaker() as session:
        status = session.get(SourceStatus, "price.mt5_push")
        assert status.last_ok_at == start and status.last_error is None
    health = client.get("/v1/health", headers=hdr("read")).json()
    assert health["status"] == "degraded" and health["sources"]["price.mt5_push"]["stale"]


def test_concurrent_identical_ingest(client: TestClient) -> None:
    barrier = Barrier(4, timeout=5)

    def send(_: int) -> tuple[int, int, int, bool]:
        barrier.wait()
        result = post(client, batch([bar("2026-12-10 20:00:00")]))
        barrier.wait()
        quote = client.post("/v1/ingest/quote", headers=hdr("ingest"), json=Q)
        assert quote.status_code == 200
        return result["accepted"], result["duplicates"], result["updated"], quote.json()["stored"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(send, range(4)))
    assert sorted(r[:3] for r in results) == [(0, 1, 0)] * 3 + [(1, 0, 0)]
    assert sum(r[3] for r in results) == 1
