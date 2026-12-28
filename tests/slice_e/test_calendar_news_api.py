"""`/v1/calendar/next`, `/v1/news/gold`, `calendar_facts` e `news_facts` (formato, asof, filtros)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import event as sql_event
from sqlalchemy import select

from tests.slice_e.conftest import FF_URL, hdr
from xau.collectors.ff_calendar import collect_ff, store_snapshot
from xau.collectors.rss_news import store_items
from xau.models import CalendarSnapshot, SourceStatus
from xau.services import source_status
from xau.services.calendar import calendar_facts
from xau.services.news import news_facts

TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|-03:00)$")


def _walk(obj: Any, key: str = "") -> None:
    assert obj is not None, f"null at {key}"
    if isinstance(obj, dict):
        for k, v in obj.items():
            _walk(v, k)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, key)
    elif isinstance(obj, str) and key.endswith(("_utc", "_brt", "_at")) and obj != "missing":
        assert TS.match(obj), (key, obj)
        assert obj.endswith("-03:00") if key.endswith("_brt") else obj.endswith("Z")


def _ev(title: str, currency: str, impact: str, t: datetime, **kw: str) -> dict[str, Any]:
    from xau.collectors.parse_ff import parse_ff_event

    ev = parse_ff_event({"title": title, "country": currency, "impact": impact, "date": t.isoformat(), **kw})
    assert ev is not None
    return ev


def _seed(factory, fetched: datetime, events: list[dict[str, Any]], payload: bytes = b"x") -> None:
    with factory() as s:
        store_snapshot(s, payload, events, fetched)
        s.commit()


@respx.mock
def test_calendar_next_contract(client, factory, fetcher, clock, fixture_bytes) -> None:
    respx.get(FF_URL).mock(
        return_value=httpx.Response(200, content=fixture_bytes("ff_calendar_thisweek.json"))
    )
    collect_ff(factory, fetcher, FF_URL, clock)
    r = client.get("/v1/calendar/next", headers=hdr("read"))
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/json; charset=utf-8"
    data = r.json()
    _walk(data)
    assert data["asof_utc"] == "2026-12-10T20:41:07Z"
    assert data["source"] == {
        "name": "faireconomy_ff",
        "fetched_utc": "2026-12-10T20:41:07Z",
        "stale": False,
        "has_actuals": False,
    }
    (ev,) = data["events"]
    assert ev["title"] == "Retail Sales m/m"
    assert ev["time_utc"] == "2026-12-11T13:30:00Z"
    assert ev["time_brt"] == "2026-12-11T10:30:00-03:00"
    assert ev["minutes_until"] == 1009  # 16h48m53s (exemplo do brief)
    assert ev["actual"] == "missing" and ev["forecast"] == "0.3%"
    assert ev["first_seen_utc"] == "2026-12-10T20:41:07Z"
    assert "null" not in r.text

    # lista de moedas + Medium inclui High
    r = client.get("/v1/calendar/next?currency=usd&currency=EUR&impact=Medium&hours=24", headers=hdr("read"))
    assert [e["title"] for e in r.json()["events"]] == ["Retail Sales m/m", "ECB Press Conference"]
    r = client.get("/v1/calendar/next?currency=USD,EUR&impact=Low&hours=1", headers=hdr("read"))
    assert r.json()["events"] == []


def test_calendar_next_asof_replay_and_validation(client, factory, clock) -> None:
    t1 = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)
    nfp = datetime(2026, 12, 11, 13, 30, tzinfo=UTC)
    _seed(factory, t1, [_ev("NFP", "USD", "High", nfp, forecast="100K")])
    _seed(
        factory,
        t2,
        [
            _ev("NFP", "USD", "High", nfp, forecast="120K"),
            _ev("Fed Speech", "USD", "High", nfp + timedelta(hours=1)),
        ],
    )
    # antes do 1º snapshot: nada, stale, fetched missing
    r = client.get("/v1/calendar/next?asof=2026-12-10T09:00:00Z&hours=48", headers=hdr("read"))
    data = r.json()
    assert (
        data["events"] == []
        and data["source"]["stale"] is True
        and data["source"]["fetched_utc"] == "missing"
    )
    # entre os snapshots: só o que se sabia (sem a revisão do forecast; Fed Speech ainda não visto)
    r = client.get("/v1/calendar/next?asof=2026-12-10T09:00:00-03:00&hours=48", headers=hdr("read"))
    data = r.json()
    assert [(e["title"], e["forecast"]) for e in data["events"]] == [("NFP", "100K")]
    assert data["source"]["fetched_utc"] == "2026-12-10T10:00:00Z" and data["source"]["stale"] is False
    # agora: snapshot mais novo, first_seen preservado
    r = client.get("/v1/calendar/next?hours=48", headers=hdr("read"))
    evs = r.json()["events"]
    assert [(e["title"], e["forecast"]) for e in evs] == [("NFP", "120K"), ("Fed Speech", "missing")]
    assert evs[0]["first_seen_utc"] == "2026-12-10T10:00:00Z"
    # asof no futuro = agora
    r = client.get("/v1/calendar/next?asof=2030-01-01T00:00:00Z", headers=hdr("read"))
    assert r.json()["asof_utc"] == "2026-12-10T20:41:07Z"
    # validação
    assert client.get("/v1/calendar/next?asof=2026-12-10T12:00:00", headers=hdr("read")).status_code == 422
    assert client.get("/v1/calendar/next?impact=Huge", headers=hdr("read")).status_code == 422
    assert client.get("/v1/calendar/next?hours=0", headers=hdr("read")).status_code == 422
    bad = client.get("/v1/calendar/next?currency=US1", headers=hdr("read"))
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"


def test_calendar_stale_by_age(client, factory, clock) -> None:
    _seed(factory, clock.now - timedelta(hours=12, minutes=1), [])
    assert client.get("/v1/calendar/next", headers=hdr("read")).json()["source"]["stale"] is True


def test_calendar_auth(client) -> None:
    assert client.get("/v1/calendar/next").status_code == 401
    assert client.get("/v1/calendar/next", headers=hdr("ingest")).status_code == 403
    assert client.get("/v1/news/gold", headers=hdr("ingest")).status_code == 403
    assert client.get("/v1/calendar/next", headers=hdr("verdicts")).status_code == 200


def test_calendar_facts_block(factory, settings, clock) -> None:
    now = clock.now
    with factory() as s:
        empty = calendar_facts(s, now, settings=settings)
    assert empty["next_high_impact"] == "missing"
    assert empty["news_risk"]["score_1_5"] == "missing"
    assert empty["events_next_4h"] == "missing" and empty["events_last_2h"] == "missing"
    assert empty["source"]["stale"] is True

    _seed(
        factory,
        now - timedelta(minutes=30),
        [
            _ev("CPI m/m", "USD", "High", now + timedelta(minutes=20), forecast="0.3%", previous="0.2%"),
            _ev("ECB Rate", "EUR", "High", now + timedelta(hours=3)),
            _ev("ISM", "USD", "Medium", now - timedelta(minutes=90)),
            _ev("AUD thing", "AUD", "High", now + timedelta(hours=1)),
            _ev("USD Low", "USD", "Low", now + timedelta(hours=1)),
            _ev("Retail Sales m/m", "USD", "High", now + timedelta(hours=14)),
        ],
    )
    with factory() as s:
        cal = calendar_facts(s, now, settings=settings)
    json.dumps(cal, default=str)
    assert cal["next_high_impact"] == {
        "title": "CPI m/m",
        "currency": "USD",
        "time_utc": now + timedelta(minutes=20),
        "minutes_until": 20,
        "forecast": "0.3%",
        "previous": "0.2%",
        "actual": "missing",
    }
    assert [e["title"] for e in cal["events_next_4h"]] == ["CPI m/m", "ECB Rate"]
    assert [e["title"] for e in cal["events_last_2h"]] == ["ISM"]
    assert cal["news_risk"]["score_1_5"] == 5 and cal["news_risk"]["version"] == "event_risk.v1"
    assert cal["news_risk"]["reasons"]
    assert cal["source"]["stale"] is False

    # snapshot velho → mesmo cálculo + motivo "stale"
    with factory() as s:
        later = calendar_facts(s, now + timedelta(hours=12), settings=settings)
    assert later["source"]["stale"] is True
    assert "calendar source is stale" in later["news_risk"]["reasons"]
    assert later["next_high_impact"]["title"] == "Retail Sales m/m"


def test_calendar_stale_when_collector_failed_after_snapshot(factory, settings, clock) -> None:
    _seed(factory, clock.now - timedelta(minutes=30), [])
    with factory() as s:
        s.add(SourceStatus(source="calendar.ff", last_error_at=clock.now - timedelta(minutes=5), stale=True))
        s.commit()
        assert calendar_facts(s, clock.now, settings=settings)["source"]["stale"] is True
        # replay antes do erro: não estava stale
        assert (
            calendar_facts(s, clock.now - timedelta(minutes=10), settings=settings)["source"]["stale"]
            is False
        )


def _news(factory, now: datetime) -> None:
    def item(title: str, published: datetime, tags: list[str], source: str = "fxstreet") -> dict[str, Any]:
        return {
            "source": source,
            "title": title,
            "url": f"https://example.test/{len(title)}",
            "published_at_utc": published,
            "tags": tags,
            "normalized_title": title.lower(),
        }

    with factory() as s:
        store_items(
            s,
            [item("Gold holds gains as US yields ease", now - timedelta(minutes=29), ["gold", "yields"])],
            now - timedelta(minutes=26),
        )
        store_items(
            s,
            [item("Fed officials signal patience", now - timedelta(hours=2), ["fed"], "investing")],
            now - timedelta(hours=2),
        )
        # publicado há 1 h, mas só visto pelo coletor DEPOIS do asof padrão de replay (-30 min)
        store_items(
            s,
            [item("Dollar slips on tariff news", now - timedelta(hours=1), ["usd", "geopolitics"])],
            now - timedelta(minutes=5),
        )
        store_items(
            s, [item("Old gold story", now - timedelta(hours=13), ["gold"])], now - timedelta(hours=13)
        )
        s.commit()


def test_news_gold_contract_filters_and_asof(client, factory, clock) -> None:
    _news(factory, clock.now)
    r = client.get("/v1/news/gold", headers=hdr("read"))
    assert r.status_code == 200
    data = r.json()
    _walk(data)
    assert data["window_hours"] == 12 and data["count"] == 3 and data["total_matching"] == 3
    assert [i["title"] for i in data["items"]] == [
        "Gold holds gains as US yields ease",
        "Dollar slips on tariff news",
        "Fed officials signal patience",
    ]
    first = data["items"][0]
    assert first["id"].startswith("n_") and first["sentiment_score"] == "missing"
    assert first["sentiment_label"] == "missing" and first["tags"] == ["gold", "yields"]
    assert (
        data["tag_counts"]["gold"] == 1 and data["tag_counts"]["cpi"] == 0 and data["tag_counts"]["fed"] == 1
    )
    assert data["source_status"] == {"rss": "missing", "alphavantage": "missing"}

    r = client.get("/v1/news/gold?tags=fed,usd&limit=1", headers=hdr("read")).json()
    assert (
        r["count"] == 1
        and r["total_matching"] == 2
        and r["items"][0]["title"] == "Dollar slips on tariff news"
    )
    assert r["tag_counts"]["gold"] == 1  # contagem antes do filtro de tags

    # asof: o mais tardio entre published e first_seen precisa ser <= asof
    asof = (clock.now - timedelta(minutes=27)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = client.get(f"/v1/news/gold?asof={asof}", headers=hdr("read")).json()
    assert [i["title"] for i in r["items"]] == ["Fed officials signal patience"]

    assert client.get("/v1/news/gold?hours=24", headers=hdr("read")).json()["count"] == 4
    assert client.get("/v1/news/gold?limit=101", headers=hdr("read")).status_code == 422
    assert client.get("/v1/news/gold?limit=100", headers=hdr("read")).status_code == 200


def test_news_source_status_values(client, factory, clock) -> None:
    with factory() as s:
        s.add(SourceStatus(source="news.rss", last_ok_at=clock.now, stale=False))
        s.commit()
    assert client.get("/v1/news/gold", headers=hdr("read")).json()["source_status"]["rss"] == "ok"
    with factory() as s:
        row = s.get(SourceStatus, "news.rss")
        assert row is not None
        row.stale = True
        s.commit()
    assert client.get("/v1/news/gold", headers=hdr("read")).json()["source_status"]["rss"] == "stale"


def test_news_facts_block(factory, settings, clock) -> None:
    _news(factory, clock.now)
    with factory() as s:
        block = news_facts(s, clock.now, settings=settings)
        assert block["window_hours"] == 6 and block["count"] == 3
        assert block["sentiment_avg"] == "missing"
        h = block["headlines"][0]
        assert set(h) == {"published_utc", "source", "title", "tags", "sentiment", "url"}
        assert h["sentiment"] == "missing"
        assert set(block["tag_counts"]) >= {"fed", "yields", "geopolitics", "usd", "gold"}
        assert news_facts(s, clock.now, 6, settings=settings, max_headlines=1)["count"] == 3
        assert len(news_facts(s, clock.now, 6, settings=settings, max_headlines=1)["headlines"]) == 1
        replay = news_facts(s, clock.now - timedelta(minutes=27), settings=settings)
        assert [x["title"] for x in replay["headlines"]] == ["Fed officials signal patience"]


def test_news_facts_missing_before_first_collection(app, factory) -> None:  # type: ignore[no-untyped-def]
    """Sem nenhuma notícia coletada até `asof`, o bloco não afirma "0 manchetes"."""
    from datetime import UTC, datetime

    from xau.services.news import news_facts

    with factory() as s:
        block = news_facts(s, datetime(2026, 12, 10, 20, 0, tzinfo=UTC), settings=app.state.settings)
    assert block["headlines"] == block["count"] == block["tag_counts"] == "missing"
    assert block["window_hours"] == 6


def test_ff_replay_after_repeated_errors_and_recovery(factory, clock, settings) -> None:
    t = clock.now
    _seed(factory, t, [_ev("NFP", "USD", "High", t)])
    with factory() as s:
        for minute in (1, 3):
            source_status.mark_error(s, "calendar.ff", t + timedelta(minutes=minute), "timeout", stale=True)
            s.commit()
        past = t + timedelta(minutes=2)
        assert calendar_facts(s, past, settings=settings)["source"]["stale"] is True
        recovery = t + timedelta(minutes=4)
        store_snapshot(s, b"new", [_ev("NFP", "USD", "High", t)], recovery)
        source_status.mark_ok(s, "calendar.ff", recovery, 1, 10)
        s.commit()
        assert calendar_facts(s, t + timedelta(minutes=5), settings=settings)["source"]["stale"] is False
        assert calendar_facts(s, past, settings=settings)["source"]["stale"] is True


def test_rss_status_history_and_configured_age(client, factory, app, clock) -> None:
    app.state.settings.rss_refresh_minutes = 5
    t = clock.now - timedelta(minutes=30)
    with factory() as s:
        source_status.mark_ok(s, "news.rss", t, 1, 10)
        s.commit()
        source_status.mark_ok(s, "news.rss", t + timedelta(minutes=20), 1, 10)
        s.commit()
        source_status.mark_error(s, "news.rss", t + timedelta(minutes=21), "timeout", stale=True)
        s.commit()
    for minute, expected in [(-1, "missing"), (15, "ok"), (16, "stale"), (20, "ok"), (21, "stale")]:
        query = {"asof": (t + timedelta(minutes=minute)).isoformat()}
        data = client.get("/v1/news/gold", headers=hdr("read"), params=query).json()
        assert data["source_status"]["rss"] == expected


def test_calendar_ingest(client, factory, clock, fixture_bytes) -> None:
    url = "/v1/ingest/calendar"
    raw = fixture_bytes("ff_calendar_thisweek.json")
    assert client.post(url, content=raw).status_code == 401
    for scope in ("read", "verdicts"):
        assert client.post(url, headers=hdr(scope), content=raw).status_code == 403

    with factory() as session:
        source_status.mark_error(session, "calendar.ff", clock.now, "offline", stale=True)
        session.commit()
    headers = {**hdr("ingest"), "Content-Type": "application/json"}
    for index, payload in enumerate([raw, json.dumps({"events": json.loads(raw)}).encode()], 1):
        response = client.post(url, headers=headers, content=payload)
        assert response.status_code == 200
        _walk(response.json())
        assert response.json() == {
            "accepted": 5,
            "snapshot_id": index,
            "source": "faireconomy_ff",
            "fetched_utc": clock.now.isoformat().replace("+00:00", "Z"),
        }
        with factory() as session:
            st = session.get(SourceStatus, "calendar.ff")
            assert st.last_ok_at == clock.now and st.stale is False
        clock.advance(minutes=1)

    event = json.loads(raw)[0]
    high = event | {"country": "USD", "impact": "High", "title": "CPI"}
    for invalid in ({"date": "bad"}, {"forecast": True}, {"previous": []}, {"forecast": {}}):
        response = client.post(url, headers=headers, json=[event, high | invalid])
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_calendar_payload"
    for invalid in ({"impact": None}, {"impact": "unknown"}, {"forecast": "1" * 65}, {"title": 1}):
        response = client.post(url, headers=headers, json=[event | invalid])
        assert response.status_code == 422
    for bad in (b"", b"{", b"[", b"[]", b"[{}]", b"{}", b'{"events":[]}', b'{"events":"wrong"}'):
        response = client.post(url, headers=headers, content=bad)
        assert response.status_code == 422
        _walk(response.json())
        assert response.json()["error"]["code"] == "invalid_calendar_payload"
    with factory() as session:
        assert len(session.scalars(select(CalendarSnapshot)).all()) == 2
    view = client.get("/v1/calendar/next", headers=hdr("read")).json()
    assert view["source"]["stale"] is False
    assert [ev["title"] for ev in view["events"]] == ["Retail Sales m/m"]


def test_last_ok_is_monotonic(factory, clock):
    with factory.begin() as session:
        source_status.mark_ok(session, "calendar.ff", clock(), 3, 4)
        source_status.mark_ok(session, "calendar.ff", clock() - timedelta(seconds=1), 1, 2)
    with factory() as session:
        row = session.get(SourceStatus, "calendar.ff")
        assert (row.last_ok_at, row.items_last_run, row.latency_ms) == (clock(), 3, 4)


def test_calendar_time_after_lock(client, factory, clock, fixture_bytes, monkeypatch):
    from xau.collectors import ff_calendar

    lock = ff_calendar.acquire_write_lock

    def delayed_lock(session, key):
        lock(session, key)
        clock.advance(minutes=1)

    monkeypatch.setattr(ff_calendar, "acquire_write_lock", delayed_lock)
    response = client.post(
        "/v1/ingest/calendar", headers=hdr("ingest"), content=fixture_bytes("ff_calendar_thisweek.json")
    )
    assert response.json()["fetched_utc"] == clock.now.isoformat().replace("+00:00", "Z")
    with factory() as session:
        assert session.scalars(select(CalendarSnapshot)).one().fetched_at == clock.now


@pytest.mark.parametrize("size", [40, 100])
def test_rss_batch_query_count(factory, clock, size):
    items = [
        {"title": str(i), "normalized_title": str(i), "published_at_utc": clock.now,
         "source": "test", "url": "https://example.org", "tags": []}
        for i in range(size)
    ]
    with factory.begin() as session:
        queries = []
        sql_event.listen(session.connection(), "before_cursor_execute", lambda *args: queries.append(args[2]))
        assert store_items(session, items * 2, clock.now) == (size, size)
        assert len(queries) == 2
        queries.clear()
        assert store_items(session, items, clock.now) == (0, size)
        assert len(queries) == 1
