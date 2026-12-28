"""Fábrica da aplicação FastAPI.

- `create_app(settings=None, clock=None)`: testável com um SQLite temporário e relógio injetado.
- Com `AUTO_MIGRATE` ativo, aplica as migrações antes de criar as chaves de `API_KEYS_BOOTSTRAP`.
- CORS fechado: nenhum `CORSMiddleware` é instalado (navegadores de outra origem são bloqueados).
- Rodar: `uvicorn --factory xau.main:create_app` ou `python -m xau` (escuta em `API_HOST`, padrão 127.0.0.1).
"""

from __future__ import annotations

import functools
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from xau import __version__
from xau.api import (
    v1_bars,
    v1_calendar,
    v1_calibration,
    v1_dossier,
    v1_fimathe,
    v1_health,
    v1_ingest,
    v1_internal,
    v1_news,
    v1_verdicts,
)
from xau.auth import KeyStore, RateLimiter
from xau.db import make_engine, make_sessionmaker, run_migrations
from xau.jsonutil import dumps, error_body, install_error_handlers, make_response_class
from xau.logging_setup import configure_logging, request_id_var
from xau.services.calendar import calendar_facts
from xau.services.channel import load_channel_rules
from xau.services.news import news_facts
from xau.settings import Settings, get_settings
from xau.timeutil import utcnow
from xau.ui.auth import LoginLimiter
from xau.ui.router import favicon
from xau.ui.router import router as ui_router

log = logging.getLogger("xau.access")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_BODY_METHODS = {"POST", "PUT", "PATCH"}


async def _send_error(send: Send, status: int, code: str, message: str) -> None:
    body = dumps(error_body(code, message))
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})


class BodySizeLimitMiddleware:
    """413 se `Content-Length` > limite **ou** se o corpo realmente recebido passar do limite
    (chunked/mentira)."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        raw_len = headers.get(b"content-length")
        if raw_len is not None:
            try:
                declared = int(raw_len)
            except ValueError:
                await _send_error(send, 400, "bad_request", "invalid Content-Length")
                return
            if declared > self.max_bytes:
                await _send_error(send, 413, "payload_too_large", f"body exceeds {self.max_bytes} bytes")
                return
        if scope.get("method") not in _BODY_METHODS:
            await self.app(scope, receive, send)
            return
        chunks: list[bytes] = []
        size = 0
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            chunk = msg.get("body", b"")
            size += len(chunk)
            if size > self.max_bytes:
                await _send_error(send, 413, "payload_too_large", f"body exceeds {self.max_bytes} bytes")
                return
            chunks.append(chunk)
            if not msg.get("more_body", False):
                break
        body = b"".join(chunks)
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


class RequestContextMiddleware:
    """`request_id` (aceita `X-Request-ID` bem formado), log de acesso JSON e cabeçalhos de segurança.

    O log de acesso registra só método, caminho (sem query string), status, duração e o rótulo da chave.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        rid = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = rid
        token = request_id_var.set(rid)
        status = {"code": 500}
        t0 = time.perf_counter()

        async def send_wrapper(msg: Message) -> None:
            if msg["type"] == "http.response.start":
                status["code"] = msg["status"]
                headers = MutableHeaders(scope=msg)
                headers["X-Request-ID"] = rid
                headers["X-Content-Type-Options"] = "nosniff"
                headers.setdefault("Cache-Control", "no-store")
            await send(msg)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            state = scope.get("state") or {}
            principal = state.get("principal")
            log.info(
                "request",
                extra={
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "status": status["code"],
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "key_label": getattr(principal, "label", "-"),
                },
            )
            request_id_var.reset(token)


def create_app(settings: Settings | None = None, clock: Callable[[], datetime] | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.secret_values())
    if (
        settings.app_env == "prod"
        and settings.ui_access_password is not None
        and settings.ui_session_secret is None
    ):
        log.warning("ui_session_secret_missing")
    if settings.auto_migrate_on:
        run_migrations(settings.database_url)
    engine = make_engine(settings.database_url)
    factory = make_sessionmaker(engine)
    now: Callable[[], datetime] = clock or utcnow

    dev = settings.app_env != "prod"

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        # scheduler dos coletores: só fora de APP_ENV=test (ou SCHEDULER_ENABLED) — ver xau.scheduler
        sched = None
        if settings.scheduler_on:
            from xau.scheduler import CollectorScheduler

            sched = CollectorScheduler(settings, factory, now)
            sched.start()
        application.state.scheduler = sched
        try:
            yield
        finally:
            if sched is not None:
                sched.shutdown()

    app = FastAPI(
        lifespan=lifespan,
        title="XAU Engine",
        version=__version__,
        default_response_class=make_response_class(settings.is_strict),
        docs_url="/docs" if dev else None,
        redoc_url=None,
        openapi_url="/openapi.json" if dev else None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = factory
    app.state.clock = now
    app.state.ui_limiter = LoginLimiter()
    app.state.channel_rules = load_channel_rules(settings)
    app.state.symbols = yaml.safe_load(Path(settings.symbols_config).read_text(encoding="utf-8"))
    # blocos `calendar` e `news` do dossiê vêm dos serviços da fatia E (só dados vistos até `asof`)
    app.state.calendar_provider = functools.partial(calendar_facts, settings=settings)
    app.state.news_provider = functools.partial(news_facts, settings=settings)
    app.state.keystore = KeyStore(
        factory,
        iterations=settings.api_key_hash_iterations,
        clock=now,
        rate_limiter=RateLimiter(settings.rate_limit_per_min),
    )
    app.state.keystore.bootstrap(settings.bootstrap_specs())

    install_error_handlers(app)

    @app.get("/robots.txt", include_in_schema=False)
    def robots() -> PlainTextResponse:
        return PlainTextResponse(
            "User-agent: *\nDisallow: /\n",
            headers={
                "Cache-Control": "public, max-age=86400",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )

    app.include_router(ui_router)
    app.get("/favicon.ico", include_in_schema=False)(favicon)
    app.include_router(v1_health.router)
    app.include_router(v1_ingest.router)
    app.include_router(v1_internal.router)
    app.include_router(v1_bars.router)
    app.include_router(v1_calendar.router)
    app.include_router(v1_news.router)
    app.include_router(v1_verdicts.router)
    app.include_router(v1_calibration.router)
    app.include_router(v1_dossier.router)
    app.include_router(v1_fimathe.router)

    # a ordem importa: o último adicionado é o mais externo
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(RequestContextMiddleware)
    return app


def run() -> None:  # pragma: no cover - ponto de entrada de processo
    import uvicorn

    settings = get_settings()
    kwargs: dict[str, Any] = {
        "host": settings.api_host,
        "port": settings.effective_port,
        "access_log": False,
    }
    uvicorn.run("xau.main:create_app", factory=True, **kwargs)
