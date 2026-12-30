"""Client for the Deceptioner grammar-correction endpoint, used by the worker (not by the website).

Standard library only. From a script in this folder:  import deceptioner
"""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

URL = "https://deceptioner.site/no-signup-ping-api"


class DeceptionerError(Exception):
    """The external grammar-correction service could not return a result."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _message(data: object, fallback: str) -> str:
    if isinstance(data, dict) and isinstance(data.get("msg"), str):
        message = data["msg"].strip()
        if message:
            return message[:500]
    return fallback


def correct(settings: object, text: str) -> dict:
    """Submit text using the payload built by another-sample/js/app.js.

    `settings` is accepted for compatibility with existing callers and isn't used.
    """
    payload = {
        "inputTextBox": text,
        "rangeSlider": "0.9",
        "aiContentDetectorDropdown": "GPTZero.me",
        "mode": "standard"
    }
    request = Request(
        URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )

    try:
        with urlopen(request, timeout=60) as response:
            raw = response.read()
            status = response.status
    except HTTPError as exc:
        try:
            data = json.loads(exc.read().decode("utf-8", errors="replace"))
        except (OSError, UnicodeError, ValueError):
            data = None
        raise DeceptionerError(_message(data, "The grammar-correction provider returned an error."), exc.code) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise DeceptionerError("The grammar-correction provider could not be reached.") from exc

    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise DeceptionerError("The grammar-correction provider returned an invalid response.", status) from exc

    if not isinstance(data, dict):
        raise DeceptionerError("The grammar-correction provider returned an invalid response.", status)
    if data.get("status") != "success" or not isinstance(data.get("paraphrased_text"), str):
        raise DeceptionerError(_message(data, "The grammar-correction provider did not return a result."), status)
    if not data["paraphrased_text"].strip():
        raise DeceptionerError("The grammar-correction provider returned an empty result.", status)
    return data
