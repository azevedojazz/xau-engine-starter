"""fatia E: colunas extras em `verdicts` (sha do dossiê, override, rótulo do alvo, corpo original) e
tabela `scheduler_locks` (lease do scheduler).

As colunas novas de `verdicts` também são imutáveis: o trigger `verdicts_immutable` é recriado com elas.

Revision ID: 0002_slice_e
Revises: 0001
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from xau.db import UTCDateTime

revision: str = "0002_slice_e"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BASE_IMMUTABLE = [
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
]
_NEW_IMMUTABLE = [
    "dossier_sha256",
    "target_label",
    "override",
    "override_rules",
    "request_json",
    "created_by",
]


_JSON_COLUMNS = frozenset({"answers_json", "gate_json", "override_rules", "request_json"})


def _is_postgresql() -> bool:
    return op.get_context().dialect.name == "postgresql"


def _immutable_trigger(columns: list[str]) -> None:
    if _is_postgresql():
        parts = [
            f"NEW.{c}::text IS DISTINCT FROM OLD.{c}::text"
            if c in _JSON_COLUMNS
            else f"NEW.{c} IS DISTINCT FROM OLD.{c}"
            for c in columns
        ]
        cond = " OR ".join(parts)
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
        return

    cond = " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in columns)
    op.execute(
        "CREATE TRIGGER verdicts_immutable BEFORE UPDATE ON verdicts "
        f"WHEN {cond} BEGIN SELECT RAISE(ABORT, 'verdicts are append-only'); END"
    )


def upgrade() -> None:
    # ADD COLUMN direto (sem batch): no SQLite o batch recriaria a tabela e perderia os triggers.
    op.add_column("verdicts", sa.Column("dossier_sha256", sa.String(length=64), nullable=True))
    op.add_column("verdicts", sa.Column("target_label", sa.String(length=8), nullable=True))
    op.add_column("verdicts", sa.Column("override", sa.Boolean(), nullable=True))
    op.add_column("verdicts", sa.Column("override_rules", sa.JSON(), nullable=True))
    op.add_column("verdicts", sa.Column("request_json", sa.JSON(), nullable=True))
    op.add_column("verdicts", sa.Column("created_by", sa.String(length=64), nullable=True))
    if not _is_postgresql():
        op.execute("DROP TRIGGER IF EXISTS verdicts_immutable")
    _immutable_trigger(_BASE_IMMUTABLE + _NEW_IMMUTABLE)

    op.create_table(
        "scheduler_locks",
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("owner", sa.String(length=128), nullable=False),
        sa.Column("acquired_at", UTCDateTime(), nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("name"),
    )


def downgrade() -> None:
    op.drop_table("scheduler_locks")
    if not _is_postgresql():
        op.execute("DROP TRIGGER IF EXISTS verdicts_immutable")
    else:
        _immutable_trigger(_BASE_IMMUTABLE)
    # DROP COLUMN no SQLite exige que nenhum trigger/índice cite a coluna; recria o trigger depois.
    for col in reversed(_NEW_IMMUTABLE):
        op.drop_column("verdicts", col)
    if not _is_postgresql():
        _immutable_trigger(_BASE_IMMUTABLE)
