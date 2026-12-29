"""The one place that calls luna (Foundry) to label a piece. Used offline by the indexer and at
runtime by the search, so a library piece and an input draft get the same treatment.

Settings: FOUNDRY_API_KEY, FOUNDRY_OPENAI_ENDPOINT, FOUNDRY_MODEL (default gpt-6-luna), read from
the environment or from writing/.env in the hope_in_steps project.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import mentor_schema as ms

ENV_FILE = Path(r"C:\Users\minru\PycharmProjects\hope_in_steps\hope_in_steps\writing\.env")
MAX_OUT = 12000      # reasoning models spend hidden tokens first; small caps return empty text
ATTEMPTS = 3

_client = None


class LunaError(Exception):
    """Labelling failed after all attempts. .raw holds the last model output, if any."""
    def __init__(self, msg: str, raw: str = ""):
        super().__init__(msg)
        self.raw = raw


def _load_env() -> None:
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*([A-Z_]+)\s*=\s*(.*)", line)
            if m and m.group(1) not in os.environ:
                os.environ[m.group(1)] = m.group(2).strip()


def model_name() -> str:
    _load_env()
    return os.getenv("FOUNDRY_MODEL", "gpt-6-luna").strip()


def _cli():
    global _client
    if _client is None:
        _load_env()
        from openai import OpenAI
        key = os.getenv("FOUNDRY_API_KEY", "").strip()
        if not key:
            raise LunaError("FOUNDRY_API_KEY not set (writing/.env or environment).")
        base = os.getenv("FOUNDRY_OPENAI_ENDPOINT",
                         "https://asr-research.openai.azure.com/openai/v1/").strip().rstrip("/") + "/"
        _client = OpenAI(base_url=base, api_key=key, timeout=300.0, max_retries=1)
    return _client


def _ask(instructions: str, user: str) -> str:
    cli, model = _cli(), model_name()
    try:
        r = cli.responses.create(model=model, instructions=instructions, input=user,
                                 max_output_tokens=MAX_OUT)
        return r.output_text or ""
    except Exception as e:
        if "content management policy" in str(e) or "content_filter" in str(e):
            raise                     # the chat endpoint is filtered the same way; don't retry it
        r = cli.chat.completions.create(model=model, max_completion_tokens=MAX_OUT, messages=[
            {"role": "system", "content": instructions}, {"role": "user", "content": user}])
        return r.choices[0].message.content or ""


def extract_json(text: str) -> dict:
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text.strip(), flags=re.I | re.S)
    start, depth = text.find("{"), 0
    if start < 0:
        raise ValueError("no JSON object in model output")
    for i in range(start, len(text)):
        depth += text[i] == "{"
        depth -= text[i] == "}"
        if depth == 0:
            return json.loads(text[start:i + 1])
    raise ValueError("unclosed JSON object in model output")


def label(text: str, log=print) -> dict:
    """Return the cleaned signal profile for `text`, or raise LunaError."""
    raw = ""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            raw = _ask(ms.profile_prompt(), f"PIECE:\n{text}")
            return ms.clean_profile(extract_json(raw))
        except Exception as e:
            msg = f"{type(e).__name__}: {str(e)[:120]}"
            log(f"    attempt {attempt} failed: {msg}")
            if "content management policy" in str(e):
                raise LunaError("blocked by Azure content filter", raw)
            time.sleep(2 * attempt)
    raise LunaError("no valid JSON after retries", raw)
