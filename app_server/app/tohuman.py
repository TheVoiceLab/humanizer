"""Small client for the ToHuman humanizer API (https://tohuman.io/docs).

Endpoint: POST https://tohuman.io/api/v1/humanizations/sync
  headers: Authorization: Bearer <key>, Content-Type: application/json
  body:    {"content": "...", "intensity": "minimal" | "subtle" | "medium" | "heavy"}
  reply:   {"output_content": "...", "intensity": "...", "word_count": 123}
The sync endpoint takes at most 2,000 words per call. Long texts take ~20 s, so the timeout is generous.

Keys come from TO_HUMAN_TOKEN in .env, a JSON list of strings. The keys are tried in order: if one is
rejected, out of words or rate limited, the next one is used. Keys are never logged or put in errors.

Standard library only (urllib), so it adds no package to requirements.txt.

Try it from app_server:
    python -m app.tohuman "Some AI-sounding text to humanize." --intensity medium
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from .config import get_settings

SYNC_URL = "https://tohuman.io/api/v1/humanizations/sync"
INTENSITIES = ("minimal", "subtle", "medium", "heavy")
MAX_WORDS = 2_000          # the sync endpoint's per-call limit
TIMEOUT_SECONDS = 120
USER_AGENT = "EssayDoctor/1.0 (+https://www.essay.doctor)"
# Statuses that mean "this key can't be used right now", so the next key is tried.
_TRY_NEXT_KEY = {401, 402, 403, 429}
_WORD = re.compile(r"\S+")


class ToHumanError(Exception):
    """The request could not be done. The message is safe to show: it never contains a key."""


def _keys() -> list[str]:
    return [k.strip() for k in get_settings().to_human_token if k and k.strip()]


def word_count(text: str) -> int:
    return len(_WORD.findall(text))


# The Human Voice Tool's price: 10 credits for every 500 words or part of 500 (1-500 = 10, 501-1000 = 20).
# Words are counted with the same rule as the workspace page, so the charge matches the price shown there.
_PRICE_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def price(text: str) -> int:
    words = len(_PRICE_WORD.findall(text))
    return -(-words // 500) * 10 if words else 0


def _post(key: str, content: str, intensity: str) -> tuple[int, dict | None, str]:
    """One HTTP call. Returns (status, parsed JSON or None, a short piece of the body for errors)."""
    body = json.dumps({"content": content, "intensity": intensity}).encode("utf-8")
    request = urllib.request.Request(
        SYNC_URL, data=body, method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "Accept": "application/json",
                 # ToHuman is behind Cloudflare, which blocks urllib's default "Python-urllib/3.x" agent
                 # with error 1010 (HTTP 403). A named agent is accepted.
                 "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ToHumanError(f"Could not reach ToHuman ({type(exc).__name__}).") from exc
    text = raw.decode("utf-8", errors="replace")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    return status, data if isinstance(data, dict) else None, text[:300]


def humanize(content: str, intensity: str = "medium") -> dict:
    """Humanize `content`. Returns {"text": ..., "intensity": ..., "words": ...}.

    Raises ToHumanError if there are no keys, the text is empty or too long, or every key fails.
    """
    if intensity not in INTENSITIES:
        raise ToHumanError(f"Intensity must be one of: {', '.join(INTENSITIES)}.")
    if not content.strip():
        raise ToHumanError("There is no text to humanize.")
    if word_count(content) > MAX_WORDS:
        raise ToHumanError(f"ToHuman takes at most {MAX_WORDS:,} words per request.")
    keys = _keys()
    if not keys:
        raise ToHumanError("No ToHuman key is set. Add TO_HUMAN_TOKEN to .env.")

    last = "no key worked"
    for n, key in enumerate(keys, start=1):
        status, data, snippet = _post(key, content, intensity)
        if status == 200 and data and isinstance(data.get("output_content"), str):
            # The live reply has output_content, status, words_remaining and unchanged; the docs also
            # mention intensity and word_count, so those are read if present.
            return {
                "text": data["output_content"],
                "intensity": data.get("intensity", intensity),
                "words": data.get("word_count") or word_count(data["output_content"]),
                "unchanged": bool(data.get("unchanged")),
                "words_remaining": data.get("words_remaining"),
                "raw": data,  # ToHuman's full reply, for the result panel. It holds no key.
            }
        last = f"key {n} of {len(keys)} got HTTP {status}"
        if status in _TRY_NEXT_KEY:
            continue  # rejected, out of words or rate limited: try the next key
        # Anything else (bad request, server error, unexpected reply) won't be fixed by another key.
        raise ToHumanError(f"ToHuman returned HTTP {status}: {snippet}")
    raise ToHumanError(f"ToHuman did not accept the request ({last}).")


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Humanize text with the ToHuman API.")
    parser.add_argument("text", nargs="?", help="Text to humanize. Reads standard input if left out.")
    parser.add_argument("--intensity", default="medium", choices=INTENSITIES)
    args = parser.parse_args()
    source = args.text if args.text is not None else sys.stdin.read()
    try:
        result = humanize(source, args.intensity)
    except ToHumanError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"[{result['intensity']}, {result['words']} words]")
    print(result["text"])
