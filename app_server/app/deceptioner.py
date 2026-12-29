"""Client for the configured Deceptioner grammar-correction endpoint."""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import Settings


class DeceptionerError(Exception):
    """The external grammar-correction service could not return a result."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _url(settings: Settings) -> str:
    return "https://deceptioner.site/no-signup-ping-api"
    


def _message(data: object, fallback: str) -> str:
    if isinstance(data, dict) and isinstance(data.get("msg"), str):
        message = data["msg"].strip()
        if message:
            return message[:500]
    return fallback


def correct(settings: Settings, text: str) -> dict:
    """Submit text using the payload built by another-sample/js/app.js."""
    payload = {
        "inputTextBox": text,
        "rangeSlider": "0.9",
        "aiContentDetectorDropdown": "GPTZero.me",    
        "mode": "standard"
    }
    request = Request(
        _url(settings),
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
