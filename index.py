"""Vercel entry point. The server code lives in app_server/; the pages it serves live in pages/.

If the app fails to start (for example a missing environment variable), a small fallback app
answers instead, so the cause is visible. It shows only yes/no checks, never setting values;
the full traceback goes to the Vercel function logs.
"""
import logging
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "app_server"))

try:
    from app.main import app  # noqa: E402
except Exception as exc:  # noqa: BLE001
    logging.error("DollarEdit failed to start:\n%s", traceback.format_exc())
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    app = FastAPI()
    checks = {
        "error": type(exc).__name__,
        "SESSION_SECRET set": bool(os.getenv("SESSION_SECRET")),
        "BASE_URL set": bool(os.getenv("BASE_URL")),
        "ENTRA_CLIENT_ID set": bool(os.getenv("ENTRA_CLIENT_ID")),
        "EXTERNAL_CLIENT_ID set": bool(os.getenv("EXTERNAL_CLIENT_ID")),
        "pages folder deployed": (ROOT / "pages" / "login.html").is_file(),
        "app_server folder deployed": (ROOT / "app_server" / "app" / "main.py").is_file(),
    }

    @app.get("/{path:path}")
    def startup_failed(path: str = ""):
        return JSONResponse({"status": "DollarEdit failed to start", **checks}, status_code=500)

__all__ = ["app"]
