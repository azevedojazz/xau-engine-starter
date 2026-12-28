"""Serialização JSON de todas as respostas da API.

Regras (brief §1, §6 e critérios 2, 3, 23):
- `datetime` → ISO-8601 em UTC com `Z`; chaves terminadas em `_brt` → America/Sao_Paulo com `-03:00`.
- `None`/`NaN`/`inf` nunca saem: em dev/test levantam `NullValueError` (o bug aparece no teste); em prod viram
  `"missing"` e geram um aviso no log.
- Chaves ordenadas (saída determinística, byte a byte).
- Erros sempre no envelope `{"error": {"code": ..., "message": ...}}`.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import uuid
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from xau.calc.types import MISSING
from xau.logging_setup import request_id_var
from xau.timeutil import brt_iso, utc_iso

log = logging.getLogger("xau.json")

_STATUS_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "unavailable",
}


class NullValueError(ValueError):
    """`None` (ou NaN) chegou na serialização: campo sem dado deve ser "missing"."""


class ApiError(StarletteHTTPException):
    """Erro da API com código estável para o envelope."""

    def __init__(
        self, status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(status_code=status_code, detail=message, headers=dict(headers) if headers else None)
        self.code = code
        self.message = message


def to_jsonable(obj: Any, *, strict: bool = True, _path: str = "$") -> Any:
    """Converte `obj` para tipos JSON puros aplicando as regras do módulo."""
    if obj is None:
        return _missing(_path, strict, "None")
    if isinstance(obj, bool | str | int):
        return obj
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return _missing(_path, strict, "non-finite float")
        return obj
    if isinstance(obj, Enum):
        return to_jsonable(obj.value, strict=strict, _path=_path)
    if isinstance(obj, datetime):
        key = _path.rsplit(".", 1)[-1]
        return brt_iso(obj) if key.endswith("_brt") else utc_iso(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return to_jsonable(float(obj), strict=strict, _path=_path)
    if isinstance(obj, BaseModel):
        return to_jsonable(obj.model_dump(mode="python"), strict=strict, _path=_path)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        data = {f.name: getattr(obj, f.name) for f in dataclasses.fields(obj)}
        return to_jsonable(data, strict=strict, _path=_path)
    if isinstance(obj, Mapping):
        return {str(k): to_jsonable(v, strict=strict, _path=f"{_path}.{k}") for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_jsonable(v, strict=strict, _path=f"{_path}[{i}]") for i, v in enumerate(obj)]
    if isinstance(obj, set | frozenset):
        return [to_jsonable(v, strict=strict, _path=f"{_path}[]") for v in sorted(obj)]
    raise TypeError(f"not JSON serializable at {_path}: {type(obj).__name__}")


def _missing(path: str, strict: bool, what: str) -> str:
    if strict:
        raise NullValueError(f'{what} at {path}; use "missing"')
    log.warning("null_replaced_with_missing", extra={"path": path})
    return MISSING


def dumps(obj: Any, *, strict: bool = True) -> bytes:
    """JSON determinístico (chaves ordenadas, compacto, UTF-8)."""
    return json.dumps(
        to_jsonable(obj, strict=strict),
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


class XauJSONResponse(JSONResponse):
    """Resposta JSON padrão da API. `strict` é True salvo em produção (ver `Settings.is_strict`)."""

    media_type = "application/json; charset=utf-8"
    strict: bool = True

    def render(self, content: Any) -> bytes:
        return dumps(content, strict=self.strict)


def make_response_class(strict: bool) -> type[XauJSONResponse]:
    return type("XauJSONResponseConfigured", (XauJSONResponse,), {"strict": strict})


def json_response(request: Request, content: Any, status_code: int = 200) -> Response:
    """Helper que **todo** endpoint usa para responder (não passa pelo `jsonable_encoder` do FastAPI, que
    trocaria `Z` por `+00:00` e não conhece `*_brt`/"missing")."""
    strict = bool(getattr(request.app.state.settings, "is_strict", True))
    return Response(
        content=dumps(content, strict=strict),
        status_code=status_code,
        media_type="application/json; charset=utf-8",
    )


def error_body(code: str, message: str) -> dict[str, dict[str, str]]:
    return {"error": {"code": code, "message": message}}


def error_response(
    status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> Response:
    return Response(
        content=dumps(error_body(code, message)),
        status_code=status_code,
        media_type="application/json; charset=utf-8",
        headers=dict(headers) if headers else None,
    )


def _validation_message(exc: RequestValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:10]:
        loc = ".".join(str(p) for p in err.get("loc", ()))
        # nunca ecoar o valor recebido (pode conter segredo); só local + mensagem
        parts.append(f"{loc}: {err.get('msg', 'invalid')}")
    return "; ".join(parts) or "invalid request"


def install_error_handlers(app: FastAPI) -> None:
    async def http_exc(_: Request, exc: Exception) -> Response:
        assert isinstance(exc, StarletteHTTPException)
        if isinstance(exc, ApiError):
            code, message = exc.code, exc.message
        else:
            code = _STATUS_CODES.get(exc.status_code, f"http_{exc.status_code}")
            message = code if exc.status_code in (401, 403) else str(exc.detail)
        return error_response(exc.status_code, code, message, exc.headers)

    async def validation_exc(_: Request, exc: Exception) -> Response:
        assert isinstance(exc, RequestValidationError)
        return error_response(422, "validation_error", _validation_message(exc))

    async def unhandled(request: Request, exc: Exception) -> Response:
        rid = getattr(request.state, "request_id", None) or request_id_var.get() or uuid.uuid4().hex
        token = request_id_var.set(rid)
        try:
            log.exception("unhandled_error", extra={"error_type": type(exc).__name__})
        finally:
            request_id_var.reset(token)
        return error_response(
            500, "internal_error", "internal error",
            {"Cache-Control": "no-store", "X-Request-ID": rid, "X-Content-Type-Options": "nosniff"},
        )

    app.add_exception_handler(StarletteHTTPException, http_exc)
    app.add_exception_handler(RequestValidationError, validation_exc)
    app.add_exception_handler(Exception, unhandled)
