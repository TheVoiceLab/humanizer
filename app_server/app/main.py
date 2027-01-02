import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import stripe
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import activity, auth, billing, credits as credit_store, detector, draft_store, engine_status, evaluation, jobs, reconstructor_store as recon, tohuman, users
from .config import get_settings

log = logging.getLogger("app_server")
settings = get_settings()
PAGES = Path(__file__).resolve().parents[1] / "pages"  # app_server/pages
PRIVATE_PAGES = Path(__file__).resolve().parents[1] / "private_pages"  # served only through guarded routes
HOME = "/mode.html"  # where signed-in users land: choose quick tool or workspace mode; "/" is the intro page

app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    https_only=settings.cookie_secure,
    same_site="lax",
    # Sliding: each visit renews the cookie, so only visitors who stay away this long sign in again.
    max_age=settings.session_days * 24 * 3600,
    session_cookie="essay_doctor_session",
)


# Every script, style sheet and image comes from this site, so the policy allows only 'self'.
# style-src-attr allows inline style="" attributes, which dashboard.js writes into its markup.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if settings.cookie_secure:  # only when the site is served over HTTPS
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    """Browsers that ask for a page get the branded 404 page; APIs and other clients keep the JSON error."""
    wants_html = "text/html" in request.headers.get("accept", "")
    if exc.status_code == 404 and wants_html and not request.url.path.startswith("/api/"):
        return FileResponse(PAGES / "404.html", status_code=404, headers={"Cache-Control": "no-store"})
    return await http_exception_handler(request, exc)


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


# Not a secret (it is in this repository): the admin check below is what protects these routes.
ADMIN_PATH = "/kylermin"


def is_admin(user: dict | None) -> bool:
    """True only if the user's Cosmos record has admin > 0. Read fresh on every call, so
    granting or removing admin takes effect at once. Fails closed if Cosmos can't be read."""
    if not user or not user.get("id"):
        return False
    try:
        level = users.get_profile(user).get("admin", 0)
        return int(level) > 0
    except (TypeError, ValueError):
        return False
    except Exception:
        log.exception("Could not read the admin flag from Cosmos")
        return False


def require_admin_page(request: Request) -> dict:
    """For admin pages: sign in first; then anyone who isn't an admin sees a plain 404,
    so the page's existence isn't revealed."""
    user = require_user(request)
    if not is_admin(user):
        raise HTTPException(404, "Not Found")
    return user


def require_admin_api(request: Request) -> dict:
    """For admin JSON APIs: 401 when signed out, 404 when not an admin."""
    user = api_user(request)
    if not is_admin(user):
        raise HTTPException(404, "Not Found")
    return user


@app.get("/", include_in_schema=False)
def root(request: Request):
    # Signed-in visitors see this page too; nav.js turns "Try for free" into "Dashboard" for them.
    response = FileResponse(PAGES / "home.html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/login", include_in_schema=False)
def login_page():
    return FileResponse(PAGES / "login.html")


@app.get("/terms", include_in_schema=False)
def terms_page():
    return FileResponse(PAGES / "terms.html")


@app.get("/privacy", include_in_schema=False)
def privacy_page():
    return FileResponse(PAGES / "privacy.html")


@app.get("/ethics", include_in_schema=False)
def ethics_page():
    return FileResponse(PAGES / "ethics.html")


@app.get("/app.html", include_in_schema=False)
def app_page(_: dict = Depends(require_user)):
    response = FileResponse(PAGES / "app.html")
    response.headers["Cache-Control"] = "no-store"  # so header changes (e.g. the mode switch) show at once
    return response


@app.get("/mode.html", include_in_schema=False)
def mode_page(_: dict = Depends(require_user)):
    # After sign-in: choose quick tool mode (app.html) or workspace mode (workspace.html).
    response = FileResponse(PAGES / "mode.html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/workspace.html", include_in_schema=False)
def workspace_page(_: dict = Depends(require_user)):
    # Sign-in required: the page reads the signed-in user's credit balance and checkout returns here.
    response = FileResponse(PAGES / "workspace.html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get(ADMIN_PATH, include_in_schema=False)
def admin_page(_: dict = Depends(require_admin_page)):
    # Kept outside pages/ so the public static file server can never hand it out.
    response = FileResponse(PRIVATE_PAGES / "admin.html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get(f"{ADMIN_PATH}.js", include_in_schema=False)
def admin_script(_: dict = Depends(require_admin_page)):
    response = FileResponse(PRIVATE_PAGES / "admin.js", media_type="text/javascript")
    response.headers["Cache-Control"] = "no-store"
    return response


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

    identity = {
        "provider": provider,
        "id": claims.get("oid") or claims.get("sub"),
        "tenant": tid,
        "name": claims.get("name"),
        "email": claims.get("email") or claims.get("preferred_username"),
    }
    try:
        profile = users.ensure_profile(identity)
    except Exception:
        log.exception("Could not create or update the Cosmos user profile")
        return RedirectResponse("/login?error=Account+storage+is+temporarily+unavailable.")

    request.session.clear()  # new session on login
    request.session["user"] = {
        "provider": profile.get("provider"),
        "id": profile.get("subject") or identity["id"],
        "tenant": profile.get("tenant"),
        "name": profile.get("name"),
        "email": profile.get("email"),
        "userId": profile.get("userId"),
    }
    return RedirectResponse(saved["next"])


@app.post("/logout")  # POST only, so another site can't sign a visitor out with a link or image
def logout(request: Request):
    request.session.clear()
    response = RedirectResponse("/", status_code=303)
    # Expire both the current cookie and the previous default cookie name.
    response.delete_cookie("essay_doctor_session", path="/")
    response.delete_cookie("session", path="/")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/me")
def me(user: dict = Depends(api_user)):
    return JSONResponse(user, headers={"Cache-Control": "no-store"})


@app.get("/api/session")
def session_status(request: Request):
    """Return fresh profile data for the visitor without redirecting."""
    user = current_user(request)
    if not user:
        return JSONResponse({"signedIn": False}, headers={"Cache-Control": "no-store"})
    profile = user
    admin = False
    if user.get("userId"):
        try:
            profile = users.get_profile(user)
            admin = int(profile.get("admin", 0) or 0) > 0
        except (TypeError, ValueError):
            admin = False
        except Exception:
            log.exception("Could not read the Cosmos user profile")
    # isAdmin only decides whether the System link is shown; the admin route checks again itself.
    # adminUrl is sent to admins only, so public pages never name the admin address.
    return JSONResponse({"signedIn": True, "email": profile.get("email"), "name": profile.get("name"),
                         "isAdmin": admin, **({"adminUrl": ADMIN_PATH} if admin else {})},
                        headers={"Cache-Control": "no-store"})


@app.get("/api/credits")
def credits(user: dict = Depends(api_user)):
    """Read the current credit balance from Cosmos, not from the browser or stale session."""
    try:
        profile = users.get_profile(user)
    except Exception:
        log.exception("Could not read the Cosmos credit balance")
        raise HTTPException(503, "Your credit balance is temporarily unavailable.")
    return JSONResponse({"balance": int(profile.get("creditBalance", 0))},
                        headers={"Cache-Control": "no-store"})


class RevisionIn(BaseModel):
    """A revision the browser has not saved yet. The server gives it an id when it is stored."""
    label: str = Field(max_length=200)
    text: str = Field(max_length=200_000)
    words: int = Field(ge=0, le=1_000_000)
    at: int = Field(ge=0)  # milliseconds since the epoch, from the browser's clock


class DraftIn(BaseModel):
    title: str = Field(max_length=120)
    text: str = Field(max_length=200_000)
    updated: int = Field(ge=0)
    revisions: list[RevisionIn] = Field(default_factory=list, max_length=30)  # only the unsaved ones


def _owner(user: dict) -> str:
    return user.get("userId") or users.user_id(user)


def _log_action(request: Request, user: dict, action: str, text: str = "", params: dict | None = None,
                credits: int = 0, outcome: str = "ok", draft_id: str | None = None,
                usage: dict | None = None) -> None:
    """Add a row to the activity log (app/activity.py). Sizes and settings only, never the text. Never raises."""
    try:
        page = request.headers.get("referer", "").split("?")[0].split("#")[0]
        source = "quick" if page.endswith("/app.html") else "workspace" if page.endswith("/workspace.html") else "unknown"
        activity.record(user_id=_owner(user), email=user.get("email"), action=action,
                        words=evaluation.word_count(text), chars=len(text), params=params, credits=credits,
                        outcome=outcome, source=source, draft_id=draft_id, **(usage or {}))
    except Exception:
        log.warning("Could not log the action %s", action, exc_info=True)


def _refund_after_failure(user: dict, cost: int, tool: str) -> tuple[str, int, int | None]:
    """Give the credits back. Returns (outcome for the log, credits kept, new balance or None)."""
    if not cost:
        return "failed", 0, None
    try:
        return "failed_refunded", 0, users.refund_credits(user, cost)
    except Exception:
        log.exception("Refunding %s credits after a failed %s call failed", cost, tool)
        return "failed_not_refunded", cost, None


@app.get("/api/drafts")
def get_drafts(user: dict = Depends(api_user)):
    try:
        items = draft_store.list_drafts(_owner(user))
    except draft_store.StorageError:
        log.exception("Could not read the drafts")
        raise HTTPException(503, "Your drafts are temporarily unavailable.")
    return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})


@app.put("/api/drafts/{draft_id}")
def put_draft(draft_id: str, body: DraftIn, request: Request, user: dict = Depends(api_user)):
    did = draft_store.valid_draft_id(draft_id)
    if did is None:
        raise HTTPException(422, "Bad draft id")
    _json_post(request)
    try:
        draft = draft_store.save_draft(_owner(user), did, body.title, body.text, body.updated,
                                       [r.model_dump() for r in body.revisions])
    except draft_store.DraftNotFound:
        raise HTTPException(404, "Draft not found")
    except draft_store.StorageError:
        log.exception("Could not save the draft")
        raise HTTPException(503, "We couldn't save your draft. Please try again.")
    if draft.pop("created", False):
        _log_action(request, user, "draft_create", body.text, draft_id=did)
    for rev in body.revisions:
        _log_action(request, user, "revision_save", rev.text, {"label": rev.label}, draft_id=did)
    return JSONResponse(draft, headers={"Cache-Control": "no-store"})


@app.delete("/api/drafts/{draft_id}/revisions/{seq}")
def remove_revision(draft_id: str, seq: int, request: Request, user: dict = Depends(api_user)):
    did = draft_store.valid_draft_id(draft_id)
    if did is None or seq <= 0:
        raise HTTPException(422, "Bad revision id")
    try:
        draft_store.delete_revision(_owner(user), did, seq)
    except draft_store.StorageError:
        log.exception("Could not delete the revision")
        raise HTTPException(503, "We couldn't delete that revision. Please try again.")
    _log_action(request, user, "revision_delete", params={"revision": seq}, draft_id=did)
    return {"ok": True}


@app.delete("/api/drafts/{draft_id}")
def remove_draft(draft_id: str, request: Request, user: dict = Depends(api_user)):
    did = draft_store.valid_draft_id(draft_id)
    if did is None:
        raise HTTPException(422, "Bad draft id")
    try:
        draft_store.delete_draft(_owner(user), did)
    except draft_store.StorageError:
        log.exception("Could not delete the draft")
        raise HTTPException(503, "We couldn't delete that draft. Please try again.")
    _log_action(request, user, "draft_delete", draft_id=did)
    return {"ok": True}


class EvaluateIn(BaseModel):
    # Workspace: the draft the result is stored on. Quick tool mode sends none: nothing is stored.
    draftId: str | None = Field(default=None, max_length=64)
    text: str = Field(max_length=200_000)
    doctor: Literal["resident", "fellow", "attending", "chief"] | None = None  # who evaluates


@app.post("/api/evaluate")
def evaluate_draft(body: EvaluateIn, request: Request, user: dict = Depends(api_user)):
    """Evaluate text with the chosen engine and charge its price; refunded if the model (or the save) fails.
    With a draftId (workspace) the result is stored on that saved draft. Without one (quick tool mode)
    nothing is stored: the metrics are only returned."""
    _json_post(request)
    did = None
    if body.draftId is not None:
        did = draft_store.valid_draft_id(body.draftId)
        if did is None:
            raise HTTPException(422, "Bad draft id")
    if not evaluation.configured():
        raise HTTPException(503, "Evaluation isn't connected yet.")
    if not body.text.strip():
        raise HTTPException(400, "Write some text to evaluate.")
    owner = _owner(user)
    if did is not None:
        try:
            exists = draft_store.draft_exists(owner, did)
        except draft_store.StorageError:
            log.exception("Could not check the draft before evaluation")
            raise HTTPException(503, "Your drafts are temporarily unavailable.")
        if not exists:
            raise HTTPException(409, "Save this draft once, then evaluate it.")
    try:
        profile = users.get_profile(user)
    except Exception:
        log.exception("Could not read the profile for evaluation")
        raise HTTPException(503, "Your account is temporarily unavailable.")
    # The doctor picked in the Evaluate pop-up; without one, the user's saved default.
    doctor = body.doctor or users.get_doctor(profile)
    cost = evaluation.cost_for(doctor, evaluation.word_count(body.text))
    balance = profile.get("creditBalance")
    charged = False
    if cost:
        try:
            balance = users.charge_credits(user, cost)
            charged = True
        except users.InsufficientCredits:
            _log_action(request, user, "evaluate", body.text, {"engine": doctor},
                        outcome="not_enough_credits", draft_id=did)
            raise HTTPException(402, f"This evaluation needs {cost} credit{'s' if cost != 1 else ''}. "
                                     "Buy more credits to continue.")
        except Exception:
            log.exception("Charging credits for evaluation failed")
            raise HTTPException(503, "We couldn't take the credits. Please try again.")
    usage: dict = {}  # model name and token counts, for the activity log
    try:
        metrics = evaluation.evaluate(body.text, doctor, usage)
    except evaluation.EvaluationError:
        log.exception("Draft evaluation failed")
        outcome, kept, _ = _refund_after_failure(user, cost if charged else 0, "evaluation")
        _log_action(request, user, "evaluate", body.text, {"engine": doctor}, kept, outcome, did, usage)
        raise HTTPException(502, "The evaluation didn't finish. You were not charged.")
    evaluated_at = int(datetime.now(timezone.utc).timestamp() * 1000)
    stored = {**metrics, "evaluatedAt": evaluated_at}
    try:
        if did is not None:  # quick tool mode: no draft, nothing stored
            draft_store.save_evaluation(owner, did, body.text, stored)
    except (draft_store.StorageError, draft_store.DraftNotFound):
        log.exception("Could not store the evaluation on the draft")
        outcome, kept, _ = _refund_after_failure(user, cost if charged else 0, "evaluation save")
        _log_action(request, user, "evaluate", body.text, {"engine": doctor}, kept, outcome, did, usage)
        raise HTTPException(503, "We couldn't save the evaluation. You were not charged.")
    _log_action(request, user, "evaluate", body.text, {"engine": doctor}, cost if charged else 0, draft_id=did,
                usage=usage)
    return JSONResponse({"doctor": doctor, "cost": cost, "balance": balance, "metrics": metrics,
                         "evaluatedAt": evaluated_at},
                        headers={"Cache-Control": "no-store"})


def _public_response(raw: dict) -> dict:
    """The part of the provider's reply that users may see. An allowlist, so the provider's ids,
    remaining-word quota and any field added later never reach the browser."""
    return {k: raw[k] for k in ("status", "processing_time", "scores", "unchanged") if k in raw}


class HumanizeIn(BaseModel):
    text: str = Field(max_length=200_000)
    intensity: Literal["subtle", "medium", "heavy"] = "medium"


@app.post("/api/humanize")
def humanize_text(body: HumanizeIn, request: Request, user: dict = Depends(api_user)):
    """Human Voice Tool: rewrite the text with ToHuman. Charges the flat price first, refunds it if ToHuman fails."""
    _json_post(request)
    if not get_settings().to_human_token:
        raise HTTPException(503, "The AI Traits Remover isn't connected yet.")
    if not body.text.strip():
        raise HTTPException(400, "There's no text to change yet.")
    if tohuman.word_count(body.text) > tohuman.MAX_WORDS:
        raise HTTPException(400, f"Select {tohuman.MAX_WORDS:,} words or fewer and try again.")
    cost = tohuman.price(body.text)  # 0 only when the text has no words (e.g. just numbers)
    balance = None
    if cost:
        try:
            balance = users.charge_credits(user, cost)
        except users.InsufficientCredits:
            _log_action(request, user, "remove_traits", body.text, {"strength": body.intensity},
                        outcome="not_enough_credits")
            raise HTTPException(402, f"This change needs {cost} credits. Buy more credits to continue.")
        except Exception:
            log.exception("Charging credits for the Human Voice Tool failed")
            raise HTTPException(503, "We couldn't take the credits. Please try again.")
    try:
        result = tohuman.humanize(body.text, body.intensity)
    except tohuman.ToHumanError as exc:
        log.warning("Human Voice Tool failed: %s", exc)  # the message never contains a key
        outcome, kept, _ = _refund_after_failure(user, cost, "AI Traits Remover")
        _log_action(request, user, "remove_traits", body.text, {"strength": body.intensity}, kept, outcome)
        raise HTTPException(502, "The AI Traits Remover didn't finish. You were not charged.")
    _log_action(request, user, "remove_traits", body.text, {"strength": body.intensity}, cost)
    return JSONResponse({"text": result["text"], "cost": cost, "balance": balance, "words": result["words"],
                         "unchanged": result["unchanged"], "response": _public_response(result["raw"])},
                        headers={"Cache-Control": "no-store"})


class DetectIn(BaseModel):
    text: str = Field(max_length=200_000)
    detector: Literal["pangram", "gptzero"] = "pangram"


@app.post("/api/detect")
def detect_ai(body: DetectIn, request: Request, user: dict = Depends(api_user)):
    """AI Detector Tool: a detector's report on the text. Charges the flat price first, refunds it if the check fails."""
    _json_post(request)
    if body.detector not in detector.ENABLED:
        raise HTTPException(400, f"{detector.NAMES[body.detector]} isn't available yet.")
    if not detector.configured(body.detector):
        raise HTTPException(503, "The AI Detector isn't connected yet.")
    if not body.text.strip():
        raise HTTPException(400, "There's no text to check yet.")
    if detector.word_count(body.text) > detector.MAX_WORDS:
        raise HTTPException(400, f"The AI Detector takes up to {detector.MAX_WORDS:,} words per check.")
    cost = detector.price(body.text)
    balance = None
    if cost:
        try:
            balance = users.charge_credits(user, cost)
        except users.InsufficientCredits:
            _log_action(request, user, "detect", body.text, {"detector": body.detector},
                        outcome="not_enough_credits")
            raise HTTPException(402, f"This report needs {cost} credits. Buy more credits to continue.")
        except Exception:
            log.exception("Charging credits for the AI Detector failed")
            raise HTTPException(503, "We couldn't take the credits. Please try again.")
    try:
        result = detector.report(body.text, body.detector)
    except detector.DetectorError as exc:
        log.warning("AI Detector failed: %s", exc)  # the message never contains a key
        outcome, kept, _ = _refund_after_failure(user, cost, "AI Detector")
        _log_action(request, user, "detect", body.text, {"detector": body.detector}, kept, outcome)
        raise HTTPException(502, "The AI report didn't finish. You were not charged.")
    _log_action(request, user, "detect", body.text, {"detector": body.detector}, cost)
    return JSONResponse({"report": result, "cost": cost, "balance": balance},
                        headers={"Cache-Control": "no-store"})


class DoctorIn(BaseModel):
    doctor: Literal["resident", "fellow", "attending", "chief"]


@app.get("/api/doctor")
def get_doctor(user: dict = Depends(api_user)):
    """The diagnosis team the signed-in user picked, from their Cosmos profile (default: resident)."""
    try:
        profile = users.get_profile(user)
    except Exception:
        log.exception("Could not read the Cosmos doctor selection")
        raise HTTPException(503, "Your diagnosis team is temporarily unavailable.")
    return JSONResponse({"doctor": users.get_doctor(profile)}, headers={"Cache-Control": "no-store"})


@app.post("/api/doctor")
def set_doctor(body: DoctorIn, request: Request, user: dict = Depends(api_user)):
    _json_post(request)
    try:
        users.set_doctor(user, body.doctor)
    except Exception:
        log.exception("Could not save the Cosmos doctor selection")
        raise HTTPException(503, "We couldn't save your diagnosis team. Please try again.")
    return {"doctor": body.doctor}


@app.get("/api/credits/history")
def credit_history(user: dict = Depends(api_user)):
    """The signed-in user's own credit purchases, newest first."""
    uid = user.get("userId")
    if not uid:
        raise HTTPException(401, "Please sign in again.")
    try:
        rows = users.list_purchases(uid)
    except Exception:
        log.exception("Could not read the payment history")
        raise HTTPException(503, "Your payment history is temporarily unavailable.")
    items = [{"date": r.get("createdAt"), "amountCents": r.get("amountCents"), "credits": r.get("credits")}
             for r in rows]
    return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})


def _billing_ready() -> None:
    if not billing.configured(get_settings()):
        raise HTTPException(503, "Membership billing isn't set up yet")


def _json_post(request: Request) -> None:
    # JSON only: other sites can't send this cross-origin without a CORS preflight, which we don't allow.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "Send JSON")


def _stripe_call(fn, *args):
    try:
        return fn(*args)
    except (billing.BillingError, credit_store.CreditError) as e:
        raise HTTPException(400, str(e))
    except stripe.StripeError as e:
        log.warning("Stripe call failed: %s", getattr(e, "code", None) or type(e).__name__)
        raise HTTPException(502, "We couldn't reach our payment provider. Please try again.")


# ---- Credit purchases (one-time Stripe Checkout) ----

class CreditCheckoutIn(BaseModel):
    amountCents: int  # which package; the server decides the credits, the browser's count is ignored
    # Which of our pages Stripe sends the buyer back to. A fixed list (see credits.RETURN_PAGES),
    # never a URL from the browser, so checkout can't be turned into a redirect to another site.
    returnTo: Literal["app", "workspace"] = "app"


class CreditConfirmIn(BaseModel):
    sessionId: str = Field(max_length=255)


def _credits_ready() -> None:
    if not credit_store.configured(get_settings()):
        raise HTTPException(503, "Credit purchases aren't set up yet.")


@app.post("/api/credits/checkout")
def credit_checkout(body: CreditCheckoutIn, request: Request, user: dict = Depends(api_user)):
    """Start Stripe Checkout for a credit package; returns the URL to send the browser to."""
    _credits_ready()
    _json_post(request)
    url = _stripe_call(credit_store.create_checkout, get_settings(), user, body.amountCents, body.returnTo)
    return JSONResponse({"url": url}, headers={"Cache-Control": "no-store"})


@app.post("/api/credits/confirm")
def credit_confirm(body: CreditConfirmIn, request: Request, user: dict = Depends(api_user)):
    """After Checkout returns: verify the payment with Stripe and add the credits (once)."""
    _credits_ready()
    _json_post(request)
    try:
        result = _stripe_call(credit_store.confirm_return, get_settings(), user, body.sessionId)
    except HTTPException:
        raise
    except Exception:
        log.exception("Could not record a credit purchase")
        raise HTTPException(503, "Your payment went through, but we couldn't add the credits yet. "
                                 "Please refresh in a minute; you won't be charged again.")
    balance = None
    try:
        balance = int(users.get_profile(user).get("creditBalance", 0))
    except Exception:
        log.exception("Could not read the credit balance after a purchase")
    return JSONResponse({**result, "balance": balance}, headers={"Cache-Control": "no-store"})


@app.post("/api/stripe/webhook", include_in_schema=False)
async def stripe_webhook(request: Request):
    """Stripe calls this. The signature check proves the request came from Stripe."""
    s = get_settings()
    if not s.stripe_webhook:
        raise HTTPException(404, "Not Found")
    payload = await request.body()  # raw bytes: the signature is computed over the exact body
    try:
        credit_store.handle_webhook(s, payload, request.headers.get("stripe-signature", ""))
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(400, "Invalid webhook")
    except credit_store.CreditError as e:
        log.warning("Ignored webhook purchase: %s", e)  # not ours or malformed; don't make Stripe retry
    except Exception:
        log.exception("Webhook fulfilment failed")
        raise HTTPException(500, "Try again")  # Stripe retries; the once-only record prevents doubles
    return JSONResponse({"received": True})


def billing_user(request: Request) -> dict:
    """The signed-in user; or, for testing with a Stripe test key, MOCK_CUSTOMER_EMAIL."""
    user = current_user(request)
    if user and user.get("id"):
        return user
    s = get_settings()
    if s.mock_customer_email and billing.test_mode(s):
        return {"id": "mock-customer", "email": s.mock_customer_email, "name": "Mock Customer", "mock": True}
    raise HTTPException(401, "Not signed in")


@app.get("/api/membership")
def get_membership(user: dict = Depends(billing_user)):
    """Is the signed-in user a member? Checked live with Stripe."""
    _billing_ready()
    s = get_settings()
    state = _stripe_call(billing.membership, s, user.get("email"))
    return JSONResponse({**state, "price": "$1.99", "testMode": billing.test_mode(s),
                         "mockCustomer": user.get("email") if user.get("mock") else None},
                        headers={"Cache-Control": "no-store"})


@app.post("/api/membership/checkout")
def membership_checkout(request: Request, user: dict = Depends(billing_user)):
    """Start Stripe Checkout for the $1.99/month membership; returns the URL to go to."""
    _billing_ready()
    _json_post(request)
    url = _stripe_call(billing.create_checkout, get_settings(), user)
    return JSONResponse({"url": url}, headers={"Cache-Control": "no-store"})


@app.post("/api/membership/portal")
def membership_portal(request: Request, user: dict = Depends(billing_user)):
    """Open the Stripe-hosted Customer Portal (cancel, change card, invoices)."""
    _billing_ready()
    _json_post(request)
    url = _stripe_call(billing.create_portal, get_settings(), user)
    return JSONResponse({"url": url}, headers={"Cache-Control": "no-store"})




# ---- Workspace tools: Reconstructor and Evaluator (batch queue), Stylizer and Descriptioner (instant) ----

class JobIn(BaseModel):
    tool: Literal["evaluator"]
    title: str = Field("", max_length=jobs.MAX_TITLE_CHARS)
    before: str = Field("", max_length=jobs.MAX_FIELD_CHARS)    # Evaluator: the draft before improving
    after: str = Field("", max_length=jobs.MAX_FIELD_CHARS)     # Evaluator: the draft after improving


class StylizeIn(BaseModel):
    text: str = Field(max_length=20_000)
    sentenceStyle: Literal["varied", "short", "long", "balanced"] = "varied"
    vocabularyStyle: Literal["plain", "rich", "academic", "conversational", "literary"] = "rich"


class DescribeIn(BaseModel):
    kind: Literal["scene", "character", "setting", "object"] = "scene"
    brief: str = Field(max_length=4_000)
    tone: str = Field("", max_length=200)
    length: Literal["short", "medium", "long"] = "medium"


def _storage_guard(fn, *args):
    try:
        return fn(*args)
    except jobs.StorageError:
        log.exception("Request queue storage failed")
        raise HTTPException(503, "The request queue isn't available right now. Please try again later.")


@app.get("/api/service-status")
def service_status(_: dict = Depends(api_user)):
    """Is the batch service (Evaluator) running right now? Requests are accepted either way.
    Reconstructor is instant-only, so it has no queue status here (and no Azure SQL query every 30 s)."""
    s = get_settings()
    counts = {}
    try:
        counts["evaluator"] = jobs.stats(s.job_data_dir)["evaluator"]
    except jobs.StorageError:
        log.exception("Request queue storage failed")
        counts["evaluator"] = None  # the page then shows a dash instead of numbers
    nxt = jobs.next_batch(datetime.now(timezone.utc), s.batch_run_time, s.batch_timezone)
    engines = {"evaluator": s.batch_service_online}
    # How many Reconstructor engines (workers) are connected right now; None if Azure SQL can't be read.
    engine_counts = {}
    try:
        engine_counts["reconstructor"] = engine_status.get("reconstructor")["engines"]
        engines["reconstructor"] = engine_counts["reconstructor"] > 0
    except engine_status.StorageError:
        log.exception("Reading the Reconstructor engine count failed")
        engine_counts["reconstructor"] = None
    return JSONResponse({"batchOnline": s.batch_service_online, "engines": engines,
                         "engineCounts": engine_counts,
                         "promiseHours": jobs.PROMISE_HOURS,
                         "nextBatch": nxt.isoformat(timespec="seconds"), "stats": counts},
                        headers={"Cache-Control": "no-store"})


@app.get("/api/jobs")
def list_jobs(tool: str | None = None, user: dict = Depends(api_user)):
    """The signed-in user's batch requests, newest first."""
    if tool is not None and tool not in jobs.BATCH_TOOLS:
        raise HTTPException(400, "Unknown tool")
    found = _storage_guard(jobs.list_for_user, get_settings().job_data_dir, user["id"], tool)
    return JSONResponse([jobs.public_view(j) for j in found], headers={"Cache-Control": "no-store"})


@app.post("/api/jobs", status_code=201)
def create_job(body: JobIn, request: Request, user: dict = Depends(api_user)):
    """Queue a batch request. Always accepted; it's processed now if the service is online, else within 24 hours."""
    _json_post(request)
    if not body.before.strip() or not body.after.strip():
        raise HTTPException(400, "Paste both the draft before and the draft after.")
    payload = {"before": body.before.strip(), "after": body.after.strip()}
    s = get_settings()
    try:
        job = jobs.create(s.job_data_dir, user["id"], body.tool, body.title, payload, s.batch_service_online)
    except jobs.QueueFull:
        raise HTTPException(429, f"You already have {jobs.MAX_OPEN_PER_USER} open requests. "
                                 "Wait for some to finish before adding more.")
    except jobs.StorageError:
        log.exception("Request queue storage failed")
        raise HTTPException(503, "The request queue isn't available right now. Please try again later.")
    return JSONResponse(jobs.public_view(job), status_code=201, headers={"Cache-Control": "no-store"})


# ---- Reconstructor requests (Azure SQL, table ReconstructorRequests) ----

class ReconstructorIn(BaseModel):
    title: str = Field("", max_length=recon.MAX_TITLE_CHARS)
    text: str = Field("", max_length=jobs.MAX_FIELD_CHARS)


_RECON_DOWN = "Reconstructor requests aren't available right now. Please try again in a minute."
_NO_STORE = {"Cache-Control": "no-store"}


def _recon_guard(fn, *args):
    try:
        return fn(*args)
    except recon.StorageError:
        log.exception("Reconstructor storage failed")
        raise HTTPException(503, _RECON_DOWN)


@app.get("/api/reconstructor/requests")
def list_reconstructor(before: int | None = None, q: str = "",
                       status: Literal["", "queued", "processing", "completed"] = "",
                       user: dict = Depends(api_user)):
    """One page (20) of the user's Reconstructor requests, newest first, summaries only.

    q searches titles; status narrows to "queued", "processing" or "completed" (done).
    """
    if len(q) > recon.MAX_QUERY_CHARS:
        raise HTTPException(400, "Search text is too long.")
    page = _recon_guard(recon.list_page, user["id"], before, recon.PAGE_SIZE, q, status)
    return JSONResponse(page, headers=_NO_STORE)


@app.get("/api/reconstructor/requests/status")
def reconstructor_status(ids: str = "", user: dict = Depends(api_user)):
    """Current summaries of the listed (unfinished) requests, comma-separated ids, at most 50."""
    found = _recon_guard(recon.statuses, user["id"], [i for i in ids.split(",") if i])
    return JSONResponse(found, headers=_NO_STORE)


@app.get("/api/reconstructor/requests/{request_id}")
def reconstructor_detail(request_id: str, user: dict = Depends(api_user)):
    """One request with its input and result text."""
    found = _recon_guard(recon.get_detail, user["id"], request_id)
    if found is None:
        raise HTTPException(404, "Request not found")
    return JSONResponse(found, headers=_NO_STORE)


@app.post("/api/reconstructor/requests", status_code=201)
def create_reconstructor(body: ReconstructorIn, request: Request, user: dict = Depends(api_user)):
    """Add a Reconstructor request to the queue (status "queued"). The worker processes it later.

    The credits are taken when the request is added, and only if the balance covers them.
    """
    _json_post(request)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Paste the text you want reconstructed.")
    cost = recon.credit_cost(len(text.split()))
    try:
        balance = users.charge_credits(user, cost)
    except users.InsufficientCredits as exc:
        have = f" You have {exc.balance:,}." if isinstance(exc.balance, int) else ""
        raise HTTPException(402, f"This request needs {cost:,} credits.{have} Buy more credits to continue.")
    except Exception:
        log.exception("Charging credits failed")
        raise HTTPException(503, "Your credit balance couldn't be checked. Please try again.")

    def refund() -> None:
        try:
            users.refund_credits(user, cost)
        except Exception:
            log.exception("Refunding %s credits to %s failed", cost, user["id"])

    try:
        item = recon.create(user["id"], body.title, text, engine_status.is_online("reconstructor"))
    except recon.QueueFull:
        refund()
        raise HTTPException(429, f"You already have {recon.MAX_OPEN_PER_USER} open requests. "
                                 "Wait for some to finish before adding more.")
    except recon.StorageError:
        refund()
        log.exception("Reconstructor storage failed")
        raise HTTPException(503, _RECON_DOWN)
    item["creditsCharged"] = cost
    item["balance"] = balance
    log.info("Reconstructor request %s queued: %s credits charged to %s", item["id"], cost, user["id"])
    return JSONResponse(item, status_code=201, headers=_NO_STORE)


# ---- Admin: System page (Usage tab) ----

@app.get("/api/kylermin/usage")
def admin_usage(days: int = 7, email: str = "", _: dict = Depends(require_admin_api)):
    """Action counts, credits, words sent to each engine and tokens per model, from the activity log."""
    if not 1 <= days <= 365:
        raise HTTPException(422, "Days must be between 1 and 365.")
    try:
        data = activity.summary(days, email.strip()[:200])
    except activity.azure_sql.StorageError:
        log.exception("Admin usage view failed")
        raise HTTPException(503, "Azure SQL isn't reachable right now. Try again in a minute.")
    return JSONResponse(data, headers=_NO_STORE)


@app.get("/api/kylermin/series")
def admin_series(days: int = 1, item: str = "", email: str = "", _: dict = Depends(require_admin_api)):
    """One action, engine or model over the last 20 periods, for the Operations graph."""
    if not 1 <= days <= 365:
        raise HTTPException(422, "Days must be between 1 and 365.")
    try:
        data = activity.series(days, item[:200], email.strip()[:200])
    except activity.azure_sql.StorageError:
        log.exception("Admin graph failed")
        raise HTTPException(503, "Azure SQL isn't reachable right now. Try again in a minute.")
    return JSONResponse(data, headers=_NO_STORE)


@app.get("/api/kylermin/find-email")
def admin_find_email(email: str = "", _: dict = Depends(require_admin_api)):
    """Whether any account's email contains the search text."""
    try:
        found = users.email_exists(email.strip()[:200])
    except Exception:
        log.exception("Admin email search failed")
        raise HTTPException(503, "The email search is temporarily unavailable.")
    return JSONResponse({"found": found}, headers=_NO_STORE)


@app.get("/api/kylermin/users")
def admin_users(days: int = 7, _: dict = Depends(require_admin_api)):
    """Total, new and active users. Profiles come from Cosmos; actions come from the SQL activity log."""
    if not 1 <= days <= 365:
        raise HTTPException(422, "Days must be between 1 and 365.")
    try:
        acted, complete = activity.user_periods(days, 20), True
    except activity.azure_sql.StorageError:
        log.exception("Admin user view: the activity log isn't reachable")
        acted, complete = set(), False
    try:
        data = users.user_report(days, acted)
    except Exception:
        log.exception("Admin user view failed")
        raise HTTPException(503, "User figures are temporarily unavailable.")
    return JSONResponse({**data, "activityIncluded": complete}, headers=_NO_STORE)


@app.get("/api/kylermin/purchases")
def admin_purchases(days: int = 7, test: bool = False, email: str = "",
                    _: dict = Depends(require_admin_api)):
    """Who paid, how often and how much, from the purchase records in Cosmos."""
    if not 1 <= days <= 365:
        raise HTTPException(422, "Days must be between 1 and 365.")
    try:
        data = users.purchase_report(days, include_test=test, email=email.strip()[:200])
    except Exception:
        log.exception("Admin purchase view failed")
        raise HTTPException(503, "Purchase history is temporarily unavailable.")
    return JSONResponse(data, headers=_NO_STORE)


# ---- Admin: Reconstructor (no tab on the System page; kept for stored requests) ----

@app.get("/api/kylermin/reconstructor")
def admin_reconstructor(_: dict = Depends(require_admin_api)):
    """Engine state and every user's pending Reconstructor requests, oldest first."""
    try:
        engine = engine_status.get("reconstructor")
        pending = recon.pending_all()
    except recon.StorageError:
        log.exception("Admin Reconstructor view failed")
        raise HTTPException(503, "Azure SQL isn't reachable right now. Try again in a minute.")
    return JSONResponse({"engine": engine, **pending}, headers=_NO_STORE)


class ResultIn(BaseModel):
    result: str = Field(max_length=200_000)


@app.get("/api/kylermin/reconstructor/requests/{request_id}")
def admin_reconstructor_detail(request_id: str, _: dict = Depends(require_admin_api)):
    """Any user's request with its input and result, for the admin to work on."""
    found = _recon_guard(recon.admin_detail, request_id)
    if found is None:
        raise HTTPException(404, "Request not found")
    return JSONResponse(found, headers=_NO_STORE)


@app.post("/api/kylermin/reconstructor/requests/{request_id}/result")
def admin_reconstructor_result(request_id: str, body: ResultIn, request: Request,
                               user: dict = Depends(require_admin_api)):
    """Save the admin's result and mark the request done."""
    _json_post(request)
    if not body.result.strip():
        raise HTTPException(400, "Write the result before saving.")
    found = _recon_guard(recon.set_result, request_id, body.result.strip())
    if found is None:
        raise HTTPException(404, "Request not found")
    log.info("Reconstructor request %s completed by admin %s", request_id, user["id"])
    return JSONResponse(found, headers=_NO_STORE)


@app.post("/api/kylermin/reconstructor/engine/reset")
def admin_reset_reconstructor_engines(request: Request, user: dict = Depends(require_admin_api)):
    """Set the Reconstructor engine count to 0 (for engines that crashed without disconnecting)."""
    _json_post(request)
    try:
        engine = engine_status.reset("reconstructor", user.get("email") or user["id"])
    except engine_status.StorageError:
        log.exception("Resetting the Reconstructor engine count failed")
        raise HTTPException(503, "Azure SQL isn't reachable right now. The engine count wasn't changed.")
    log.info("Reconstructor engine count reset to 0 by %s", user["id"])
    return JSONResponse(engine, headers=_NO_STORE)


@app.post("/api/stylize")
def stylize(body: StylizeIn, request: Request, _: dict = Depends(api_user)):
    _json_post(request)
    if not body.text.strip():
        raise HTTPException(400, "Paste the text you want stylized.")
    raise HTTPException(501, "Stylizer isn't connected to the writing model yet.")


@app.post("/api/describe")
def describe(body: DescribeIn, request: Request, _: dict = Depends(api_user)):
    _json_post(request)
    if not body.brief.strip():
        raise HTTPException(400, "Tell us what to describe.")
    raise HTTPException(501, "Descriptioner isn't connected to the writing model yet.")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


# Must be last: serves style.css, the scripts and any other files in pages/.
app.mount("/", StaticFiles(directory=PAGES, html=True), name="pages")
