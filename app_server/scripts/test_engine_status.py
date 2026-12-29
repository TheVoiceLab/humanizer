"""Smoke test for the engine switch and the admin pending list, against the configured Azure SQL database.

Restores the Reconstructor engine to its original state and deletes its test rows. Run from app_server/:
    python scripts/test_engine_status.py
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import engine_status, main, reconstructor_store as recon  # noqa: E402

before = engine_status.get("reconstructor")
user = f"test-{uuid.uuid4().hex[:8]}"
try:
    on = engine_status.set_online("reconstructor", True, "smoke-test")
    assert on["online"] is True and on["updatedBy"] == "smoke-test" and on["updatedAt"], on
    assert engine_status.is_online("reconstructor") is True
    off = engine_status.set_online("reconstructor", False, "smoke-test")
    assert off["online"] is False, off

    a = recon.create(user, "a", "one", service_online=False)
    b = recon.create(user, "b", "two", service_online=False)
    pending = recon.pending_all()
    ids = [i["id"] for i in pending["items"]]
    assert a["id"] in ids and b["id"] in ids and ids.index(a["id"]) < ids.index(b["id"]), "oldest first"
    mine = next(i for i in pending["items"] if i["id"] == a["id"])
    assert mine["userId"] == user and "input" not in mine
    assert pending["total"] >= 2

    d = recon.admin_detail(a["id"])
    assert d["input"] == "one" and d["result"] is None and d["userId"] == user, d
    done = recon.set_result(a["id"], "rebuilt text")
    assert done["status"] == "done" and done["result"] == "rebuilt text" and done["finishedAt"], done
    seen = recon.get_detail(user, a["id"])  # the user sees both input and output
    assert seen["input"] == "one" and seen["result"] == "rebuilt text" and seen["status"] == "done", seen
    assert a["id"] not in [i["id"] for i in recon.pending_all()["items"]], "done is no longer pending"
    assert recon.set_result(str(uuid.uuid4()), "x") is None and recon.admin_detail("bad") is None

    client = TestClient(main.app)
    for method, path in [("get", "/api/admin/reconstructor"), ("post", "/api/admin/reconstructor/engine"),
                         ("get", f"/api/admin/reconstructor/requests/{a['id']}"),
                         ("post", f"/api/admin/reconstructor/requests/{a['id']}/result"),
                         ("get", "/admin.js"), ("get", "/admin")]:
        r = getattr(client, method)(path, follow_redirects=False)
        assert r.status_code in (401, 302, 303, 307), (path, r.status_code)
    print("OK: engine on/off saved, pending list oldest-first, admin detail + save result, "
          "user sees input and output, admin routes guarded")
finally:
    engine_status.set_online("reconstructor", before["online"], before["updatedBy"] or "smoke-test")
    recon._run(lambda cur: cur.execute("DELETE FROM dbo.ReconstructorRequests WHERE UserId = ?", (user,)))
