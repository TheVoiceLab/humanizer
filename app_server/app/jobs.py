"""Request queue for the batch tools (Reconstructor and Evaluator).

A request is always accepted and stored as "queued". A batch worker (not part of this app yet) picks
queued requests up when the service is online; when it is offline they wait, and the promise to the
user is "within 24 hours".

Storage is a small JSON file, which is enough for local development. Serverless hosts such as Vercel
cannot keep files, so production needs a database-backed store with the same interface (a Cosmos DB
container partitioned by user id is the plan). If the file can't be written, StorageError is raised
and the API answers 503 instead of pretending the request was saved.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

BATCH_TOOLS = ("reconstructor", "evaluator")
PROMISE_HOURS = 24
MAX_OPEN_PER_USER = 25
MAX_FIELD_CHARS = 60_000
MAX_TITLE_CHARS = 120

_DEFAULT_DIR = Path(__file__).resolve().parents[1] / "data"
_lock = threading.Lock()


class StorageError(Exception):
    """The queue could not be read or written."""


class QueueFull(Exception):
    """The user already has the maximum number of open requests."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _path(data_dir: str) -> Path:
    return (Path(data_dir) if data_dir else _DEFAULT_DIR) / "jobs.json"


def _read(path: Path) -> list[dict]:
    try:
        if not path.exists():
            return []
        return json.loads(path.read_text(encoding="utf-8")) or []
    except (OSError, ValueError) as exc:
        raise StorageError(str(exc)) from exc


def _write(path: Path, jobs: list[dict]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(jobs, fh, ensure_ascii=False)
        os.replace(tmp, path)  # atomic: a crash never leaves a half-written queue
    except OSError as exc:
        raise StorageError(str(exc)) from exc


def _words(*texts: str) -> int:
    return sum(len(t.split()) for t in texts)


def parse_run_time(value: str) -> tuple[int, int]:
    """'19:00' -> (19, 0). Anything invalid falls back to 19:00 instead of breaking the page."""
    try:
        hour, minute = (int(part) for part in value.strip().split(":"))
        if 0 <= hour < 24 and 0 <= minute < 60:
            return hour, minute
    except ValueError:
        pass
    return 19, 0


def next_batch(now: datetime, run_time: str, tz_name: str) -> datetime:
    """The next daily batch start after `now`, as a UTC time. The run time is local wall-clock time in tz_name."""
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        tz = timezone.utc
    hour, minute = parse_run_time(run_time)
    local = now.astimezone(tz)
    candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= local:
        candidate += timedelta(days=1)  # wall-clock arithmetic, so the hour stays put across daylight saving
    return candidate.astimezone(timezone.utc)


def stats(data_dir: str) -> dict:
    """Service-wide counts per batch tool: {tool: {completed, pending}}. Numbers only, nothing about any user."""
    counts = {tool: {"completed": 0, "pending": 0} for tool in BATCH_TOOLS}
    with _lock:
        everything = _read(_path(data_dir))
    for job in everything:
        bucket = counts.get(job["tool"])
        if bucket is None:
            continue
        if job["status"] == "done":
            bucket["completed"] += 1
        elif job["status"] in ("queued", "processing"):
            bucket["pending"] += 1
    return counts


def public_view(job: dict) -> dict:
    """What the browser may see: no stored input text, just a summary and the result."""
    return {
        "id": job["id"],
        "tool": job["tool"],
        "title": job["title"],
        "status": job["status"],
        "words": job["words"],
        "createdAt": job["createdAt"],
        "expectedBy": job["expectedBy"],
        "queuedWhileOffline": job["queuedWhileOffline"],
        "result": job.get("result"),
        "error": job.get("error"),
    }


def create(data_dir: str, user_id: str, tool: str, title: str, payload: dict, service_online: bool) -> dict:
    """Queue a request for this user. Raises QueueFull or StorageError."""
    path = _path(data_dir)
    now = _now()
    job = {
        "id": uuid.uuid4().hex,
        "userId": user_id,
        "tool": tool,
        "title": title.strip()[:MAX_TITLE_CHARS],
        "input": payload,
        "words": _words(*payload.values()),
        "status": "queued",
        "queuedWhileOffline": not service_online,
        "createdAt": _iso(now),
        "expectedBy": _iso(now + timedelta(hours=PROMISE_HOURS)),
        "result": None,
        "error": None,
    }
    with _lock:
        jobs = _read(path)
        open_count = sum(1 for j in jobs if j["userId"] == user_id and j["status"] in ("queued", "processing"))
        if open_count >= MAX_OPEN_PER_USER:
            raise QueueFull
        jobs.append(job)
        _write(path, jobs)
    return job


def list_for_user(data_dir: str, user_id: str, tool: str | None = None) -> list[dict]:
    """This user's requests, newest first. Only this user's: other people's are never returned."""
    with _lock:
        jobs = _read(_path(data_dir))
    mine = [j for j in jobs if j["userId"] == user_id and (tool is None or j["tool"] == tool)]
    return mine[::-1]  # the file is appended in time order, so reversed = newest first (timestamps can tie)
