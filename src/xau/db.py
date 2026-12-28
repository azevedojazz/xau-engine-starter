"""Banco de dados: engine SQLAlchemy 2 (SQLite WAL ou PostgreSQL/psycopg) e helpers dual-dialect."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi import Request
from sqlalchemy import DateTime, Engine, create_engine, event, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Dialect, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator

MIGRATION_ADVISORY_LOCK_KEY = 842901731
PLAN_WRITE_ADVISORY_LOCK_KEY = 842901732
BOOTSTRAP_ADVISORY_LOCK_KEY = 842901733
CALENDAR_WRITE_ADVISORY_LOCK_KEY = 842901734
VERDICT_WRITE_ADVISORY_LOCK_KEY = 842901735
INGEST_WRITE_ADVISORY_LOCK_KEY = 842901736


class UTCDateTime(TypeDecorator[datetime]):
    """Datetime sempre aware em UTC na ida e na volta.

    Gravado como timestamp ingênuo em UTC (no SQLite ordena lexicograficamente); na leitura volta com
    `tzinfo=UTC`. Gravar datetime ingênuo é erro (bug de fuso aparece cedo).
    """

    impl = DateTime(timezone=False)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError("UTCDateTime expects datetime")
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("naive datetime cannot be stored; use timezone-aware UTC")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


def normalize_database_url(database_url: str) -> str:
    """Normaliza URLs PostgreSQL sem driver explícito para `postgresql+psycopg://`."""
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    return database_url


def dialect_name(bind_or_session: Session | Engine) -> str:
    """Nome do dialeto SQLAlchemy (`sqlite`, `postgresql`, etc.)."""
    if hasattr(bind_or_session, "get_bind"):
        return str(bind_or_session.get_bind().dialect.name)
    return str(bind_or_session.dialect.name)


def insert_ignore(session: Session, table: Any) -> Any:
    """Cria comando `INSERT` do dialeto ativo (com suporte a `on_conflict_do_nothing`)."""
    if dialect_name(session) == "postgresql":
        return pg_insert(table)
    return sqlite_insert(table)


def acquire_write_lock(session: Session, lock_key: int) -> None:
    """Serializa gravações concorrentes: `BEGIN IMMEDIATE` no SQLite ou advisory lock xact no PostgreSQL."""
    if dialect_name(session) == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
    else:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")


def _sqlite_on_connect(dbapi_conn: Any, _record: Any) -> None:
    cur = dbapi_conn.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.execute("PRAGMA synchronous=NORMAL")
    finally:
        cur.close()


def make_engine(database_url: str) -> Engine:
    url = make_url(normalize_database_url(database_url))
    kwargs: dict[str, Any] = {"future": True}
    backend = url.get_backend_name()
    if backend == "sqlite":
        db = url.database
        if db and db != ":memory:" and not db.startswith("file:"):
            Path(db).parent.mkdir(parents=True, exist_ok=True)
        kwargs["connect_args"] = {"check_same_thread": False}
    elif backend == "postgresql":
        kwargs.update(pool_size=3, max_overflow=5)
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = 1800
    engine = create_engine(url, **kwargs)
    if backend == "sqlite":
        event.listen(engine, "connect", _sqlite_on_connect)
    return engine


def _alembic_config(database_url: str) -> AlembicConfig:
    normalized = normalize_database_url(database_url)
    for base in (Path(__file__).resolve().parents[2], Path.cwd()):
        ini = base / "alembic.ini"
        scripts = base / "alembic"
        if ini.is_file() and scripts.is_dir():
            cfg = AlembicConfig(str(ini))
            cfg.set_main_option("script_location", str(scripts))
            cfg.set_main_option("sqlalchemy.url", normalized.replace("%", "%%"))
            cfg.attributes["configure_logger"] = False
            return cfg
    raise FileNotFoundError("alembic.ini and alembic/ directory not found")


def run_migrations(database_url: str) -> None:
    """Executa `alembic upgrade head` de forma idempotente (com advisory lock no PostgreSQL)."""
    cfg = _alembic_config(database_url)
    normalized = normalize_database_url(database_url)
    if make_url(normalized).get_backend_name() == "postgresql":
        engine = make_engine(normalized)
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_ADVISORY_LOCK_KEY})
                conn.commit()
                try:
                    cfg.attributes["connection"] = conn
                    command.upgrade(cfg, "head")
                finally:
                    conn.execute(
                        text("SELECT pg_advisory_unlock(:key)"),
                        {"key": MIGRATION_ADVISORY_LOCK_KEY},
                    )
                    conn.commit()
        finally:
            engine.dispose()
    else:
        command.upgrade(cfg, "head")


def make_sessionmaker(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def get_session(request: Request) -> Iterator[Session]:
    """Dependência FastAPI: uma sessão por requisição (commit explícito no endpoint)."""
    factory: sessionmaker[Session] = request.app.state.sessionmaker
    with factory() as session:
        yield session
