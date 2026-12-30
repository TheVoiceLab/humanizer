"""Reconstructor requests, stored in Azure SQL (table dbo.ReconstructorRequests).

Each tool gets its own table; this module owns the Reconstructor one. Requests are kept for months,
so the list is paged and returns summaries only. The input and result texts are read only when the
user opens one request.

Driver: mssql-python. Placeholders are qmark style (`?` with a tuple).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from . import azure_sql
from .azure_sql import StorageError  # noqa: F401  (re-exported: callers catch recon.StorageError)

PROMISE_HOURS = 24
MAX_OPEN_PER_USER = 25
MAX_TITLE_CHARS = 120
PAGE_SIZE = 20
OPEN_STATUSES = ("queued", "processing")

_SCHEMA = """
IF OBJECT_ID('dbo.ReconstructorRequests', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.ReconstructorRequests (
        Seq                bigint IDENTITY(1,1) NOT NULL,
        Id                 uniqueidentifier NOT NULL,
        UserId             nvarchar(200)    NOT NULL,
        Title              nvarchar(120)    NOT NULL DEFAULT N'',
        InputText          nvarchar(max)    NOT NULL,
        WordCount          int              NOT NULL,
        Status             varchar(20)      NOT NULL DEFAULT 'queued',
        ResultText         nvarchar(max)    NULL,
        ErrorMessage       nvarchar(500)    NULL,
        QueuedWhileOffline bit              NOT NULL,
        CreatedAt          datetime2(0)     NOT NULL,
        ExpectedBy         datetime2(0)     NOT NULL,
        StartedAt          datetime2(0)     NULL,
        FinishedAt         datetime2(0)     NULL,
        CONSTRAINT PK_ReconstructorRequests PRIMARY KEY NONCLUSTERED (Id),
        CONSTRAINT CK_ReconstructorRequests_Status
            CHECK (Status IN ('queued', 'processing', 'done', 'failed'))
    );
    CREATE UNIQUE CLUSTERED INDEX CX_ReconstructorRequests_Seq ON dbo.ReconstructorRequests (Seq);
    CREATE INDEX IX_ReconstructorRequests_User ON dbo.ReconstructorRequests (UserId, Seq DESC)
        INCLUDE (Status);
    CREATE INDEX IX_ReconstructorRequests_Status ON dbo.ReconstructorRequests (Status, CreatedAt);
END
-- UpdatedAt: when the row last changed. Starts equal to CreatedAt; every status change sets it.
-- Added to tables made before it existed: old rows get their latest known time (finished, started, created).
IF COL_LENGTH('dbo.ReconstructorRequests', 'UpdatedAt') IS NULL
BEGIN
    ALTER TABLE dbo.ReconstructorRequests
        ADD UpdatedAt datetime2(0) NOT NULL
            CONSTRAINT DF_ReconstructorRequests_UpdatedAt DEFAULT SYSUTCDATETIME();
    EXEC('UPDATE dbo.ReconstructorRequests SET UpdatedAt = COALESCE(FinishedAt, StartedAt, CreatedAt)');
END
-- Attempts: how many times a worker has taken the request (mcp-worker/taskrunner.py retries up to 3).
IF COL_LENGTH('dbo.ReconstructorRequests', 'Attempts') IS NULL
    ALTER TABLE dbo.ReconstructorRequests
        ADD Attempts int NOT NULL CONSTRAINT DF_ReconstructorRequests_Attempts DEFAULT 0;
"""

_SUMMARY_COLS = ("Seq, Id, Title, WordCount, Status, ErrorMessage, QueuedWhileOffline, CreatedAt, ExpectedBy, "
                 "FinishedAt, UpdatedAt")
_N = len(_SUMMARY_COLS.split(","))  # extra columns selected after the summary start at row[_N]

class QueueFull(Exception):
    """The user already has the maximum number of open requests."""


def _run(work):
    azure_sql.ensure_schema("ReconstructorRequests", _SCHEMA)
    return azure_sql.run(work)


def _utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds")


def _summary(row) -> dict:
    seq, rid, title, words, status, error, offline, created, expected, finished, updated = row
    return {
        "id": str(rid).lower(),
        "tool": "reconstructor",
        "title": title,
        "status": status,
        "words": words,
        "error": error,
        "queuedWhileOffline": bool(offline),
        "createdAt": _utc(created),
        "expectedBy": _utc(expected),
        "finishedAt": _utc(finished),
        "updatedAt": _utc(updated),
        "cursor": seq,
    }


def _valid_id(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError):
        return None


def create(user_id: str, title: str, text: str, service_online: bool) -> dict:
    """Queue a request for this user. Raises QueueFull or StorageError."""
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    rid = str(uuid.uuid4())
    title = title.strip()[:MAX_TITLE_CHARS]

    def work(cur):
        # UPDLOCK + HOLDLOCK serialise concurrent submits by the same user, so the open-request cap holds.
        cur.execute("SELECT COUNT(*) FROM dbo.ReconstructorRequests WITH (UPDLOCK, HOLDLOCK) "
                    "WHERE UserId = ? AND Status IN ('queued', 'processing')", (user_id,))
        if cur.fetchone()[0] >= MAX_OPEN_PER_USER:
            raise QueueFull
        cur.execute(
            "INSERT INTO dbo.ReconstructorRequests "
            "(Id, UserId, Title, InputText, WordCount, Status, QueuedWhileOffline, CreatedAt, ExpectedBy, UpdatedAt) "
            f"OUTPUT {', '.join('INSERTED.' + c.strip() for c in _SUMMARY_COLS.split(','))} "
            "VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)",
            (rid, user_id, title, text, len(text.split()), not service_online,
             now, now + timedelta(hours=PROMISE_HOURS), now))  # last update = creation time at first
        return _summary(cur.fetchone())

    return _run(work)


MAX_QUERY_CHARS = 100
MIN_QUERY_CHARS = 2


def _like_pattern(q: str) -> str:
    """'50% off' -> '%50[%] off%': LIKE wildcards in the user's text are matched literally."""
    escaped = q.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]")
    return f"%{escaped}%"


# List filters: one per stage of the queue.
STATUS_FILTERS = {"queued": ("queued",), "processing": ("processing",), "completed": ("done",)}


def list_page(user_id: str, before: int | None = None, limit: int = PAGE_SIZE, q: str = "",
              status: str = "") -> dict:
    """One page of this user's requests, newest first, summaries only.

    q filters by title (case-insensitive, substring; ignored under 2 characters). status is "" (all),
    "queued", "processing" or "completed" (see STATUS_FILTERS). Returns {items, next, total}; total counts the
    matches on the first page and is None on later pages. Pass `next` back as `before` to get the
    following page.
    """
    limit = max(1, min(limit, 50))
    q = q.strip()[:MAX_QUERY_CHARS]
    if len(q) < MIN_QUERY_CHARS:
        q = ""  # one character matches almost everything; treat it as no search
    wanted = STATUS_FILTERS.get(status, ())

    def work(cur):
        where, args = "UserId = ?", [user_id]
        if q:
            where += " AND Title LIKE ?"
            args.append(_like_pattern(q))
        if wanted:
            where += f" AND Status IN ({', '.join('?' for _ in wanted)})"
            args.extend(wanted)
        count_where, count_args = where, tuple(args)
        if before is not None:
            where += " AND Seq < ?"
            args.append(before)
        cur.execute(f"SELECT TOP (?) {_SUMMARY_COLS} FROM dbo.ReconstructorRequests "
                    f"WHERE {where} ORDER BY Seq DESC", (limit + 1, *args))
        rows = cur.fetchall()
        total = None  # Load more pages skip the count; the browser keeps the first page's total
        if before is None:
            cur.execute(f"SELECT COUNT(*) FROM dbo.ReconstructorRequests WHERE {count_where}", count_args)
            total = cur.fetchone()[0]
        items = [_summary(r) for r in rows[:limit]]
        return {"items": items, "next": items[-1]["cursor"] if len(rows) > limit else None, "total": total}

    return _run(work)


def statuses(user_id: str, ids: list[str]) -> list[dict]:
    """Current summaries of the given requests, for polling unfinished ones. Other users' ids are ignored."""
    clean = [i for i in (_valid_id(x) for x in ids[:50]) if i]
    if not clean:
        return []

    def work(cur):
        marks = ", ".join("?" for _ in clean)
        cur.execute(f"SELECT {_SUMMARY_COLS} FROM dbo.ReconstructorRequests "
                    f"WHERE UserId = ? AND Id IN ({marks})", (user_id, *clean))
        return [_summary(r) for r in cur.fetchall()]

    return _run(work)


def get_detail(user_id: str, request_id: str) -> dict | None:
    """One request with its input and result text, or None if it isn't this user's."""
    rid = _valid_id(request_id)
    if not rid:
        return None

    def work(cur):
        cur.execute(f"SELECT {_SUMMARY_COLS}, InputText, ResultText FROM dbo.ReconstructorRequests "
                    "WHERE UserId = ? AND Id = ?", (user_id, rid))
        row = cur.fetchone()
        if row is None:
            return None
        out = _summary(row[:_N])
        out["input"] = row[_N]
        out["result"] = row[_N + 1]
        return out

    return _run(work)


def admin_detail(request_id: str) -> dict | None:
    """Admin view of any user's request, with input and result text."""
    rid = _valid_id(request_id)
    if not rid:
        return None

    def work(cur):
        cur.execute(f"SELECT {_SUMMARY_COLS}, UserId, InputText, ResultText FROM dbo.ReconstructorRequests "
                    "WHERE Id = ?", (rid,))
        row = cur.fetchone()
        if row is None:
            return None
        out = _summary(row[:_N])
        out["userId"], out["input"], out["result"] = row[_N], row[_N + 1], row[_N + 2]
        return out

    return _run(work)


# 15 cents per 1,000 words. 1 credit = 1 cent (see credits.py), so 15 credits per 1,000 words.
CREDITS_PER_1000_WORDS = 15


def credit_cost(words: int) -> int:
    """Credits for one request: words / 1000 * 15, rounded up to a whole credit, at least 1.
    e.g. 30 words -> 1, 100 -> 2, 1000 -> 15, 2550 -> 39."""
    return max(1, -(-int(words) * CREDITS_PER_1000_WORDS // 1000))


def claim(request_id: str) -> bool:
    """Worker: move a queued request to processing. False if it was already taken or isn't queued."""
    rid = _valid_id(request_id)
    if not rid:
        return False
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

    def work(cur):
        cur.execute("UPDATE dbo.ReconstructorRequests SET Status = 'processing', StartedAt = ?, UpdatedAt = ? "
                    "WHERE Id = ? AND Status = 'queued'", (now, now, rid))
        return cur.rowcount

    return _run(work) == 1


def set_result(request_id: str, result: str) -> dict | None:
    """Admin: save the result text and mark the request done. Returns the updated detail, or None."""
    rid = _valid_id(request_id)
    if not rid:
        return None
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

    def work(cur):
        cur.execute("UPDATE dbo.ReconstructorRequests SET ResultText = ?, Status = 'done', ErrorMessage = NULL, "
                    "StartedAt = COALESCE(StartedAt, ?), FinishedAt = ?, UpdatedAt = ? WHERE Id = ?",
                    (result, now, now, now, rid))
        return cur.rowcount

    if not _run(work):
        return None
    return admin_detail(rid)


def set_failed(request_id: str, message: str) -> bool:
    """Worker: mark a request failed with a short reason the user can read. False if it doesn't exist."""
    rid = _valid_id(request_id)
    if not rid:
        return False
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

    def work(cur):
        cur.execute("UPDATE dbo.ReconstructorRequests SET Status = 'failed', ErrorMessage = ?, "
                    "StartedAt = COALESCE(StartedAt, ?), FinishedAt = ?, UpdatedAt = ? WHERE Id = ?",
                    (message[:500], now, now, now, rid))
        return cur.rowcount

    return _run(work) == 1


def pending_all(limit: int = 500) -> dict:
    """Admin view: every user's queued or processing requests, oldest first (queue order).

    Returns {items, total}. Each item is a summary plus userId; no input or result text.
    """
    limit = max(1, min(limit, 1000))

    def work(cur):
        cur.execute(f"SELECT TOP (?) {_SUMMARY_COLS}, UserId FROM dbo.ReconstructorRequests "
                    "WHERE Status IN ('queued', 'processing') ORDER BY Seq ASC", (limit,))
        rows = cur.fetchall()
        cur.execute("SELECT COUNT(*) FROM dbo.ReconstructorRequests WHERE Status IN ('queued', 'processing')")
        total = cur.fetchone()[0]
        items = []
        for r in rows:
            item = _summary(r[:_N])
            item["userId"] = r[_N]
            items.append(item)
        return {"items": items, "total": total}

    return _run(work)


def stats() -> dict:
    """Service-wide counts: {completed, pending}. Numbers only."""
    def work(cur):
        cur.execute("SELECT "
                    "SUM(CASE WHEN Status = 'done' THEN 1 ELSE 0 END), "
                    "SUM(CASE WHEN Status IN ('queued', 'processing') THEN 1 ELSE 0 END) "
                    "FROM dbo.ReconstructorRequests")
        done, pending = cur.fetchone()
        return {"completed": int(done or 0), "pending": int(pending or 0)}

    return _run(work)
