"""Create dbo.ActivityLog (if missing), write one test row and show it. Safe to run more than once.

    python scripts/create_activity_log.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import activity, azure_sql  # noqa: E402

print("Connecting (a paused database can take a minute to wake)...", flush=True)
azure_sql.ensure_schema("ActivityLog", activity._SCHEMA)
print("Table dbo.ActivityLog is ready.")

activity.record(user_id="__test__", email=None, action="selftest", words=1, chars=4, params={"a": 1},
                source="script")
activity._writer.shutdown(wait=True)


def read(cur):
    cur.execute("SELECT TOP 5 At, Action, Words, Params, Credits, Outcome FROM dbo.ActivityLog "
                "WHERE UserId = ? ORDER BY Id DESC", ("__test__",))
    return [tuple(r) for r in cur.fetchall()]


rows = azure_sql.run(read)
print("Test rows:" if rows else "No test row was written; see the warning above.")
for row in rows:
    print("  ", row)
print("To remove them: DELETE FROM dbo.ActivityLog WHERE UserId = '__test__';")
