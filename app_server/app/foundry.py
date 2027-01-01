"""Calls to the models deployed in Azure AI Foundry, shared by every tool that uses them.

Pass a dict as `usage` and it is filled with the model name and the token counts. Hand the same dict to the
activity log (main._log_action(..., usage=usage)) and the call shows up under "Foundry models" on the admin page,
listed against the tool's action name.

    usage: dict = {}
    reply = foundry.model_text(deployment, instructions, text, usage)
"""
from __future__ import annotations

from openai import OpenAI, OpenAIError

from .config import get_settings


def configured() -> bool:
    s = get_settings()
    return bool(s.foundry_openai_endpoint and s.foundry_api_key)


def _client() -> OpenAI:
    s = get_settings()
    # Same base URL form as experiment/llm_direct: the endpoint with a trailing slash.
    return OpenAI(base_url=s.foundry_openai_endpoint.strip().rstrip("/") + "/",
                  api_key=s.foundry_api_key, timeout=120, max_retries=1)


def _add_usage(usage: dict | None, reply_usage, input_name: str, output_name: str) -> None:
    """Add the tokens a call reported to `usage`. Output tokens include any reasoning tokens."""
    if usage is None or reply_usage is None:
        return
    usage["input_tokens"] = usage.get("input_tokens", 0) + (getattr(reply_usage, input_name, 0) or 0)
    usage["output_tokens"] = usage.get("output_tokens", 0) + (getattr(reply_usage, output_name, 0) or 0)


def model_text(model: str, instructions: str, user_input: str, usage: dict | None = None,
               max_output_tokens: int = 16_000) -> str:
    """The model's reply as text. Responses API first; Chat Completions for deployments that don't support it.
    Raises openai.OpenAIError when the call fails."""
    if usage is not None:
        usage["model"] = model
    client = _client()
    try:
        response = client.responses.create(model=model, instructions=instructions, input=user_input,
                                           max_output_tokens=max_output_tokens)
        _add_usage(usage, getattr(response, "usage", None), "input_tokens", "output_tokens")
        return response.output_text or ""
    except OpenAIError:
        response = client.chat.completions.create(
            model=model, max_tokens=max_output_tokens,
            messages=[{"role": "system", "content": instructions}, {"role": "user", "content": user_input}])
        _add_usage(usage, getattr(response, "usage", None), "prompt_tokens", "completion_tokens")
        return response.choices[0].message.content or ""
