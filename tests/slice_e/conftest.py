"""Fixtures da fatia E (reusa as da fundação: SQLite migrado, relógio falso, TestClient, chaves)."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from tests.foundation.conftest import (  # noqa: F401  (fixtures reexportadas)
    KEYS,
    FakeClock,
    app,
    client,
    clock,
    db_path,
    hdr,
    make_settings,
    migrated_template,
    settings,
)
from xau.collectors.http import HttpFetcher
from xau.models import DossierRow

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
FXSTREET_URL = "https://www.fxstreet.com/rss/news"
INVESTING_URL = "https://www.investing.com/rss/news_95.rss"

# Bloco `fimathe` no formato do exemplo do brief §6.2 (modo do Vision, compra disparada).
BASE_DOSSIER: dict[str, Any] = {
    "schema_version": "3.0",
    "dossier_id": "dos_20261210T204107Z_cr4062-4070_buy_9f3a1c",
    "asof_utc": "2026-12-10T20:41:07Z",
    "fimathe": {
        "rules_version": "fimathe.v2",
        "geometry_mode": "zn_on_breakout_side",
        "entry_trigger_mode": "close_beyond_zn_outer_edge",
        "side_requested": "buy",
        "side_resolved": "buy",
        "cr": {"cr_high": 4070.0, "cr_low": 4062.0, "cr_size": 8.0},
        "zn": {"zn_side": "above_cr", "zn_low": 4070.0, "zn_high": 4078.0, "zn_outer_edge": 4078.0},
        "trigger_level": {"price": 4078.0, "rule": "zn_outer_edge"},
        "last_close_vs_zn": "beyond_zn_outer_edge",
        "trigger": {"rule": "m15_close_beyond_zn_outer_edge", "level": 4078.0, "occurred": True},
        "armed": {"occurred": True},
        "consumed": {"from_level": 4078.0, "expansion1_consumed_pct": 26.25, "late_flag": False},
        "stop_suggestion": {"price": 4061.7, "rule": "beyond_cr_far_edge_minus_buffer"},
        "targets": [
            {"label": "T1", "price": 4086.0, "rr_from_zn_outer_edge": 0.49},
            {"label": "T2", "price": 4094.0, "rr_from_zn_outer_edge": 0.98},
        ],
        "state": "buy_triggered",
        "state_detail": {
            "since_utc": "2026-12-10T20:30:00Z",
            "invalidated": False,
            "invalidation_reason": "none",
        },
    },
}


def dossier_payload(**fimathe_overrides: Any) -> dict[str, Any]:
    payload = copy.deepcopy(BASE_DOSSIER)
    for path, value in fimathe_overrides.items():
        cur = payload["fimathe"]
        parts = path.split("__")
        for part in parts[:-1]:
            cur = cur[part]
        cur[parts[-1]] = value
    return payload


def insert_dossier(factory: sessionmaker[Session], dossier_id: str, payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    sha = hashlib.sha256(raw).hexdigest()
    with factory() as s:
        s.add(
            DossierRow(
                dossier_id=dossier_id,
                asof_utc=datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC),
                params_json={},
                payload_json=payload,
                payload_sha256=sha,
                created_at=datetime(2026, 12, 10, 20, 41, 7, tzinfo=UTC),
            )
        )
        s.commit()
    return sha


@pytest.fixture
def factory(app) -> sessionmaker[Session]:  # noqa: F811
    return app.state.sessionmaker  # type: ignore[no-any-return]


@pytest.fixture
def fetcher() -> HttpFetcher:
    return HttpFetcher(timeout_s=12.0, sleep=lambda _s: None)


@pytest.fixture
def fixture_bytes() -> Callable[[str], bytes]:
    return lambda name: (FIXTURES / name).read_bytes()
