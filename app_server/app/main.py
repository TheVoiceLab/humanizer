import logging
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

from . import auth, billing, credits as credit_store, deceptioner, engine_status, jobs, reconstructor_store as recon, users
from .config import get_settings

log = logging.getLogger("app_server")
settings = get_settings()
PAGES = Path(__file__).resolve().parents[1] / "pages"  # app_server/pages
PRIVATE_PAGES = Path(__file__).resolve().parents[1] / "private_pages"  # served only through guarded routes
HOME = "/app.html"  # where signed-in users land; "/" is the intro page

app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    https_only=settings.cookie_secure,
    same_site="lax",
    max_age=8 * 3600,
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
    return FileResponse(PAGES / "app.html")


@app.get("/admin", include_in_schema=False)
def admin_page(_: dict = Depends(require_admin_page)):
    # Kept outside pages/ so the public static file server can never hand it out.
    response = FileResponse(PRIVATE_PAGES / "admin.html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/admin.js", include_in_schema=False)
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
    # isAdmin only decides whether the System link is shown; the /admin route checks again itself.
    return JSONResponse({"signedIn": True, "email": profile.get("email"), "name": profile.get("name"),
                         "isAdmin": admin},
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
    url = _stripe_call(credit_store.create_checkout, get_settings(), user, body.amountCents)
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
    if not s.stripe_webhook_secret:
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


class RewriteIn(BaseModel):
    # `text` is the app API shape; `inputTextBox` keeps compatibility with the extension payload.
    text: str = Field("", max_length=60_000)
    inputTextBox: str = Field("", max_length=60_000)


def _deceptioner_detail(exc: deceptioner.DeceptionerError) -> str:
    status = f" HTTP {exc.status}" if exc.status is not None else ""
    detail = str(exc).strip() or "No response details were returned."
    return f"Deceptioner response{status}: {detail}"


@app.post("/api/rewrite")
def rewrite(body: RewriteIn, request: Request, _: dict = Depends(api_user)):
    """Correct grammar through the configured external writing provider."""
    _json_post(request)
    text = body.text.strip() or body.inputTextBox.strip()
    if not text:
        raise HTTPException(400, "Paste the text you want corrected.")

    try:
        result = deceptioner.correct(get_settings(), text)
    except deceptioner.DeceptionerError as exc:
        if exc.status == 429:
            raise HTTPException(503, _deceptioner_detail(exc)) from exc
        if exc.status in (401, 403):
            raise HTTPException(503, _deceptioner_detail(exc)) from exc
        if exc.status is None:
            raise HTTPException(503, _deceptioner_detail(exc)) from exc
        log.warning("Grammar-correction provider returned HTTP %s", exc.status)
        raise HTTPException(502, _deceptioner_detail(exc)) from exc

    return JSONResponse({
        "status": "success",
        "text": result["paraphrased_text"],
        "paraphrased_text": result["paraphrased_text"],
        "prev_paraphrased_text": result.get("prev_paraphrased_text"),
    }, headers={"Cache-Control": "no-store"})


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


@app.post("/api/reconstructor/requests/instant", status_code=201)
def instant_reconstructor(body: ReconstructorIn, request: Request, user: dict = Depends(api_user)):
    """Process a Reconstructor request immediately and save the completed result."""
    _json_post(request)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Paste the text you want reconstructed.")

    # Pay first: the credits are taken before any work, and only if the balance covers them.
    cost = recon.credit_cost(len(text.split()))
    try:
        balance = users.charge_credits(user, cost)
    except users.InsufficientCredits as exc:
        have = f"You have {exc.balance:,}." if isinstance(exc.balance, int) else ""
        raise HTTPException(402, f"This request needs {cost:,} credits. {have} "
                                 "Buy more credits to continue.".replace("  ", " "))
    except Exception:
        log.exception("Charging credits failed")
        raise HTTPException(503, "Your credit balance couldn't be checked. Please try again.")

    item = None
    refunded = False

    def refund() -> None:
        """Give the credits back when the request didn't produce a result. Runs at most once."""
        nonlocal refunded, balance
        if refunded:
            return
        refunded = True
        try:
            balance = users.refund_credits(user, cost)
        except Exception:
            log.exception("Refunding %s credits to %s failed", cost, user["id"])

    def mark_failed(message: str) -> None:
        refund()
        if item is None:
            return
        try:
            recon.set_failed(item["id"], message)
        except recon.StorageError:
            log.exception("Could not mark instant Reconstructor request failed")

    try:
        # Create the row first so the request is retained even when the provider fails.
        item = _recon_guard(recon.create, user["id"], body.title, text, True)
        if not _recon_guard(recon.claim, item["id"]):
            raise HTTPException(503, "The request could not be started. Please try again.")

        provider_result = deceptioner.correct(get_settings(), text)
        saved = _recon_guard(recon.set_result, item["id"], provider_result["paraphrased_text"])
        if saved is None:
            raise HTTPException(503, "The result could not be saved. Please try again.")
        # set_result already returned the saved request; it's done and paid for from here on.
        detail = {k: v for k, v in saved.items() if k != "userId"}
        detail["creditsCharged"] = cost
        detail["balance"] = balance
        log.info("Reconstructor request %s: %s credits charged to %s", item["id"], cost, user["id"])
        return JSONResponse(detail, status_code=201, headers=_NO_STORE)
    except recon.QueueFull:
        refund()
        raise HTTPException(429, f"You already have {recon.MAX_OPEN_PER_USER} open requests. "
                                 "Wait for some to finish before adding more.")
    except deceptioner.DeceptionerError as exc:
        mark_failed(str(exc))
        if exc.status == 429:
            raise HTTPException(503, _deceptioner_detail(exc)) from exc
        if exc.status in (401, 403):
            raise HTTPException(503, _deceptioner_detail(exc)) from exc
        if exc.status is None:
            raise HTTPException(503, _deceptioner_detail(exc)) from exc
        log.warning("Instant Reconstructor provider returned HTTP %s: %s", exc.status, str(exc))
        raise HTTPException(502, str(exc)) from exc
    except HTTPException as exc:
        mark_failed(str(exc.detail))
        raise
    except Exception as exc:
        mark_failed(f"Instant processing failed: {type(exc).__name__}: {exc}")
        log.exception("Instant Reconstructor processing failed")
        raise HTTPException(502, "Instant processing failed. Please try again.") from exc


# ---- Admin: System page (Reconstructor tab) ----

@app.get("/api/admin/reconstructor")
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


@app.get("/api/admin/reconstructor/requests/{request_id}")
def admin_reconstructor_detail(request_id: str, _: dict = Depends(require_admin_api)):
    """Any user's request with its input and result, for the admin to work on."""
    found = _recon_guard(recon.admin_detail, request_id)
    if found is None:
        raise HTTPException(404, "Request not found")
    return JSONResponse(found, headers=_NO_STORE)


@app.post("/api/admin/reconstructor/requests/{request_id}/result")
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


@app.post("/api/admin/reconstructor/engine/reset")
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
