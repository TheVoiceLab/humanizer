"""Engine on/off per batch tool, stored in Azure SQL (table dbo.EngineStatus, one row per tool).

Admins switch it from the System page. When a tool has no row yet, the BATCH_SERVICE_ONLINE setting
is used as the default.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import azure_sql
from .azure_sql import StorageError  # noqa: F401  (re-exported for callers)
from .config import get_settings

TOOLS = ("reconstructor",)  # Evaluator and others are added when they move to Azure SQL

_SCHEMA = """
IF OBJECT_ID('dbo.EngineStatus', 'U') IS NULL
    CREATE TABLE dbo.EngineStatus (
        Tool         varchar(40)   NOT NULL CONSTRAINT PK_EngineStatus PRIMARY KEY,
        EngineOnline bit           NOT NULL,
        UpdatedAt    datetime2(0)  NOT NULL,
        UpdatedBy    nvarchar(320) NOT NULL DEFAULT N''
    );
"""


def _utc(dt):
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if dt else None


def get(tool: str) -> dict:
    """{tool, online, updatedAt, updatedBy}. Raises StorageError."""
    azure_sql.ensure_schema("EngineStatus", _SCHEMA)

    def work(cur):
        cur.execute("SELECT EngineOnline, UpdatedAt, UpdatedBy FROM dbo.EngineStatus WHERE Tool = ?", (tool,))
        return cur.fetchone()

    row = azure_sql.run(work)
    if row is None:
        return {"tool": tool, "online": get_settings().batch_service_online, "updatedAt": None, "updatedBy": None}
    return {"tool": tool, "online": bool(row[0]), "updatedAt": _utc(row[1]), "updatedBy": row[2]}


def is_online(tool: str) -> bool:
    """Engine state for request handling. If the database can't be read, fall back to the setting."""
    try:
        return get(tool)["online"]
    except StorageError:
        return get_settings().batch_service_online


def set_online(tool: str, online: bool, updated_by: str) -> dict:
    """Switch a tool's engine on or off. Raises StorageError."""
    if tool not in TOOLS:
        raise ValueError(tool)
    azure_sql.ensure_schema("EngineStatus", _SCHEMA)
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

    def work(cur):
        cur.execute(
            "MERGE dbo.EngineStatus WITH (HOLDLOCK) AS t "
            "USING (SELECT ? AS Tool) AS s ON t.Tool = s.Tool "
            "WHEN MATCHED THEN UPDATE SET EngineOnline = ?, UpdatedAt = ?, UpdatedBy = ? "
            "WHEN NOT MATCHED THEN INSERT (Tool, EngineOnline, UpdatedAt, UpdatedBy) VALUES (?, ?, ?, ?);",
            (tool, online, now, updated_by[:320], tool, online, now, updated_by[:320]))

    azure_sql.run(work)
    return get(tool)
