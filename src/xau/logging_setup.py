"""Logs JSON estruturados com `request_id` e redação de segredos (defesa em profundidade: o código já não loga
chaves nem senhas; o filtro troca por `***` qualquer valor secreto conhecido que escape)."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from copy import copy
from datetime import UTC, datetime
from typing import Any, TextIO

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}
_HANDLER_NAME = "xau-json"


class JsonFormatter(logging.Formatter):
    def __init__(self, secrets: list[str] | None = None) -> None:
        super().__init__()
        variants = {
            value
            for s in secrets or []
            if s
            for value in (s, repr(s)[1:-1], json.dumps(s)[1:-1], json.dumps(s, ensure_ascii=False)[1:-1])
        }
        self.secrets = sorted(variants, key=len, reverse=True)

    def _redact(self, text: str) -> str:
        for s in self.secrets:
            if s in text:
                text = text.replace(s, "***")
        return text

    def _clean(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {self._redact(str(k)): self._clean(v) for k, v in value.items()}
        if isinstance(value, tuple):
            return tuple(self._clean(v) for v in value)
        if isinstance(value, list):
            return [self._clean(v) for v in value]
        if isinstance(value, (int, float, bool)) or value is None:
            return value
        return self._redact(str(value))

    def format(self, record: logging.LogRecord) -> str:
        record = copy(record)
        record.args = self._clean(record.args)
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        for k, v in record.__dict__.items():
            if k not in _RESERVED and not k.startswith("_"):
                payload[k] = v
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(self._clean(payload), ensure_ascii=False, sort_keys=True)


def configure_logging(
    level: str = "INFO", secrets: list[str] | None = None, stream: TextIO | None = None
) -> None:
    """Instala (ou substitui) o handler JSON no logger raiz. Idempotente."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if h.get_name() == _HANDLER_NAME:
            root.removeHandler(h)
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(JsonFormatter(secrets))
    root.addHandler(handler)
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
