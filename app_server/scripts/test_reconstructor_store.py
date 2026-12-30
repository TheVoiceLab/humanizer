"""Smoke test for the Reconstructor store against the configured Azure SQL database.

Creates the table if needed, adds 25 requests for a throwaway test user, pages through them,
reads one back, then deletes that test user's rows. Run from app_server/:
    python scripts/test_reconstructor_store.py
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import reconstructor_store as recon  # noqa: E402

user = f"test-{uuid.uuid4().hex[:8]}"
try:
    first = recon.create(user, "first", "one two three", service_online=False)
    assert first["status"] == "queued" and first["words"] == 3 and first["queuedWhileOffline"], first
    assert first["updatedAt"] == first["createdAt"], "a new row's last update equals its creation time"
    for i in range(24):
        recon.create(user, f"r{i}", "word " * (i + 1), service_online=True)

    page1 = recon.list_page(user)
    assert len(page1["items"]) == 20 and page1["total"] == 25 and page1["next"], page1["total"]
    assert page1["items"][0]["title"] == "r23", page1["items"][0]["title"]
    assert "input" not in page1["items"][0] and "result" not in page1["items"][0]
    page2 = recon.list_page(user, page1["next"])
    assert len(page2["items"]) == 5 and page2["next"] is None
    assert page2["items"][-1]["id"] == first["id"]

    # Title search: substring, case-insensitive, paged, and wildcards are literal.
    hits = recon.list_page(user, q="R1")  # r1, r10..r19
    assert hits["total"] == 11 and [i["title"] for i in hits["items"]][:2] == ["r19", "r18"], hits["total"]
    assert recon.list_page(user, q="FIRST")["total"] == 1
    assert recon.list_page(user, q="r%")["total"] == 0 and recon.list_page(user, q="r_")["total"] == 0
    assert recon.list_page(user, q="x")["total"] == 25, "1 character is ignored (no search)"
    small = recon.list_page(user, limit=5, q="r1")  # 11 matches
    assert small["total"] == 11 and len(small["items"]) == 5 and small["next"]
    rest = recon.list_page(user, before=small["next"], limit=50, q="r1")
    assert len(rest["items"]) == 6 and rest["next"] is None
    assert rest["total"] is None, "Load more pages skip the count query"
    assert page2["total"] is None
    assert recon.list_page("someone-else", q="r")["total"] == 0

    try:
        recon.create(user, "26th", "x", service_online=True)
        raise AssertionError("cap of 25 open requests not enforced")
    except recon.QueueFull:
        pass

    detail = recon.get_detail(user, first["id"])
    assert detail["input"] == "one two three" and detail["result"] is None
    assert detail["updatedAt"] == detail["createdAt"]
    import time
    time.sleep(1.1)  # timestamps are whole seconds
    assert recon.claim(first["id"])
    claimed = recon.get_detail(user, first["id"])
    assert claimed["status"] == "processing" and claimed["updatedAt"] > claimed["createdAt"], claimed
    time.sleep(1.1)
    finished = recon.set_result(first["id"], "out")
    assert finished["status"] == "done" and finished["updatedAt"] > claimed["updatedAt"], finished
    assert recon.get_detail("someone-else", first["id"]) is None
    assert recon.get_detail(user, "not-a-uuid") is None

    st = recon.statuses(user, [first["id"], "junk"])
    assert len(st) == 1 and st[0]["status"] == "done" and st[0]["updatedAt"] == finished["updatedAt"]
    assert recon.statuses("someone-else", [first["id"]]) == []

    s = recon.stats()
    assert s["pending"] >= 24, s
    print("OK: create, paging, cap, detail, ownership, status polling, stats, "
          "updatedAt = createdAt at first and moves on each status change")
finally:
    recon._run(lambda cur: cur.execute("DELETE FROM dbo.ReconstructorRequests WHERE UserId = ?", (user,)))
