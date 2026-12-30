"""Number of running engines per batch tool, stored in Azure SQL (table dbo.EngineStatus, one row per tool).

Each worker (engine) adds 1 when it connects and takes 1 away when it disconnects, so EngineCount is
how many are running now; 0 (the default) means none. The tool counts as online while EngineCount > 0.
If a worker crashes without disconnecting, its 1 stays counted: an admin can reset the count to 0
on the System page.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import azure_sql
from .azure_sql import StorageError  # noqa: F401  (re-exported for callers)
from .config import get_settings

TOOLS = ("reconstructor",)  # Evaluator and others are added when they move to Azure SQL

# Creates the table, and adds EngineCount to a table made before engines were counted.
# EngineOnline is kept in step (EngineCount > 0) for anything that still reads it.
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
"""


def _utc(dt):
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if dt else None


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def get(tool: str) -> dict:
    """{tool, engines, online, updatedAt, updatedBy}. Raises StorageError."""
    azure_sql.ensure_schema("EngineStatus", _SCHEMA)

    def work(cur):
        cur.execute("SELECT EngineCount, UpdatedAt, UpdatedBy FROM dbo.EngineStatus WHERE Tool = ?", (tool,))
        return cur.fetchone()

    row = azure_sql.run(work)
    if row is None:
        return {"tool": tool, "engines": 0, "online": False, "updatedAt": None, "updatedBy": None}
    count = int(row[0])
    return {"tool": tool, "engines": count, "online": count > 0, "updatedAt": _utc(row[1]), "updatedBy": row[2]}


def is_online(tool: str) -> bool:
    """True while at least one engine is connected. If the database can't be read, fall back to the setting."""
    try:
        return get(tool)["online"]
    except StorageError:
        return get_settings().batch_service_online


def _change(tool: str, delta: int | None, updated_by: str) -> dict:
    """Add delta to the engine count (never below 0), or set it to 0 when delta is None. One atomic statement."""
    if tool not in TOOLS:
        raise ValueError(tool)
    azure_sql.ensure_schema("EngineStatus", _SCHEMA)
    now, by = _now(), updated_by[:320]
    new_count = "0" if delta is None else "CASE WHEN t.EngineCount + ? < 0 THEN 0 ELSE t.EngineCount + ? END"
    first = "0" if delta is None else ("1" if delta > 0 else "0")
    params = [tool] + ([] if delta is None else [delta, delta]) + [now, by, tool, now, by]

    def work(cur):
        cur.execute(
            "MERGE dbo.EngineStatus WITH (HOLDLOCK) AS t "
            "USING (SELECT ? AS Tool) AS s ON t.Tool = s.Tool "
            f"WHEN MATCHED THEN UPDATE SET EngineCount = {new_count}, UpdatedAt = ?, UpdatedBy = ? "
            "WHEN NOT MATCHED THEN INSERT (Tool, EngineOnline, EngineCount, UpdatedAt, UpdatedBy) "
            f"VALUES (?, {first}, {first}, ?, ?);",
            tuple(params))
        cur.execute("UPDATE dbo.EngineStatus SET EngineOnline = CASE WHEN EngineCount > 0 THEN 1 ELSE 0 END "
                    "WHERE Tool = ?", (tool,))

    azure_sql.run(work)
    return get(tool)


def connect(tool: str, updated_by: str) -> dict:
    """An engine started: engine count + 1. Returns the new state. Raises StorageError."""
    return _change(tool, 1, updated_by)


def disconnect(tool: str, updated_by: str) -> dict:
    """An engine stopped: engine count - 1 (not below 0). Returns the new state. Raises StorageError."""
    return _change(tool, -1, updated_by)


def reset(tool: str, updated_by: str) -> dict:
    """Admin: set the engine count to 0, e.g. after a worker crashed without disconnecting."""
    return _change(tool, None, updated_by)
