"""Autenticação por `X-API-Key` (brief §4).

- No banco fica só `pbkdf2_sha256$<iterações>$<salt>$<hash>` (salt aleatório por chave; comparação em tempo
  constante). O valor da chave nunca é gravado nem logado.
- Escopos: `read`, `verdicts`, `ingest`, `admin`. Hierarquia (DECISÃO DE PROJETO): `admin` inclui todos;
  `verdicts` inclui `read` (o Trader usa uma chave `verdicts` para ler o dossiê e gravar vereditos);
  `ingest` é isolado (a chave do MT5 não lê dados).
- 401 sem detalhe; 403 escopo insuficiente; 429 com `Retry-After` (limite por chave, em memória, janela de
  60 s).
- Cache em memória (por processo) do SHA-256 da chave → id, para não pagar o PBKDF2 a cada requisição.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from xau.db import BOOTSTRAP_ADVISORY_LOCK_KEY, acquire_write_lock
from xau.jsonutil import ApiError
from xau.models import ApiKey

log = logging.getLogger("xau.auth")

Scope = Literal["read", "verdicts", "ingest", "admin"]
SCOPES: tuple[Scope, ...] = ("read", "verdicts", "ingest", "admin")
_IMPLIES: dict[str, frozenset[str]] = {
    "admin": frozenset(SCOPES),
    "verdicts": frozenset({"verdicts", "read"}),
    "read": frozenset({"read"}),
    "ingest": frozenset({"ingest"}),
}
_ALGO = "pbkdf2_sha256"
_MIN_KEY_LEN = 16
_LAST_USED_THROTTLE = timedelta(seconds=60)

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def client_ip(request: Request, trusted_proxy_hops: int) -> str:
    peer = request.client
    if trusted_proxy_hops <= 0:
        return peer.host if peer else "unknown"
    chain = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
    if peer:
        chain.append(peer.host)
    return chain[max(0, len(chain) - 1 - trusted_proxy_hops)] if chain else "unknown"


def scope_allows(granted: str, required: str) -> bool:
    return required in _IMPLIES.get(granted, frozenset())


def hash_key(key: str, iterations: int) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", key.encode("utf-8"), salt, iterations)
    b64 = base64.b64encode
    return f"{_ALGO}${iterations}${b64(salt).decode()}${b64(digest).decode()}"


def verify_key(key: str, stored: str) -> bool:
    try:
        algo, iters_s, salt_b64, hash_b64 = stored.split("$")
        if algo != _ALGO:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        iterations = int(iters_s)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", key.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(digest, expected)


def generate_key() -> str:
    return secrets.token_urlsafe(32)


def parse_bootstrap(raw: str) -> list[tuple[Scope, str]]:
    """`scope:key,scope:key` → lista. Erros de formato não ecoam a chave."""
    out: list[tuple[Scope, str]] = []
    for i, part in enumerate(p.strip() for p in raw.split(",")):
        if not part:
            continue
        scope, sep, key = part.partition(":")
        scope, key = scope.strip(), key.strip()
        if not sep or scope not in SCOPES:
            raise ValueError(f"API_KEYS_BOOTSTRAP entry #{i}: invalid scope (expected one of {SCOPES})")
        if len(key) < _MIN_KEY_LEN:
            raise ValueError(f"API_KEYS_BOOTSTRAP entry #{i}: key shorter than {_MIN_KEY_LEN} chars")
        out.append((scope, key))
    return out


@dataclass(frozen=True, slots=True)
class Principal:
    key_id: int
    label: str
    scope: str
    expires_at: datetime | None


class RateLimiter:
    """Janela deslizante de 60 s por chave, em memória (um processo)."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = per_minute
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, bucket: str) -> int | None:
        """Registra uma requisição; devolve `None` se permitida ou os segundos para `Retry-After`."""
        now = self._clock()
        with self._lock:
            q = self._hits.setdefault(bucket, deque())
            while q and q[0] <= now - 60.0:
                q.popleft()
            if len(q) >= self.per_minute:
                return max(1, math.ceil(q[0] + 60.0 - now))
            q.append(now)
            return None

    def blocked(self, bucket: str) -> int | None:
        """Como `hit`, mas sem registrar: devolve os segundos para `Retry-After` se o balde está cheio."""
        now = self._clock()
        with self._lock:
            q = self._hits.get(bucket)
            if not q:
                return None
            while q and q[0] <= now - 60.0:
                q.popleft()
            if len(q) >= self.per_minute:
                return max(1, math.ceil(q[0] + 60.0 - now))
            return None


class KeyStore:
    def __init__(
        self,
        factory: sessionmaker[Session],
        iterations: int,
        clock: Callable[[], datetime],
        rate_limiter: RateLimiter,
        failed_limiter: RateLimiter | None = None,
        cache_ttl_s: int = 30,
        negative_ttl_s: int = 5,
    ) -> None:
        self._factory = factory
        self._iterations = iterations
        self._clock = clock
        self.rate_limiter = rate_limiter
        self.failed_limiter = failed_limiter or RateLimiter(30)
        self._cache_ttl = timedelta(seconds=cache_ttl_s)
        self._negative_ttl = timedelta(seconds=negative_ttl_s)
        self._revocation_gen = 0
        self._cache: dict[bytes, tuple[Principal, datetime]] = {}
        self._negative: OrderedDict[bytes, datetime] = OrderedDict()
        self._last_used: dict[int, datetime] = {}
        self._lock = threading.Lock()

    # --- gestão ---
    def bootstrap(self, raw: str | None) -> int:
        """Cria as chaves de `API_KEYS_BOOTSTRAP` que ainda não existem. Idempotente. Devolve quantas
        criou."""
        if not raw:
            return 0
        created = 0
        with self._factory() as s:
            acquire_write_lock(s, BOOTSTRAP_ADVISORY_LOCK_KEY)
            rows = list(s.scalars(select(ApiKey)))
            for i, (scope, key) in enumerate(parse_bootstrap(raw)):
                if any(verify_key(key, r.key_hash) for r in rows):
                    continue
                row = ApiKey(
                    key_hash=hash_key(key, self._iterations),
                    scope=scope,
                    label=f"bootstrap-{scope}-{i}",
                    created_at=self._clock(),
                )
                s.add(row)
                rows.append(row)
                created += 1
            s.commit()
        with self._lock:
            self._negative.clear()
        log.info("api_keys_bootstrap", extra={"keys_created": created})
        return created

    def create(self, scope: Scope, label: str, expires_at: datetime | None = None) -> str:
        """Cria uma chave nova e devolve o valor (única vez em que ele existe em claro)."""
        key = generate_key()
        with self._factory() as s:
            s.add(
                ApiKey(
                    key_hash=hash_key(key, self._iterations),
                    scope=scope,
                    label=label,
                    created_at=self._clock(),
                    expires_at=expires_at,
                )
            )
            s.commit()
        with self._lock:
            self._negative.clear()
        return key

    def revoke(self, key_id: int) -> bool:
        with self._factory() as s:
            row = s.get(ApiKey, key_id)
            if row is None:
                return False
            row.revoked_at = self._clock()
            s.commit()
        with self._lock:
            self._revocation_gen += 1
            self._cache = {k: p for k, p in self._cache.items() if p[0].key_id != key_id}
        return True

    # --- verificação ---
    def authenticate_cached(self, key: str) -> Principal | None:
        fp = hashlib.sha256(key.encode("utf-8")).digest()
        now = self._clock()
        with self._lock:
            entry = self._cache.get(fp)
        if entry is None or entry[1] <= now:
            return None
        return self._accept(entry[0], now)

    def authenticate(self, key: str) -> Principal | None:
        fp = hashlib.sha256(key.encode("utf-8")).digest()
        now = self._clock()
        with self._lock:
            if self._negative.get(fp, now) > now:
                return None
            self._negative.pop(fp, None)
            entry = self._cache.get(fp)
            cached = entry[0] if entry and entry[1] > now else None
            generation = self._revocation_gen
        while cached is None:
            principal = self._lookup(key)
            with self._lock:
                if generation != self._revocation_gen:
                    generation = self._revocation_gen
                    continue
                if principal is None:
                    self._cache.pop(fp, None)
                    self._negative[fp] = now + self._negative_ttl
                    while len(self._negative) > 1024:
                        self._negative.popitem(last=False)
                    return None
                cached = principal
                self._negative.pop(fp, None)
                self._cache[fp] = (cached, now + self._cache_ttl)
        return self._accept(cached, now)

    def _accept(self, cached: Principal, now: datetime) -> Principal | None:
        if cached.expires_at is not None and cached.expires_at <= now:
            return None
        self._touch(cached.key_id, now)
        return cached

    def _lookup(self, key: str) -> Principal | None:
        with self._factory() as s:
            rows = s.scalars(select(ApiKey).where(ApiKey.revoked_at.is_(None))).all()
        found: Principal | None = None
        for r in rows:  # percorre todas (tempo não depende de qual chave casou)
            if verify_key(key, r.key_hash) and found is None:
                found = Principal(key_id=r.id, label=r.label, scope=r.scope, expires_at=r.expires_at)
        return found

    def _touch(self, key_id: int, now: datetime) -> None:
        with self._lock:
            last = self._last_used.get(key_id)
            if last is not None and now - last < _LAST_USED_THROTTLE:
                return
            self._last_used[key_id] = now
        with self._factory() as s:
            row = s.get(ApiKey, key_id)
            if row is not None:
                row.last_used_at = now
                s.commit()


def _unauthorized() -> ApiError:
    return ApiError(401, "unauthorized", "unauthorized")


def require_scope(scope: Scope) -> Callable[..., Principal]:
    """Dependência FastAPI: exige `X-API-Key` válida com o escopo `scope` (ou um que o inclua)."""

    def dependency(request: Request, x_api_key: str | None = Depends(api_key_header)) -> Principal:
        store: KeyStore = request.app.state.keystore
        if not x_api_key:
            raise _unauthorized()
        client = client_ip(request, request.app.state.settings.trusted_proxy_hops)
        principal = store.authenticate_cached(x_api_key)
        if principal is None:
            blocked = store.failed_limiter.blocked(f"fail:{client}")
            if blocked is not None:
                raise ApiError(429, "rate_limited", "too many requests", {"Retry-After": str(blocked)})
            principal = store.authenticate(x_api_key)
        if principal is None:
            retry = store.failed_limiter.hit(f"fail:{client}")
            if retry is not None:
                raise ApiError(429, "rate_limited", "too many requests", {"Retry-After": str(retry)})
            log.warning("auth_failed", extra={"client": client})
            raise _unauthorized()
        request.state.principal = principal
        retry = store.rate_limiter.hit(f"key:{principal.key_id}")
        if retry is not None:
            log.warning("rate_limited", extra={"key_label": principal.label})
            raise ApiError(429, "rate_limited", "too many requests", {"Retry-After": str(retry)})
        if not scope_allows(principal.scope, scope):
            raise ApiError(403, "forbidden", "forbidden")
        return principal

    return dependency
