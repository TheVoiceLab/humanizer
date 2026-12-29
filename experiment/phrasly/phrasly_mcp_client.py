"""Minimal MCP client for Phrasly's developer MCP server.

    python experiment/phrasly/phrasly_mcp_client.py tools
    python experiment/phrasly/phrasly_mcp_client.py call <tool> --file draft.txt
    python experiment/phrasly/phrasly_mcp_client.py call <tool> --args '{"text": "..."}'

Server:  https://business.phrasly.ai/mcp  (override with PHRASLY_MCP_URL)
Auth:    PHRASLY_API_KEY, read from the environment or experiment/phrasly/.env.
         Sent as the `x-api-key` header, as in Phrasly's REST API. If the server wants a
         bearer token instead, set PHRASLY_AUTH_HEADER=authorization.

Tool names are not hardcoded: `tools` lists what the server offers, with each tool's input
schema. `call --file` puts the file's text in the tool's text argument (the first required
string property in its schema).

Limits checked before sending (from Phrasly's docs):
  humanize: 20 to 5,000 words      detect: at least 50 words, at most 15,000 characters

Requires: pip install "mcp>=1.9"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "https://business.phrasly.ai/mcp"


def load_env() -> None:
    env = HERE / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*([A-Z_]+)\s*=\s*(.*)", line)
            if m and m.group(1) not in os.environ:
                os.environ[m.group(1)] = m.group(2).strip().strip('"').strip("'")


def headers() -> dict[str, str]:
    key = os.getenv("PHRASLY_API_KEY", "").strip()
    if not key:
        raise SystemExit("PHRASLY_API_KEY is not set (environment or experiment/phrasly/.env).")
    if os.getenv("PHRASLY_AUTH_HEADER", "x-api-key").lower() == "authorization":
        return {"Authorization": f"Bearer {key}"}
    return {"x-api-key": key}


def check_limits(tool: str, text: str) -> None:
    words, chars, name = len(text.split()), len(text), tool.lower()
    if "humaniz" in name and not 20 <= words <= 5000:
        raise SystemExit(f"humanize needs 20 to 5,000 words; this text has {words:,}.")
    if "detect" in name and (words < 50 or chars > 15000):
        raise SystemExit(f"detect needs at least 50 words and at most 15,000 characters; "
                         f"this text has {words:,} words, {chars:,} characters.")


def text_argument(schema: dict) -> str:
    props = schema.get("properties") or {}
    for name in schema.get("required") or list(props):
        if (props.get(name) or {}).get("type") == "string":
            return name
    return "text"


async def run(args) -> int:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    url = os.getenv("PHRASLY_MCP_URL", DEFAULT_URL)
    async with streamablehttp_client(url, headers=headers(), timeout=60, sse_read_timeout=600) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}

            if args.cmd == "tools":
                for t in tools.values():
                    print(f"{t.name}\n  {(t.description or '').strip()}\n"
                          f"  input: {json.dumps(t.inputSchema, ensure_ascii=False)}\n")
                return 0

            if args.tool not in tools:
                raise SystemExit(f"No tool {args.tool!r}. Available: {', '.join(tools)}")
            call_args = json.loads(args.args) if args.args else {}
            if args.file:
                text = Path(args.file).read_text(encoding="utf-8")
                call_args[text_argument(tools[args.tool].inputSchema or {})] = text
            for v in call_args.values():
                if isinstance(v, str):
                    check_limits(args.tool, v)

            result = await session.call_tool(args.tool, call_args)
            out = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
            if result.isError:
                print(out or "(tool returned an error)", file=sys.stderr)
                return 1
            if args.output:
                Path(args.output).write_text(out, encoding="utf-8")
                print(f"saved {len(out.split()):,} words to {args.output}")
            else:
                print(out)
            return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tools", help="list the server's tools and their input schemas")
    c = sub.add_parser("call", help="call one tool")
    c.add_argument("tool")
    c.add_argument("--file", help="text file to send as the tool's text argument")
    c.add_argument("--args", help="JSON object of tool arguments")
    c.add_argument("--output", help="save the tool's text result to this file")
    args = p.parse_args()
    load_env()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
