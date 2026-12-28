#!/usr/bin/env python3
"""Smoke dos endpoints de leitura (critério 41).

Uso (chaves só por env — nunca em argv, nunca impressas):
  XAU_READ_KEY=... XAU_VERDICTS_KEY=... uv run python scripts/smoke.py [--base-url URL]

`--base-url` padrão = env `XAU_API_URL` ou http://127.0.0.1:8000.
O núcleo `run_smoke(client, read_key, verdicts_key) -> list[str]` aceita qualquer cliente
compatível com httpx (inclui `TestClient`).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

EXPECTED_CT = "application/json;charset=utf-8"

# caminho → (escopo da chave, query params, chaves de topo obrigatórias)
CHECKS: list[tuple[str, str, dict[str, str], frozenset[str]]] = [
    ("/ui", "public", {}, frozenset()),
    ("/v1/health", "read", {}, frozenset({"status", "time_utc", "version", "sources"})),
    (
        "/v1/bars/xauusd",
        "read",
        {},
        frozenset({"symbol", "tf", "source", "to_utc", "count", "bars", "gaps"}),
    ),
    (
        "/v1/calendar/next",
        "read",
        {},
        frozenset({"asof_utc", "query", "events", "source"}),
    ),
    (
        "/v1/news/gold",
        "read",
        {},
        frozenset(
            {"asof_utc", "window_hours", "count", "total_matching", "items", "tag_counts", "source_status"}
        ),
    ),
    (
        "/v1/fimathe/management",
        "read",
        {},
        frozenset(
            {
                "asof_utc",
                "price_source",
                "state",
                "plan_id",
                "management",
                "volume",
                "volatility",
                "flow",
                "warnings",
                "missing",
            }
        ),
    ),
    (
        "/v1/fimathe/channel",
        "read",
        {"cr_low": "4062", "cr_high": "4070", "side": "buy"},
        frozenset({"asof_utc", "rules_version", "state", "cr", "zn", "param_status"}),
    ),
    (
        "/v1/dossier/xauusd",
        "read",
        {"cr_low": "4062", "cr_high": "4070", "side": "buy", "persist": "false"},
        frozenset(
            {
                "schema_version",
                "dossier_id",
                "asof_utc",
                "asof_brt",
                "instrument",
                "price",
                "fimathe",
                "volatility",
                "trend",
                "session",
                "calendar",
                "news",
                "macro",
                "missing",
                "data_quality",
            }
        ),
    ),
    ("/v1/fimathe/plans/active", "read", {}, frozenset({"plan"})),
    (
        "/v1/calibration/weekly",
        "read",
        {},
        frozenset(
            {
                "week",
                "horizon_h",
                "gate_version",
                "totals",
                "enter_by_probability",
                "passes",
                "expectancy_r",
                "monotonic_check",
                "warnings",
                "missing",
            }
        ),
    ),
    ("/v1/calibration/weekly.md", "read", {}, frozenset()),
    (
        "/v1/verdicts",
        "verdicts",
        {},
        frozenset({"from_utc", "to_utc", "count", "verdicts"}),
    ),
]


class _Response(Protocol):
    status_code: int
    headers: Mapping[str, str]
    text: str

    def json(self) -> Any: ...


class _Client(Protocol):
    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    ) -> _Response: ...


def _content_type(headers: Mapping[str, str]) -> str:
    raw = headers.get("content-type") or headers.get("Content-Type") or ""
    return raw.lower().replace(" ", "")


def _walk_nulls(obj: Any, path: str = "") -> list[str]:
    if obj is None:
        return [f"null at {path or '<'}"]
    errors: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            errors.extend(_walk_nulls(value, f"{path}.{key}" if path else str(key)))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            errors.extend(_walk_nulls(value, f"{path}[{index}]"))
    return errors


def _walk_timestamps(obj: Any, path: str = "") -> list[str]:
    errors: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{path}.{key}" if path else str(key)
            if isinstance(value, str) and value != "missing":
                if key.endswith("_brt") and not value.endswith("-03:00"):
                    errors.append(f"{child} must end with -03:00, got {value!r}")
                elif key.endswith(("_utc", "_at")) and not value.endswith("Z"):
                    # created_at / last_ok_at / first_seen_at etc. também são UTC com Z
                    errors.append(f"{child} must end with Z, got {value!r}")
            errors.extend(_walk_timestamps(value, child))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            errors.extend(_walk_timestamps(value, f"{path}[{index}]"))
    return errors


def _check_response(
    path: str,
    response: _Response,
    required: frozenset[str],
) -> list[str]:
    errors: list[str] = []
    if response.status_code != 200:
        errors.append(f"{path}: expected 200, got {response.status_code}")
        return errors
    ct = _content_type(response.headers)
    if path == "/ui":
        if ct != "text/html;charset=utf-8":
            errors.append(f"{path}: expected text/html; charset=utf-8, got {ct!r}")
        return errors
    if path.endswith(".md"):
        if ct != "text/markdown;charset=utf-8":
            errors.append(f"{path}: expected text/markdown; charset=utf-8, got {ct!r}")
        if not all(bucket in response.text for bucket in ("0.70-0.79", "0.80-0.89", "0.90+")):
            errors.append(f"{path}: missing probability buckets")
        return errors
    if ct != EXPECTED_CT:
        errors.append(
            f"{path}: Content-Type {response.headers.get('content-type')!r} "
            f"!= 'application/json; charset=utf-8'"
        )
    try:
        body = response.json()
    except Exception as exc:  # noqa: BLE001 - relatório de smoke
        errors.append(f"{path}: invalid JSON ({exc})")
        return errors
    if not isinstance(body, dict):
        errors.append(f"{path}: body is not an object")
        return errors
    missing = sorted(required - body.keys())
    if missing:
        errors.append(f"{path}: missing top-level keys {missing}")
    errors.extend(f"{path}: {msg}" for msg in _walk_nulls(body))
    errors.extend(f"{path}: {msg}" for msg in _walk_timestamps(body))
    return errors


def run_smoke(client: _Client, read_key: str, verdicts_key: str) -> list[str]:
    """Chama cada endpoint de leitura e devolve a lista de erros (vazia = ok)."""
    if not read_key or not verdicts_key:
        return ["XAU_READ_KEY and XAU_VERDICTS_KEY must be set (non-empty)"]

    errors: list[str] = []
    keys = {"read": read_key, "verdicts": verdicts_key}

    # 401 sem chave (qualquer GET autenticado)
    bare = client.get("/v1/health")
    if bare.status_code != 401:
        errors.append(f"/v1/health without key: expected 401, got {bare.status_code}")

    for path, scope, params, required in CHECKS:
        headers = None if scope == "public" else {"X-API-Key": keys[scope]}
        response = client.get(path, headers=headers, params=params or None)
        errors.extend(_check_response(path, response, required))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke dos endpoints de leitura do XAU Engine")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("XAU_API_URL", "http://127.0.0.1:8000"),
        help="URL base da API (padrão: env XAU_API_URL ou http://127.0.0.1:8000)",
    )
    args = parser.parse_args(argv)
    read_key = os.environ.get("XAU_READ_KEY", "")
    verdicts_key = os.environ.get("XAU_VERDICTS_KEY", "")

    import httpx

    with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=30.0) as client:
        errors = run_smoke(client, read_key, verdicts_key)

    if errors:
        print(f"smoke FAILED ({len(errors)} issue(s))")
        for item in errors:
            print(f"  - {item}")
        return 1
    print(f"smoke OK ({len(CHECKS)} endpoints + 401 check) base={args.base_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
