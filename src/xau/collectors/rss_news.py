"""Coletor RSS com persistência em `news_items` (brief §5, §6.4 e §7).

- Um GET por feed de `RSS_FEEDS`; um feed com erro não derruba os outros.
- Só entram manchetes que casam com `config/keywords.yaml` (filtro "gold"); itens sem data são descartados.
- Dedupe por `sha1(título normalizado)` numa janela de 24 h em torno de `published_at`: título repetido no
  mesmo feed ou em outro feed conta 1 e mantém o `first_seen_at` original (nada é sobrescrito).
- `source_status["news.rss"]`: sucesso se pelo menos um feed respondeu; `stale=true` só se todos falharem.
  Falhas parciais ficam em `last_error`/`last_error_at`.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from xau.collectors.http import FetchError, HttpFetcher
from xau.collectors.parse_rss import parse_rss_feed
from xau.models import NewsItem
from xau.services import source_status
from xau.timeutil import ensure_utc

log = logging.getLogger("xau.collectors.rss")

SOURCE_STATUS_NAME = "news.rss"
DEDUPE_WINDOW = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class RssResult:
    ok: bool
    inserted: int
    duplicates: int
    failed_feeds: list[str] = field(default_factory=list)


def title_hash(normalized_title: str) -> str:
    return hashlib.sha1(normalized_title.encode("utf-8")).hexdigest()


def source_name(url: str) -> str:
    """Nome curto da fonte a partir do host (`www.fxstreet.com` → `fxstreet`)."""
    host = (urlsplit(url).hostname or "unknown").lower()
    parts = [p for p in host.split(".") if p not in {"www", "feeds", "rss"}]
    return parts[0] if parts else host


def store_items(session: Session, items: Sequence[Mapping[str, Any]], now: datetime) -> tuple[int, int]:
    """Insere itens novos (sem commit). Devolve (inseridos, duplicados)."""
    if not items:
        return 0, 0
    keys = [(title_hash(str(it["normalized_title"])), ensure_utc(it["published_at_utc"])) for it in items]
    seen: dict[str, list[datetime]] = {h: [] for h, _ in keys}
    hashes = list(seen)
    start = min(pub for _, pub in keys) - DEDUPE_WINDOW
    end = max(pub for _, pub in keys) + DEDUPE_WINDOW
    for i in range(0, len(hashes), 500):
        stmt = select(NewsItem.title_hash, NewsItem.published_at_utc).where(
            NewsItem.title_hash.in_(hashes[i : i + 500]), NewsItem.published_at_utc.between(start, end)
        )
        for h, published in session.execute(stmt):
            seen[h].append(published)

    rows = []
    for it, (h, published) in zip(items, keys, strict=True):
        if any(abs(published - previous) <= DEDUPE_WINDOW for previous in seen[h]):
            continue
        seen[h].append(published)
        rows.append({
            "source": str(it["source"]),
            "title": str(it["title"]),
            "title_hash": h,
            "url": str(it["url"]),
            "published_at_utc": published,
            "first_seen_at": now,
            "tags": list(it["tags"]),
            "sentiment_score": it.get("sentiment_score"),
            "sentiment_label": it.get("sentiment_label"),
            "raw": {"normalized_title": it["normalized_title"]},
        })
    for i in range(0, len(rows), 500):
        session.execute(insert(NewsItem), rows[i : i + 500])
    return len(rows), len(items) - len(rows)


def collect_rss(
    factory: sessionmaker[Session],
    fetcher: HttpFetcher,
    feeds: Sequence[str],
    keywords_cfg: Mapping[str, Any],
    clock: Callable[[], datetime],
) -> RssResult:
    """Uma execução do coletor RSS. Nunca levanta (erros vão para `source_status`)."""
    t0 = time.perf_counter()
    parsed: list[dict[str, Any]] = []
    failed: list[str] = []
    for url in feeds:
        name = source_name(url)
        try:
            resp = fetcher.get(url)
            parsed.extend(parse_rss_feed(resp.content, source=name, keywords_cfg=keywords_cfg))
        except FetchError as exc:
            failed.append(f"{name}: {exc}")
        except Exception as exc:  # feed malformado não pode derrubar o ciclo
            failed.append(f"{name}: parse error {type(exc).__name__}")
    now = clock()
    latency = int((time.perf_counter() - t0) * 1000)
    all_failed = bool(feeds) and len(failed) == len(feeds)
    with factory() as session:
        inserted = dup = 0
        if not all_failed:
            inserted, dup = store_items(session, parsed, now)
            source_status.mark_ok(session, SOURCE_STATUS_NAME, now, items=inserted, latency_ms=latency)
        if failed:
            source_status.mark_error(session, SOURCE_STATUS_NAME, now, "; ".join(failed), stale=all_failed)
        session.commit()
    log.info(
        "rss_collected",
        extra={"inserted": inserted, "duplicates": dup, "failed_feeds": len(failed)},
    )
    return RssResult(ok=not all_failed, inserted=inserted, duplicates=dup, failed_feeds=failed)
