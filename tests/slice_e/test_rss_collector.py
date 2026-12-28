"""Coletor RSS: filtro gold, item sem data descartado, dedupe entre feeds e em 24 h (critério 29), falhas."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import respx
from sqlalchemy import select

from tests.slice_e.conftest import FXSTREET_URL, INVESTING_URL
from xau.collectors.rss_news import collect_rss, source_name, store_items, title_hash
from xau.configfiles import load_yaml
from xau.models import NewsItem, SourceStatus

KW = load_yaml("config/keywords.yaml")
FEEDS = [FXSTREET_URL, INVESTING_URL]


def _mock_feeds(fixture_bytes) -> None:
    respx.get(FXSTREET_URL).mock(
        return_value=httpx.Response(200, content=fixture_bytes("rss_fxstreet_sample.xml"))
    )
    respx.get(INVESTING_URL).mock(
        return_value=httpx.Response(200, content=fixture_bytes("rss_investing_sample.xml"))
    )


@respx.mock
def test_rss_filters_drops_undated_and_dedupes_across_feeds(factory, fetcher, clock, fixture_bytes) -> None:
    _mock_feeds(fixture_bytes)
    res = collect_rss(factory, fetcher, FEEDS, KW, clock)
    assert res.ok and res.inserted == 2 and res.duplicates == 1 and res.failed_feeds == []
    with factory() as s:
        items = {i.title: i for i in s.scalars(select(NewsItem))}
        assert set(items) == {
            "Gold holds gains as US yields ease",
            "Fed officials signal patience on inflation",
        }
        gold = items["Gold holds gains as US yields ease"]
        assert gold.source == "fxstreet"  # primeiro feed vence
        assert gold.published_at_utc == datetime(2026, 12, 10, 20, 12, tzinfo=UTC)
        assert gold.first_seen_at == clock.now
        assert "gold" in gold.tags and "yields" in gold.tags
        assert items["Fed officials signal patience on inflation"].source == "investing"
        st = s.get(SourceStatus, "news.rss")
        assert st is not None and st.stale is False and st.items_last_run == 2 and st.last_error is None


@respx.mock
def test_rss_rerun_keeps_first_seen(factory, fetcher, clock, fixture_bytes) -> None:
    _mock_feeds(fixture_bytes)
    t0 = clock.now
    collect_rss(factory, fetcher, FEEDS, KW, clock)
    clock.advance(minutes=10)
    res = collect_rss(factory, fetcher, FEEDS, KW, clock)
    assert res.inserted == 0 and res.duplicates == 3
    with factory() as s:
        assert {i.first_seen_at for i in s.scalars(select(NewsItem))} == {t0}


def test_dedupe_window_is_24h(factory, clock) -> None:
    base = {"source": "x", "title": "Gold up", "url": "u", "tags": ["gold"], "normalized_title": "gold up"}
    t = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    with factory() as s:
        assert store_items(s, [{**base, "published_at_utc": t}], clock.now) == (1, 0)
        assert store_items(s, [{**base, "published_at_utc": t.replace(hour=23)}], clock.now) == (0, 1)
        later = datetime(2026, 12, 11, 13, 0, tzinfo=UTC)  # 25 h depois: notícia nova
        assert store_items(s, [{**base, "published_at_utc": later}], clock.now) == (1, 0)
        s.commit()
        assert all(i.title_hash == title_hash("gold up") for i in s.scalars(select(NewsItem)))


@respx.mock
def test_rss_partial_failure_ok_with_error_and_total_failure_stale(
    factory, fetcher, clock, fixture_bytes
) -> None:
    respx.get(FXSTREET_URL).mock(return_value=httpx.Response(500))
    respx.get(INVESTING_URL).mock(
        return_value=httpx.Response(200, content=fixture_bytes("rss_investing_sample.xml"))
    )
    res = collect_rss(factory, fetcher, FEEDS, KW, clock)
    assert res.ok and res.inserted == 2 and res.failed_feeds == ["fxstreet: http 500 after 3 attempts"]
    with factory() as s:
        st = s.get(SourceStatus, "news.rss")
        assert st is not None and st.stale is False and st.last_error_at == clock.now
    clock.advance(minutes=10)
    respx.get(INVESTING_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    res = collect_rss(factory, fetcher, FEEDS, KW, clock)
    assert not res.ok and len(res.failed_feeds) == 2
    with factory() as s:
        st = s.get(SourceStatus, "news.rss")
        assert st is not None and st.stale is True
        assert st.last_ok_at is not None and st.last_ok_at < clock.now


@respx.mock
def test_rss_garbage_feed_does_not_break_cycle(factory, fetcher, clock, fixture_bytes, monkeypatch) -> None:
    respx.get(FXSTREET_URL).mock(return_value=httpx.Response(200, content=b"\x00not xml at all"))
    respx.get(INVESTING_URL).mock(
        return_value=httpx.Response(200, content=fixture_bytes("rss_investing_sample.xml"))
    )
    res = collect_rss(factory, fetcher, FEEDS, KW, clock)
    assert res.ok and res.inserted == 2  # feed lixo só não traz itens

    import xau.collectors.rss_news as mod

    def boom(*_a, **_k):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(mod, "parse_rss_feed", boom)
    res = collect_rss(factory, fetcher, [INVESTING_URL], KW, clock)
    assert not res.ok and res.failed_feeds == ["investing: parse error RuntimeError"]


def test_source_name() -> None:
    assert source_name("https://www.fxstreet.com/rss/news") == "fxstreet"
    assert source_name("https://www.federalreserve.gov/feeds/press_all.xml") == "federalreserve"
    assert source_name("not a url") == "unknown"
