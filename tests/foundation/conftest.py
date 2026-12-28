"""Fixtures da fatia de fundação: SQLite temporário migrado pelo Alembic, relógio injetável e TestClient."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi import FastAPI
from fastapi.testclient import TestClient

from xau.main import create_app
from xau.settings import Settings

ROOT = Path(__file__).resolve().parents[2]

KEYS = {
    "read": "read-key-0123456789abcdef",
    "verdicts": "verdicts-key-0123456789abcdef",
    "ingest": "ingest-key-0123456789abcdef",
    "admin": "admin-key-0123456789abcdef",
}
BOOTSTRAP = ",".join(f"{scope}:{key}" for scope, key in KEYS.items())


def alembic_config(url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    return cfg


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now = self.now + timedelta(**kw)


@pytest.fixture(scope="session")
def migrated_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("template") / "template.db"
    command.upgrade(alembic_config(sqlite_url(path)), "head")
    return path


@pytest.fixture
def db_path(tmp_path: Path, migrated_template: Path) -> Path:
    path = tmp_path / "xau.db"
    shutil.copy(migrated_template, path)
    return path


@pytest.fixture
def clock() -> FakeClock:
    # quinta-feira 10/12/2026 20:41:07 UTC (mercado aberto)
    return FakeClock(datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC))


def make_settings(db_path: Path, **overrides: object) -> Settings:
    base: dict[str, object] = {
        "_env_file": None,
        "app_env": "test",
        "database_url": sqlite_url(db_path),
        "api_keys_bootstrap": BOOTSTRAP,
        "api_key_hash_iterations": 1000,
        "rate_limit_per_min": 1000,
        "log_level": "INFO",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def settings(db_path: Path) -> Settings:
    return make_settings(db_path)


@pytest.fixture
def app(settings: Settings, clock: FakeClock) -> Iterator[FastAPI]:
    application = create_app(settings, clock=clock)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


def hdr(scope: str) -> dict[str, str]:
    return {"X-API-Key": KEYS[scope]}
