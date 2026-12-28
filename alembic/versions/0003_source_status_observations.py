"""Preserva a saúde das fontes para o replay do dossiê."""

import sqlalchemy as sa
from alembic import op

from xau.db import UTCDateTime

revision = "0003_source_status_observations"
down_revision = "0002_slice_e"
branch_labels = None
depends_on = None


def _is_postgresql() -> bool:
    return op.get_context().dialect.name == "postgresql"


def _snapshot(prefix: str = "") -> str:
    activity = f"max(coalesce({prefix}last_ok_at, ''), coalesce({prefix}last_error_at, ''))"
    return (
        "INSERT INTO source_status_observations (source, observed_at, last_ok_at, stale) "
        f"SELECT {prefix}source, {activity}, {prefix}last_ok_at, {prefix}stale "
    )


def _pg_activity(prefix: str = "") -> str:
    return (
        f"GREATEST(COALESCE({prefix}last_ok_at, '-infinity'::timestamp), "
        f"COALESCE({prefix}last_error_at, '-infinity'::timestamp))"
    )


def upgrade() -> None:
    op.create_table(
        "source_status_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("observed_at", UTCDateTime(), nullable=False),
        sa.Column("last_ok_at", UTCDateTime(), nullable=True),
        sa.Column("stale", sa.Boolean(), nullable=False),
    )
    op.create_index(
        "ix_source_status_observation", "source_status_observations", ["source", "observed_at", "id"]
    )
    if _is_postgresql():
        op.execute(
            "INSERT INTO source_status_observations (source, observed_at, last_ok_at, stale) "
            f"SELECT source, {_pg_activity()}, last_ok_at, stale "
            "FROM source_status WHERE last_ok_at IS NOT NULL OR last_error_at IS NOT NULL"
        )
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION xau_observe_source_status()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF (NEW.last_ok_at IS NOT NULL OR NEW.last_error_at IS NOT NULL) AND (
                    TG_OP = 'INSERT'
                    OR NEW.last_ok_at IS DISTINCT FROM OLD.last_ok_at
                    OR NEW.last_error_at IS DISTINCT FROM OLD.last_error_at
                    OR NEW.stale IS DISTINCT FROM OLD.stale
                ) THEN
                    INSERT INTO source_status_observations (source, observed_at, last_ok_at, stale)
                    VALUES (NEW.source, {_pg_activity('NEW.')}, NEW.last_ok_at, NEW.stale);
                END IF;
                RETURN NEW;
            END;
            $$
            """
        )
        op.execute(
            "CREATE TRIGGER source_status_observe AFTER INSERT OR UPDATE ON source_status "
            "FOR EACH ROW EXECUTE FUNCTION xau_observe_source_status()"
        )
        return

    op.execute(_snapshot() + "FROM source_status WHERE last_ok_at IS NOT NULL OR last_error_at IS NOT NULL")
    op.execute(
        "CREATE TRIGGER source_status_observe_insert AFTER INSERT ON source_status "
        "WHEN NEW.last_ok_at IS NOT NULL OR NEW.last_error_at IS NOT NULL "
        f"BEGIN {_snapshot('NEW.')}; END"
    )
    op.execute(
        "CREATE TRIGGER source_status_observe_update AFTER UPDATE ON source_status "
        "WHEN (NEW.last_ok_at IS NOT NULL OR NEW.last_error_at IS NOT NULL) AND "
        "(NEW.last_ok_at IS NOT OLD.last_ok_at OR NEW.last_error_at IS NOT OLD.last_error_at "
        "OR NEW.stale IS NOT OLD.stale) "
        f"BEGIN {_snapshot('NEW.')}; END"
    )


def downgrade() -> None:
    if _is_postgresql():
        op.execute("DROP TRIGGER IF EXISTS source_status_observe ON source_status")
        op.execute("DROP FUNCTION IF EXISTS xau_observe_source_status()")
    else:
        op.execute("DROP TRIGGER source_status_observe_update")
        op.execute("DROP TRIGGER source_status_observe_insert")
    op.drop_table("source_status_observations")
