"""O script de smoke é testado in-process contra create_app + TestClient (critério 41)."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import insert

from tests.foundation.conftest import KEYS, FakeClock, alembic_config, hdr, make_settings, sqlite_url
from xau.calc.types import Timeframe
from xau.main import create_app
from xau.models import BarRow
from xau.timeutil import utc_to_server

ROOT = Path(__file__).resolve().parents[1]
AT = datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC)
M15 = Timeframe.M15.delta


def _load_smoke():
    path = ROOT / "scripts" / "smoke.py"
    spec = importlib.util.spec_from_file_location("xau_smoke", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["xau_smoke"] = mod
    spec.loader.exec_module(mod)
    return mod


smoke = _load_smoke()


@pytest.fixture(scope="module")
def migrated_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from alembic import command

    path = tmp_path_factory.mktemp("smoke_tpl") / "template.db"
    command.upgrade(alembic_config(sqlite_url(path)), "head")
    return path


@pytest.fixture
def app(tmp_path: Path, migrated_db: Path) -> Iterator[FastAPI]:
    db = tmp_path / "xau.db"
    shutil.copy(migrated_db, db)
    clock = FakeClock(AT)
    application = create_app(make_settings(db), clock=clock)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


def _row(opened: datetime, c: float, tf: str = "M15", offset: int = 120) -> dict[str, Any]:
    return {
        "symbol": "XAUUSD",
        "source": "mt5_push",
        "tf": tf,
        "open_time_utc": opened,
        "o": c,
        "h": c + 1,
        "l": c - 1,
        "c": c,
        "tick_volume": 10,
        "server_offset_min": offset,
        "ingested_at": opened + Timeframe(tf).delta,
    }


def _seed(app: FastAPI, *rows: dict[str, Any]) -> None:
    with app.state.sessionmaker() as session:
        session.execute(insert(BarRow), list(rows))
        session.commit()


def _ingest(client: TestClient, bars: list[dict[str, Any]], offset: int = 120, tf: str = "M15") -> None:
    body = {
        "tf": tf,
        "symbol": "XAUUSD",
        "server_utc_offset_min": offset,
        "bars": [
            {
                "open_time_server": utc_to_server(row["open_time_utc"], offset).isoformat(),
                **{key: row[key] for key in ("o", "h", "l", "c")},
            }
            for row in bars
        ],
    }
    result = client.post("/v1/ingest/bars", headers=hdr("ingest"), json=body)
    assert result.status_code == 200, result.text


@pytest.mark.parametrize("enabled", [False, True])
def test_run_smoke_ok(client: TestClient, app: FastAPI, enabled: bool) -> None:
    from pydantic import SecretStr

    app.state.settings.ui_access_password = SecretStr("smoke-password") if enabled else None
    first = datetime(2026, 12, 10, 16, tzinfo=UTC)
    rows = [_row(first + i * M15, 4065) for i in range(15)]
    rows += [_row(first + 15 * M15, 4072), _row(first + 17 * M15, 4079.5)]
    _ingest(client, rows)
    for tf in (Timeframe.H1, Timeframe.H4, Timeframe.D1):
        _seed(
            app,
            *[
                _row((AT - tf.delta * (60 - i)).replace(minute=0, second=0), 4065 + i % 5, tf.value)
                for i in range(60)
            ],
        )
    errors = smoke.run_smoke(client, KEYS["read"], KEYS["verdicts"])
    assert errors == [], errors
    assert ("/ui", "public", {}, frozenset()) in smoke.CHECKS
    assert {path for path, scope, *_ in smoke.CHECKS if scope == "read" and "/calibration/" in path} == {
        "/v1/calibration/weekly",
        "/v1/calibration/weekly.md",
    }


def test_run_smoke_rejects_missing_keys(client: TestClient) -> None:
    assert smoke.run_smoke(client, "", KEYS["verdicts"])
    assert smoke.run_smoke(client, KEYS["read"], "")


def test_smoke_ui_checks_status_and_mime(client: TestClient) -> None:
    check = smoke._check_response
    assert check("/ui", client.get("/ui"), frozenset()) == []
    assert check("/ui", client.get("/ui/assets/app.css"), frozenset())
    assert check("/ui", client.get("/ui/missing"), frozenset())
