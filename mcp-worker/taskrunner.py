"""Reconstructor task runner: the main worker. Runs until you stop it (Ctrl+C).

1. Connects to Azure SQL and counts itself in as an engine (engine count + 1).
2. Takes the oldest request that needs work: queued, or failed / processing whose last update is more
   than 60 seconds old, and only if it has had fewer than 3 attempts. Marks it processing, sets its
   last-update time and adds 1 to its attempt count (one atomic step, so two runners never take the
   same request). After the 3rd failed attempt it stays failed.
3. Sends its text to the Deceptioner (deceptioner.py).
4. Saves the output and marks it completed (done); if the Deceptioner fails, marks it failed with the reason.
5. Goes on to the next one, at most 5 requests per minute (it waits before taking the next request
   once 5 have been sent in the last 60 seconds). When nothing is due, checks again every 10 seconds.
6. On Ctrl+C (or any crash) it counts itself out again (engine count - 1).

Settings come from .env in this folder (AZURE_SQL_SERVER, AZURE_SQL_DATABASE, AZURE_SQL_USER,
AZURE_SQL_PASSWORD). Self-contained: needs only this folder and requirements.txt. Run:
    python taskrunner.py
"""
from __future__ import annotations

import os
import socket
import sys
import time
from collections import deque
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REQUIRED = ("AZURE_SQL_SERVER", "AZURE_SQL_DATABASE", "AZURE_SQL_USER", "AZURE_SQL_PASSWORD")

load_dotenv(HERE / ".env", override=True)
missing = [k for k in REQUIRED if not os.environ.get(k)]
if missing:
    sys.exit(f"Fill in {', '.join(missing)} in {HERE / '.env'}")

sys.path.insert(0, str(HERE))  # this folder's modules, from any working directory

import deceptioner  # noqa: E402
import reconstructor_db as db  # noqa: E402

POLL_SECONDS = 10     # how often to look again when nothing is due
STALE_SECONDS = 60    # failed / processing requests untouched this long are taken again
MAX_ATTEMPTS = 3      # a request is tried at most this many times, then stays failed
MAX_PER_MINUTE = 5    # Deceptioner calls per rolling 60 seconds, per runner
# Shown on the System page as who last changed the engine count.
RUNNER_NAME = f"taskrunner@{socket.gethostname()}"


def log(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {message}", flush=True)


class RateLimit:
    """At most `limit` Deceptioner calls in any rolling 60 seconds."""

    def __init__(self, limit: int):
        self.limit = limit
        self.sent: deque[float] = deque()  # monotonic times of the calls in the last 60 s

    def wait(self) -> None:
        """Sleep until one more call fits. Called before claiming, so a waiting runner holds no request."""
        while True:
            now = time.monotonic()
            while self.sent and now - self.sent[0] >= 60:
                self.sent.popleft()
            if len(self.sent) < self.limit:
                return
            delay = 60 - (now - self.sent[0]) + 0.1
            log(f"Rate limit: {self.limit} requests per minute reached; waiting {delay:.0f} s.")
            time.sleep(delay)

    def record(self) -> None:
        self.sent.append(time.monotonic())


def process_one(item: dict) -> bool:
    """Send one claimed request to the Deceptioner and save the outcome. True if it completed."""
    attempt = f"attempt {item['attempt']} of {MAX_ATTEMPTS}"
    label = (f"{item['id']} '{item['title'] or 'Untitled request'}' "
             f"({item['words']:,} words, was {item['previous']}, {attempt})")
    last = item["attempt"] >= MAX_ATTEMPTS
    retry_note = "No more retries." if last else f"Will retry in {STALE_SECONDS} s."

    def fail(reason: str) -> bool:
        db.set_failed(item["id"], f"{reason} ({attempt}). {retry_note}")
        log(f"{label}: FAILED: {reason}. {retry_note}")
        return False

    text = (item["input"] or "").strip()
    if not text:
        return fail("The request has no text")
    try:
        result = deceptioner.correct(None, text)
        output = result["paraphrased_text"]
    except deceptioner.DeceptionerError as exc:
        status = f" (HTTP {exc.status})" if exc.status else ""
        return fail(f"Processing failed{status}: {exc}")
    except Exception as exc:  # anything unexpected still ends as a readable failure, not a stuck row
        return fail(f"Processing failed: {type(exc).__name__}")
    db.set_result(item["id"], output)
    log(f"{label}: completed")
    return True


def run() -> None:
    engines = db.engine_connect(RUNNER_NAME)
    log(f"Engine connected as {RUNNER_NAME}. Engines running: {engines}.")
    done = failed = 0
    idle = False
    limit = RateLimit(MAX_PER_MINUTE)
    try:
        while True:
            limit.wait()  # before claiming: a request is never held "processing" while we wait
            try:
                item = db.claim_next(STALE_SECONDS, MAX_ATTEMPTS)
            except db.StorageError as exc:  # database asleep or unreachable: wait and try again
                log(f"Database error ({exc}); retrying in {POLL_SECONDS} s.")
                time.sleep(POLL_SECONDS)
                continue
            if item is None:
                if not idle:
                    log(f"No requests due. Checking every {POLL_SECONDS} s (Ctrl+C to stop).")
                    idle = True
                time.sleep(POLL_SECONDS)
                continue
            idle = False
            limit.record()  # counted when sent: the provider counts the call even if it then fails
            try:
                if process_one(item):
                    done += 1
                else:
                    failed += 1
            except db.StorageError as exc:
                # The outcome couldn't be saved. The row stays "processing" and is taken again after
                # STALE_SECONDS, so nothing is lost.
                failed += 1
                log(f"{item['id']}: could not save the outcome ({exc}); it will be retried.")
    finally:
        try:
            left = db.engine_disconnect(RUNNER_NAME)
            log(f"Engine disconnected. Engines running: {left}. {done} completed, {failed} failed.")
        except Exception as exc:
            log(f"Could not record the disconnect ({type(exc).__name__}); "
                f"reset the count on the System page. {done} completed, {failed} failed.")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        run()
    except KeyboardInterrupt:
        log("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
