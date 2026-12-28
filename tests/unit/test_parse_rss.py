"""Critério 29 (RSS): dedupe cross-feed, drop sem data, filtro gold/tags."""

from __future__ import annotations

from pathlib import Path

import yaml

from xau.collectors.parse_rss import (
    compile_keywords,
    match_tags,
    normalize_title,
    parse_rss_feed,
    parse_rss_feeds,
    passes_gold_filter,
)

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures"
KEYWORDS = yaml.safe_load((ROOT / "config" / "keywords.yaml").read_text(encoding="utf-8"))


def test_normalize_title() -> None:
    assert normalize_title("  Gold, HOLDS!!! Gains  ") == "gold holds gains"


def test_drop_items_without_date() -> None:
    raw = (FIX / "rss_fxstreet_sample.xml").read_text(encoding="utf-8")
    items = parse_rss_feed(raw, source="fxstreet", keywords_cfg=None, apply_gold_filter=False)
    titles = [i["title"] for i in items]
    assert "Market wrap without a date" not in titles
    assert "Gold holds gains as US yields ease" in titles


def test_cross_feed_dedupe_and_gold_filter() -> None:
    feeds = [
        ("fxstreet", (FIX / "rss_fxstreet_sample.xml").read_bytes()),
        ("investing", (FIX / "rss_investing_sample.xml").read_bytes()),
    ]
    items = parse_rss_feeds(feeds, keywords_cfg=KEYWORDS, apply_gold_filter=True)
    titles = [i["title"] for i in items]
    # Shared headline once.
    assert titles.count("Gold holds gains as US yields ease") == 1
    # Oil fails gold filter.
    assert "Oil jumps on supply fears" not in titles
    # Fed/inflation item kept.
    assert any("Fed officials" in t for t in titles)
    # Undated dropped.
    assert not any("Undated" in t for t in titles)
    gold = next(i for i in items if i["title"].startswith("Gold holds"))
    assert "gold" in gold["tags"]
    assert "yields" in gold["tags"]


def test_geopolitic_wildcard() -> None:
    assert passes_gold_filter("Geopolitical tensions lift bullion", KEYWORDS)
    assert passes_gold_filter("Tariff threats hit the dollar", KEYWORDS)


def test_word_boundary_false_positives_rejected() -> None:
    """Substring traps must not fire once patterns use \\b."""
    assert match_tags("Analyst warns of forward award in software", KEYWORDS) == []
    assert not passes_gold_filter("Analyst warns of forward award in software", KEYWORDS)
    assert "gold" not in match_tags("Goldman Sachs raises target", KEYWORDS)
    assert not passes_gold_filter("Goldman Sachs raises target", KEYWORDS)
    assert "fed" not in match_tags("FedEx delays shipments", KEYWORDS)
    assert not passes_gold_filter("FedEx delays shipments", KEYWORDS)


def test_word_boundary_true_positives() -> None:
    cases = [
        ("Gold climbs on softer USD", "usd"),
        ("U.S. Dollar firms", "usd"),
        ("Greenback rises vs CAD", "usd"),
        ("US CPI surprises as Australian yields fall", "cpi"),
        ("US inflation slows", "inflation"),
        ("PCE report due", "inflation"),
        ("Gold holds near highs", "gold"),
        ("XAU/USD slips in Asia", "gold"),
        ("Fed signals patience", "fed"),
        ("Federal Reserve minutes released", "fed"),
        ("FOMC statement in focus", "fed"),
        ("CPI print tops forecast", "cpi"),
        ("Treasury yields climb", "yields"),
        ("US dollar firm vs peers", "usd"),
        ("Geopolitical risk premium rises", "geopolitics"),
        ("War fears lift bullion", "geopolitics"),
        ("New tariffs on imports", "geopolitics"),
    ]
    for title, tag in cases:
        tags = match_tags(title, KEYWORDS)
        assert tag in tags, f"{title!r} expected tag {tag!r}, got {tags}"


def test_secondary_economies_need_us_or_gold_context() -> None:
    for title in (
        "Canadian Dollar rebounds",
        "Australian Dollar slips",
        "New Zealand Dollar weakens",
        "Mexican inflation accelerates",
        "CAD rises on Canadian CPI",
        "AUD yields jump",
        "NZD inflation expectations ease",
        "MXN rallies on tariff news",
        "Dollar slides",
    ):
        assert match_tags(title, KEYWORDS) == []
    assert match_tags("softer USD", KEYWORDS) == ["usd"]
    assert match_tags("Australian Dollar falls after Fed decision", KEYWORDS) == ["fed"]
    assert match_tags("Canadian Dollar tracks gold", KEYWORDS) == ["gold"]


def test_compile_keywords_cached_by_content() -> None:
    a = compile_keywords(KEYWORDS)
    b = compile_keywords(KEYWORDS)
    assert a == b
    assert len(a) >= 10
    # Same object identity from lru_cache underlying tuple → list copy, patterns equal.
    assert a[0][0].pattern == b[0][0].pattern
