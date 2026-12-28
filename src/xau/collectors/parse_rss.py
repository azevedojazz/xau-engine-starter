"""Parser puro de feeds RSS de notícias (brief §6.4 / §7 / critério 29).

- Entrada: bytes ou str (sem rede).
- Descarta itens sem data publicável.
- Dedupe por título normalizado (lowercase, colapsa whitespace, remove pontuação)
  **entre feeds** (primeira ocorrência vence).
- Filtro gold + tags a partir do dict de ``config/keywords.yaml``.
- Keywords: word boundaries (``\\b``); glob ``*`` só estende a palavra
  (``geopolitic*`` → ``\\bgeopolitic\\w*``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any

import feedparser  # type: ignore[import-untyped]

from xau.calc.types import MISSING

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")
_SECONDARY = re.compile(
    r"\b(?:CAD|AUD|NZD|MXN|Canada|Canadian|Australia|Australian|New Zealand|Mexican|Mexico|"
    r"Aussie|Kiwi|BoC|RBA|RBNZ|Banxico)\b", re.IGNORECASE
)
_US_CONTEXT = re.compile(r"\b(?:US|U\.S|USA|United States|American)\b", re.IGNORECASE)

KeywordRule = tuple[re.Pattern[str], str]


def normalize_title(title: str) -> str:
    """Título normalizado para dedupe."""
    text = title.casefold()
    text = _PUNCT_RE.sub(" ", text)
    text = _SPACE_RE.sub(" ", text).strip()
    return text


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """Converte pattern YAML em regex com word boundaries.

    - ``gold`` → ``\\bgold\\b``
    - ``federal reserve`` → ``\\bfederal\\s+reserve\\b``
    - ``geopolitic*`` → ``\\bgeopolitic\\w*`` (glob só no fim da palavra)
    """
    raw = pattern.strip()
    if not raw:
        raise ValueError("empty keyword pattern")

    if "*" in raw:
        # Glob only extends a word; support a single trailing * per token.
        tokens = raw.split()
        parts: list[str] = []
        for tok in tokens:
            if tok.endswith("*") and tok.count("*") == 1:
                stem = re.escape(tok[:-1])
                parts.append(rf"{stem}\w*")
            elif "*" in tok:
                # Non-trailing *: treat each * as word-char extension inside the token.
                chunks = tok.split("*")
                escaped_chunks = [re.escape(c) for c in chunks]
                parts.append(r"\w*".join(escaped_chunks))
            else:
                parts.append(re.escape(tok))
        body = r"\s+".join(parts)
        # Trailing glob already consumes word chars; still anchor the start.
        if tokens[-1].endswith("*"):
            return re.compile(rf"\b{body}", re.IGNORECASE)
        return re.compile(rf"\b{body}\b", re.IGNORECASE)

    words = raw.split()
    body = r"\s+".join(re.escape(w) for w in words)
    return re.compile(rf"\b{body}\b", re.IGNORECASE)


def _extract_keyword_items(keywords_cfg: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    if "keywords" in keywords_cfg:
        raw_list: Any = keywords_cfg["keywords"]
    elif "patterns" in keywords_cfg:
        raw_list = keywords_cfg["patterns"]
    else:
        raw_list = keywords_cfg

    items: list[tuple[str, str]] = []
    if isinstance(raw_list, Mapping):
        for k, v in raw_list.items():
            pattern = str(k).strip()
            tag = str(v).strip()
            if pattern and tag:
                items.append((pattern, tag))
        return tuple(items)

    for item in raw_list:
        if not isinstance(item, Mapping):
            continue
        pattern = str(item.get("pattern", "")).strip()
        tag = str(item.get("tag", "")).strip()
        if not pattern or not tag:
            continue
        items.append((pattern, tag))
    return tuple(items)


@lru_cache(maxsize=32)
def _compile_items(items: tuple[tuple[str, str], ...]) -> tuple[KeywordRule, ...]:
    return tuple((_pattern_to_regex(pattern), tag) for pattern, tag in items)


def compile_keywords(keywords_cfg: Mapping[str, Any]) -> list[KeywordRule]:
    """Compila patterns do YAML uma vez (cache por conteúdo canônico)."""
    return list(_compile_items(_extract_keyword_items(keywords_cfg)))


def _match_with_rules(title: str, rules: Sequence[KeywordRule]) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for cre, tag in rules:
        if cre.search(title) and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    # CPI, inflação ou yields de outra economia, sem vínculo com ouro ou EUA.
    if _SECONDARY.search(title) and seen.isdisjoint({"usd", "gold", "fed"}) and not _US_CONTEXT.search(title):
        return []
    return tags


def match_tags(title: str, keywords_cfg: Mapping[str, Any]) -> list[str]:
    """Tags disparadas pelo título, na ordem do YAML, sem duplicar."""
    return _match_with_rules(title, compile_keywords(keywords_cfg))


def passes_gold_filter(title: str, keywords_cfg: Mapping[str, Any]) -> bool:
    """True se o título casa com qualquer keyword do filtro gold."""
    return bool(match_tags(title, keywords_cfg))


def _entry_published_utc(entry: Any) -> datetime | None:
    # Prefer structured time tuples from feedparser.
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                year, month, day, hour, minute, second = parsed[:6]
                return datetime(year, month, day, hour, minute, second, tzinfo=UTC)
            except (TypeError, ValueError):
                pass
    for key in ("published", "updated"):
        raw = entry.get(key)
        if not raw:
            continue
        try:
            dt = parsedate_to_datetime(str(raw))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC)
        except (TypeError, ValueError, IndexError, OverflowError):
            try:
                dt2 = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if dt2.tzinfo is None:
                    return None
                return dt2.astimezone(UTC)
            except ValueError:
                continue
    return None


def parse_rss_feed(
    payload: str | bytes,
    *,
    source: str,
    keywords_cfg: Mapping[str, Any] | None = None,
    apply_gold_filter: bool = True,
) -> list[dict[str, Any]]:
    """Parse um único feed. Sem dedupe cross-feed (ver ``parse_rss_feeds``)."""
    parsed = feedparser.parse(payload)
    rules = compile_keywords(keywords_cfg) if keywords_cfg is not None else None
    items: list[dict[str, Any]] = []
    for entry in parsed.entries:
        title = str(entry.get("title", "")).strip()
        if not title:
            continue
        published = _entry_published_utc(entry)
        if published is None:
            continue
        link = str(entry.get("link", "")).strip() or MISSING
        tags: list[str] = []
        if rules is not None:
            tags = _match_with_rules(title, rules)
            if apply_gold_filter and not tags:
                continue
        items.append(
            {
                "source": source,
                "title": title,
                "url": link,
                "published_at_utc": published,
                "tags": tags,
                "normalized_title": normalize_title(title),
            }
        )
    return items


def parse_rss_feeds(
    feeds: Sequence[tuple[str, str | bytes]],
    *,
    keywords_cfg: Mapping[str, Any] | None = None,
    apply_gold_filter: bool = True,
) -> list[dict[str, Any]]:
    """Parse vários feeds; dedupe por título normalizado (primeira ocorrência vence)."""
    # Compile once for the whole batch (not per title / per feed).
    rules = compile_keywords(keywords_cfg) if keywords_cfg is not None else None
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source, payload in feeds:
        # Inline parse using shared compiled rules (avoid recompile per feed).
        parsed = feedparser.parse(payload)
        for entry in parsed.entries:
            title = str(entry.get("title", "")).strip()
            if not title:
                continue
            published = _entry_published_utc(entry)
            if published is None:
                continue
            link = str(entry.get("link", "")).strip() or MISSING
            tags: list[str] = []
            if rules is not None:
                tags = _match_with_rules(title, rules)
                if apply_gold_filter and not tags:
                    continue
            key = normalize_title(title)
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "source": source,
                    "title": title,
                    "url": link,
                    "published_at_utc": published,
                    "tags": tags,
                    "normalized_title": key,
                }
            )
    return out
