"""Reconstructor runner: processes every pending Reconstructor request once, then stops.

1. Turns the Reconstructor engine on.
2. Reads the pending requests (oldest first).
3. For each one: marks it processing, makes a FAKE result, saves it, and marks it done.
4. Turns the engine off, even if something failed, and exits.

The result is a placeholder until the real reconstruction model is plugged into make_result().
Database credentials come from mcp-worker/.env (AZURE_SQL_SERVER, AZURE_SQL_DATABASE,
AZURE_SQL_USER, AZURE_SQL_PASSWORD). It reuses the web app's database code (app_server/app).
Run from anywhere:
    python mcp-worker/reconstructor-runner.py
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
REQUIRED = ("AZURE_SQL_SERVER", "AZURE_SQL_DATABASE", "AZURE_SQL_USER", "AZURE_SQL_PASSWORD")

# This folder's .env wins over anything else (environment variables beat the app's own .env file).
load_dotenv(HERE / ".env", override=True)
missing = [k for k in REQUIRED if not os.environ.get(k)]
if missing:
    sys.exit(f"Fill in {', '.join(missing)} in {HERE / '.env'}")
# The app's settings require a session secret; the runner never uses sessions.
os.environ.setdefault("SESSION_SECRET", "unused-by-runner")

# ../app_server, so `from app import ...` finds the web app's database modules.
sys.path.insert(0, str(HERE.parent / "app_server"))

from app import engine_status, reconstructor_store as recon  # noqa: E402

RUNNER_NAME = "reconstructor-runner"


def make_result(item: dict) -> str:
    """FAKE output. Replace with the real reconstruction call."""
    return (f"[Fake reconstruction by {RUNNER_NAME}]\n"
            f"Title: {item['title'] or 'Untitled request'} · {item['words']} words\n\n"
            f"{item['input']}")


def main() -> int:
    engine_status.set_online("reconstructor", True, RUNNER_NAME)
    print("Engine on.")
    done = failed = 0
    try:
        pending = recon.pending_all()
        items = pending["items"]
        print(f"{pending['total']} pending request(s); processing {len(items)}.")
        for n, summary in enumerate(items, 1):
            label = f"[{n}/{len(items)}] {summary['id']} '{summary['title'] or 'Untitled request'}'"
            # Queued ones are claimed first so two runners never work on the same request.
            # Ones already "processing" (e.g. a runner that crashed) are picked up as they are.
            if summary["status"] == "queued" and not recon.claim(summary["id"]):
                print(f"{label}: skipped, already taken")
                continue
            try:
                item = recon.admin_detail(summary["id"])
                if item is None:
                    print(f"{label}: skipped, no longer exists")
                    continue
                recon.set_result(item["id"], make_result(item))
                done += 1
                print(f"{label}: done")
            except Exception as exc:  # keep going with the rest
                failed += 1
                print(f"{label}: FAILED ({type(exc).__name__}: {exc})")
    finally:
        engine_status.set_online("reconstructor", False, RUNNER_NAME)
        print(f"Engine off. {done} done, {failed} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
