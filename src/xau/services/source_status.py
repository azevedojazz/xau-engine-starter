"""Registro de saúde das fontes (`source_status`) e regra de `stale` (brief §6.1).

`stale` = sem sucesso há mais que 3× o intervalo da fonte. Preço (M15): mais de `PRICE_STALE_MINUTES` (20)
minutos **de mercado aberto** sem sucesso; fora do horário de mercado o preço não fica `stale` (o relógio
"para"). Uma fonte nunca vista, ou marcada `stale` pelo coletor, é `stale`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from xau.db import insert_ignore
from xau.models import SourceStatus, SourceStatusObservation
from xau.settings import Settings
from xau.timeutil import ensure_utc, market_open_seconds_between

MAX_ERROR_LEN = 300


@dataclass(frozen=True, slots=True)
class SourceRule:
    interval: timedelta
    market_hours_only: bool = False
    # limite explícito (preço); senão 3 × interval
    stale_after: timedelta | None = None

    @property
    def threshold(self) -> timedelta:
        return self.stale_after if self.stale_after is not None else 3 * self.interval


def _get_or_create(session: Session, source: str) -> SourceStatus:
    session.execute(
        insert_ignore(session, SourceStatus)
        .values(source=source, stale=False)
        .on_conflict_do_nothing(index_elements=[SourceStatus.source])
    )
    return session.get_one(SourceStatus, source, with_for_update=True, populate_existing=True)


def mark_ok(session: Session, source: str, now: datetime, items: int, latency_ms: int) -> None:
    row = _get_or_create(session, source)
    if row.last_ok_at is not None and now < row.last_ok_at:
        return
    row.last_ok_at = now
    row.items_last_run = items
    row.latency_ms = latency_ms
    row.stale = False


def mark_error(session: Session, source: str, now: datetime, error: str, *, stale: bool = False) -> None:
    """Registra erro. `error` deve ser uma descrição curta, **sem** URL com chave nem segredo."""
    row = _get_or_create(session, source)
    row.last_error_at = now
    row.last_error = error[:MAX_ERROR_LEN]
    if stale:
        row.stale = True


def is_stale(row: SourceStatus | SourceStatusObservation | None, rule: SourceRule, now: datetime) -> bool:
    if row is None or row.last_ok_at is None:
        return True
    if row.stale:
        return True
    threshold = rule.threshold.total_seconds()
    if rule.market_hours_only:
        return market_open_seconds_between(row.last_ok_at, now, cap_s=threshold) > threshold
    return (now - row.last_ok_at).total_seconds() > threshold


def source_rules(settings: Settings) -> dict[str, SourceRule]:
    """Inclui as fontes conhecidas antes da primeira consulta."""
    return {
        f"price.{settings.price_source_primary}": SourceRule(
            interval=timedelta(minutes=15),
            market_hours_only=True,
            stale_after=timedelta(minutes=settings.price_stale_minutes),
        ),
        "calendar.ff": SourceRule(interval=timedelta(minutes=settings.ff_refresh_minutes)),
        "news.rss": SourceRule(interval=timedelta(minutes=settings.rss_refresh_minutes)),
        "news.alphavantage": SourceRule(interval=timedelta(minutes=90)),
        "macro.fred": SourceRule(interval=timedelta(days=1)),
    }


_DEFAULT_RULE = SourceRule(interval=timedelta(minutes=60))


def rule_for(name: str, known: dict[str, SourceRule], settings: Settings) -> SourceRule:
    if name in known:
        return known[name]
    if name.startswith("quote."):
        return SourceRule(
            interval=timedelta(minutes=1),
            market_hours_only=True,
            stale_after=timedelta(seconds=settings.quote_max_age_s),
        )
    if name.startswith("price."):
        return known[f"price.{settings.price_source_primary}"]
    return _DEFAULT_RULE


def latest_observation(session: Session, source: str, asof: datetime) -> SourceStatusObservation | None:
    obs = SourceStatusObservation
    return session.scalar(
        select(obs)
        .where(obs.source == source, obs.observed_at <= ensure_utc(asof))
        .order_by(obs.observed_at.desc(), obs.id.desc())
        .limit(1)
    )


def stale_sources_at(session: Session, settings: Settings, asof: datetime) -> list[str]:
    """Aplica a mesma regra de /health ao último estado conhecido em `asof`."""
    observation = SourceStatusObservation
    latest_id = (
        select(observation.id)
        .where(observation.source == SourceStatus.source, observation.observed_at <= asof)
        .order_by(observation.observed_at.desc(), observation.id.desc())
        .limit(1)
        .correlate(SourceStatus)
        .scalar_subquery()
    )
    stmt = select(observation).select_from(SourceStatus).join(observation, observation.id == latest_id)
    rows = {row.source: row for row in session.scalars(stmt)}
    known = source_rules(settings)
    return [
        name
        for name in sorted(known.keys() | rows.keys())
        if is_stale(rows.get(name), rule_for(name, known, settings), asof)
    ]
