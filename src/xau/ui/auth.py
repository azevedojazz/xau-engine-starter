"""Sessões exclusivas do painel. A API usa somente suas próprias chaves."""

import hashlib
import hmac
import math
import re
import secrets
from base64 import urlsafe_b64encode
from collections import OrderedDict
from threading import Lock
from urllib.parse import urlsplit

from fastapi import Request, Response

from xau.auth import client_ip
from xau.settings import Settings

COOKIE = "xau_ui_session"


def _signature(settings: Settings, payload: str) -> str:
    assert settings.ui_access_password is not None
    password = settings.ui_access_password.get_secret_value().encode()
    # Vincula também à senha para invalidar sessões em qualquer rotação.
    seed = (
        settings.ui_session_secret.get_secret_value().encode()
        if settings.ui_session_secret
        else b"xau-ui-session-v1"
    )
    key = hmac.new(seed, password, hashlib.sha256).digest()
    return urlsafe_b64encode(hmac.digest(key, payload.encode(), "sha256")).decode().rstrip("=")


def authenticated(request: Request) -> bool:
    settings: Settings = request.app.state.settings
    if settings.ui_access_password is None:
        return True
    token = request.cookies.get(COOKIE, "")
    match = re.fullmatch(r"(v1\.([0-9]{1,12})\.[\w-]{32})\.([\w-]{43})", token, re.ASCII)
    if not match:
        return False
    payload, expiry, signature = match.groups()
    return hmac.compare_digest(signature, _signature(settings, payload)) and int(expiry) > int(
        request.app.state.clock().timestamp()
    )


def _forwarded_proto(request: Request) -> str:
    return request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()


def same_origin(request: Request) -> bool:
    if request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
        return False
    scheme = _forwarded_proto(request) or request.url.scheme
    expected = f"{scheme}://{request.url.netloc}".lower()
    origin = request.headers.get("origin")
    if origin is not None:
        return origin.lower() == expected
    referer = request.headers.get("referer")
    if referer is None:
        return True
    try:
        url = urlsplit(referer)
    except ValueError:
        return False
    return f"{url.scheme}://{url.netloc}".lower() == expected


def set_session(request: Request, response: Response, *, remember: bool = False, clear: bool = False) -> None:
    token = ""
    max_age: int | None = 0
    if not clear:
        settings: Settings = request.app.state.settings
        ttl = settings.ui_session_ttl_hours * 3600
        max_age = ttl if remember else None
        expiry = int(request.app.state.clock().timestamp()) + (ttl if remember else min(ttl, 43200))
        payload = f"v1.{expiry}.{secrets.token_urlsafe(24)}"
        token = f"{payload}.{_signature(settings, payload)}"
    response.set_cookie(
        COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        samesite="strict",
        path="/",
        secure=request.url.scheme == "https" or _forwarded_proto(request) == "https",
    )


class LoginLimiter:
    """Janela móvel por IP. A verificação e a atualização são atômicas."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._failures: OrderedDict[str, list[float]] = OrderedDict()

    def check(self, request: Request, password: str) -> tuple[bool, int]:
        settings: Settings = request.app.state.settings
        assert settings.ui_access_password is not None
        ip = client_ip(request, settings.trusted_proxy_hops)
        with self._lock:
            now = request.app.state.clock().timestamp()
            window = settings.ui_login_window_s
            recent = [t for t in self._failures.get(ip, []) if t > now - window]
            if len(recent) >= settings.ui_login_max_attempts:
                return False, max(1, math.ceil(recent[0] + window - now))
            expected = settings.ui_access_password.get_secret_value()
            self._failures.pop(ip, None)
            if hmac.compare_digest(
                hashlib.sha256(password.encode()).digest(), hashlib.sha256(expected.encode()).digest()
            ):
                return True, 0
            if len(self._failures) >= 2048:
                self._failures.popitem(last=False)
            self._failures[ip] = [*recent, now]
            return False, 0
