"""Compatibilidade dual-dialect (SQLite / PostgreSQL) e config Cloud Run / Antigravity Apps."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from xau.db import (
    acquire_write_lock,
    insert_ignore,
    normalize_database_url,
)
from xau.main import create_app
from xau.models import DossierRow
from xau.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


def _render_alembic_sql(url: str, rev_range: str) -> str:
    buf = io.StringIO()
    cfg = Config(str(ROOT / "alembic.ini"), stdout=buf)
    cfg.output_buffer = buf
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, rev_range, sql=True) if ":" not in rev_range or rev_range.endswith(
        "head"
    ) else command.downgrade(cfg, rev_range, sql=True)
    return buf.getvalue()


def test_normalize_database_url() -> None:
    assert (
        normalize_database_url("postgres://u:p@db.local:5432/xau")
        == "postgresql+psycopg://u:p@db.local:5432/xau"
    )
    assert (
        normalize_database_url("postgresql://u:p@db.local:5432/xau")
        == "postgresql+psycopg://u:p@db.local:5432/xau"
    )
    assert (
        normalize_database_url("postgresql+psycopg://u:p@db.local:5432/xau")
        == "postgresql+psycopg://u:p@db.local:5432/xau"
    )
    assert normalize_database_url("sqlite:///./data/xau.db") == "sqlite:///./data/xau.db"


def test_alembic_offline_sql_postgresql_upgrade_and_downgrade() -> None:
    up_sql = _render_alembic_sql("postgresql://user:pass@localhost/xau", "head")
    assert "LANGUAGE plpgsql" in up_sql
    assert "IS DISTINCT FROM" in up_sql
    assert "NEW.answers_json::text IS DISTINCT FROM OLD.answers_json::text" in up_sql
    assert "NEW.override_rules::text IS DISTINCT FROM OLD.override_rules::text" in up_sql
    assert "NEW.request_json::text IS DISTINCT FROM OLD.request_json::text" in up_sql
    assert "GREATEST(COALESCE(" in up_sql
    assert "EXECUTE FUNCTION xau_abort_append_only()" in up_sql
    assert "EXECUTE FUNCTION xau_observe_source_status()" in up_sql
    assert "RAISE(ABORT" not in up_sql
    assert "max(coalesce(" not in up_sql.lower()

    down_sql = _render_alembic_sql("postgresql://user:pass@localhost/xau", "head:base")
    assert "%%" not in up_sql + down_sql
    assert "DROP TRIGGER IF EXISTS dossiers_no_modify ON dossiers" in down_sql
    assert "DROP TRIGGER IF EXISTS verdicts_immutable ON verdicts" in down_sql
    assert "DROP TRIGGER IF EXISTS verdicts_no_delete ON verdicts" in down_sql
    assert "DROP TRIGGER IF EXISTS source_status_observe ON source_status" in down_sql
    assert "DROP FUNCTION IF EXISTS xau_abort_append_only()" in down_sql
    assert "DROP FUNCTION IF EXISTS xau_verdicts_immutable()" in down_sql
    assert "DROP FUNCTION IF EXISTS xau_observe_source_status()" in down_sql


def test_insert_ignore_and_write_lock_dispatch() -> None:
    pg_session = MagicMock(spec=Session)
    pg_session.get_bind.return_value.dialect.name = "postgresql"
    stmt_pg = insert_ignore(pg_session, DossierRow).on_conflict_do_nothing(
        index_elements=[DossierRow.dossier_id]
    )
    compiled_pg = str(stmt_pg.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (dossier_id) DO NOTHING" in compiled_pg

    sq_session = MagicMock(spec=Session)
    sq_session.get_bind.return_value.dialect.name = "sqlite"
    stmt_sq = insert_ignore(sq_session, DossierRow).on_conflict_do_nothing(
        index_elements=[DossierRow.dossier_id]
    )
    compiled_sq = str(stmt_sq.compile(dialect=sqlite.dialect()))
    assert "ON CONFLICT (dossier_id) DO NOTHING" in compiled_sq

    acquire_write_lock(pg_session, 12345)
    pg_session.execute.assert_called_once()
    args, _ = pg_session.execute.call_args
    assert "pg_advisory_xact_lock" in str(args[0])
    assert args[1] == {"key": 12345}

    acquire_write_lock(sq_session, 12345)
    sq_session.connection.return_value.exec_driver_sql.assert_called_once_with("BEGIN IMMEDIATE")


def test_create_app_auto_migrate_idempotent(tmp_path: Path) -> None:
    db_file = tmp_path / "fresh.db"
    settings = Settings(
        app_env="test",
        auto_migrate=True,
        database_url=f"sqlite:///{db_file.as_posix()}",
        api_key_hash_iterations=1000,
        xau_verdicts_key=SecretStr("v_key_0123456789abcdef"),
        xau_ingest_key=SecretStr("i_key_0123456789abcdef"),
        xau_admin_key=SecretStr("a_key_0123456789abcdef"),
        scheduler_enabled=False,
    )
    app1 = create_app(settings)
    app2 = create_app(settings)
    try:
        from sqlalchemy import inspect

        tables = set(inspect(app2.state.engine).get_table_names())
        assert {
            "api_keys",
            "bars",
            "quotes",
            "dossiers",
            "verdicts",
            "fimathe_plans",
            "fimathe_plan_events",
            "calendar_snapshots",
            "calendar_events",
            "news_items",
            "source_status",
            "source_status_observations",
            "scheduler_locks",
        }.issubset(tables)
        assert app2.state.keystore.authenticate("v_key_0123456789abcdef") is not None
        assert app2.state.keystore.authenticate("i_key_0123456789abcdef") is not None
        assert app2.state.keystore.authenticate("a_key_0123456789abcdef") is not None
        from sqlalchemy import func, select

        from xau.models import ApiKey

        with app2.state.sessionmaker() as s:
            assert s.scalar(select(func.count()).select_from(ApiKey)) == 3
    finally:
        app1.state.engine.dispose()
        app2.state.engine.dispose()


def test_settings_cloud_run_ports_tokens_and_redaction() -> None:
    s = Settings(
        app_env="test",
        api_port=8000,
        port=9090,
        xau_verdicts_key=SecretStr("verdicts_secret_value_123"),
        xau_ingest_key=SecretStr("ingest_secret_value_123"),
        xau_admin_key=SecretStr("admin_secret_value_123"),
        oanda_api_token=SecretStr("oanda_primary_token_123"),
        oanda_token=SecretStr("oanda_legacy_token_123"),
    )
    assert s.effective_port == 9090
    assert s.effective_oanda_token == "oanda_primary_token_123"
    specs = s.bootstrap_specs() or ""
    assert "verdicts:verdicts_secret_value_123" in specs
    assert "ingest:ingest_secret_value_123" in specs
    assert "admin:admin_secret_value_123" in specs
    secrets = s.secret_values()
    assert "verdicts_secret_value_123" in secrets
    assert "ingest_secret_value_123" in secrets
    assert "admin_secret_value_123" in secrets
    assert "oanda_primary_token_123" in secrets

    legacy = Settings(app_env="test", oanda_token=SecretStr("oanda_legacy_token_456"))
    assert legacy.effective_port == 8000
    assert legacy.effective_oanda_token == "oanda_legacy_token_456"
    assert legacy.auto_migrate_on is False
    assert Settings(app_env="prod").auto_migrate_on is True
