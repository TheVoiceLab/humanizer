import logging
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import auth
from .config import get_settings

log = logging.getLogger("app_server")
settings = get_settings()
PAGES = Path(__file__).resolve().parents[1] / "pages"  # app_server/pages
HOME = "/app.html"  # where signed-in users land; "/" is the sign-in page

app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    https_only=settings.cookie_secure,
    same_site="lax",
    max_age=8 * 3600,
)


@app.middleware("http")
async def revalidate_pages(request: Request, call_next):
    """Browsers re-check pages, scripts and styles on every load, so edits show up right away."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache"
    return response


def safe_next(value: str | None) -> str:
    """Allow only local paths, to prevent open redirects."""
    if value and value.startswith("/") and not value.startswith(("//", "/\\")):
        return value
    return HOME


def current_user(request: Request) -> dict | None:
    return request.session.get("user")


def require_user(request: Request) -> dict:
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=307, headers={"Location": f"/login?next={request.url.path}"})
    return user


def api_user(request: Request) -> dict:
    """For JSON APIs: answers 401 instead of redirecting to the sign-in page."""
    user = current_user(request)
    if not user or not user.get("id"):
        raise HTTPException(401, "Not signed in")
    return user


@app.get("/", include_in_schema=False)
def root(request: Request):
    if current_user(request):
        return RedirectResponse(HOME)
    return FileResponse(PAGES / "login.html")


@app.get("/login", include_in_schema=False)
def login_page():
    return FileResponse(PAGES / "login.html")


@app.get("/app.html", include_in_schema=False)
def app_page(_: dict = Depends(require_user)):
    return FileResponse(PAGES / "app.html")


@app.get("/api/providers")
def list_providers():
    return [{"key": p.key, "label": p.label} for p in auth.providers(get_settings()).values()]


@app.get("/login/{provider}")
def login(request: Request, provider: str, next: str = HOME):
    s = get_settings()
    if provider not in auth.providers(s):
        raise HTTPException(404, "Unknown provider")
    flow = auth.start_flow(s, provider)
    request.session["flow"] = {"provider": provider, "data": flow, "next": safe_next(next)}
    return RedirectResponse(flow["auth_uri"])


@app.get("/auth/callback/{provider}")
def callback(request: Request, provider: str):
    s = get_settings()
    saved = request.session.pop("flow", None)
    if not saved or saved["provider"] != provider:
        return RedirectResponse("/login?error=Sign-in+session+expired.+Try+again.")
    try:
        result = auth.finish_flow(provider, saved["data"], dict(request.query_params))
    except ValueError:  # state mismatch, possible CSRF
        log.warning("State mismatch on %s callback", provider)
        return RedirectResponse("/login?error=Sign-in+failed.+Try+again.")
    if "error" in result:
        log.warning("Sign-in error: %s", result.get("error"))
        return RedirectResponse("/login?error=Sign-in+failed.")

    claims = result.get("id_token_claims", {})
    tid = str(claims.get("tid", "")).lower()
    if provider == "entra" and s.allowed_tenants and tid not in s.allowed_tenants:
        log.warning("Rejected sign-in from tenant %s", tid)
        return RedirectResponse("/login?error=Your+organization+is+not+allowed.")

    request.session.clear()  # new session on login
    request.session["user"] = {
        "provider": provider,
        "id": claims.get("oid") or claims.get("sub"),
        "tenant": tid,
        "name": claims.get("name"),
        "email": claims.get("email") or claims.get("preferred_username"),
    }
    return RedirectResponse(saved["next"])


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/")


@app.get("/api/me")
def me(user: dict = Depends(api_user)):
    return JSONResponse(user, headers={"Cache-Control": "no-store"})


@app.get("/api/session")
def session_status(request: Request):
    """Is the visitor signed in? Never redirects. Returns only a first name."""
    user = current_user(request)
    if not user:
        return JSONResponse({"signedIn": False}, headers={"Cache-Control": "no-store"})
    first = (user.get("name") or "").split(" ")[0][:40] or None
    return JSONResponse({"signedIn": True, "firstName": first}, headers={"Cache-Control": "no-store"})


@app.post("/api/rewrite")
def rewrite(_: dict = Depends(api_user)):
    raise HTTPException(501, "Rewriting is not connected yet.")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


# Must be last: serves style.css, the scripts and any other files in pages/.
app.mount("/", StaticFiles(directory=PAGES, html=True), name="pages")
