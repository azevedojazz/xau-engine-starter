"""Cliente HTTP comum dos coletores (brief §7).

- Timeout de 10–15 s (`COLLECTOR_TIMEOUT_S`), User-Agent identificável e genérico (sem dados pessoais).
- Retry exponencial com tenacity, no máximo 3 tentativas, só para falhas transitórias: erro de transporte
  (inclui timeout), 429 e 5xx.
- `Retry-After` (segundos ou data HTTP) é respeitado; se pedir mais que `max_retry_after_s`, desiste na hora
  (o próximo ciclo do scheduler tenta de novo) em vez de segurar o worker.
- Mensagens de erro curtas e sem URL (a URL de algum feed pode carregar chave no futuro).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception,
    stop_after_attempt,
)

from xau.settings import Settings

MAX_ATTEMPTS = 3


class FetchError(Exception):
    """Falha definitiva de busca (depois dos retries). `str(exc)` é seguro para `source_status`."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class _Transient(Exception):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """`Retry-After` em segundos (aceita inteiro ou data HTTP). Valor inválido → `None`."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    ref = now or datetime.now(UTC)
    return max(0.0, (when - ref).total_seconds())


@dataclass
class HttpFetcher:
    timeout_s: float = 12.0
    user_agent: str = "xau-engine/0.1 (self-hosted market-data collector)"
    max_attempts: int = MAX_ATTEMPTS
    base_backoff_s: float = 1.0
    max_retry_after_s: float = 120.0
    sleep: Callable[[float], None] = time.sleep
    transport: httpx.BaseTransport | None = None
    waits: list[float] = field(default_factory=list)
    deadline: float | None = None

    @classmethod
    def from_settings(cls, settings: Settings, **kw: object) -> HttpFetcher:
        return cls(
            timeout_s=settings.collector_timeout_s,
            user_agent=settings.collector_user_agent,
            **kw,  # type: ignore[arg-type]
        )

    def _wait(self, state: RetryCallState) -> float:
        exc = state.outcome.exception() if state.outcome is not None else None
        backoff = self.base_backoff_s * float(2 ** max(state.attempt_number - 1, 0))
        if isinstance(exc, _Transient) and exc.retry_after is not None:
            return max(float(exc.retry_after), 0.0)
        return backoff

    def _once(self, client: httpx.Client, url: str, params: Mapping[str, Any] | None) -> httpx.Response:
        try:
            resp = client.get(url, params=params)
        except httpx.TimeoutException:
            raise _Transient("timeout") from None
        except httpx.TransportError as exc:
            raise _Transient(f"transport error: {type(exc).__name__}") from None
        if resp.status_code == 429 or resp.status_code >= 500:
            retry_after = parse_retry_after(resp.headers.get("Retry-After"))
            if retry_after is not None and retry_after > self.max_retry_after_s:
                raise FetchError(
                    f"http {resp.status_code} (retry-after {int(retry_after)}s too long)", transient=True
                )
            raise _Transient(f"http {resp.status_code}", retry_after)
        if resp.status_code >= 400:
            raise FetchError(f"http {resp.status_code}")
        return resp

    def get(
        self, url: str, *, headers: Mapping[str, str] | None = None, params: Mapping[str, Any] | None = None
    ) -> httpx.Response:
        """GET com retry. Levanta `FetchError` com mensagem curta em caso de falha definitiva."""
        # O cliente também é usado fora da app, sem configure_logging.
        for name in ("httpx", "httpcore"):
            logger = logging.getLogger(name)
            if logger.isEnabledFor(logging.INFO):
                logger.setLevel(logging.WARNING)
        headers = {"User-Agent": self.user_agent, "Accept": "*/*", **(headers or {})}

        def record_sleep(seconds: float) -> None:
            self.waits.append(seconds)
            self.sleep(seconds)

        timeout = self.timeout_s
        if self.deadline is not None:
            timeout = min(timeout, self.deadline - time.monotonic())
            if timeout <= 0:
                raise FetchError("sync deadline exceeded", transient=True)
        with httpx.Client(
            timeout=timeout, headers=headers, follow_redirects=True, transport=self.transport
        ) as client:
            retrying = Retrying(
                stop=stop_after_attempt(self.max_attempts),
                wait=self._wait,
                retry=retry_if_exception(lambda e: isinstance(e, _Transient)),
                sleep=record_sleep,
                reraise=True,
            )
            try:
                return retrying(self._once, client, url, params)
            except _Transient as exc:
                raise FetchError(f"{exc} after {self.max_attempts} attempts", transient=True) from None
            except (httpx.HTTPError, httpx.InvalidURL, ValueError):
                raise FetchError("invalid HTTP request or response") from None
