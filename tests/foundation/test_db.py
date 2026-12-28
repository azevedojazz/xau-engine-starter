from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import DatabaseError, StatementError

from tests.foundation.conftest import alembic_config, sqlite_url
from xau.db import Base, make_engine, make_sessionmaker
from xau.models import ApiKey, DossierRow, SourceStatus, VerdictRow

T = datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC)

EXPECTED_TABLES = {
    "api_keys",
    "bars",
    "quotes",
    "calendar_snapshots",
    "calendar_events",
    "news_items",
    "macro_points",
    "cot_points",
    "dossiers",
    "verdicts",
    "fimathe_plans",
    "fimathe_plan_events",
    "outcomes",
    "source_status",
}


def test_pragmas_wal_and_foreign_keys(db_path: Path) -> None:
    engine = make_engine(sqlite_url(db_path))
    with engine.connect() as c:
        assert c.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
    engine.dispose()


def test_migration_creates_all_tables_and_matches_models(db_path: Path) -> None:
    engine = make_engine(sqlite_url(db_path))
    assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
    with engine.connect() as c:
        diff = compare_metadata(MigrationContext.configure(c), Base.metadata)
    assert diff == []
    engine.dispose()


def test_downgrade_and_upgrade(tmp_path: Path) -> None:
    url = sqlite_url(tmp_path / "m.db")
    cfg = alembic_config(url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    engine = make_engine(url)
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    engine.dispose()
    command.upgrade(cfg, "head")


def test_utc_datetime_roundtrip(db_path: Path) -> None:
    engine = make_engine(sqlite_url(db_path))
    factory = make_sessionmaker(engine)
    brt = timezone(timedelta(hours=-3))
    with factory() as s:
        s.add(SourceStatus(source="a", last_ok_at=T.astimezone(brt), stale=False))
        s.commit()
    with factory() as s:
        row = s.get(SourceStatus, "a")
        assert row is not None and row.last_ok_at == T
        assert row.last_ok_at.tzinfo is UTC
        assert row.last_error_at is None
    with factory() as s:
        s.add(SourceStatus(source="b", last_ok_at=datetime(2026, 1, 1), stale=False))  # noqa: DTZ001
        with pytest.raises(StatementError):
            s.commit()
    engine.dispose()


def _seed_verdict(factory) -> None:  # type: ignore[no-untyped-def]
    with factory() as s:
        s.add(
            DossierRow(
                dossier_id="d1",
                asof_utc=T,
                params_json={},
                payload_json={},
                payload_sha256="x" * 64,
                created_at=T,
            )
        )
        s.add(
            VerdictRow(
                verdict_id="v1",
                created_at=T,
                dossier_id="d1",
                answers_json={"p": 0.7},
                gate_json={},
                gate_version="gate.fimathe.v2",
                action="pass",
            )
        )
        s.commit()


def test_append_only_triggers(db_path: Path) -> None:
    engine = make_engine(sqlite_url(db_path))
    factory = make_sessionmaker(engine)
    _seed_verdict(factory)
    with engine.begin() as c:
        c.execute(text("UPDATE verdicts SET executed = 1, fill_price = 4070.5 WHERE verdict_id = 'v1'"))
    for stmt in (
        "UPDATE dossiers SET payload_sha256 = 'y' WHERE dossier_id = 'd1'",
        "DELETE FROM dossiers",
        "UPDATE verdicts SET answers_json = '{}' WHERE verdict_id = 'v1'",
        "UPDATE verdicts SET action = 'enter' WHERE verdict_id = 'v1'",
        "DELETE FROM verdicts",
    ):
        with pytest.raises(DatabaseError, match="append-only"), engine.begin() as c:
            c.execute(text(stmt))
    with factory() as s:
        v = s.get(VerdictRow, "v1")
        assert v is not None and v.executed is True and v.answers_json == {"p": 0.7}
    engine.dispose()


def test_foreign_keys_enforced(db_path: Path) -> None:
    engine = make_engine(sqlite_url(db_path))
    factory = make_sessionmaker(engine)
    with factory() as s:
        s.add(
            VerdictRow(
                verdict_id="v9",
                created_at=T,
                dossier_id="nope",
                answers_json={},
                gate_json={},
                gate_version="g",
                action="pass",
            )
        )
        with pytest.raises(DatabaseError):
            s.commit()
    with factory() as s:
        assert s.query(ApiKey).count() == 0
    engine.dispose()
