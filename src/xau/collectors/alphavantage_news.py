"""Notícias macro com sentimento. Uma única tentativa por janela de 90 minutos."""

from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from math import isfinite
from time import perf_counter
from typing import Any

from xau.collectors.cloud import Clock, Factory
from xau.collectors.http import FetchError, HttpFetcher
from xau.collectors.parse_rss import match_tags, normalize_title
from xau.collectors.rss_news import store_items
from xau.configfiles import load_yaml
from xau.services.source_status import mark_error, mark_ok
from xau.settings import Settings

SOURCE = "news.alphavantage"
URL = "https://www.alphavantage.co/query"
ERROR_CODES = frozenset({
    "rate_limited", "http_error", "provider_notice", "request_rejected",
    "invalid_response", "invalid_articles", "storage_error",
})


def _item(row: dict[str, Any], keywords: dict[str, Any]) -> dict[str, Any]:
    title = row["title"].strip()
    score = float(row["overall_sentiment_score"])
    label = row["overall_sentiment_label"].strip()
    if not title or not label or not isfinite(score) or abs(score) > 1:
        raise ValueError("invalid news item")
    return {
        "source": "alphavantage",
        "title": title,
        "normalized_title": normalize_title(title),
        "published_at_utc": datetime.strptime(row["time_published"], "%Y%m%dT%H%M%S").replace(tzinfo=UTC),
        "url": row["url"],
        "tags": match_tags(title, keywords),
        "sentiment_label": label,
        "sentiment_score": score,
    }


def collect_alphavantage(factory: Factory, fetcher: HttpFetcher, settings: Settings, clock: Clock) -> bool:
    key = settings.alphavantage_api_key
    if not key:
        return False
    started = perf_counter()
    failure = "invalid_response"
    try:
        data = (
            replace(fetcher, max_attempts=1)
            .get(
                URL,
                params={
                    "function": "NEWS_SENTIMENT",
                    "apikey": key.get_secret_value(),
                    "topics": "economy_macro,economy_monetary,financial_markets",
                    "limit": 25,
                },
            )
            .json()
        )
        if "Information" in data or "Note" in data:
            failure = "provider_notice"
            raise ValueError
        if "Error Message" in data:
            failure = "request_rejected"
            raise ValueError
        if not isinstance(data.get("feed"), list):
            raise ValueError
        keywords = load_yaml(settings.keywords_config)
        items = []
        for row in data["feed"]:
            try:
                items.append(_item(row, keywords))
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                continue
        if data["feed"] and not items:
            failure = "invalid_articles"
            raise ValueError
        failure = "storage_error"
        now = clock()
        with factory.begin() as session:
            inserted, _ = store_items(session, items, now)
            mark_ok(session, SOURCE, now, inserted, int((perf_counter() - started) * 1000))
        return True
    except FetchError as exc:
        failure = "rate_limited" if str(exc).startswith("http 429") else "http_error"
    except Exception:
        # Nunca registre a resposta do provedor ou exceções contendo a URL da consulta.
        pass
    with suppress(Exception), factory.begin() as session:
        mark_error(session, SOURCE, clock(), failure, stale=True)
    return False
