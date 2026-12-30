"""Azure SQL access for the Reconstructor worker. Self-contained: needs only mssql-python.

Reads AZURE_SQL_SERVER, AZURE_SQL_DATABASE, AZURE_SQL_USER and AZURE_SQL_PASSWORD from the environment
(the runner loads them from mcp-worker/.env).

Uses the same tables as the website (dbo.ReconstructorRequests and dbo.EngineStatus). The website
creates them; the statements below only add columns a newer version expects, so a worker and a
website of different ages still work together. Keep them in step with
app_server/app/reconstructor_store.py and app_server/app/engine_status.py.

Placeholders are qmark style (`?` with a tuple).
"""
from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import mssql_python

TOOL = "reconstructor"

_SCHEMA = """
IF OBJECT_ID('dbo.EngineStatus', 'U') IS NULL
    CREATE TABLE dbo.EngineStatus (
        Tool         varchar(40)   NOT NULL CONSTRAINT PK_EngineStatus PRIMARY KEY,
        EngineOnline bit           NOT NULL,
        UpdatedAt    datetime2(0)  NOT NULL,
        UpdatedBy    nvarchar(320) NOT NULL DEFAULT N''
    );
IF COL_LENGTH('dbo.EngineStatus', 'EngineCount') IS NULL
    ALTER TABLE dbo.EngineStatus
        ADD EngineCount int NOT NULL CONSTRAINT DF_EngineStatus_EngineCount DEFAULT 0;
IF OBJECT_ID('dbo.ReconstructorRequests', 'U') IS NOT NULL
   AND COL_LENGTH('dbo.ReconstructorRequests', 'UpdatedAt') IS NULL
BEGIN
    ALTER TABLE dbo.ReconstructorRequests
        ADD UpdatedAt datetime2(0) NOT NULL
            CONSTRAINT DF_ReconstructorRequests_UpdatedAt DEFAULT SYSUTCDATETIME();
    EXEC('UPDATE dbo.ReconstructorRequests SET UpdatedAt = COALESCE(FinishedAt, StartedAt, CreatedAt)');
END
-- Attempts: how many times a runner has taken the request (for the retry limit).
IF OBJECT_ID('dbo.ReconstructorRequests', 'U') IS NOT NULL
   AND COL_LENGTH('dbo.ReconstructorRequests', 'Attempts') IS NULL
    ALTER TABLE dbo.ReconstructorRequests
        ADD Attempts int NOT NULL CONSTRAINT DF_ReconstructorRequests_Attempts DEFAULT 0;
"""

_schema_ready = False


class StorageError(Exception):
    """Azure SQL could not be reached or the query failed."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _conn_str() -> str:
    names = ("AZURE_SQL_SERVER", "AZURE_SQL_DATABASE", "AZURE_SQL_USER", "AZURE_SQL_PASSWORD")
    server, database, user, password = (os.environ.get(n, "") for n in names)
    if not (server and database and user and password):
        raise StorageError("Azure SQL settings are missing")
    return (f"Server=tcp:{server},1433;Database={database};Uid={user};Pwd={password};"
            "Encrypt=yes;TrustServerCertificate=no;")


def _connect():
    """Open a connection. The free serverless database pauses when idle and needs a few seconds to wake."""
    last = None
    for attempt in range(3):
        try:
            return mssql_python.connect(_conn_str())
        except mssql_python.Error as exc:
            last = exc
            text = str(exc)
            if "40613" in text or "not currently available" in text.lower():
                time.sleep(5 * (attempt + 1))
                continue
            break
    raise StorageError(type(last).__name__) from last


def _run(work):
    """Run work(cursor) in one connection and commit. Driver errors become StorageError."""
    global _schema_ready
    try:
        conn = _connect()
        try:
            cur = conn.cursor()
            if not _schema_ready:
                cur.execute(_SCHEMA)
                conn.commit()
                _schema_ready = True
            result = work(cur)
            conn.commit()
            return result
        finally:
            conn.close()
    except mssql_python.Error as exc:
        raise StorageError(type(exc).__name__) from exc


def _valid_id(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError):
        return None


# ---- engine count -------------------------------------------------------------------------------

def _change_engines(delta: int, by: str) -> int:
    """Add delta to the Reconstructor engine count (never below 0). Returns the new count."""
    now, by = _now(), by[:320]
    first = 1 if delta > 0 else 0

    def work(cur):
        cur.execute(
            "MERGE dbo.EngineStatus WITH (HOLDLOCK) AS t "
            "USING (SELECT ? AS Tool) AS s ON t.Tool = s.Tool "
            "WHEN MATCHED THEN UPDATE SET "
            "  EngineCount = CASE WHEN t.EngineCount + ? < 0 THEN 0 ELSE t.EngineCount + ? END, "
            "  UpdatedAt = ?, UpdatedBy = ? "
            "WHEN NOT MATCHED THEN INSERT (Tool, EngineOnline, EngineCount, UpdatedAt, UpdatedBy) "
            f"VALUES (?, {first}, {first}, ?, ?);",
            (TOOL, delta, delta, now, by, TOOL, now, by))
        cur.execute("UPDATE dbo.EngineStatus SET EngineOnline = CASE WHEN EngineCount > 0 THEN 1 ELSE 0 END "
                    "WHERE Tool = ?", (TOOL,))
        cur.execute("SELECT EngineCount FROM dbo.EngineStatus WHERE Tool = ?", (TOOL,))
        return int(cur.fetchone()[0])

    return _run(work)


def engine_connect(by: str) -> int:
    """This worker started: engine count + 1. Returns the new count."""
    return _change_engines(1, by)


def engine_disconnect(by: str) -> int:
    """This worker stopped: engine count - 1 (not below 0). Returns the new count."""
    return _change_engines(-1, by)


# ---- requests -----------------------------------------------------------------------------------

def pending_all(limit: int = 500) -> dict:
    """Every user's queued or processing requests, oldest first (queue order).

    Returns {items, total}; each item is {id, title, words, status}. No text.
    """
    limit = max(1, min(limit, 1000))

    def work(cur):
        cur.execute("SELECT OBJECT_ID('dbo.ReconstructorRequests', 'U')")
        if cur.fetchone()[0] is None:  # the website hasn't created the table yet: nothing to do
            return {"items": [], "total": 0}
        cur.execute("SELECT TOP (?) Id, Title, WordCount, Status FROM dbo.ReconstructorRequests "
                    "WHERE Status IN ('queued', 'processing') ORDER BY Seq ASC", (limit,))
        rows = cur.fetchall()
        cur.execute("SELECT COUNT(*) FROM dbo.ReconstructorRequests WHERE Status IN ('queued', 'processing')")
        total = cur.fetchone()[0]
        items = [{"id": str(r[0]).lower(), "title": r[1], "words": r[2], "status": r[3]} for r in rows]
        return {"items": items, "total": total}

    return _run(work)


def claim_next(stale_seconds: int = 60, max_attempts: int = 3) -> dict | None:
    """Take the oldest request that needs work and mark it processing, in one atomic statement.

    Eligible: queued, or failed / processing whose last update is more than `stale_seconds` ago
    (a failed one is retried; a processing one whose runner stopped or crashed is picked up again),
    and only while it has had fewer than `max_attempts` attempts. Each claim adds 1 to Attempts.
    A processing request that has used all its attempts and gone quiet is marked failed for good.
    UPDLOCK + READPAST mean two runners never take the same row: each skips rows the other has locked.
    Returns {id, title, words, previous, attempt, input} (previous = status before), or None.
    """
    now = _now()
    cutoff = now - timedelta(seconds=stale_seconds)

    def work(cur):
        cur.execute("SELECT OBJECT_ID('dbo.ReconstructorRequests', 'U')")
        if cur.fetchone()[0] is None:  # the website hasn't created the table yet
            return None
        # A runner died on its last attempt: don't leave the request "processing" forever.
        cur.execute(
            "UPDATE dbo.ReconstructorRequests SET Status = 'failed', FinishedAt = ?, UpdatedAt = ?, "
            "ErrorMessage = CONCAT('Gave up after ', Attempts, ' attempts: processing did not finish.') "
            "WHERE Status = 'processing' AND UpdatedAt <= ? AND Attempts >= ?",
            (now, now, cutoff, max_attempts))
        cur.execute(
            "WITH next AS ("
            "  SELECT TOP (1) * FROM dbo.ReconstructorRequests WITH (UPDLOCK, READPAST, ROWLOCK) "
            "  WHERE Attempts < ? AND (Status = 'queued' "
            "     OR (Status IN ('failed', 'processing') AND UpdatedAt <= ?)) "
            "  ORDER BY Seq ASC"
            ") "
            "UPDATE next SET Status = 'processing', StartedAt = ?, UpdatedAt = ?, Attempts = Attempts + 1 "
            "OUTPUT INSERTED.Id, INSERTED.Title, INSERTED.WordCount, DELETED.Status, INSERTED.Attempts, "
            "INSERTED.InputText;",
            (max_attempts, cutoff, now, now))
        r = cur.fetchone()
        if r is None:
            return None
        return {"id": str(r[0]).lower(), "title": r[1], "words": r[2], "previous": r[3],
                "attempt": int(r[4]), "input": r[5]}

    return _run(work)


def get_request(request_id: str) -> dict | None:
    """One request with its input text: {id, title, words, status, input}, or None."""
    rid = _valid_id(request_id)
    if not rid:
        return None

    def work(cur):
        cur.execute("SELECT Id, Title, WordCount, Status, InputText FROM dbo.ReconstructorRequests "
                    "WHERE Id = ?", (rid,))
        r = cur.fetchone()
        if r is None:
            return None
        return {"id": str(r[0]).lower(), "title": r[1], "words": r[2], "status": r[3], "input": r[4]}

    return _run(work)


def claim(request_id: str) -> bool:
    """Move a queued request to processing. False if it was already taken or isn't queued."""
    rid = _valid_id(request_id)
    if not rid:
        return False
    now = _now()

    def work(cur):
        cur.execute("UPDATE dbo.ReconstructorRequests SET Status = 'processing', StartedAt = ?, UpdatedAt = ? "
                    "WHERE Id = ? AND Status = 'queued'", (now, now, rid))
        return cur.rowcount

    return _run(work) == 1


def set_result(request_id: str, result: str) -> bool:
    """Save the result and mark the request done. False if it doesn't exist."""
    rid = _valid_id(request_id)
    if not rid:
        return False
    now = _now()

    def work(cur):
        cur.execute("UPDATE dbo.ReconstructorRequests SET ResultText = ?, Status = 'done', ErrorMessage = NULL, "
                    "StartedAt = COALESCE(StartedAt, ?), FinishedAt = ?, UpdatedAt = ? WHERE Id = ?",
                    (result, now, now, now, rid))
        return cur.rowcount

    return _run(work) == 1


def set_failed(request_id: str, message: str) -> bool:
    """Mark a request failed with a short reason the user can read. False if it doesn't exist."""
    rid = _valid_id(request_id)
    if not rid:
        return False
    now = _now()

    def work(cur):
        cur.execute("UPDATE dbo.ReconstructorRequests SET Status = 'failed', ErrorMessage = ?, "
                    "StartedAt = COALESCE(StartedAt, ?), FinishedAt = ?, UpdatedAt = ? WHERE Id = ?",
                    (message[:500], now, now, now, rid))
        return cur.rowcount

    return _run(work) == 1
