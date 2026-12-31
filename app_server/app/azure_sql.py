"""Shared Azure SQL access (driver: mssql-python, qmark placeholders `?` with a tuple)."""
from __future__ import annotations

import threading
import time

import mssql_python

from .config import get_settings


class StorageError(Exception):
    """Azure SQL could not be reached or the query failed."""


def _conn_str() -> str:
    s = get_settings()
    if not (s.azure_sql_server and s.azure_sql_database and s.azure_sql_user and s.azure_sql_password):
        raise StorageError("Azure SQL settings are missing")
    return (f"Server=tcp:{s.azure_sql_server},1433;Database={s.azure_sql_database};"
            f"Uid={s.azure_sql_user};Pwd={s.azure_sql_password};Encrypt=yes;TrustServerCertificate=no;")


def connect():
    """Open a connection. The free serverless database pauses when idle and needs a few seconds to wake."""
    last = None
    for attempt in range(3):
        try:
            return mssql_python.connect(_conn_str())
        except mssql_python.Error as exc:
            last = exc
            text = str(exc)
            # 40613 = database waking up; a TCP timeout (258) also happens while a paused database resumes.
            if "40613" in text or "not currently available" in text.lower() or "timeout" in text.lower():
                time.sleep(5 * (attempt + 1))
                continue
            break
    raise StorageError(type(last).__name__) from last


_ready: set[str] = set()
_ready_lock = threading.Lock()


def ensure_schema(name: str, ddl: str) -> None:
    """Run a table's IF-NOT-EXISTS DDL once per process."""
    if name in _ready:
        return
    with _ready_lock:
        if name in _ready:
            return
        run(lambda cur: cur.execute(ddl))
        _ready.add(name)


def run(work):
    """Run work(cursor) in one connection and commit. Any driver error becomes StorageError."""
    try:
        conn = connect()
        try:
            result = work(conn.cursor())
            conn.commit()
            return result
        finally:
            conn.close()
    except mssql_python.Error as exc:
        raise StorageError(type(exc).__name__) from exc
