"""Count the rows in dbo.ReconstructorRequests, per user and status.
Run from app_server/:
    python scripts/reconstructor_rows.py               # count only (read-only)
    python scripts/reconstructor_rows.py --delete-all  # delete EVERY row, all users (asks first)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import reconstructor_store as recon  # noqa: E402


def work(cur):
    cur.execute("SELECT COUNT(*) FROM dbo.ReconstructorRequests")
    total = cur.fetchone()[0]
    cur.execute("SELECT LEFT(UserId, 8), Status, COUNT(*) FROM dbo.ReconstructorRequests "
                "GROUP BY LEFT(UserId, 8), Status ORDER BY 1, 2")
    return total, cur.fetchall()


def delete_all(cur):
    cur.execute("DELETE FROM dbo.ReconstructorRequests")
    return cur.rowcount


if __name__ == "__main__":
    total, rows = recon._run(work)
    print(f"total rows: {total}")
    for user, status, n in rows:
        print(f"user {user}...  {status:<10} {n}")
    if "--delete-all" in sys.argv and total:
        answer = input(f"Delete all {total} Reconstructor requests for ALL users? This can't be undone. "
                       "Type DELETE to confirm: ")
        if answer.strip() == "DELETE":
            print(f"Deleted {recon._run(delete_all)} rows. The table itself is kept.")
        else:
            print("Nothing deleted.")
