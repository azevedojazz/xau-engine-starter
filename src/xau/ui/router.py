"""Interface com acesso opcional por senha."""

from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from starlette.staticfiles import StaticFiles

from xau.ui.auth import LoginLimiter, authenticated, same_origin, set_session

router = APIRouter(prefix="/ui", include_in_schema=False)
ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
PUBLIC = {"login.css", "favicon.svg", "favicon.ico", "apple-touch-icon.png"}
TYPES = {
    "login.css": "text/css",
    "favicon.svg": "image/svg+xml",
    "favicon.ico": "image/x-icon",
    "apple-touch-icon.png": "image/png",
    "app.css": "text/css",
    "app.js": "application/javascript",
    "chart.js": "application/javascript",
    "gradient.js": "application/javascript",
    "lightweight-charts.standalone.production.js": "application/javascript",
    "lightweight-charts.LICENSE.txt": "text/plain",
    "lightweight-charts.NOTICE.txt": "text/plain",
}
_static = StaticFiles(directory=ROOT)
HEADERS = {
    "Cache-Control": "no-cache",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}


PRIVATE = {**HEADERS, "Cache-Control": "no-store"}
LOGIN_HTML = (ROOT / "login.html").read_text(encoding="utf-8")


def _login_page(status: int = 200, message: str = "") -> Response:
    headers = {
        **PRIVATE,
        # Um POST com no-referrer pode enviar Origin: null.
        "Referrer-Policy": "same-origin",
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'none'; style-src 'self'; img-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        ),
    }
    return HTMLResponse(LOGIN_HTML.replace("<!-- error -->", message), status, headers)


@router.get("/session")
def session(request: Request) -> Response:
    enabled = request.app.state.settings.ui_access_password is not None
    return JSONResponse({"gate_enabled": enabled, "authenticated": authenticated(request)}, headers=PRIVATE)


@router.post("/login")
async def login(request: Request) -> Response:
    response = RedirectResponse("/ui", status_code=303, headers=PRIVATE)
    if request.app.state.settings.ui_access_password is None:
        return response
    if not same_origin(request):
        return Response(status_code=403, headers=PRIVATE)
    if (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
        != "application/x-www-form-urlencoded"
    ):
        return Response(status_code=415, headers=PRIVATE)
    try:
        form = parse_qs((await request.body()).decode(), max_num_fields=8, errors="strict")
    except ValueError:
        return Response(status_code=400, headers=PRIVATE)
    limiter: LoginLimiter = request.app.state.ui_limiter
    valid, retry = limiter.check(request, form.get("password", [""])[0])
    if retry:
        blocked = _login_page(429, "Muitas tentativas. Aguarde alguns minutos.")
        blocked.headers["Retry-After"] = str(retry)
        return blocked
    if not valid:
        return _login_page(401, "Senha incorreta.")
    set_session(request, response, remember=form.get("remember") == ["1"])
    return response


@router.post("/logout")
def logout(request: Request) -> Response:
    if request.headers.get("x-requested-with") != "xau-ui" or not same_origin(request):
        return Response(status_code=403, headers=PRIVATE)
    response = JSONResponse({"ok": True}, headers=PRIVATE)
    set_session(request, response, clear=True)
    return response


def _file(request: Request, path: Path, mime: str) -> Response:
    headers = HEADERS.copy()
    if request.app.state.settings.ui_access_password and path.name not in PUBLIC:
        headers["Cache-Control"] = "no-store"
    elif mime.startswith("image/") or path.name == "lightweight-charts.standalone.production.js":
        headers["Cache-Control"] = "public, max-age=86400"
    if mime.startswith("text/") or mime in {"application/javascript", "image/svg+xml"}:
        mime += "; charset=utf-8"
    response = FileResponse(path, media_type=mime, headers=headers, stat_result=path.stat())
    if headers["Cache-Control"] != "no-store" and _static.is_not_modified(response.headers, request.headers):
        return Response(status_code=304, headers={**headers, "ETag": response.headers["etag"]})
    return response


@router.get("")
def index(request: Request) -> Response:
    if not authenticated(request):
        return _login_page()
    return _file(request, ROOT / "index.html", "text/html")


@router.get("/assets/{asset_path}")
def asset(request: Request, asset_path: str) -> Response:
    if asset_path not in TYPES:
        raise HTTPException(404)
    if asset_path not in PUBLIC and not authenticated(request):
        return Response(status_code=401, headers=PRIVATE)
    path = ASSETS / asset_path
    if not path.is_file() or path.resolve().parent != ASSETS:
        raise HTTPException(404)
    return _file(request, path, TYPES[asset_path])


def favicon(request: Request) -> Response:
    return asset(request, "favicon.ico")
