"""OAuth sign-in for Phrasly's Standard Accounts MCP server (https://phrasly.ai/api/mcp).

The worker's own copy (originally experiment/phrasly/phrasly_oauth.py), so mcp-worker/ runs on its own.

No API key or client ID/secret: the MCP SDK discovers the server's OAuth endpoints, registers
this client dynamically, and refreshes tokens. The first run opens a browser to sign in with
your Phrasly account; a small local server on 127.0.0.1 receives the redirect.

Tokens and the registered client are saved in ~/.phrasly_mcp/ (outside the repo, so they are
never committed). Delete that folder to sign out.
"""
from __future__ import annotations

import asyncio
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.shared.auth import (AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata,
                             OAuthToken)

SERVER_URL = "https://phrasly.ai/api/mcp"
CALLBACK_PORT = 3030
REDIRECT_URI = f"http://127.0.0.1:{CALLBACK_PORT}/callback"
STORE = Path.home() / ".phrasly_mcp"


class FileTokenStorage(TokenStorage):
    def __init__(self, folder: Path = STORE):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)

    def _read(self, name: str):
        p = self.folder / name
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None

    def _write(self, name: str, data: dict) -> None:
        (self.folder / name).write_text(json.dumps(data), encoding="utf-8")

    async def get_tokens(self) -> OAuthToken | None:
        d = self._read("tokens.json")
        return OAuthToken.model_validate(d) if d else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self._write("tokens.json", tokens.model_dump(mode="json", exclude_none=True))

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        d = self._read("client.json")
        return OAuthClientInformationFull.model_validate(d) if d else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._write("client.json", client_info.model_dump(mode="json", exclude_none=True))


class _Callback:
    """One-shot local HTTP server that captures ?code=...&state=... from the redirect."""

    def __init__(self):
        self.result: dict = {}
        self.done = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlparse(self.path)
                if url.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                owner.result = q
                ok = "code" in q
                self.send_response(200 if ok else 400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                msg = ("Signed in to Phrasly. You can close this tab." if ok
                       else f"Sign-in failed: {q.get('error_description') or q.get('error') or 'no code'}")
                self.wfile.write(f"<html><body><p>{msg}</p></body></html>".encode())
                owner.done.set()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", CALLBACK_PORT), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def wait(self, timeout: float = 300) -> AuthorizationCodeResult:
        if not self.done.wait(timeout):
            raise TimeoutError("No sign-in within 5 minutes.")
        self.server.shutdown()
        if "code" not in self.result:
            raise RuntimeError(f"Sign-in failed: {self.result}")
        return AuthorizationCodeResult(code=self.result["code"], state=self.result.get("state"),
                                       iss=self.result.get("iss"))


def oauth_provider(server_url: str = SERVER_URL) -> OAuthClientProvider:
    callback: dict[str, _Callback] = {}

    async def redirect_handler(auth_url: str) -> None:
        callback["cb"] = _Callback()          # listen before the browser redirects back
        print(f"Opening your browser to sign in to Phrasly:\n  {auth_url}", flush=True)
        webbrowser.open(auth_url)

    async def callback_handler() -> AuthorizationCodeResult:
        return await asyncio.to_thread(callback["cb"].wait)

    async def select_scopes(offered: list[str]) -> list[str]:
        # Phrasly's MCP server lists no scopes of its own, so ask for everything its sign-in offers
        # (humanize, detect, account). Passing this callback avoids the SDK's deprecated fallback.
        return offered

    return OAuthClientProvider(
        server_url=server_url,
        client_metadata=OAuthClientMetadata(
            client_name="Essay.Doctor Phrasly client",
            redirect_uris=[REDIRECT_URI],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
        ),
        storage=FileTokenStorage(),
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
        select_scopes=select_scopes,
    )
