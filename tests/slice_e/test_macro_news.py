from datetime import timedelta

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from tests.foundation.conftest import hdr
from xau.collectors.alphavantage_news import collect_alphavantage
from xau.collectors.fred_macro import collect_fred
from xau.collectors.http import HttpFetcher
from xau.models import MacroPoint, NewsItem, SourceStatus
from xau.scheduler import CollectorScheduler, component_lease
from xau.services.macro import macro_facts
from xau.services.sync import sync_components

KEY = "fixture-private-key"
FEED = {
    "title": "Gold and yields",
    "url": "https://example.org/gold",
    "time_published": "20261210T203000",
    "overall_sentiment_label": "Bullish",
    "overall_sentiment_score": "0.45",
}


def test_unconfigured(settings, factory, clock):
    fetcher = HttpFetcher(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request")))
    assert not collect_fred(factory, fetcher, settings, clock)
    assert not collect_alphavantage(factory, fetcher, settings, clock)
    with factory() as session:
        assert not session.get(SourceStatus, "macro.fred")
        assert not session.get(SourceStatus, "news.alphavantage")


def test_provider_sync(settings, factory, clock, client, monkeypatch, caplog):
    calls = []
    settings.fred_api_key = settings.alphavantage_api_key = SecretStr(KEY)

    def handle(request):
        params = request.url.params
        if request.url.host == "api.stlouisfed.org":
            calls.append(params["series_id"])
            assert params["limit"] == "5" and params["sort_order"] == "desc"
            return httpx.Response(
                200,
                json={
                    "observations": [
                        {"date": "2026-12-10", "value": "."},
                        {"date": "2026-12-09", "value": "2.41"},
                        {"date": "2026-12-08", "value": "2.40"},
                    ]
                },
            )
        calls.append("alpha")
        assert params["function"] == "NEWS_SENTIMENT" and params["limit"] == "25"
        return httpx.Response(200, json={"feed": [{"title": "incomplete"}, FEED, FEED]})

    fetcher = HttpFetcher(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(HttpFetcher, "from_settings", lambda _: fetcher)
    parts = ["fred", "alphavantage"]
    with component_lease(factory, settings, clock, "fred") as acquired:
        assert acquired
        result = sync_components(factory, settings, clock, components=parts, lazy=True)
        assert result == {"fred": "skipped_locked", "alphavantage": "synced"}
    response = client.post(
        "/v1/internal/sync", headers=hdr("ingest"), json={"components": parts, "force": True}
    )
    assert response.json()["components"] == {"fred": "synced", "alphavantage": "skipped_cooldown"}
    assert calls == ["alpha", *settings.fred_series_list]
    health = client.get("/v1/health", headers=hdr("read")).json()["sources"]
    for name in ("macro.fred", "news.alphavantage"):
        assert health[name]["age_s"] == 0 and not health[name]["stale"]
    dossier = client.get("/v1/dossier/xauusd?persist=false", headers=hdr("read")).json()
    assert dossier["macro"]["real_yield_10y_dfii10"] == {
        "series_id": "DFII10",
        "obs_date": "2026-12-09",
        "value": 2.41,
        "change": 0.01,
    }
    news = client.get("/v1/news/gold", headers=hdr("read")).json()
    assert news["source_status"]["alphavantage"] == "ok"
    assert dossier["news"]["sentiment_avg"] == 0.45
    assert dossier["news"]["headlines"][0]["sentiment_label"] == "Bullish"
    with factory() as session:
        assert macro_facts(session, settings, clock() - timedelta(seconds=1))["vix"] == "missing"
    scheduler = CollectorScheduler(settings, factory, clock, fetcher)
    scheduler.configure()
    assert scheduler.scheduler.get_job("collect_providers")
    clock.advance(minutes=90)
    scheduler.run_providers()
    assert calls.count("alpha") == 2 and calls.count("DFII10") == 1
    clock.advance(hours=5)
    scheduler.run_providers()
    assert calls.count("DFII10") == 2
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(MacroPoint)) == 12
        assert session.scalar(select(func.count()).select_from(NewsItem)) == 1
    assert KEY not in caplog.text


@pytest.mark.parametrize("error", ["Note", "Information", "timeout", "429"])
def test_provider_failures(settings, factory, clock, error, caplog, client):
    settings.alphavantage_api_key = settings.fred_api_key = SecretStr(KEY)
    calls = []

    def handle(request):
        calls.append(request.url.host)
        if error == "timeout":
            raise httpx.ReadTimeout(KEY)
        if error == "429":
            return httpx.Response(429)
        return httpx.Response(200, json={error: KEY})

    previous = clock() - timedelta(days=1)
    with factory.begin() as session:
        session.add(SourceStatus(source="news.alphavantage", last_ok_at=previous))
    fetcher = HttpFetcher(transport=httpx.MockTransport(handle), sleep=lambda _: None)
    for reason in ("error", "skipped_cooldown"):
        assert sync_components(
            factory, settings, clock, components=["alphavantage", "fred"], force=True, fetcher=fetcher
        ) == {"alphavantage": reason, "fred": reason}
    assert calls.count("www.alphavantage.co") == 1
    with factory() as session:
        assert session.get_one(SourceStatus, "macro.fred").last_ok_at is None
        row = session.get_one(SourceStatus, "news.alphavantage")
        assert row.stale and row.last_ok_at == previous
        assert KEY not in row.last_error and KEY not in caplog.text
    health = client.get("/v1/health", headers=hdr("read")).json()["sources"]
    code = {"429": "rate_limited", "timeout": "http_error"}.get(error, "provider_notice")
    assert health["news.alphavantage"]["error_code"] == code
    pulse = client.post("/v1/internal/sync", headers=hdr("ingest"), json={"components": ["alphavantage"]})
    assert pulse.json() == {
        "components": {"alphavantage": "skipped_cooldown"}, "errors": {"alphavantage": code}
    }
    assert client.get("/v1/dossier/xauusd?persist=false", headers=hdr("read")).status_code == 200
