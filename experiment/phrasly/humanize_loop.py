"""Interactive humanizer over Phrasly's MCP server, signed in with a Standard Account (OAuth).

    python experiment/phrasly/humanize_loop.py

Uses only the MCP server at https://phrasly.ai/api/mcp (no REST API, no API key).
The first run opens a browser to sign in with your free or paid Phrasly account; the tokens
are kept in ~/.phrasly_mcp/ so later runs connect straight away.

Then it loops:
  - type or paste text; finish it with an empty line
  - the text goes to the server's humanize tool and the result is printed
  - "exit" or "quit" (or Ctrl+C) stops

Optional: PHRASLY_TOOL=<name> forces the tool, if the humanize tool isn't auto-detected.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phrasly_oauth import SERVER_URL, oauth_provider  # noqa: E402

QUIT = {"exit", "quit", ":q"}
MIN_WORDS, MAX_WORDS = 20, 5000          # Phrasly's humanize limits


def read_text() -> str | None:
    """Read lines until an empty line. Returns None to quit."""
    print("\nText (empty line to send, 'exit' to quit):", flush=True)
    lines: list[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            return "\n".join(lines) if lines else None
        if not lines and line.strip().lower() in QUIT:
            return None
        if not line.strip():
            if lines:
                return "\n".join(lines)
            continue
        lines.append(line)


def pick_tool(tools: dict):
    forced = os.getenv("PHRASLY_TOOL", "").strip()
    if forced:
        if forced not in tools:
            raise SystemExit(f"PHRASLY_TOOL={forced!r} is not on the server. Available: {', '.join(tools)}")
        return tools[forced]
    matches = [t for n, t in tools.items() if "humaniz" in n.lower()]
    if len(matches) != 1:
        raise SystemExit(f"Can't pick the humanize tool automatically ({len(matches)} matches). "
                         f"Set PHRASLY_TOOL to one of: {', '.join(tools)}")
    return matches[0]


def text_argument(schema: dict) -> str:
    """The tool's text argument: the first required string property in its input schema."""
    props = schema.get("properties") or {}
    for name in schema.get("required") or list(props):
        if (props.get(name) or {}).get("type") == "string":
            return name
    return "text"


async def main() -> int:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    print(f"Connecting to {SERVER_URL} …", flush=True)
    http = httpx2.AsyncClient(auth=oauth_provider(), timeout=httpx2.Timeout(60.0, read=600.0))
    async with http, streamable_http_client(SERVER_URL, http_client=http) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            tool = pick_tool(tools)
            arg = text_argument(getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {})
            print(f"Ready: tool '{tool.name}' (text goes in '{arg}').", flush=True)

            while True:
                text = await asyncio.to_thread(read_text)
                if text is None:
                    print("Bye.")
                    return 0
                words = len(text.split())
                if not MIN_WORDS <= words <= MAX_WORDS:
                    print(f"Not sent: humanize takes {MIN_WORDS} to {MAX_WORDS:,} words; this has {words:,}.")
                    continue
                print("Humanizing …", flush=True)
                try:
                    result = await session.call_tool(tool.name, {arg: text})
                except Exception as e:
                    print(f"Call failed: {type(e).__name__}: {e}")
                    continue
                out = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
                is_error = getattr(result, "is_error", None) if hasattr(result, "is_error") else getattr(result, "isError", False)
                print(("ERROR: " if is_error else "") + (out or "(empty result)"))
                print("-" * 60, flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\nBye.")
