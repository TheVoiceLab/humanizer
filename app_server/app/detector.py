"""AI Detector Report: reports from mainstream AI detectors. Pangram is connected; GPTZero is not yet.

Pangram uses the official Python SDK, `pangram-sdk` (https://docs.pangram.com/sdk/python):
  client = Pangram(api_key=...)
  client.list_models()                      -> ["default", "pangram-4"]   (depends on the key)
  client.predict(text, model="pangram-4")   -> submits a task, polls until it finishes, returns the result
  client.get_balance()                      -> the account's USD balance
Realtime pricing (Pangram's): $0.05 per 100 words.

Model choice: PANGRAM_MODEL, default "latest" = the highest numbered model the key lists (see model()).
The key comes from PANGRAM_KEY in .env. It is never logged or put in errors.

Try it from app_server:
    python -m app.detector --models
    python -m app.detector --balance
    python -m app.detector "Some text to check."
"""
from __future__ import annotations

import json
import re
import threading

from pangram import Pangram

from .config import get_settings

DETECTORS = ("pangram", "gptzero")
ENABLED = ("pangram",)          # GPTZero is shown as "coming soon"
NAMES = {"pangram": "Pangram", "gptzero": "GPTZero"}
MAX_WORDS = 10_000              # per check; keeps one request (and its cost to us) bounded
TIMEOUT_SECONDS = 120           # submit + polling, so a request never hangs the page for long
_WORD = re.compile(r"\S+")
# Same word rule as the workspace page, so the charge matches the price shown there.
_PRICE_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")

_client: Pangram | None = None
_models: list[str] | None = None
_lock = threading.Lock()


class DetectorError(Exception):
    """The check could not be done. The message is safe to log: it never contains a key."""


def word_count(text: str) -> int:
    return len(_WORD.findall(text))


def price(text: str) -> int:
    """25 credits for every 500 words or part of 500 (1-500 = 25, 501-1,000 = 50).
    Matches Pangram's realtime rate ($0.05 per 100 words = $0.25 per 500) at 1 credit ≈ 1 cent."""
    words = len(_PRICE_WORD.findall(text))
    return -(-words // 500) * 25 if words else 0


def configured(detector: str) -> bool:
    return detector == "pangram" and bool(get_settings().pangram_key.strip())


def _pangram() -> Pangram:
    """One SDK client per process, made on first use."""
    global _client
    if _client is None:
        key = get_settings().pangram_key.strip()
        if not key:
            raise DetectorError("No Pangram key is set. Add PANGRAM_KEY to .env.")
        with _lock:
            if _client is None:
                _client = Pangram(api_key=key)
    return _client


def _safe(exc: Exception) -> str:
    """A short, key-free description of an SDK error, for the server log."""
    status = getattr(exc, "status_code", None)
    text = str(exc).replace(get_settings().pangram_key.strip() or "\0", "***")[:200]
    return f"{type(exc).__name__}{f' (HTTP {status})' if status else ''}: {text}"


def list_models(refresh: bool = False) -> list[str]:
    """The model selectors this key may use, in Pangram's order. Cached for the life of the process."""
    global _models
    if _models is not None and not refresh:
        return _models
    try:
        _models = [m for m in _pangram().list_models() if isinstance(m, str)]
    except DetectorError:
        raise
    except Exception as exc:
        raise DetectorError(f"Pangram didn't list its models: {_safe(exc)}") from exc
    return _models


_VERSIONED = re.compile(r"^pangram-(\d+(?:\.\d+)*)$")


def _latest(models: list[str]) -> str | None:
    """The highest numbered text model, e.g. pangram-4.2 out of [default, pangram-4, pangram-4.1, pangram-4.2].
    At equal numbers the more specific name wins (pangram-4.0 over pangram-4)."""
    best, best_key = None, None
    for m in models:
        found = _VERSIONED.match(m)
        if not found:
            continue
        key = tuple(int(p) for p in found.group(1).split("."))
        if best_key is None or key > best_key:
            best, best_key = m, key
    return best


def model() -> str:
    """The model to send. PANGRAM_MODEL=latest (the default) picks the highest numbered model this key lists,
    so a new version (e.g. pangram-4.3) is used as soon as Pangram offers it. Any other value is used when the
    key lists it. Fallbacks: "default" if listed, else the first listed model. If the list can't be read,
    "default" (or the configured name) is sent and the prediction call reports the real problem."""
    wanted = get_settings().pangram_model.strip() or "latest"
    try:
        models = list_models()
    except DetectorError:
        return "default" if wanted == "latest" else wanted
    if wanted == "latest":
        chosen = _latest(models)
        if chosen:
            return chosen
    elif wanted in models:
        return wanted
    return "default" if "default" in models or not models else models[0]


def balance() -> dict:
    """The Pangram account's balance (USD amounts as decimal strings). For the admin side, never the browser."""
    try:
        return dict(_pangram().get_balance())
    except DetectorError:
        raise
    except Exception as exc:
        raise DetectorError(f"Pangram didn't return the balance: {_safe(exc)}") from exc


def _share(value) -> float | None:
    return round(float(value), 4) if isinstance(value, (int, float)) else None


def report(text: str, detector: str = "pangram") -> dict:
    """Check `text` with `detector`. Returns only the fields the page shows (an allowlist, so task ids,
    dashboard links and anything the provider adds later never reach the browser)."""
    if detector not in ENABLED:
        raise DetectorError(f"{NAMES.get(detector, detector)} isn't available yet.")
    if not text.strip():
        raise DetectorError("There is no text to check.")
    if word_count(text) > MAX_WORDS:
        raise DetectorError(f"The AI Detector takes at most {MAX_WORDS:,} words per check.")
    try:
        raw = dict(_pangram().predict(text, public_dashboard_link=False, timeout=TIMEOUT_SECONDS,
                                      poll_interval=1.0, model=model()))
    except DetectorError:
        raise
    except Exception as exc:  # ValueError / PangramRequestError (API errors, failed task), TimeoutError, network
        raise DetectorError(f"Pangram couldn't check the text: {_safe(exc)}") from exc
    if raw.get("stage") not in (None, "STAGE_SUCCESS"):
        raise DetectorError(f"Pangram couldn't check the text: {str(raw.get('headline'))[:200]}")
    segments = []
    for w in raw.get("windows") or []:
        if isinstance(w, dict):
            segments.append({k: w.get(k) for k in ("label", "ai_assistance_score", "confidence",
                                                     "start_index", "end_index", "word_count",
                                                     "is_humanized", "humanizer_score")})
    return {
        "detector": detector,
        "name": NAMES[detector],
        "headline": raw.get("headline") or "",
        "prediction": raw.get("prediction") or "",
        "prediction_short": raw.get("prediction_short") or "",
        "fraction_ai": _share(raw.get("fraction_ai")),
        "fraction_ai_assisted": _share(raw.get("fraction_ai_assisted")),
        "fraction_human": _share(raw.get("fraction_human")),
        "num_ai_segments": raw.get("num_ai_segments"),
        "num_ai_assisted_segments": raw.get("num_ai_assisted_segments"),
        "num_human_segments": raw.get("num_human_segments"),
        "version": raw.get("version") or "",
        "segments": segments,
    }


if __name__ == "__main__":
    import sys

    try:
        if sys.argv[1:] == ["--models"]:
            print(json.dumps({"models": list_models(), "using": model()}, indent=2))
        elif sys.argv[1:] == ["--balance"]:
            print(json.dumps(balance(), indent=2))
        else:
            source = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
            print(json.dumps(report(source), indent=2))
    except DetectorError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
