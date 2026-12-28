"""Leitura das manchetes persistidas (brief §6.2 bloco `news`, §6.4) com corte `asof`.

Corte anti look-ahead (plano.md §7): um item só existe em `asof` se **o mais tardio** entre `published_at`
(fonte) e `first_seen_at` (nosso coletor) for `<= asof`. A janela (`hours`) é medida por `published_at`
(idade da notícia): `asof - hours <= published_at`.

`tag_counts` traz todas as tags de `config/keywords.yaml` (zero quando não houver) e conta os itens da janela
**antes** do filtro `tags` e do `limit`.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from xau.calc.types import MISSING
from xau.collectors.rss_news import SOURCE_STATUS_NAME
from xau.configfiles import load_yaml
from xau.models import NewsItem
from xau.services.source_status import is_stale, latest_observation, rule_for, source_rules
from xau.settings import Settings, get_settings
from xau.timeutil import ensure_utc

DEFAULT_HEADLINES = 20


def known_tags(keywords_cfg: dict[str, Any]) -> list[str]:
    items = keywords_cfg.get("keywords", [])
    tags = {str(i.get("tag")) for i in items if isinstance(i, dict) and i.get("tag")}
    return sorted(tags)


def window_items(session: Session, asof: datetime, hours: float) -> list[NewsItem]:
    """Itens visíveis em `asof` dentro da janela, do mais recente para o mais antigo (ordem estável)."""
    asof = ensure_utc(asof)
    stmt = (
        select(NewsItem)
        .where(
            NewsItem.published_at_utc >= asof - timedelta(hours=hours),
            NewsItem.published_at_utc <= asof,
            NewsItem.first_seen_at <= asof,
        )
        .order_by(NewsItem.published_at_utc.desc(), NewsItem.id.desc())
    )
    return list(session.scalars(stmt))


def _collected_before(session: Session, asof: datetime) -> bool:
    """Existe alguma notícia vista até `asof` (o coletor já rodou com sucesso naquele instante)?"""
    stmt = select(NewsItem.id).where(NewsItem.first_seen_at <= ensure_utc(asof)).limit(1)
    return session.scalars(stmt).first() is not None


def tag_counts(items: Sequence[NewsItem], tags: Sequence[str]) -> dict[str, int]:
    counts = dict.fromkeys(tags, 0)
    for it in items:
        for t in set(it.tags or []):
            counts[t] = counts.get(t, 0) + 1
    return counts


def _num_or_missing(v: float | None) -> float | str:
    return v if v is not None else MISSING


def item_out(it: NewsItem) -> dict[str, Any]:
    return {
        "id": f"n_{it.id}",
        "published_utc": it.published_at_utc,
        "first_seen_utc": it.first_seen_at,
        "source": it.source,
        "title": it.title,
        "url": it.url or MISSING,
        "tags": sorted(it.tags or []),
        "sentiment_score": _num_or_missing(it.sentiment_score),
        "sentiment_label": it.sentiment_label or MISSING,
    }


def rss_status(session: Session, asof: datetime, settings: Settings) -> str:
    obs = latest_observation(session, SOURCE_STATUS_NAME, asof)
    if obs is None or obs.last_ok_at is None:
        return MISSING
    rule = rule_for(SOURCE_STATUS_NAME, source_rules(settings), settings)
    return "stale" if is_stale(obs, rule, asof) else "ok"


def news_facts(
    session: Session,
    asof: datetime,
    window_hours: int = 6,
    *,
    settings: Settings | None = None,
    max_headlines: int = DEFAULT_HEADLINES,
) -> dict[str, Any]:
    """Bloco `news` do dossiê (brief §6.2): `window_hours`, `count`, `headlines`, `tag_counts`,
    `sentiment_avg` (média dos itens com pontuação disponível)."""
    settings = settings or get_settings()
    items = window_items(session, asof, window_hours)
    tags = known_tags(load_yaml(settings.keywords_config))
    headlines = [
        {
            "published_utc": it.published_at_utc,
            "source": it.source,
            "title": it.title,
            "tags": sorted(it.tags or []),
            "sentiment": it.sentiment_label or MISSING,
            **(
                {"sentiment_score": _num_or_missing(it.sentiment_score),
                 "sentiment_label": it.sentiment_label or MISSING}
                if it.source == "alphavantage" else {}
            ),
            "url": it.url or MISSING,
        }
        for it in items[:max_headlines]
    ]
    scores = [it.sentiment_score for it in items if it.sentiment_score is not None]
    if not items and not _collected_before(session, asof):
        # nenhuma notícia coletada até `asof`: não houve consulta, então nada de "0 manchetes"
        return {
            "window_hours": window_hours,
            "count": MISSING,
            "headlines": MISSING,
            "tag_counts": MISSING,
            "sentiment_avg": MISSING,
        }
    return {
        "window_hours": window_hours,
        "count": len(items),
        "headlines": headlines,
        "tag_counts": tag_counts(items, tags),
        "sentiment_avg": round(sum(scores) / len(scores), 4) if scores else MISSING,
    }
