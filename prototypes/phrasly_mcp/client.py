"""Prototype MCP client that talks to Phrasly's MCP server.

Usage:
    python client.py tools                         # list the tools Phrasly offers
    python client.py call <tool> --arg text=@draft.txt --arg mode=standard
    python client.py call <tool> --json '{"text": "..."}'

Auth: set PHRASLY_API_KEY (environment variable or a .env file next to this script).
The key is sent in the x-api-key header, which the Phrasly business MCP server accepts.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "https://business.phrasly.ai/mcp"


def load_env_file() -> None:
    """Read KEY=value lines from .env next to this script, without overriding real env vars."""
    path = HERE / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def parse_args_to_dict(pairs: list[str], raw_json: str | None) -> dict:
    """--arg key=value (value '@file' reads that file) and/or --json '{...}'."""
    args: dict = json.loads(raw_json) if raw_json else {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"--arg needs key=value, got: {pair}")
        key, value = pair.split("=", 1)
        if value.startswith("@"):
            value = Path(value[1:]).read_text(encoding="utf-8")
        else:
            try:
                value = json.loads(value)  # lets numbers and true/false through as their real types
            except json.JSONDecodeError:
                pass
        args[key] = value
    return args


def print_tools(result) -> None:
    if not result.tools:
        print("The server offers no tools.")
        return
    for tool in result.tools:
        print(f"\n{tool.name}")
        if tool.description:
            print(f"  {tool.description.strip()}")
        schema = tool.inputSchema or {}
        required = set(schema.get("required") or [])
        for name, prop in (schema.get("properties") or {}).items():
            kind = prop.get("type", "any")
            note = " (required)" if name in required else ""
            desc = f" - {prop['description']}" if prop.get("description") else ""
            print(f"    {name}: {kind}{note}{desc}")


def print_call_result(result) -> None:
    if getattr(result, "isError", False):
        print("The tool reported an error:", file=sys.stderr)
    for item in getattr(result, "content", None) or []:
        if getattr(item, "type", None) == "text":
            print(item.text)
        else:
            print(f"[{getattr(item, 'type', 'item')} content]")
    structured = getattr(result, "structuredContent", None)
    if structured:
        print("\nStructured result:")
        print(json.dumps(structured, indent=2, ensure_ascii=False))


async def run(url: str, api_key: str, command: str, tool: str | None, tool_args: dict) -> None:
    headers = {"x-api-key": api_key, "User-Agent": "essay-doctor-mcp-prototype/0.1"}
    http_client = create_mcp_http_client(headers=headers, timeout=httpx2.Timeout(60.0, read=120.0))
    async with http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                info = await session.initialize()
                server = getattr(info, "serverInfo", None)
                if server:
                    print(f"Connected to {server.name} {server.version or ''}".rstrip())
                if command == "tools":
                    print_tools(await session.list_tools())
                else:
                    print_call_result(await session.call_tool(tool, tool_args))


HINTS = {
    401: "the API key is missing or wrong. Check PHRASLY_API_KEY.",
    402: "the Phrasly plan has no balance left.",
    403: "this key isn't allowed to use that tool.",
    429: "too many requests. Wait a moment and try again.",
}


def diagnose(url: str, api_key: str) -> str | None:
    """The SDK reports HTTP failures only as a generic error, so ask the server directly why."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "essay-doctor-mcp-prototype", "version": "0.1"}}}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "x-api-key": api_key, "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream", "User-Agent": "essay-doctor-mcp-prototype/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=20):
            return None  # the handshake works, so the failure was in a later step
    except urllib.error.HTTPError as e:
        try:
            reason = json.loads(e.read(2000) or b"{}").get("error_description")
        except (ValueError, AttributeError):
            reason = None
        hint = HINTS.get(e.code, "")
        return f"HTTP {e.code}: {reason or hint or e.reason}"
    except (urllib.error.URLError, TimeoutError) as e:
        return f"couldn't reach {url} ({e})"


def explain(exc: BaseException, url: str, api_key: str) -> str:
    """Turn the SDK's nested errors into one readable line."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in HINTS:
        return f"HTTP {status}: {HINTS[status]}"
    return diagnose(url, api_key) or f"{type(exc).__name__}: {exc}"


def main() -> None:
    load_env_file()
    parser = argparse.ArgumentParser(description="Prototype MCP client for Phrasly.")
    parser.add_argument("--url", default=os.environ.get("PHRASLY_MCP_URL", DEFAULT_URL))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("tools", help="List the tools the server offers")
    call = sub.add_parser("call", help="Call one tool")
    call.add_argument("tool", help="Tool name, as shown by 'tools'")
    call.add_argument("--arg", action="append", default=[], metavar="KEY=VALUE",
                      help="Tool argument; use KEY=@file.txt to read a file")
    call.add_argument("--json", help="All arguments as one JSON object")
    opts = parser.parse_args()

    api_key = os.environ.get("PHRASLY_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("Set PHRASLY_API_KEY first (environment variable or prototypes/phrasly_mcp/.env).")

    tool_args = parse_args_to_dict(opts.arg, opts.json) if opts.command == "call" else {}
    try:
        asyncio.run(run(opts.url, api_key, opts.command, getattr(opts, "tool", None), tool_args))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except BaseException as exc:  # noqa: BLE001  the SDK wraps errors in exception groups
        if isinstance(exc, SystemExit):
            raise
        raise SystemExit(f"Request failed. {explain(exc, opts.url, api_key)}")


if __name__ == "__main__":
    main()
