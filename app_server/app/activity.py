"""Activity log: one row per user action in Azure SQL (dbo.ActivityLog).

Who did what, when, how big the content was, with which settings, and how many credits were kept.
The text itself is never stored.

record() returns at once; a background thread writes the row, so a slow or sleeping database doesn't delay
the user and a failed write never breaks the action. A row can be lost if the server stops before writing it,
so this is a usage log: Cosmos remains the record for money. Rows older than 12 months are deleted.

Example query (credits per user this month):
    SELECT Email, SUM(Credits) AS Credits, COUNT(*) AS Actions FROM dbo.ActivityLog
    WHERE At >= DATEFROMPARTS(YEAR(SYSUTCDATETIME()), MONTH(SYSUTCDATETIME()), 1)
    GROUP BY Email ORDER BY Credits DESC;
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import azure_sql

log = logging.getLogger(__name__)

KEEP_MONTHS = 12

_SCHEMA = """
IF OBJECT_ID('dbo.ActivityLog', 'U') IS NULL
CREATE TABLE dbo.ActivityLog (
    Id       bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_ActivityLog PRIMARY KEY,
    At       datetime2(0)     NOT NULL,
    UserId   nvarchar(200)    NOT NULL,
    Email    nvarchar(320)    NULL,
    Action   varchar(30)      NOT NULL,
    Words    int              NOT NULL,
    Chars    int              NOT NULL,
    Params   nvarchar(500)    NOT NULL,
    Credits  int              NOT NULL,
    Outcome  varchar(30)      NOT NULL,
    Source   varchar(20)      NOT NULL,
    DraftId  uniqueidentifier NULL
);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_ActivityLog_User' AND object_id = OBJECT_ID('dbo.ActivityLog'))
CREATE INDEX IX_ActivityLog_User ON dbo.ActivityLog (UserId, At DESC);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_ActivityLog_At' AND object_id = OBJECT_ID('dbo.ActivityLog'))
CREATE INDEX IX_ActivityLog_At ON dbo.ActivityLog (At);
IF COL_LENGTH('dbo.ActivityLog', 'Model') IS NULL
ALTER TABLE dbo.ActivityLog ADD Model nvarchar(100) NULL, InputTokens int NULL, OutputTokens int NULL;
"""

# One worker keeps rows in order and uses at most one extra database connection.
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="activity")
_purged_on = None  # date of the last clean-up in this process


def record(*, user_id: str, email: str | None, action: str, words: int = 0, chars: int = 0,
           params: dict | None = None, credits: int = 0, outcome: str = "ok", source: str = "unknown",
           draft_id: str | None = None, model: str | None = None, input_tokens: int | None = None,
           output_tokens: int | None = None) -> None:
    """Queue one row. Never raises."""
    try:
        row = (datetime.now(timezone.utc).replace(tzinfo=None), user_id[:200], (email or None) and email[:320],
               action[:30], int(words), int(chars), json.dumps(params or {}, ensure_ascii=False)[:500],
               int(credits), outcome[:30], source[:20], draft_id,
               (model or None) and model[:100], input_tokens, output_tokens)
        _writer.submit(_write, row)
    except Exception:
        log.warning("Could not queue an activity row", exc_info=True)


def summary(days: int, email: str = "") -> dict:
    """Totals for the last `days` days, for the admin page; only users whose email contains `email` when
    one is given. Raises azure_sql.StorageError."""
    azure_sql.ensure_schema("ActivityLog", _SCHEMA)
    where = "WHERE At >= DATEADD(day, ?, SYSUTCDATETIME()) AND UserId <> '__test__'"

    params: tuple = (-days,)
    if email:
        where += " AND Email LIKE ?"
        # The search text is matched literally: LIKE's own wildcards are escaped.
        params += ("%" + email.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]") + "%",)

    def work(cur):
        def query(sql):
            cur.execute(sql, params)
            return cur.fetchall()

        actions = query("SELECT Action, COUNT(*), SUM(CASE WHEN Outcome <> 'ok' THEN 1 ELSE 0 END), SUM(Credits), "
                        f"COUNT(DISTINCT UserId) FROM dbo.ActivityLog {where} GROUP BY Action ORDER BY COUNT(*) DESC")
        # Words sent to the rewriting and detection engines. A run refused for lack of credits sent nothing.
        # Per user as well, so each engine's unique users can be counted across its settings.
        engines = query("SELECT Action, Params, COUNT(*), SUM(CAST(Words AS bigint)), SUM(Credits), UserId "
                        "FROM dbo.ActivityLog "
                        f"{where} AND Action IN ('remove_traits', 'detect') AND Outcome <> 'not_enough_credits' "
                        "GROUP BY Action, Params, UserId")
        models = query("SELECT Model, Action, COUNT(*), SUM(CAST(Words AS bigint)), SUM(CAST(InputTokens AS bigint)), "
                       f"SUM(CAST(OutputTokens AS bigint)), SUM(Credits), COUNT(DISTINCT UserId) "
                       f"FROM dbo.ActivityLog {where} AND Model IS NOT NULL "
                       "GROUP BY Model, Action ORDER BY Model, Action")
        return actions, engines, models

    actions, engines, models = azure_sql.run(work)
    sent: dict[str, dict] = {}
    for action, params, calls, words, credits, user_id in engines:
        if action == "remove_traits":
            name = "ToHuman"
        else:
            try:
                name = str(json.loads(params).get("detector", "")).lower()
            except (ValueError, AttributeError):
                name = ""
            name = {"pangram": "Pangram", "gptzero": "GPTZero"}.get(name, "Unknown detector")
        entry = sent.setdefault(name, {"engine": name, "calls": 0, "words": 0, "credits": 0, "users": set()})
        entry["users"].add(user_id)
        entry["calls"] += calls
        entry["words"] += words or 0
        entry["credits"] += credits or 0
    for name, entry in sent.items():
        entry["users"] = len(entry["users"])
    return {
        "days": days,
        "actions": [{"action": a, "times": n, "failed": f or 0, "credits": c or 0, "users": u}
                    for a, n, f, c, u in actions],
        "engines": sorted(sent.values(), key=lambda e: e["engine"]),
        "models": [{"model": m, "action": a, "calls": n, "words": w or 0, "inputTokens": i or 0, "outputTokens": o or 0,
                    "credits": c or 0, "users": u} for m, a, n, w, i, o, c, u in models],
    }


def user_periods(days: int, count: int) -> set[tuple[str, int]]:
    """(user id, periods ago) for every logged action in the last `count` periods of `days` days each.
    Period 0 is the one ending now."""
    azure_sql.ensure_schema("ActivityLog", _SCHEMA)

    def work(cur):
        cur.execute("SELECT DISTINCT UserId, DATEDIFF(second, At, SYSUTCDATETIME()) / ? FROM dbo.ActivityLog "
                    "WHERE At >= DATEADD(day, ?, SYSUTCDATETIME()) AND UserId <> '__test__'",
                    (days * 86400, -days * count))
        return {(r[0], max(0, int(r[1]))) for r in cur.fetchall()}

    return azure_sql.run(work)


# The graphed engines: which rows in the log are words sent to each.
_ENGINE_ROWS = {
    "ToHuman": "Action = 'remove_traits'",
    "Pangram": "Action = 'detect' AND Params LIKE '%\"pangram\"%'",
    "GPTZero": "Action = 'detect' AND Params LIKE '%\"gptzero\"%'",
}


def series(days: int, item: str = "", email: str = "", count: int = 20) -> dict:
    """One row of the admin Operations tables over the last `count` periods of `days` days, the last ending now.

    `item` is "action:<name>" (counts times), "engine:<name>" (words sent) or "model:<name>" (input plus response
    tokens). An empty or unknown item means the first one available. `total` is the running total, including
    what came before the first period shown. Raises azure_sql.StorageError."""
    azure_sql.ensure_schema("ActivityLog", _SCHEMA)

    def work(cur):
        def query(sql, params=()):
            cur.execute(sql, params)
            return cur.fetchall()

        base = "FROM dbo.ActivityLog WHERE UserId <> '__test__'"
        items = [f"action:{r[0]}" for r in query(f"SELECT DISTINCT Action {base} ORDER BY Action")]
        items += [f"engine:{name}" for name, rows in _ENGINE_ROWS.items()
                  if query(f"SELECT TOP 1 1 {base} AND {rows}")]
        items += [f"model:{r[0]}" for r in query(f"SELECT DISTINCT Model {base} AND Model IS NOT NULL ORDER BY Model")]
        chosen = item if item in items else (items[0] if items else "")
        if not chosen:
            return items, chosen, []
        kind, name = chosen.split(":", 1)
        where, params = base, []
        if kind == "action":
            value, where = "1", where + " AND Action = ?"
            params.append(name)
        elif kind == "engine":
            value = "Words"
            where += f" AND {_ENGINE_ROWS[name]} AND Outcome <> 'not_enough_credits'"
        else:
            value, where = "COALESCE(InputTokens, 0) + COALESCE(OutputTokens, 0)", where + " AND Model = ?"
            params.append(name)
        if email:
            where += " AND Email LIKE ?"
            params.append("%" + email.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]") + "%")
        rows = query(f"SELECT ago, SUM(CAST(v AS bigint)) FROM (SELECT DATEDIFF(second, At, SYSUTCDATETIME()) / ? "
                     f"AS ago, {value} AS v {where}) AS x GROUP BY ago", (days * 86400, *params))
        return items, chosen, rows

    items, chosen, rows = azure_sql.run(work)
    values = [0] * count
    earlier = 0
    for ago, total in rows:
        ago = max(0, int(ago))
        if ago < count:
            values[ago] += int(total or 0)
        else:
            earlier += int(total or 0)
    now = datetime.now(timezone.utc)
    points, running = [], earlier
    for ago in range(count - 1, -1, -1):  # oldest first
        running += values[ago]
        points.append({"end": (now - timedelta(days=days * ago)).isoformat(), "value": values[ago], "total": running})
    return {"days": days, "items": items, "item": chosen, "series": points}


def _write(row: tuple) -> None:
    global _purged_on
    try:
        azure_sql.ensure_schema("ActivityLog", _SCHEMA)
        azure_sql.run(lambda cur: cur.execute(
            "INSERT INTO dbo.ActivityLog (At, UserId, Email, Action, Words, Chars, Params, Credits, Outcome, "
            "Source, DraftId, Model, InputTokens, OutputTokens) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            row))
        today = row[0].date()
        if _purged_on != today:
            _purged_on = today
            azure_sql.run(lambda cur: cur.execute(
                "DELETE TOP (5000) FROM dbo.ActivityLog WHERE At < DATEADD(month, ?, SYSUTCDATETIME())",
                (-KEEP_MONTHS,)))
    except Exception:
        log.warning("Could not write an activity row (%s)", row[3], exc_info=True)
