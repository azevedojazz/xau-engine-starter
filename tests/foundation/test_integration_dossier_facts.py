"""Integração: o dossiê usa os provedores reais de calendário e notícias (fatia E) com corte em `asof`."""

from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.foundation.test_dossier import AT, M15, MANUAL, _dossier, _ingest, _row
from xau.collectors.ff_calendar import store_snapshot
from xau.collectors.parse_ff import parse_ff_event
from xau.collectors.rss_news import store_items


def test_dossier_carries_real_calendar_and_news(client: TestClient, app: FastAPI) -> None:
    first = AT.replace(hour=16, minute=0, second=0)
    _ingest(client, [_row(first + i * M15, 4065) for i in range(16)])
    when = (AT + timedelta(minutes=20)).isoformat()
    cpi = parse_ff_event({"title": "CPI m/m", "country": "USD", "impact": "High", "date": when})
    assert cpi is not None
    item = {
        "source": "fxstreet",
        "title": "Gold holds gains as US yields ease",
        "url": "https://example.test/gold",
        "published_at_utc": AT - timedelta(minutes=30),
        "tags": ["gold", "yields"],
        "normalized_title": "gold holds gains as us yields ease",
    }
    late = {**item, "title": "Fed surprise", "normalized_title": "fed surprise", "tags": ["fed"]}
    with app.state.sessionmaker() as s:
        store_snapshot(s, b"cal", [cpi], AT - timedelta(minutes=40))
        store_items(s, [item], AT - timedelta(minutes=25))
        store_items(s, [late], AT + timedelta(minutes=5))  # visto depois de asof: não pode entrar
        s.commit()

    body = _dossier(client, **MANUAL, asof=AT.isoformat().replace("+00:00", "Z"), persist="false")
    cal, news = body["calendar"], body["news"]
    assert cal["next_high_impact"]["title"] == "CPI m/m"
    assert cal["next_high_impact"]["minutes_until"] == 20
    assert cal["news_risk"]["score_1_5"] == 5
    assert news["count"] == 1 and news["headlines"][0]["title"] == item["title"]
    assert "calendar.next_high_impact" not in body["missing"]
