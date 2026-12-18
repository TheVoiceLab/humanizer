"""Vercel entry point. The server code lives in app_server/; the pages it serves live in pages/."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "app_server"))

from app.main import app  # noqa: E402

__all__ = ["app"]
