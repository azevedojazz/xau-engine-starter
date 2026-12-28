"""Modelos ORM (brief §5) + `api_keys` e `quotes`.

Tabelas **append-only** (a migração cria triggers no SQLite que abortam UPDATE/DELETE):
- `dossiers`, `fimathe_plans`, `fimathe_plan_events`, `calendar_snapshots`, `calendar_events`;
- `verdicts`: só os campos de resultado real do Vision (`executed`, `fill_price`, `close_price`, `closed_at`,
  `manual_result_r`) podem mudar; correção = novo veredito com `supersedes`. DELETE é proibido.

O status atual de um plano Fimathe é o do evento mais recente em `fimathe_plan_events`; a coluna
`fimathe_plans.status` guarda só o status na criação.

Todas as datas são `UTCDateTime` (aware UTC). Colunas anuláveis existem no banco, mas a API nunca devolve
`null`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from xau.db import Base, UTCDateTime

APPEND_ONLY_TABLES: tuple[str, ...] = (
    "dossiers",
    "fimathe_plans",
    "fimathe_plan_events",
    "calendar_snapshots",
    "calendar_events",
)
VERDICT_MUTABLE_COLUMNS: tuple[str, ...] = (
    "executed",
    "fill_price",
    "close_price",
    "closed_at",
    "manual_result_r",
)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key_hash: Mapped[str] = mapped_column(String(255), unique=True)
    scope: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class BarRow(Base):
    __tablename__ = "bars"

    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    tf: Mapped[str] = mapped_column(String(4), primary_key=True)
    open_time_utc: Mapped[datetime] = mapped_column(UTCDateTime(), primary_key=True)
    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    o: Mapped[float] = mapped_column(Float)
    h: Mapped[float] = mapped_column(Float)
    l: Mapped[float] = mapped_column(Float)  # noqa: E741
    c: Mapped[float] = mapped_column(Float)
    tick_volume: Mapped[int] = mapped_column(Integer, default=0)
    spread_points: Mapped[int | None] = mapped_column(Integer, nullable=True)
    server_offset_min: Mapped[int] = mapped_column(Integer)
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime())


class QuoteRow(Base):
    """Histórico curto de bid/ask (6.8b). Não é append-only: entradas antigas são podadas."""

    __tablename__ = "quotes"
    __table_args__ = (
        UniqueConstraint("symbol", "source", "time_utc", name="uq_quotes_symbol_source_time"),
        Index("ix_quotes_symbol_time", "symbol", "time_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(32))
    time_utc: Mapped[datetime] = mapped_column(UTCDateTime())
    bid: Mapped[float] = mapped_column(Float)
    ask: Mapped[float] = mapped_column(Float)
    server_offset_min: Mapped[int] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime())


class CalendarSnapshot(Base):
    __tablename__ = "calendar_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    source: Mapped[str] = mapped_column(String(32))
    payload_hash: Mapped[str] = mapped_column(String(64))


class CalendarEvent(Base):
    """Um registro por (evento, snapshot): o histórico de revisões fica preservado."""

    __tablename__ = "calendar_events"
    __table_args__ = (
        UniqueConstraint("event_key", "snapshot_id", name="uq_calendar_events_key_snapshot"),
        Index("ix_calendar_events_time", "time_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(40), index=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("calendar_snapshots.id"))
    title: Mapped[str] = mapped_column(String(255))
    currency: Mapped[str] = mapped_column(String(8))
    impact: Mapped[str] = mapped_column(String(16))
    time_utc: Mapped[datetime] = mapped_column(UTCDateTime())
    forecast: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actual: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime())
    raw: Mapped[dict[str, Any]] = mapped_column(JSON)


class NewsItem(Base):
    __tablename__ = "news_items"
    __table_args__ = (Index("ix_news_items_title_hash_published", "title_hash", "published_at_utc"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(Text)
    title_hash: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(Text)
    published_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime())
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    sentiment_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON)


class MacroPoint(Base):
    __tablename__ = "macro_points"
    __table_args__ = (UniqueConstraint("series_id", "obs_date", name="uq_macro_points_series_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[str] = mapped_column(String(32))
    obs_date: Mapped[date] = mapped_column(Date)
    value: Mapped[float] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime())
    release_lag_note: Mapped[str | None] = mapped_column(String(255), nullable=True)


class CotPoint(Base):
    __tablename__ = "cot_points"
    __table_args__ = (UniqueConstraint("report_date", "market", name="uq_cot_points_date_market"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_date: Mapped[date] = mapped_column(Date)
    market: Mapped[str] = mapped_column(String(32))
    mm_long: Mapped[int] = mapped_column(Integer)
    mm_short: Mapped[int] = mapped_column(Integer)
    open_interest: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime())


class DossierRow(Base):
    """Append-only."""

    __tablename__ = "dossiers"

    dossier_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    asof_utc: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())


class VerdictRow(Base):
    """Append-only (exceto os campos de resultado real, ver `VERDICT_MUTABLE_COLUMNS`)."""

    __tablename__ = "verdicts"

    verdict_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    dossier_id: Mapped[str] = mapped_column(ForeignKey("dossiers.dossier_id"))
    answers_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    gate_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    gate_version: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(16), index=True)
    side: Mapped[str | None] = mapped_column(String(8), nullable=True)
    entry: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop: Mapped[float | None] = mapped_column(Float, nullable=True)
    target: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    supersedes: Mapped[str | None] = mapped_column(ForeignKey("verdicts.verdict_id"), nullable=True)
    # migração 0002 (fatia E): imutáveis como as colunas acima
    dossier_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_label: Mapped[str | None] = mapped_column(String(8), nullable=True)
    override: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    override_rules: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    request_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    executed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    manual_result_r: Mapped[float | None] = mapped_column(Float, nullable=True)


class FimathePlan(Base):
    """Append-only. Status atual = último `FimathePlanEvent`."""

    __tablename__ = "fimathe_plans"

    plan_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    symbol: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(8))
    cr_mode: Mapped[str] = mapped_column(String(24))
    cr_tf: Mapped[str] = mapped_column(String(4))
    cr_price_basis: Mapped[str] = mapped_column(String(8))
    cr_high: Mapped[float] = mapped_column(Float)
    cr_low: Mapped[float] = mapped_column(Float)
    cr_start_utc: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    cr_candles: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    valid_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_from: Mapped[str | None] = mapped_column(String(255), nullable=True)
    geometry_mode: Mapped[str] = mapped_column(String(32))
    entry_trigger_mode: Mapped[str] = mapped_column(String(48))
    params_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class FimathePlanEvent(Base):
    """Append-only: criação, `superseded`, `closed` (com motivo)."""

    __tablename__ = "fimathe_plan_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("fimathe_plans.plan_id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    related_plan_id: Mapped[str | None] = mapped_column(ForeignKey("fimathe_plans.plan_id"), nullable=True)


class Outcome(Base):
    __tablename__ = "outcomes"

    verdict_id: Mapped[str] = mapped_column(ForeignKey("verdicts.verdict_id"), primary_key=True)
    horizon_h: Mapped[int] = mapped_column(Integer, primary_key=True)
    labeled_at: Mapped[datetime] = mapped_column(UTCDateTime())
    mfe_atr: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_atr: Mapped[float | None] = mapped_column(Float, nullable=True)
    hit_t1_first: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    hit_t2_first: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    hit_stop_first: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    r_multiple: Mapped[float | None] = mapped_column(Float, nullable=True)
    green: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    green_t2: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class SourceStatus(Base):
    __tablename__ = "source_status"

    source: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    items_last_run: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)


class SchedulerLock(Base):
    """Trava simples com prazo (lease) para haver um só scheduler coletando por banco (migração 0002)."""

    __tablename__ = "scheduler_locks"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner: Mapped[str] = mapped_column(String(128))
    acquired_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class SourceStatusObservation(Base):
    """Histórico dos campos usados para medir a saúde de uma fonte no replay."""

    __tablename__ = "source_status_observations"
    __table_args__ = (Index("ix_source_status_observation", "source", "observed_at", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    stale: Mapped[bool] = mapped_column(Boolean)
