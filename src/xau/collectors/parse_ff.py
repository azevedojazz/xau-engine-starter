"""Parser puro do JSON faireconomy / Forex Factory (``ff_calendar_thisweek``).

Regras (brief §7 + critério 27):
- ``date`` ISO com o **offset do próprio timestamp** → ``time_utc`` aware UTC.
- ``time_brt`` string com offset fixo ``-03:00`` (BRT informativo).
- ``event_key = sha1(currency|title|time_utc_iso)`` onde ``time_utc_iso`` termina em ``Z``.
- ``forecast`` / ``previous`` vazios → ``\"missing\"``; ``actual`` sempre ``\"missing\"``.
- Dedupe de duplicatas exatas (mesmo event_key).

decisao_de_projeto — datas especiais:
- ``Tentative`` no campo date (ou impact/title marcando tentativo): se houver
  timestamp parseável, **mantém** o evento com ``flags=["tentative"]``; senão descarta.
- ``All Day`` / horários sem instante: **descarta** (sem ``time_utc`` confiável).
- Eventos malformados invalidam o lote inteiro.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from xau.calc.types import MISSING

_IMPACTS = {name.lower(): name for name in ("Low", "Medium", "High", "Holiday")}
_IMPACTS["non-economic"] = "Low"
_BRT = timezone(timedelta(hours=-3))
_ALL_DAY_RE = re.compile(r"^\s*all\s*day\s*$", re.IGNORECASE)
_TENTATIVE_RE = re.compile(r"tentative", re.IGNORECASE)


def _as_missing(value: Any) -> str:
    if value is None:
        return MISSING
    text = str(value).strip()
    if text == "" or text.lower() == "null":
        return MISSING
    return text


def _format_utc_z(dt: datetime) -> str:
    aware = dt.astimezone(UTC)
    return aware.strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_brt(dt: datetime) -> str:
    local = dt.astimezone(_BRT)
    return local.strftime("%Y-%m-%dT%H:%M:%S-03:00")


def _event_key(currency: str, title: str, time_utc: datetime) -> str:
    payload = f"{currency}|{title}|{_format_utc_z(time_utc)}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _parse_ff_date(raw: str) -> tuple[datetime | None, list[str]]:
    """Parse FF date string. Returns (utc_dt or None, flags)."""
    flags: list[str] = []
    text = raw.strip()
    if _ALL_DAY_RE.fullmatch(text) or _TENTATIVE_RE.fullmatch(text):
        return None, flags
    if "T" not in text and len(text) <= 10:
        date.fromisoformat(text)  # Apenas datas válidas sem horário são descartadas.
        return None, flags

    tentative = bool(_TENTATIVE_RE.search(text))
    # Strip trailing Tentative marker if glued somehow.
    cleaned = re.sub(r"\s*\(tentative\)\s*", "", text, flags=re.IGNORECASE).strip()
    cleaned = _TENTATIVE_RE.sub("", cleaned).strip() or text

    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        raise ValueError("calendar timestamp requires an offset")

    if tentative:
        flags.append("tentative")
    return dt.astimezone(UTC), flags


def parse_ff_event(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    """A consulta individual também devolve None para eventos inválidos."""
    try:
        return _validated_event(raw)
    except (ValueError, OverflowError):
        return None


def _validated_event(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    title = raw.get("title")
    currency = raw.get("country", raw.get("currency"))
    impact = raw.get("impact")
    date_str = raw.get("date")
    if not isinstance(title, str) or not isinstance(currency, str):
        raise ValueError("invalid calendar title or currency")
    if not isinstance(date_str, str):
        raise ValueError("invalid calendar date")
    time_utc, flags = _parse_ff_date(date_str)
    if not isinstance(impact, str):
        raise ValueError("invalid calendar impact")
    title, currency = title.strip(), currency.strip().upper()
    tentative = _TENTATIVE_RE.search(impact) or _TENTATIVE_RE.search(title)
    impact = _IMPACTS.get(re.sub(r"(?i)\(tentative\)|\btentative\b", "", impact).strip().lower())
    if not impact or not 1 <= len(title) <= 255 or not 1 <= len(currency) <= 16:
        raise ValueError("invalid calendar fields")
    for field in ("forecast", "previous"):
        value = raw.get(field)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, float))):
            raise ValueError("invalid calendar optional field")
        if value is not None and len(str(value)) > 64:
            raise ValueError("calendar optional field too long")
    forecast, previous = _as_missing(raw.get("forecast")), _as_missing(raw.get("previous"))
    if time_utc is None:
        return None

    if tentative and "tentative" not in flags:
        flags.append("tentative")

    return {
        "event_key": _event_key(currency, title, time_utc),
        "title": title,
        "currency": currency,
        "impact": impact,
        "time_utc": time_utc,
        "time_utc_iso": _format_utc_z(time_utc),
        "time_brt": _format_brt(time_utc),
        "forecast": forecast,
        "previous": previous,
        "actual": MISSING,
        "flags": flags,
    }


def parse_ff_calendar(payload: str | bytes | Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Parse o array JSON do FF; dedupe por ``event_key`` (primeira ocorrência vence)."""
    data = json.loads(payload) if isinstance(payload, (str, bytes)) else list(payload)
    if not isinstance(data, list):
        raise ValueError("ff calendar payload must be a JSON array")

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, Mapping):
            raise ValueError("invalid calendar row")
        try:
            parsed = _validated_event(item)
        except OverflowError as exc:
            raise ValueError("calendar date out of range") from exc
        if parsed is None:
            continue
        key = str(parsed["event_key"])
        if key in seen:
            continue
        seen.add(key)
        out.append(parsed)
    return out
