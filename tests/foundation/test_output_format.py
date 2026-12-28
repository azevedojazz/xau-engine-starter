"""Critérios 2 e 3 nas rotas da fatia A: nenhum `null`; UTC em `Z`, BRT e servidor com offset."""

import json
import re
from typing import Any

from fastapi.testclient import TestClient

from tests.foundation.conftest import hdr

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


def walk(obj: Any, path: str = "$") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += walk(v, f"{path}[{i}]")
    else:
        out.append((path, obj))
    return out


def test_no_null_and_utc_timestamps(client: TestClient) -> None:
    client.post(
        "/v1/ingest/bars",
        headers=hdr("ingest"),
        json={
            "symbol": "XAUUSD",
            "server_utc_offset_min": 120,
            "tf": "M15",
            "bars": [
                {"open_time_server": "2026-12-10 21:00:00", "o": 1, "h": 2, "l": 0.5, "c": 1.5},
                {
                    "open_time_server": "2026-12-10 22:00:00",
                    "o": 1,
                    "h": 2,
                    "l": 0.5,
                    "c": 1.5,
                    "spread_points": 30,
                },
            ],
        },
    )
    client.post(
        "/v1/ingest/quote",
        headers=hdr("ingest"),
        json={
            "symbol": "XAUUSD",
            "time_server": "2026-12-10 22:41:00",
            "server_utc_offset_min": 120,
            "bid": 1.0,
            "ask": 1.1,
        },
    )
    dossier = client.get("/v1/dossier/xauusd", headers=hdr("read"), params={"persist": False})
    assert dossier.status_code == 200 and "ny_time_iso" not in dossier.text
    assert dossier.json()["session"]["next_daily_pause_utc"].endswith("Z")
    responses = [
        dossier,
        client.get("/v1/health", headers=hdr("read")),
        client.get("/v1/bars/xauusd", headers=hdr("read")),
        client.get("/v1/bars/xauusd", headers=hdr("read"), params={"tf": "H1"}),
        client.get("/v1/health"),
        client.get("/v1/bars/xauusd", headers=hdr("read"), params={"limit": 0}),
    ]
    seen_ts = 0
    for r in responses:
        assert r.headers["content-type"] == "application/json; charset=utf-8"
        assert "null" not in r.text
        for path, value in walk(json.loads(r.text)):
            assert value is not None, path
            if isinstance(value, str) and ISO.match(value):
                seen_ts += 1
                if path.endswith("_brt"):
                    assert value.endswith("-03:00"), path
                elif path.endswith("_server_time"):
                    assert value.endswith("+02:00"), path
                else:
                    assert value.endswith("Z"), path
    assert seen_ts >= 5
