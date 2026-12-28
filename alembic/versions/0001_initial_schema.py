"""initial schema: todas as tabelas da secao 5 do brief + api_keys + quotes.

Tabelas append-only recebem triggers que abortam UPDATE/DELETE (ver xau.models).

Revision ID: 0001
Revises:
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from xau.db import UTCDateTime

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Cópia congelada (migrações não importam constantes que podem mudar depois).
APPEND_ONLY_TABLES = (
    "dossiers",
    "fimathe_plans",
    "fimathe_plan_events",
    "calendar_snapshots",
    "calendar_events",
)
VERDICT_MUTABLE_COLUMNS = ("executed", "fill_price", "close_price", "closed_at", "manual_result_r")


_BASE_IMMUTABLE = (
    "verdict_id",
    "created_at",
    "dossier_id",
    "answers_json",
    "gate_json",
    "gate_version",
    "action",
    "side",
    "entry",
    "stop",
    "target",
    "notes",
    "supersedes",
)
_JSON_COLUMNS = frozenset({"answers_json", "gate_json"})


def _is_postgresql() -> bool:
    return op.get_context().dialect.name == "postgresql"


def _pg_immutable_condition(columns: Sequence[str]) -> str:
    parts = []
    for col in columns:
        if col in _JSON_COLUMNS:
            parts.append(f"NEW.{col}::text IS DISTINCT FROM OLD.{col}::text")
        else:
            parts.append(f"NEW.{col} IS DISTINCT FROM OLD.{col}")
    return " OR ".join(parts)


def _create_append_only_triggers() -> None:
    assert not set(_BASE_IMMUTABLE) & set(VERDICT_MUTABLE_COLUMNS)
    if _is_postgresql():
        op.execute(
            """
            CREATE OR REPLACE FUNCTION xau_abort_append_only()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION USING MESSAGE = TG_TABLE_NAME || ' is append-only';
            END;
            $$
            """
        )
        for table in APPEND_ONLY_TABLES:
            op.execute(
                f"CREATE TRIGGER {table}_no_modify BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION xau_abort_append_only()"
            )
        cond = _pg_immutable_condition(_BASE_IMMUTABLE)
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION xau_verdicts_immutable()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF {cond} THEN
                    RAISE EXCEPTION 'verdicts are append-only';
                END IF;
                RETURN NEW;
            END;
            $$
            """
        )
        op.execute(
            "CREATE TRIGGER verdicts_immutable BEFORE UPDATE ON verdicts "
            "FOR EACH ROW EXECUTE FUNCTION xau_verdicts_immutable()"
        )
        op.execute(
            "CREATE TRIGGER verdicts_no_delete BEFORE DELETE ON verdicts "
            "FOR EACH ROW EXECUTE FUNCTION xau_abort_append_only()"
        )
        return

    for table in APPEND_ONLY_TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
        )
    cond = " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in _BASE_IMMUTABLE)
    op.execute(
        "CREATE TRIGGER verdicts_immutable BEFORE UPDATE ON verdicts "
        f"WHEN {cond} BEGIN SELECT RAISE(ABORT, 'verdicts are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER verdicts_no_delete BEFORE DELETE ON verdicts "
        "BEGIN SELECT RAISE(ABORT, 'verdicts are append-only'); END"
    )


def _drop_append_only_triggers() -> None:
    if _is_postgresql():
        for table in APPEND_ONLY_TABLES:
            op.execute(f"DROP TRIGGER IF EXISTS {table}_no_modify ON {table}")
        op.execute("DROP TRIGGER IF EXISTS verdicts_immutable ON verdicts")
        op.execute("DROP TRIGGER IF EXISTS verdicts_no_delete ON verdicts")
        op.execute("DROP FUNCTION IF EXISTS xau_verdicts_immutable()")
        op.execute("DROP FUNCTION IF EXISTS xau_abort_append_only()")
        return

    for table in APPEND_ONLY_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_no_update")
        op.execute(f"DROP TRIGGER IF EXISTS {table}_no_delete")
    op.execute("DROP TRIGGER IF EXISTS verdicts_immutable")
    op.execute("DROP TRIGGER IF EXISTS verdicts_no_delete")


def upgrade() -> None:
    op.create_table(
        "api_keys",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key_hash", sa.String(length=255), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=True),
        sa.Column("last_used_at", UTCDateTime(), nullable=True),
        sa.Column("revoked_at", UTCDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash"),
    )
    op.create_table(
        "bars",
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("tf", sa.String(length=4), nullable=False),
        sa.Column("open_time_utc", UTCDateTime(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("o", sa.Float(), nullable=False),
        sa.Column("h", sa.Float(), nullable=False),
        sa.Column("l", sa.Float(), nullable=False),
        sa.Column("c", sa.Float(), nullable=False),
        sa.Column("tick_volume", sa.Integer(), nullable=False),
        sa.Column("spread_points", sa.Integer(), nullable=True),
        sa.Column("server_offset_min", sa.Integer(), nullable=False),
        sa.Column("ingested_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("symbol", "tf", "open_time_utc", "source"),
    )
    op.create_table(
        "calendar_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("fetched_at", UTCDateTime(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("calendar_snapshots", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_calendar_snapshots_fetched_at"), ["fetched_at"], unique=False)

    op.create_table(
        "cot_points",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("market", sa.String(length=32), nullable=False),
        sa.Column("mm_long", sa.Integer(), nullable=False),
        sa.Column("mm_short", sa.Integer(), nullable=False),
        sa.Column("open_interest", sa.Integer(), nullable=False),
        sa.Column("fetched_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("report_date", "market", name="uq_cot_points_date_market"),
    )
    op.create_table(
        "dossiers",
        sa.Column("dossier_id", sa.String(length=96), nullable=False),
        sa.Column("asof_utc", UTCDateTime(), nullable=False),
        sa.Column("params_json", sa.JSON(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("dossier_id"),
    )
    with op.batch_alter_table("dossiers", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_dossiers_asof_utc"), ["asof_utc"], unique=False)

    op.create_table(
        "fimathe_plans",
        sa.Column("plan_id", sa.String(length=32), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("cr_mode", sa.String(length=24), nullable=False),
        sa.Column("cr_tf", sa.String(length=4), nullable=False),
        sa.Column("cr_price_basis", sa.String(length=8), nullable=False),
        sa.Column("cr_high", sa.Float(), nullable=False),
        sa.Column("cr_low", sa.Float(), nullable=False),
        sa.Column("cr_start_utc", UTCDateTime(), nullable=True),
        sa.Column("cr_candles", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("valid_until", UTCDateTime(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_from", sa.String(length=255), nullable=True),
        sa.Column("geometry_mode", sa.String(length=32), nullable=False),
        sa.Column("entry_trigger_mode", sa.String(length=48), nullable=False),
        sa.Column("params_snapshot_json", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("plan_id"),
    )
    with op.batch_alter_table("fimathe_plans", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_fimathe_plans_created_at"), ["created_at"], unique=False)

    op.create_table(
        "macro_points",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("series_id", sa.String(length=32), nullable=False),
        sa.Column("obs_date", sa.Date(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("fetched_at", UTCDateTime(), nullable=False),
        sa.Column("release_lag_note", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("series_id", "obs_date", name="uq_macro_points_series_date"),
    )
    op.create_table(
        "news_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_hash", sa.String(length=40), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("published_at_utc", UTCDateTime(), nullable=False),
        sa.Column("first_seen_at", UTCDateTime(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("sentiment_score", sa.Float(), nullable=True),
        sa.Column("sentiment_label", sa.String(length=32), nullable=True),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("news_items", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_news_items_published_at_utc"), ["published_at_utc"], unique=False
        )
        batch_op.create_index(
            "ix_news_items_title_hash_published", ["title_hash", "published_at_utc"], unique=False
        )

    op.create_table(
        "quotes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("time_utc", UTCDateTime(), nullable=False),
        sa.Column("bid", sa.Float(), nullable=False),
        sa.Column("ask", sa.Float(), nullable=False),
        sa.Column("server_offset_min", sa.Integer(), nullable=False),
        sa.Column("received_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("symbol", "source", "time_utc", name="uq_quotes_symbol_source_time"),
    )
    with op.batch_alter_table("quotes", schema=None) as batch_op:
        batch_op.create_index("ix_quotes_symbol_time", ["symbol", "time_utc"], unique=False)

    op.create_table(
        "source_status",
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("last_ok_at", UTCDateTime(), nullable=True),
        sa.Column("last_error_at", UTCDateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("items_last_run", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("stale", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("source"),
    )
    op.create_table(
        "calendar_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_key", sa.String(length=40), nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("impact", sa.String(length=16), nullable=False),
        sa.Column("time_utc", UTCDateTime(), nullable=False),
        sa.Column("forecast", sa.String(length=64), nullable=True),
        sa.Column("previous", sa.String(length=64), nullable=True),
        sa.Column("actual", sa.String(length=64), nullable=True),
        sa.Column("first_seen_at", UTCDateTime(), nullable=False),
        sa.Column("last_seen_at", UTCDateTime(), nullable=False),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["calendar_snapshots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_key", "snapshot_id", name="uq_calendar_events_key_snapshot"),
    )
    with op.batch_alter_table("calendar_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_calendar_events_event_key"), ["event_key"], unique=False)
        batch_op.create_index("ix_calendar_events_time", ["time_utc"], unique=False)

    op.create_table(
        "fimathe_plan_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("plan_id", sa.String(length=32), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=True),
        sa.Column("related_plan_id", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["fimathe_plans.plan_id"],
        ),
        sa.ForeignKeyConstraint(
            ["related_plan_id"],
            ["fimathe_plans.plan_id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("fimathe_plan_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_fimathe_plan_events_plan_id"), ["plan_id"], unique=False)

    op.create_table(
        "verdicts",
        sa.Column("verdict_id", sa.String(length=32), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("dossier_id", sa.String(length=96), nullable=False),
        sa.Column("answers_json", sa.JSON(), nullable=False),
        sa.Column("gate_json", sa.JSON(), nullable=False),
        sa.Column("gate_version", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=True),
        sa.Column("entry", sa.Float(), nullable=True),
        sa.Column("stop", sa.Float(), nullable=True),
        sa.Column("target", sa.Float(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("supersedes", sa.String(length=32), nullable=True),
        sa.Column("executed", sa.Boolean(), nullable=True),
        sa.Column("fill_price", sa.Float(), nullable=True),
        sa.Column("close_price", sa.Float(), nullable=True),
        sa.Column("closed_at", UTCDateTime(), nullable=True),
        sa.Column("manual_result_r", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(
            ["dossier_id"],
            ["dossiers.dossier_id"],
        ),
        sa.ForeignKeyConstraint(
            ["supersedes"],
            ["verdicts.verdict_id"],
        ),
        sa.PrimaryKeyConstraint("verdict_id"),
    )
    with op.batch_alter_table("verdicts", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_verdicts_action"), ["action"], unique=False)
        batch_op.create_index(batch_op.f("ix_verdicts_created_at"), ["created_at"], unique=False)

    op.create_table(
        "outcomes",
        sa.Column("verdict_id", sa.String(length=32), nullable=False),
        sa.Column("horizon_h", sa.Integer(), nullable=False),
        sa.Column("labeled_at", UTCDateTime(), nullable=False),
        sa.Column("mfe_atr", sa.Float(), nullable=True),
        sa.Column("mae_atr", sa.Float(), nullable=True),
        sa.Column("hit_t1_first", sa.Boolean(), nullable=True),
        sa.Column("hit_t2_first", sa.Boolean(), nullable=True),
        sa.Column("hit_stop_first", sa.Boolean(), nullable=True),
        sa.Column("r_multiple", sa.Float(), nullable=True),
        sa.Column("green", sa.Boolean(), nullable=True),
        sa.Column("green_t2", sa.Boolean(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["verdict_id"],
            ["verdicts.verdict_id"],
        ),
        sa.PrimaryKeyConstraint("verdict_id", "horizon_h"),
    )

    _create_append_only_triggers()


def downgrade() -> None:
    _drop_append_only_triggers()
    op.drop_table("outcomes")
    with op.batch_alter_table("verdicts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_verdicts_created_at"))
        batch_op.drop_index(batch_op.f("ix_verdicts_action"))

    op.drop_table("verdicts")
    with op.batch_alter_table("fimathe_plan_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_fimathe_plan_events_plan_id"))

    op.drop_table("fimathe_plan_events")
    with op.batch_alter_table("calendar_events", schema=None) as batch_op:
        batch_op.drop_index("ix_calendar_events_time")
        batch_op.drop_index(batch_op.f("ix_calendar_events_event_key"))

    op.drop_table("calendar_events")
    op.drop_table("source_status")
    with op.batch_alter_table("quotes", schema=None) as batch_op:
        batch_op.drop_index("ix_quotes_symbol_time")

    op.drop_table("quotes")
    with op.batch_alter_table("news_items", schema=None) as batch_op:
        batch_op.drop_index("ix_news_items_title_hash_published")
        batch_op.drop_index(batch_op.f("ix_news_items_published_at_utc"))

    op.drop_table("news_items")
    op.drop_table("macro_points")
    with op.batch_alter_table("fimathe_plans", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_fimathe_plans_created_at"))

    op.drop_table("fimathe_plans")
    with op.batch_alter_table("dossiers", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_dossiers_asof_utc"))

    op.drop_table("dossiers")
    op.drop_table("cot_points")
    with op.batch_alter_table("calendar_snapshots", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_calendar_snapshots_fetched_at"))

    op.drop_table("calendar_snapshots")
    op.drop_table("bars")
    op.drop_table("api_keys")
