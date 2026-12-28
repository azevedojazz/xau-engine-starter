from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.foundation.conftest import KEYS, FakeClock, hdr, make_settings
from xau.auth import KeyStore, RateLimiter, hash_key, parse_bootstrap, scope_allows, verify_key
from xau.main import create_app
from xau.models import ApiKey


def test_hash_and_verify() -> None:
    h = hash_key("some-long-secret-key", 1000)
    assert h.startswith("pbkdf2_sha256$1000$") and "some-long-secret-key" not in h
    assert verify_key("some-long-secret-key", h)
    assert not verify_key("other-long-secret-key", h)
    assert hash_key("some-long-secret-key", 1000) != h  # salt aleatório
    assert not verify_key("x", "garbage")
    assert not verify_key("x", "md5$1$a$b")


def test_parse_bootstrap() -> None:
    assert parse_bootstrap(" read:abcdefghijklmnop , ,ingest:qrstuvwxyz012345") == [
        ("read", "abcdefghijklmnop"),
        ("ingest", "qrstuvwxyz012345"),
    ]
    with pytest.raises(ValueError, match="invalid scope") as e1:
        parse_bootstrap("root:abcdefghijklmnop")
    with pytest.raises(ValueError, match="shorter") as e2:
        parse_bootstrap("read:tinyk")
    assert "abcdefghijklmnop" not in str(e1.value) and "tinyk" not in str(e2.value)


def test_scope_hierarchy() -> None:
    assert scope_allows("admin", "ingest") and scope_allows("verdicts", "read")
    assert not scope_allows("read", "verdicts") and not scope_allows("ingest", "read")
    assert not scope_allows("bogus", "read")


def test_keys_stored_only_as_hash_and_bootstrap_idempotent(
    app: FastAPI, db_path: Path, clock: FakeClock
) -> None:
    with app.state.sessionmaker() as s:
        rows = list(s.scalars(select(ApiKey)))
    assert len(rows) == 4 and {r.scope for r in rows} == set(KEYS)
    raw = db_path.read_bytes() + (
        db_path.with_name(db_path.name + "-wal").read_bytes()
        if db_path.with_name(db_path.name + "-wal").exists()
        else b""
    )
    for key in KEYS.values():
        assert key.encode() not in raw
    # segunda inicialização com o mesmo bootstrap não cria nada
    app2 = create_app(make_settings(db_path), clock=clock)
    assert app2.state.keystore.bootstrap(",".join(f"{s}:{k}" for s, k in KEYS.items())) == 0
    with app2.state.sessionmaker() as s:
        assert len(list(s.scalars(select(ApiKey)))) == 4
    app2.state.engine.dispose()


def test_health_auth_codes(client: TestClient) -> None:
    r = client.get("/v1/health")
    assert r.status_code == 401 and r.json() == {"error": {"code": "unauthorized", "message": "unauthorized"}}
    assert client.get("/v1/health", headers={"X-API-Key": "wrong-key-0123456789"}).status_code == 401
    assert client.get("/v1/health", headers=hdr("read")).status_code == 200
    assert client.get("/v1/health", headers=hdr("verdicts")).status_code == 200
    assert client.get("/v1/health", headers=hdr("admin")).status_code == 200
    r = client.get("/v1/health", headers=hdr("ingest"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    r = client.post("/v1/ingest/quote", headers=hdr("read"), json={})
    assert r.status_code == 403


def test_expired_and_revoked_keys(app: FastAPI, client: TestClient, clock: FakeClock) -> None:
    store = app.state.keystore
    key = store.create("read", "temp", expires_at=clock.now + timedelta(minutes=5))
    assert client.get("/v1/health", headers={"X-API-Key": key}).status_code == 200
    clock.advance(minutes=6)
    assert client.get("/v1/health", headers={"X-API-Key": key}).status_code == 401
    key2 = store.create("read", "temp2")
    assert client.get("/v1/health", headers={"X-API-Key": key2}).status_code == 200
    with app.state.sessionmaker() as s:
        row = s.scalars(select(ApiKey).where(ApiKey.label == "temp2")).one()
        assert row.last_used_at == clock.now
    assert store.revoke(row.id) and not store.revoke(99999)
    assert client.get("/v1/health", headers={"X-API-Key": key2}).status_code == 401


def test_rate_limit_429_with_retry_after(db_path: Path, clock: FakeClock) -> None:
    app = create_app(make_settings(db_path, rate_limit_per_min=3), clock=clock)
    c = TestClient(app)
    for _ in range(3):
        assert c.get("/v1/health", headers=hdr("read")).status_code == 200
    r = c.get("/v1/health", headers=hdr("read"))
    assert r.status_code == 429
    assert 1 <= int(r.headers["Retry-After"]) <= 60
    assert r.json()["error"]["code"] == "rate_limited"
    # outra chave tem a própria cota
    assert c.get("/v1/health", headers=hdr("admin")).status_code == 200
    app.state.engine.dispose()


def test_failed_auth_is_rate_limited(client: TestClient) -> None:
    codes = [
        client.get("/v1/health", headers={"X-API-Key": f"bad-key-{i:04d}-xxxxxxxx"}).status_code
        for i in range(35)
    ]
    assert codes[:30] == [401] * 30 and codes[-1] == 429


def test_blocked_ip_skips_key_lookup(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for i in range(30):
        client.get("/v1/health", headers={"X-API-Key": f"bad-key-{i:04d}-xxxxxxxx"})
    store = client.app.state.keystore  # type: ignore[attr-defined]
    calls: list[str] = []
    monkeypatch.setattr(store, "authenticate", lambda key: calls.append(key))
    r = client.get("/v1/health", headers={"X-API-Key": "another-bad-key-xxxxxxxx"})
    assert r.status_code == 429 and r.headers["Retry-After"]
    assert calls == []


def test_cached_key_survives_shared_ip_block(app: FastAPI, client: TestClient, clock: FakeClock) -> None:
    store = app.state.keystore
    store.failed_limiter = RateLimiter(1)
    app.state.settings.trusted_proxy_hops = 2
    peer = {"X-Forwarded-For": "forged, 192.0.2.1, , proxy"}
    assert client.get("/v1/health", headers=peer | hdr("read")).status_code == 200
    assert client.get("/v1/health", headers=peer | {"X-API-Key": "bad"}).status_code == 401
    assert client.get("/v1/health", headers=peer | hdr("admin")).status_code == 429
    assert client.get("/v1/health", headers=peer | hdr("read")).status_code == 200
    other = {"X-Forwarded-For": "forged, 192.0.2.2, proxy"}
    assert client.get("/v1/health", headers=other | hdr("admin")).status_code == 200
    clock.advance(seconds=30)
    assert client.get("/v1/health", headers=peer | hdr("read")).status_code == 429


def test_cached_expiry_without_lookup(
    app: FastAPI, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = app.state.keystore
    key = store.create("read", "short", expires_at=clock() + timedelta(seconds=1))
    principal = store.authenticate(key)
    monkeypatch.setattr(store, "_lookup", lambda _: pytest.fail("unexpected lookup"))
    assert principal and store.authenticate_cached(key) == principal
    assert store.authenticate_cached("unknown") is None
    clock.advance(seconds=1)
    assert store.authenticate_cached(key) is None


def test_rate_limiter_blocked_does_not_record() -> None:
    now = [0.0]
    rl = RateLimiter(1, clock=lambda: now[0])
    assert rl.blocked("k") is None
    assert rl.hit("k") is None
    assert rl.blocked("k") == 60
    now[0] = 60.0
    assert rl.blocked("k") is None
    assert rl.hit("k") is None


def test_rate_limiter_window() -> None:
    now = [0.0]
    rl = RateLimiter(2, clock=lambda: now[0])
    assert rl.hit("k") is None and rl.hit("k") is None
    assert rl.hit("k") == 60
    now[0] = 59.5
    assert rl.hit("k") == 1
    now[0] = 60.0
    assert rl.hit("k") is None


def test_key_cache_ttls_propagate_between_instances(app: FastAPI, clock: FakeClock) -> None:
    reader = app.state.keystore
    writer = KeyStore(app.state.sessionmaker, 1000, clock, RateLimiter(30))
    key = "cross-instance-test-key"
    assert reader.authenticate(key) is None
    assert writer.bootstrap(f"read:{key}") == 1
    clock.advance(seconds=4)
    assert reader.authenticate(key) is None
    clock.advance(seconds=1)
    principal = reader.authenticate(key)
    assert principal and writer.revoke(principal.key_id)
    clock.advance(seconds=29)
    assert reader.authenticate(key) == principal
    clock.advance(seconds=1)
    assert reader.authenticate(key) is None


def test_concurrent_bootstraps_create_one_key(app: FastAPI, clock: FakeClock) -> None:
    barrier = Barrier(4)

    def bootstrap(_: int) -> int:
        store = KeyStore(app.state.sessionmaker, 1000, clock, RateLimiter(30))
        barrier.wait(timeout=5)
        return store.bootstrap("read:concurrent-bootstrap-key")

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(bootstrap, range(4))) == [0, 0, 0, 1]


def test_revocation_during_lookup(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    store: KeyStore = app.state.keystore
    lookup = store._lookup
    key = store.create("read", "race")
    principal = lookup(key)
    assert principal
    barrier = Barrier(2, timeout=5)

    def paused(value: str):
        result = lookup(value)
        if result is not None:
            barrier.wait()
            barrier.wait()
        return result

    monkeypatch.setattr(store, "_lookup", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(store.authenticate, key)
        barrier.wait()
        assert store.revoke(principal.key_id)
        barrier.wait()
        assert pending.result(timeout=5) is None
    assert store.authenticate(key) is None
