"""Leitura do calendário econômico persistido (brief §6.2 bloco `calendar`, §6.3) com corte `asof`.

Regra de replay: usa o **último snapshot com `fetched_at <= asof`** e, dele, só eventos com
`first_seen_at <= asof`. Nada do futuro entra.

`stale` (consistente com `asof`): o snapshot usado tem mais de 3× `FF_REFRESH_MINUTES` em `asof`, **ou** o
coletor marcou a fonte como desatualizada depois desse snapshot e até `asof`.

Escolhas (DECISÃO DE PROJETO, documentadas no README):
- `next_high_impact` = próximo evento `High` de **USD** (o motor do ouro é o dólar; é a mesma moeda que
  pesa no `news_risk`).
- `events_next_4h` / `events_last_2h` = eventos `High`/`Medium` de USD e das moedas de `other_high_currencies`
  de `config/event_risk.yaml`, em `(asof, asof+4h]` e `[asof-2h, asof]`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from xau.calc.event_risk import (
    EVENT_RISK_VERSION,
    CalendarEventRef,
    EventRiskParams,
    load_event_risk_params,
    news_risk_score,
)
from xau.calc.types import MISSING
from xau.collectors.ff_calendar import SNAPSHOT_SOURCE, SOURCE_STATUS_NAME
from xau.configfiles import load_yaml
from xau.models import CalendarEvent, CalendarSnapshot
from xau.services.source_status import latest_observation
from xau.settings import Settings, get_settings
from xau.timeutil import ensure_utc

IMPACT_RANK: dict[str, int] = {"Low": 1, "Medium": 2, "High": 3}


@dataclass(frozen=True, slots=True)
class CalendarView:
    snapshot: CalendarSnapshot | None
    events: list[CalendarEvent]
    stale: bool


def _or_missing(value: str | None) -> str:
    return value if value not in (None, "") else MISSING


def minutes_until(t: datetime, asof: datetime) -> int:
    """Minutos inteiros até `t`, arredondados (negativo = passado). Ex.: 16h48m53s → 1009 (brief §6.3)."""
    return round((t - asof).total_seconds() / 60)


def load_view(session: Session, asof: datetime, refresh_minutes: int) -> CalendarView:
    asof = ensure_utc(asof)
    snap = session.scalars(
        select(CalendarSnapshot)
        .where(CalendarSnapshot.fetched_at <= asof, CalendarSnapshot.source == SNAPSHOT_SOURCE)
        .order_by(CalendarSnapshot.fetched_at.desc(), CalendarSnapshot.id.desc())
        .limit(1)
    ).first()
    if snap is None:
        return CalendarView(snapshot=None, events=[], stale=True)
    events = list(
        session.scalars(
            select(CalendarEvent)
            .where(CalendarEvent.snapshot_id == snap.id, CalendarEvent.first_seen_at <= asof)
            .order_by(CalendarEvent.time_utc, CalendarEvent.currency, CalendarEvent.title)
        )
    )
    stale = asof - snap.fetched_at > 3 * timedelta(minutes=refresh_minutes)
    obs = latest_observation(session, SOURCE_STATUS_NAME, asof)
    if obs is not None and obs.stale and obs.observed_at >= snap.fetched_at:
        stale = True
    return CalendarView(snapshot=snap, events=events, stale=stale)


def source_block(view: CalendarView) -> dict[str, Any]:
    return {
        "name": SNAPSHOT_SOURCE,
        "fetched_utc": view.snapshot.fetched_at if view.snapshot is not None else MISSING,
        "stale": view.stale,
        "has_actuals": False,
    }


def event_out(ev: CalendarEvent, asof: datetime, *, full: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "event_key": ev.event_key,
        "title": ev.title,
        "currency": ev.currency,
        "impact": ev.impact,
        "time_utc": ev.time_utc,
        "minutes_until": minutes_until(ev.time_utc, asof),
        "forecast": _or_missing(ev.forecast),
        "previous": _or_missing(ev.previous),
        "actual": _or_missing(ev.actual),
    }
    if full:
        out["time_brt"] = ev.time_utc
        out["first_seen_utc"] = ev.first_seen_at
        flags = ev.raw.get("flags") if isinstance(ev.raw, dict) else None
        out["flags"] = sorted(str(f) for f in flags) if isinstance(flags, list) else []
    return out


def filter_events(
    events: Iterable[CalendarEvent],
    *,
    currencies: Sequence[str] | None,
    min_impact: str,
    start: datetime,
    end: datetime,
) -> list[CalendarEvent]:
    """Eventos com impacto ≥ `min_impact`, moeda em `currencies` (None = todas) e `start <= t <= end`."""
    rank = IMPACT_RANK[min_impact]
    curset = {c.upper() for c in currencies} if currencies is not None else None
    out: list[CalendarEvent] = []
    for ev in events:
        if IMPACT_RANK.get(ev.impact, 0) < rank:
            continue
        if curset is not None and ev.currency.upper() not in curset:
            continue
        if ev.time_utc < start or ev.time_utc > end:
            continue
        out.append(ev)
    return out


def event_risk_params(settings: Settings) -> EventRiskParams:
    return load_event_risk_params(load_yaml(settings.event_risk_config))


def calendar_facts(
    session: Session,
    asof: datetime,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Bloco `calendar` do dossiê (brief §6.2) no instante `asof`.

    Sem snapshot até `asof` → `next_high_impact`, `events_next_4h`, `events_last_2h` e
    `news_risk.score_1_5` = `"missing"`
    (não chutar risco sem dados). Sempre traz `source` (`fetched_utc`, `stale`, `has_actuals=false`).
    """
    settings = settings or get_settings()
    asof = ensure_utc(asof)
    params = event_risk_params(settings)
    view = load_view(session, asof, settings.ff_refresh_minutes)
    watch = ["USD", *params.other_high_currencies]

    upcoming_usd_high = filter_events(
        view.events, currencies=["USD"], min_impact="High", start=asof, end=asof + timedelta(days=31)
    )
    nxt: Any = event_out(upcoming_usd_high[0], asof, full=False) if upcoming_usd_high else MISSING
    if nxt != MISSING:
        nxt.pop("event_key")
        nxt.pop("impact")

    next_4h = [
        e
        for e in filter_events(
            view.events, currencies=watch, min_impact="Medium", start=asof, end=asof + timedelta(hours=4)
        )
        if e.time_utc > asof
    ]
    last_2h = filter_events(
        view.events, currencies=watch, min_impact="Medium", start=asof - timedelta(hours=2), end=asof
    )

    if view.snapshot is None:
        risk: dict[str, Any] = {
            "score_1_5": MISSING,
            "version": params.version or EVENT_RISK_VERSION,
            "reasons": ["calendar snapshot unavailable at asof"],
        }
    else:
        refs = [
            CalendarEventRef(currency=e.currency, impact=e.impact, time_utc=e.time_utc, title=e.title)
            for e in view.events
        ]
        risk = dict(news_risk_score(refs, asof, params))
        if view.stale:
            reasons = risk.get("reasons")
            risk["reasons"] = [*(reasons if isinstance(reasons, list) else []), "calendar source is stale"]

    # sem snapshot até `asof` não houve consulta: listas viram "missing" (lista vazia = "consultei e não há")
    consulted = view.snapshot is not None
    return {
        "next_high_impact": nxt,
        "events_next_4h": [event_out(e, asof, full=False) for e in next_4h] if consulted else MISSING,
        "events_last_2h": [event_out(e, asof, full=False) for e in last_2h] if consulted else MISSING,
        "news_risk": risk,
        "source": source_block(view),
    }
