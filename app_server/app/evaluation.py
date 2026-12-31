"""Draft evaluation: the writing characteristics come from the Foundry model for the user's diagnosis team.

Each team has one model deployment. An evaluation costs BASE_COST credits times the team's multiplier,
rounded up; Resident is always free. The server reads the team from the user's profile, so the browser
cannot pick a different model or price.

Calls use the same client as experiment/llm_direct: the OpenAI client with the Foundry endpoint and key,
the Responses API, and Chat Completions as a fallback.
"""
from __future__ import annotations

import json
import math
import re

from openai import OpenAI, OpenAIError

from .config import get_settings

BASE_COST = 1
MULTIPLIERS = {"resident": 0, "fellow": 0.5, "attending": 1, "chief": 2}
# Reasoning models count their internal thinking against this limit, so it must leave room for the JSON.
MAX_OUTPUT_TOKENS = 16_000
CEFR_LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")

# Ranges for each number the model returns. Values outside a range are clamped.
_RANGES = {
    "unique": (0.0, 1.0),
    "rare": (0.0, 1.0),
    "clauses": (1.0, 10.0),
    "variation": (0.0, 1.0),
    "descriptive": (1.0, 5.0),
    "mechanics": (1.0, 5.0),
    "voice": (1.0, 5.0),
    "coherence": (1.0, 5.0),
    "originality": (1.0, 5.0),
}

PROMPT = (
    "You measure the writing characteristics of a draft. Reply with one JSON object and nothing else, "
    "with these keys: "
    "unique (share of distinct words, 0 to 1), "
    "rare (share of uncommon words, 0 to 1), "
    "clauses (average clauses per sentence, a number), "
    "variation (how much sentence lengths vary, 0 to 1), "
    "descriptive (an integer 1 to 5 for descriptive language: 1 = flat and abstract, tells without concrete "
    "detail, 3 = some concrete, sensory detail and serviceable word choice, 5 = vivid, precise detail across "
    "the senses with fresh images that fit the scene; score overwriting low: piled-up adjectives or "
    "decoration that slows the text is not good description), "
    "mechanics (an integer 1 to 5 for grammar, punctuation and word usage: 1 = frequent errors that get in "
    "the way, 3 = some errors, 5 = clean and correct; deliberate style choices such as fragments in "
    "dialogue are not errors), "
    "cefr (the CEFR level of the English, one of A1, A2, B1, B2, C1, C2, judged from vocabulary and grammar), "
    "voice (an integer 1 to 5: 1 = generic and interchangeable, 3 = some personality, "
    "5 = a distinct, consistent writer comes through in word choice, opinions and rhythm), "
    "coherence (an integer 1 to 5: 1 = ideas or scenes jump without connection, 3 = mostly follows, "
    "5 = every part builds on the last and the whole holds together), "
    "originality (an integer 1 to 5: 1 = clichés and stock phrases, 3 = competent but familiar, "
    "5 = fresh images, ideas and turns of phrase), "
    "genre (a short label, two or three words), "
    "tone (a short label, two or three words). "
    "Measure only the text you are given. Do not rewrite it."
)


class EvaluationError(Exception):
    """The model could not be reached, or it returned something we cannot use."""


_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")  # the same word rule as the page's word count


def word_count(text: str) -> int:
    return len(_WORD.findall(text))


def cost_for(doctor: str, words: int) -> int:
    """Per started 1,000 words × the doctor's rate (Resident 0, Fellow 0.5, Attending 1, Chief 2),
    rounded up, at least 1 credit for a paid doctor. Resident is always free."""
    multiplier = MULTIPLIERS[doctor]
    if multiplier == 0:
        return 0
    return max(1, math.ceil(math.ceil(words / 1000) * multiplier))


def _deployment(doctor: str) -> str:
    s = get_settings()
    return {
        "resident": s.foundry_resident,
        "fellow": s.foundry_fellow,
        "attending": s.foundry_attending,
        "chief": s.foundry_chief,
    }[doctor]


def configured() -> bool:
    s = get_settings()
    return bool(s.foundry_openai_endpoint and s.foundry_api_key)


def _client() -> OpenAI:
    s = get_settings()
    # Same base URL form as experiment/llm_direct: the endpoint with a trailing slash.
    return OpenAI(base_url=s.foundry_openai_endpoint.strip().rstrip("/") + "/",
                  api_key=s.foundry_api_key, timeout=120, max_retries=1)


def _model_text(client: OpenAI, model: str, instructions: str, user_input: str) -> str:
    """Responses API first; Chat Completions for deployments that don't support it."""
    try:
        response = client.responses.create(model=model, instructions=instructions, input=user_input,
                                           max_output_tokens=MAX_OUTPUT_TOKENS)
        return response.output_text or ""
    except OpenAIError:
        response = client.chat.completions.create(
            model=model, max_tokens=MAX_OUTPUT_TOKENS,
            messages=[{"role": "system", "content": instructions}, {"role": "user", "content": user_input}])
        return response.choices[0].message.content or ""


def _json_object(text: str) -> dict:
    """Pull the JSON object out of the reply. Some models wrap it in <think> tags or a code fence."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise EvaluationError("the model did not return JSON")
    try:
        return json.loads(text[start:end + 1])
    except ValueError as exc:
        raise EvaluationError("the model returned invalid JSON") from exc


def _checked(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise EvaluationError("the model did not return an object")
    out: dict = {}
    for key, (low, high) in _RANGES.items():
        value = raw.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise EvaluationError(f"the model returned no usable {key}")
        out[key] = min(max(float(value), low), high)
    for key in ("genre", "tone"):
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 60:
            raise EvaluationError(f"the model returned no usable {key}")
        out[key] = value.strip()
    cefr = raw.get("cefr")
    if not isinstance(cefr, str) or cefr.strip().upper() not in CEFR_LEVELS:
        raise EvaluationError("the model returned no usable cefr")
    out["cefr"] = cefr.strip().upper()
    return out


def evaluate(text: str, doctor: str) -> dict:
    """Ask the team's model for the characteristics of `text`. Raises EvaluationError on any failure."""
    if not configured():
        raise EvaluationError("evaluation is not configured")
    try:
        reply = _model_text(_client(), _deployment(doctor), PROMPT, text)
    except OpenAIError as exc:
        raise EvaluationError("the model call failed") from exc
    return _checked(_json_object(reply))
