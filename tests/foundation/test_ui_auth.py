"""Sessão do painel, cache e isolamento da API."""

import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from tests.foundation.conftest import FakeClock, make_settings
from tests.foundation.test_ui import CSP
from xau.logging_setup import JsonFormatter
from xau.main import create_app
from xau.settings import Settings
from xau.ui.auth import COOKIE

PASSWORD = "teste-senha+&á"
SECRET = "secret-ui-session"
FORM = {"password": PASSWORD, "remember": "1"}
XHR = {"X-Requested-With": "xau-ui"}
ASSETS = ("app.js", "app.css", "gradient.js", "chart.js", "lightweight-charts.standalone.production.js")


@pytest.fixture
def settings(db_path: Path) -> Settings:
    return make_settings(db_path, ui_access_password=PASSWORD, ui_session_secret=None)


def test_public(client: TestClient) -> None:
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert robots.text == "User-agent: *\nDisallow: /\n"
    assert robots.headers["content-type"] == "text/plain; charset=utf-8"
    assert robots.headers["cache-control"] == "public, max-age=86400"
    assert robots.headers["x-frame-options"] == "DENY"
    assert robots.headers["referrer-policy"] == "no-referrer"
    assert robots.headers["cross-origin-resource-policy"] == "same-origin"
    page = client.get("/ui")
    assert page.status_code == 200
    assert page.headers["content-type"] == "text/html; charset=utf-8"
    assert page.headers["x-robots-tag"] == "noindex, nofollow, noarchive"
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["content-security-policy"] == (
        "default-src 'none'; script-src 'none'; style-src 'self'; img-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    assert "Acesso restrito" in page.text and "Manter conectado por 7 dias" in page.text
    for term in ("Fimathe", "RVOL", "ADX", "CR", "ZN", "app.js", "chart.js", "bgCanvas", "<script"):
        assert term not in page.text
    for asset in (*ASSETS, "lightweight-charts.NOTICE.txt", "lightweight-charts.LICENSE.txt"):
        denied = client.get("/ui/assets/" + asset)
        assert denied.status_code == 401 and not denied.content
        assert denied.headers["cache-control"] == "no-store"
    for asset in ("login.css", "favicon.ico", "favicon.svg", "apple-touch-icon.png"):
        url = "/ui/assets/" + asset
        response = client.get(url)
        assert response.status_code == 200
        assert client.get(url, headers={"If-None-Match": response.headers["etag"]}).status_code == 304
    assert client.get("/ui/session").json() == {"gate_enabled": True, "authenticated": False}


def test_ip_limit(client: TestClient, clock: FakeClock, settings: Settings) -> None:
    settings.trusted_proxy_hops = 1
    for i in range(5):
        response = client.post(
            "/ui/login", data={"password": "bad"}, headers={"X-Forwarded-For": f"{i}, 1.2.3.4"}
        )
        assert response.status_code == 401 and "Senha incorreta." in response.text
        assert response.headers["cache-control"] == "no-store"
    headers = {"X-Forwarded-For": "1.2.3.4"}
    blocked = client.post("/ui/login", data=FORM, headers=headers)
    assert blocked.status_code == 429 and blocked.headers["retry-after"] == "300"
    assert "Muitas tentativas. Aguarde alguns minutos." in blocked.text
    assert client.post("/ui/login", data=FORM, follow_redirects=False).status_code == 303
    clock.advance(seconds=300)
    assert client.post("/ui/login", data=FORM, headers=headers, follow_redirects=False).status_code == 303


def test_untrusted_forwarding_cannot_reset_login_limit(client: TestClient, settings: Settings) -> None:
    settings.ui_login_max_attempts = 1
    assert settings.trusted_proxy_hops == 0
    bad = client.post("/ui/login", data={"password": "bad"}, headers={"X-Forwarded-For": "192.0.2.1"})
    assert bad.status_code == 401
    assert client.post("/ui/login", data=FORM, headers={"X-Forwarded-For": "192.0.2.2"}).status_code == 429


def test_production_warns_without_session_secret(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    warnings = []
    monkeypatch.setattr("xau.main.log.warning", warnings.append)
    settings.app_env = "prod"
    settings.auto_migrate = False
    app = create_app(settings)
    app.state.engine.dispose()
    assert warnings == ["ui_session_secret_missing"]


def test_success_resets_failures(client: TestClient, settings: Settings) -> None:
    settings.ui_login_max_attempts = 2
    for _ in range(3):
        assert client.post("/ui/login", data={"password": "bad"}).status_code == 401
        assert client.post("/ui/login", data=FORM, follow_redirects=False).status_code == 303


def test_csrf_and_https(client: TestClient) -> None:
    for origin in ("https://evil.example", "https://testserver", "null"):
        headers = {"Origin": origin}
        assert client.post("/ui/login", data=FORM, headers=headers).status_code == 403
        assert client.post("/ui/logout", headers=XHR | headers).status_code == 403
    for headers in (
        {"Sec-Fetch-Site": " Cross-Site ", "Origin": "http://testserver"},
        {"Referer": "http://testserver.evil.example/ui"},
        {"Referer": "https://testserver/ui"},
        {"Referer": "http://["},
    ):
        assert client.post("/ui/login", data=FORM, headers=headers).status_code == 403
    same_site = {"Referer": "http://testserver/ui?login=1"}
    assert client.post("/ui/login", data=FORM, headers=same_site, follow_redirects=False).status_code == 303
    assert client.post("/ui/logout").status_code == 403
    proxy = {"Origin": "https://testserver", "X-Forwarded-Proto": "https, http"}
    response = client.post("/ui/login", data=FORM, headers=proxy, follow_redirects=False)
    assert response.status_code == 303 and "Secure" in response.headers["set-cookie"]
    assert "Secure" in client.post("/ui/logout", headers=XHR | proxy).headers["set-cookie"]


def test_login_logout(client: TestClient) -> None:
    login = client.post("/ui/login", data=FORM, follow_redirects=False)
    assert login.status_code == 303 and login.headers["location"] == "/ui"
    cookie = login.headers["set-cookie"]
    for flag in ("HttpOnly", "SameSite=strict", "Path=/", "Max-Age=604800", "xau_ui_session=v1."):
        assert flag in cookie
    assert "Secure" not in cookie
    page = client.get("/ui")
    assert "bgCanvas" in page.text and page.headers["content-security-policy"] == CSP
    assert page.headers["cache-control"] == "no-store"
    for asset in ASSETS:
        response = client.get("/ui/assets/" + asset)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    session = client.get("/ui/session")
    assert session.json() == {"gate_enabled": True, "authenticated": True}
    assert session.headers["cache-control"] == "no-store"
    assert client.get("/v1/health").status_code == 401
    logout = client.post("/ui/logout", headers=XHR)
    assert logout.status_code == 200 and logout.json() == {"ok": True}
    assert "Max-Age=0" in logout.headers["set-cookie"] and COOKIE not in client.cookies
    assert logout.headers["cache-control"] == "no-store"
    assert "Acesso restrito" in client.get("/ui").text
    assert client.get("/ui/assets/app.js").status_code == 401


@pytest.mark.parametrize("remember,hours", [(True, 168), (False, 12)])
def test_expiry(client: TestClient, clock: FakeClock, remember: bool, hours: int) -> None:
    login = client.post(
        "/ui/login", data=FORM if remember else {"password": PASSWORD}, follow_redirects=False
    )
    assert ("Max-Age=" in login.headers["set-cookie"]) == remember
    clock.advance(hours=hours, seconds=-1)
    assert client.get("/ui/session").json()["authenticated"]
    clock.advance(seconds=1)
    assert not client.get("/ui/session").json()["authenticated"]


@pytest.mark.parametrize("secret", [None, SECRET])
def test_restart_rotation_and_tamper(
    client: TestClient, settings: Settings, clock: FakeClock, secret: str | None
) -> None:
    settings.ui_session_secret = SecretStr(secret) if secret else None
    client.post("/ui/login", data=FORM)
    token = client.cookies[COOKIE]
    restarted = create_app(settings, clock)
    try:
        with TestClient(restarted) as other:
            other.cookies.set(COOKIE, token)
            assert other.get("/ui/session").json()["authenticated"]
            other.cookies.set(COOKIE, token[:-1] + ("A" if token[-1] != "A" else "B"))
            assert not other.get("/ui/session").json()["authenticated"]
    finally:
        restarted.state.engine.dispose()
    settings.ui_access_password = SecretStr("new-password")
    assert not client.get("/ui/session").json()["authenticated"]


def test_settings_and_redaction(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UI_ACCESS_PASSWORD", PASSWORD)
    monkeypatch.setenv("UI_SESSION_SECRET", SECRET)
    settings = make_settings(db_path)
    assert {PASSWORD, SECRET} <= set(settings.secret_values())
    record = logging.makeLogRecord({"msg": f"{PASSWORD} {SECRET}"})
    assert "*** ***" in JsonFormatter(settings.secret_values()).format(record)
    with pytest.raises(ValidationError, match="UI_ACCESS_PASSWORD"):
        make_settings(db_path, ui_access_password=" 1234567 ")
    blank = make_settings(db_path, ui_access_password=" ", ui_session_secret="")
    assert blank.ui_access_password is blank.ui_session_secret is None


def test_schema_and_disabled(client: TestClient, app: FastAPI, settings: Settings) -> None:
    settings.ui_session_secret = SecretStr(SECRET)
    schema = str(app.openapi())
    for path in ("/ui/login", "/ui/logout", "/ui/session", "/robots.txt"):
        assert path not in schema
    for text in (
        schema,
        client.get("/ui").text,
        client.get("/ui/session").text,
        client.post("/ui/login", data=FORM).text,
    ):
        assert PASSWORD not in text and SECRET not in text
    settings.ui_access_password = None
    client.cookies.clear()
    assert client.get("/ui/session").json() == {"gate_enabled": False, "authenticated": True}
    assert client.post("/ui/login", follow_redirects=False).status_code == 303
    assert "bgCanvas" in client.get("/ui").text
