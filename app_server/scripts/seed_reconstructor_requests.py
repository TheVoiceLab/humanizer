"""Test data: add 100 queued Reconstructor requests (30 words each, titles test1..test100).

They go to the owner of the most recent real request (smoke-test users "test-..." are skipped),
so they show up in that person's Reconstructor list. Inserted directly, so the 25-open-requests
cap doesn't apply. test100 is the newest. Run from app_server/:
    python scripts/seed_reconstructor_requests.py
Remove them later with:
    python scripts/seed_reconstructor_requests.py --delete
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import reconstructor_store as recon  # noqa: E402

COUNT = 100
WORDS = ("the quick brown fox jumps over the lazy dog while a small bird sings softly in the old oak "
         "tree near the quiet river bank on a warm summer afternoon").split()
assert len(WORDS) == 30


def owner(cur) -> str:
    cur.execute("SELECT TOP (1) UserId FROM dbo.ReconstructorRequests "
                "WHERE UserId NOT LIKE 'test-%' ORDER BY Seq DESC")
    row = cur.fetchone()
    if row is None:
        sys.exit("No real request found. Submit one Reconstructor request first, then rerun.")
    return row[0]


def seed(cur) -> str:
    user = owner(cur)
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    text = " ".join(WORDS)
    for n in range(1, COUNT + 1):
        created = now - timedelta(minutes=COUNT - n)  # test1 oldest, test100 newest
        cur.execute(
            "INSERT INTO dbo.ReconstructorRequests "
            "(Id, UserId, Title, InputText, WordCount, Status, QueuedWhileOffline, CreatedAt, ExpectedBy, UpdatedAt) "
            "VALUES (?, ?, ?, ?, ?, 'queued', 1, ?, ?, ?)",
            (str(uuid.uuid4()), user, f"test{n}", text, len(WORDS), created,
             created + timedelta(hours=recon.PROMISE_HOURS), created))
    return user


def delete(cur) -> int:
    user = owner(cur)
    cur.execute("DELETE FROM dbo.ReconstructorRequests WHERE UserId = ? AND Title LIKE 'test[0-9]%' "
                "AND InputText LIKE 'the quick brown fox jumps over the lazy dog while%'", (user,))
    return cur.rowcount


if __name__ == "__main__":
    if "--delete" in sys.argv:
        print(f"Deleted {recon._run(delete)} test requests.")
    else:
        user = recon._run(seed)
        total = recon.list_page(user)["total"]
        print(f"Added {COUNT} requests (test1..test{COUNT}, 30 words each) for user {user[:8]}…; "
              f"that user now has {total} requests.")
