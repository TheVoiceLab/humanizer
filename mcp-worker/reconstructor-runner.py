"""Reconstructor runner: processes every pending Reconstructor request once, then stops.

1. Turns the Reconstructor engine on.
2. Connects to Phrasly's MCP server (https://phrasly.ai/api/mcp) and finds its humanize tool.
3. Reads the pending requests (oldest first).
4. For each one: marks it processing, sends its text to Phrasly, saves the result, and marks it done.
5. Turns the engine off, even if something failed, and exits.

Phrasly limits it keeps to (see Limits below):
    6 humanizations per minute, 60 per hour  -> it waits until the next one is allowed
    50,000 words per day                     -> it stops, leaving the rest pending for the next run
    words per request: 800 on a trial, 5,000 on paid plans
                                             -> longer text is cut to that many words before sending
The account's current usage is read from get_account_status at the start, so earlier use counts too.

Phrasly sign-in: OAuth with a Standard Phrasly account, reusing experiment/phrasly/phrasly_oauth.py.
The first run opens a browser to sign in; tokens are kept in ~/.phrasly_mcp/ so later runs connect
straight away. Delete that folder to sign out.

Database credentials come from mcp-worker/.env (AZURE_SQL_SERVER, AZURE_SQL_DATABASE,
AZURE_SQL_USER, AZURE_SQL_PASSWORD). It reuses the web app's database code (app_server/app).
Optional in the same .env:
    PHRASLY_TOOL=<name>   forces the tool if the humanize tool isn't auto-detected.
    PHRASLY_MODE=<mode>   Phrasly Ultra mode: max_fidelity (Gentle), quality (Light), balanced,
                          aggressive (Strong) or max_evasion (Max). Leave it out for Balanced.

Run it from the repo root, or from inside mcp-worker/:
    python mcp-worker/reconstructor-runner.py     (repo root)
    python reconstructor-runner.py                (inside mcp-worker/)
"""
import asyncio
import os
import re
import sys
import time
from collections import deque
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REQUIRED = ("AZURE_SQL_SERVER", "AZURE_SQL_DATABASE", "AZURE_SQL_USER", "AZURE_SQL_PASSWORD")

# This folder's .env wins over anything else (environment variables beat the app's own .env file).
load_dotenv(HERE / ".env", override=True)
missing = [k for k in REQUIRED if not os.environ.get(k)]
if missing:
    sys.exit(f"Fill in {', '.join(missing)} in {HERE / '.env'}")
# The app's settings require a session secret; the runner never uses sessions.
os.environ.setdefault("SESSION_SECRET", "unused-by-runner")

# ../app_server, so `from app import ...` finds the web app's database modules,
# and ../experiment/phrasly for the Phrasly OAuth sign-in.
sys.path.insert(0, str(ROOT / "app_server"))
sys.path.insert(0, str(ROOT / "experiment" / "phrasly"))

from app import engine_status, reconstructor_store as recon  # noqa: E402
from phrasly_oauth import SERVER_URL, oauth_provider  # noqa: E402

RUNNER_NAME = "reconstructor-runner"

# Phrasly limits.
PER_MINUTE = 6
PER_HOUR = 60
WORDS_PER_DAY = 50_000
TRIAL_WORD_CAP = 800        # words per request on a trial
PAID_WORD_CAP = 5_000       # words per request on a paid plan; nothing longer is ever sent
MIN_WORDS = 30              # humanize_text refuses shorter text
MIN_CHARS, MAX_CHARS = 50, 50_000
STOP_AFTER_SAME_ERROR = 3   # the same error this many times in a row means a setup problem, not one bad request

# Phrasly's humanize_text rejects calls without `user_request`, so the shortest accurate one is sent.
# Nothing else goes with the text: no site name, no title, no user details.
USER_REQUEST = "Rewrite this text so it reads as naturally human-written."


class PermanentError(Exception):
    """This request can never succeed as it is (e.g. too short). Marked failed instead of retried."""


class Limits:
    """Keeps the runner inside Phrasly's per-minute, per-hour, per-day and per-request limits."""

    def __init__(self):
        self.minute: deque[float] = deque()   # send times in the last 60 s
        self.hour: deque[float] = deque()     # send times in the last hour
        self.words_left_today = WORDS_PER_DAY
        self.word_cap = TRIAL_WORD_CAP        # assume a trial until the account says otherwise

    def seed_from_status(self, text: str) -> None:
        """Count usage Phrasly already reports, so earlier runs and the website count too."""
        def number(pattern: str) -> int | None:
            m = re.search(pattern, text, re.IGNORECASE)
            return int(m.group(1).replace(",", "")) if m else None

        now = time.monotonic()
        used_minute = number(r"(\d[\d,]*)\s*/\s*[\d,]+\s+humanizations this minute")
        used_hour = number(r"(\d[\d,]*)\s*/\s*[\d,]+\s+this hour")
        used_today = number(r"(\d[\d,]*)\s*/\s*[\d,]+\s+words today")
        words_remaining = number(r"Words remaining:\s*([\d,]+)")
        reported_cap = number(r"Per-request cap:\s*([\d,]+)")

        # Treated as if they happened just now: they may expire a little later than real, never earlier.
        self.minute.extend([now] * min(used_minute or 0, PER_MINUTE))
        self.hour.extend([now] * min(used_hour or 0, PER_HOUR))
        if used_today is not None:
            self.words_left_today = max(0, WORDS_PER_DAY - used_today)
        if words_remaining is not None:  # the plan's own allowance, e.g. on a trial
            self.words_left_today = min(self.words_left_today, words_remaining)
        trial = "trial" in text.lower()
        self.word_cap = TRIAL_WORD_CAP if trial else PAID_WORD_CAP
        if reported_cap:
            self.word_cap = min(reported_cap, PAID_WORD_CAP)

    def summary(self) -> str:
        return (f"Limits: {PER_MINUTE}/minute, {PER_HOUR}/hour, {self.words_left_today:,} words left today, "
                f"{self.word_cap:,} words per request.")

    def _drop_old(self, now: float) -> None:
        while self.minute and now - self.minute[0] >= 60:
            self.minute.popleft()
        while self.hour and now - self.hour[0] >= 3600:
            self.hour.popleft()

    async def wait_for_slot(self) -> None:
        """Sleep until one more humanization fits in both the minute and the hour window."""
        while True:
            now = time.monotonic()
            self._drop_old(now)
            waits = []
            if len(self.minute) >= PER_MINUTE:
                waits.append(60 - (now - self.minute[0]))
            if len(self.hour) >= PER_HOUR:
                waits.append(3600 - (now - self.hour[0]))
            if not waits:
                return
            delay = max(waits) + 0.5
            which = "hourly" if len(self.hour) >= PER_HOUR else "per-minute"
            print(f"  waiting {delay:,.0f} s for Phrasly's {which} limit …", flush=True)
            await asyncio.sleep(delay)

    def record(self, words: int) -> None:
        now = time.monotonic()
        self.minute.append(now)
        self.hour.append(now)
        self.words_left_today -= words


def cut_to_words(text: str, limit: int) -> tuple[str, int]:
    """The text up to and including its `limit`-th word, original spacing kept. Returns (text, words)."""
    words = list(re.finditer(r"\S+", text))
    if len(words) <= limit:
        return text, len(words)
    return text[: words[limit - 1].end()], limit


def pick_tool(tools: dict):
    forced = os.getenv("PHRASLY_TOOL", "").strip()
    if forced:
        if forced not in tools:
            raise SystemExit(f"PHRASLY_TOOL={forced!r} is not on the server. Available: {', '.join(tools)}")
        return tools[forced]
    matches = [t for name, t in tools.items() if "humaniz" in name.lower()]
    if len(matches) != 1:
        raise SystemExit(f"Can't pick the humanize tool automatically ({len(matches)} matches). "
                         f"Set PHRASLY_TOOL in {HERE / '.env'} to one of: {', '.join(tools)}")
    return matches[0]


def _field(obj, new: str, old: str):
    """MCP SDK 2.x renamed camelCase fields (inputSchema -> input_schema); read either."""
    return getattr(obj, new, None) if hasattr(obj, new) else getattr(obj, old, None)


def text_argument(schema: dict) -> str:
    """The tool's text argument: the first required string property in its input schema."""
    props = schema.get("properties") or {}
    for name in schema.get("required") or list(props):
        if (props.get(name) or {}).get("type") == "string":
            return name
    return "text"


def prepare_text(item: dict, limits: Limits) -> tuple[str, int, int]:
    """The text to send, cut to the per-request cap. Returns (text, words sent, original words)."""
    text = (item["input"] or "").strip()
    original = len(text.split())
    if original < MIN_WORDS:
        raise PermanentError(f"Reconstructor needs at least {MIN_WORDS} words; this request has {original:,}.")
    text, words = cut_to_words(text, limits.word_cap)
    if not MIN_CHARS <= len(text) <= MAX_CHARS:
        raise PermanentError(f"Reconstructor takes {MIN_CHARS} to {MAX_CHARS:,} characters; "
                             f"this request has {len(text):,}.")
    return text, words, original


async def humanize(session, tool, arg: str, text: str) -> str:
    """Send text to Phrasly's humanize tool and return the humanized text."""
    args = {arg: text}
    props = (_field(tool, "input_schema", "inputSchema") or {}).get("properties") or {}
    if "user_request" in props:
        args["user_request"] = USER_REQUEST
    mode = os.getenv("PHRASLY_MODE", "").strip()
    if mode:
        allowed = (props.get("mode") or {}).get("enum") or []
        if allowed and mode not in allowed:
            raise SystemExit(f"PHRASLY_MODE={mode!r} isn't a Phrasly Ultra mode. Use one of: {', '.join(allowed)}")
        args["mode"] = mode
    result = await session.call_tool(tool.name, args)
    out = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text").strip()
    if _field(result, "is_error", "isError"):
        raise RuntimeError(out or "Phrasly returned an error")
    if not out:
        raise RuntimeError("Phrasly returned an empty result")
    return out


async def process(session, tool, arg: str, limits: Limits) -> tuple[int, int]:
    done = failed = 0
    last_error, repeats = None, 0
    pending = await asyncio.to_thread(recon.pending_all)
    items = pending["items"]
    print(f"{pending['total']} pending request(s); processing {len(items)}.", flush=True)
    for n, summary in enumerate(items, 1):
        label = f"[{n}/{len(items)}] {summary['id']} '{summary['title'] or 'Untitled request'}'"

        # Daily word budget: checked before claiming, so a request that doesn't fit stays queued.
        # Requests go oldest first, so the run stops here instead of skipping ahead to shorter ones.
        planned = min(summary["words"], limits.word_cap)
        if summary["words"] >= MIN_WORDS and planned > limits.words_left_today:
            print(f"{label}: needs {planned:,} words but only {limits.words_left_today:,} are left today. "
                  f"Stopping; the rest stay pending for the next run.", flush=True)
            break

        # Queued ones are claimed first so two runners never work on the same request.
        # Ones already "processing" (e.g. a runner that crashed) are picked up as they are.
        if summary["status"] == "queued" and not await asyncio.to_thread(recon.claim, summary["id"]):
            print(f"{label}: skipped, already taken", flush=True)
            continue
        try:
            item = await asyncio.to_thread(recon.admin_detail, summary["id"])
            if item is None:
                print(f"{label}: skipped, no longer exists", flush=True)
                continue
            text, words, original = prepare_text(item, limits)
            if words < original:
                print(f"{label}: cut from {original:,} to {words:,} words (per-request limit)", flush=True)
            await limits.wait_for_slot()
            limits.record(words)  # counted when sent: Phrasly counts the attempt even if it then fails
            result = await humanize(session, tool, arg, text)
            await asyncio.to_thread(recon.set_result, item["id"], result)
            done += 1
            print(f"{label}: done ({words:,} words; {limits.words_left_today:,} left today)", flush=True)
        except PermanentError as exc:
            failed += 1
            await asyncio.to_thread(recon.set_failed, summary["id"], str(exc))
            print(f"{label}: FAILED, marked failed ({exc})", flush=True)
        except Exception as exc:  # keep going; it stays "processing" and is retried next run
            failed += 1
            reason = f"{type(exc).__name__}: {exc}"
            print(f"{label}: FAILED, will retry next run ({reason})", flush=True)
            repeats = repeats + 1 if reason == last_error else 1
            last_error = reason
            if repeats >= STOP_AFTER_SAME_ERROR:
                print(f"Stopping: the same error {repeats} times in a row, so it is a setup problem, not "
                      f"one bad request. The rest stay pending for the next run.", flush=True)
                break
            continue
        last_error, repeats = None, 0
    return done, failed


async def run() -> int:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    # This runner is one engine: count it in while it runs, and out again when it stops.
    state = await asyncio.to_thread(engine_status.connect, "reconstructor", RUNNER_NAME)
    print(f"Engine connected. Engines running: {state['engines']}.", flush=True)
    done = failed = 0
    try:
        print(f"Connecting to {SERVER_URL} …", flush=True)
        http = httpx2.AsyncClient(auth=oauth_provider(), timeout=httpx2.Timeout(60.0, read=600.0))
        async with http, streamable_http_client(SERVER_URL, http_client=http) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                tool = pick_tool(tools)
                arg = text_argument(_field(tool, "input_schema", "inputSchema") or {})
                print(f"Using Phrasly tool '{tool.name}' (text goes in '{arg}').", flush=True)
                limits = Limits()
                if "get_account_status" in tools:  # plan, usage so far, suspension, pending verification
                    status = await session.call_tool("get_account_status", {})
                    text = "\n".join(c.text for c in status.content if getattr(c, "type", "") == "text").strip()
                    print(f"Phrasly account:\n{text}\n", flush=True)
                    limits.seed_from_status(text)
                print(limits.summary(), flush=True)
                done, failed = await process(session, tool, arg, limits)
    finally:
        try:
            state = await asyncio.to_thread(engine_status.disconnect, "reconstructor", RUNNER_NAME)
            left = f"Engines running: {state['engines']}."
        except Exception as exc:  # still report the results; an admin can reset the count
            left = f"Could not record the disconnect ({type(exc).__name__}); reset the count on the System page."
        print(f"Engine disconnected. {left} {done} done, {failed} failed.", flush=True)
    return 1 if failed else 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        return asyncio.run(run())
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
