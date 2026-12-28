"""Critérios 39 e 40 + envelope de erro, CORS fechado e cabeçalhos."""

import asyncio
import io
import json
import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.foundation.conftest import KEYS, FakeClock, hdr, make_settings
from xau.logging_setup import JsonFormatter, configure_logging
from xau.main import BodySizeLimitMiddleware, create_app

MB = 1_048_576


def _bars_payload(n: int) -> dict:  # type: ignore[type-arg]
    return {
        "symbol": "XAUUSD",
        "server_utc_offset_min": 120,
        "tf": "M15",
        "bars": [{"open_time_server": "2026-12-10 10:00:00", "o": 1, "h": 2, "l": 0.5, "c": 1.5}] * n,
    }


def test_413_by_content_length(client: TestClient) -> None:
    body = b"x" * (MB + 1)
    r = client.post(
        "/v1/ingest/bars", headers={**hdr("ingest"), "Content-Type": "application/json"}, content=body
    )
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"


def test_413_by_streamed_body_without_content_length(client: TestClient) -> None:
    def gen() -> Iterator[bytes]:
        for _ in range(20):
            yield b"x" * 65536

    r = client.post(
        "/v1/ingest/bars", headers={**hdr("ingest"), "Content-Type": "application/json"}, content=gen()
    )
    assert r.status_code == 413


def test_body_under_limit_passes(client: TestClient) -> None:
    r = client.post("/v1/ingest/bars", headers=hdr("ingest"), json=_bars_payload(1))
    assert r.status_code == 200


def _run_mw(headers: list[tuple[bytes, bytes]], messages: list[dict], method: str = "POST") -> list[dict]:  # type: ignore[type-arg]
    sent: list[dict] = []  # type: ignore[type-arg]
    called = []

    async def app(scope, receive, send):  # type: ignore[no-untyped-def]
        called.append(await receive())
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    msgs = iter(messages)

    async def receive():  # type: ignore[no-untyped-def]
        return next(msgs)

    async def send(m):  # type: ignore[no-untyped-def]
        sent.append(m)

    mw = BodySizeLimitMiddleware(app, max_bytes=10)
    asyncio.run(mw({"type": "http", "method": method, "headers": headers}, receive, send))
    return sent + [{"_called": called}]


def test_body_middleware_edge_cases() -> None:
    out = _run_mw([(b"content-length", b"abc")], [])
    assert out[0]["status"] == 400
    out = _run_mw(
        [],
        [
            {"type": "http.request", "body": b"12345", "more_body": True},
            {"type": "http.request", "body": b"67890", "more_body": False},
        ],
    )
    assert out[0]["status"] == 204 and out[-1]["_called"][0]["body"] == b"1234567890"
    out = _run_mw([], [{"type": "http.disconnect"}])
    assert out == [{"_called": []}]
    out = _run_mw([], [{"type": "http.request", "body": b"", "more_body": False}], method="GET")
    assert out[0]["status"] == 204


def test_logs_never_contain_keys(db_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    app = create_app(make_settings(db_path), clock=clock)
    stream = io.StringIO()
    configure_logging("DEBUG", app.state.settings.secret_values(), stream=stream)
    c = TestClient(app)
    c.get("/v1/health", headers=hdr("read"))
    c.get("/v1/health", headers=hdr("ingest"))
    c.get("/v1/health", headers={"X-API-Key": "totally-wrong-key-123456"})
    c.get(f"/v1/health?api_key={KEYS['read']}", headers=hdr("read"))
    c.post("/v1/ingest/bars", headers=hdr("ingest"), json={**_bars_payload(1), "symbol": KEYS["admin"]})
    c.post("/v1/ingest/bars", headers=hdr("ingest"), json={"bars": KEYS["admin"]})
    logs = caplog.text + stream.getvalue()
    assert "request" in stream.getvalue()
    for line in stream.getvalue().strip().splitlines():
        json.loads(line)
    for key in [*KEYS.values(), "totally-wrong-key-123456"]:
        assert key not in logs
    app.state.engine.dispose()


def test_redaction_filter() -> None:
    f = JsonFormatter(["supersecretvalue"])
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "leak %s", ("supersecretvalue",), None)
    rec.extra_field = "also supersecretvalue"
    out = f.format(rec)
    assert "supersecretvalue" not in out and out.count("***") == 2


def test_error_envelope_does_not_echo_values(client: TestClient) -> None:
    r = client.post("/v1/ingest/bars", headers=hdr("ingest"), json={"bars": "secret-value-xyz"})
    assert r.status_code == 422
    body = r.json()
    assert set(body) == {"error"} and body["error"]["code"] == "validation_error"
    assert "secret-value-xyz" not in r.text
    r = client.get("/v1/nothing-here")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    r = client.delete("/v1/health", headers=hdr("read"))
    assert r.status_code == 405 and r.json()["error"]["code"] == "method_not_allowed"


def test_unhandled_error_envelope(db_path: Path, clock: FakeClock) -> None:
    app = create_app(make_settings(db_path), clock=clock)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("kaboom")

    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/boom")
    assert r.headers["cache-control"] == "no-store"
    assert r.status_code == 500 and r.json() == {
        "error": {"code": "internal_error", "message": "internal error"}
    }
    app.state.engine.dispose()


def test_cors_closed_and_security_headers(client: TestClient) -> None:
    r = client.options(
        "/v1/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"}
    )
    assert "access-control-allow-origin" not in r.headers
    r = client.get(
        "/v1/health", headers={**hdr("read"), "Origin": "https://evil.example", "X-Request-ID": "abc12345"}
    )
    assert "access-control-allow-origin" not in r.headers
    assert r.headers["x-request-id"] == "abc12345"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-type"].startswith("application/json")


def test_docs_disabled_in_prod(db_path: Path, clock: FakeClock) -> None:
    app = create_app(make_settings(db_path, app_env="prod"), clock=clock)
    assert TestClient(app).get("/openapi.json").status_code == 404
    app.state.engine.dispose()


def test_redaction_escaped_values_and_exceptions() -> None:
    secret = 'marker"quoted\\path'
    escaped = json.dumps(secret)[1:-1]
    try:
        raise ValueError(secret)
    except ValueError:
        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, f"{escaped} %r", ([secret],), sys.exc_info())
    rec.details = {"nested": [secret, escaped]}
    output = JsonFormatter([secret]).format(rec)
    assert "marker" not in output
    data = json.loads(output)
    assert data["msg"] == "*** ['***']"
    assert data["details"]["nested"] == ["***", "***"]
    assert "ValueError: ***" in data["exc"]


def test_unhandled_error_headers(app: FastAPI) -> None:
    @app.get("/v1/boom")
    async def boom() -> None:
        raise RuntimeError("private details")

    response = TestClient(app, raise_server_exceptions=False).get(
        "/v1/boom", headers={"X-Request-ID": "request-500"}
    )
    assert response.status_code == 500
    assert response.headers["x-request-id"] == "request-500"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"error": {"code": "internal_error", "message": "internal error"}}
