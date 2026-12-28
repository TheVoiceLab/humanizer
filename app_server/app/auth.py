"""Sign-in providers built on MSAL.

entra    Workforce Entra ID tenant ("Special Needs Children Login").
external Entra External ID customer tenant ("Public Login", email one-time passcode).
"""
from dataclasses import dataclass
from functools import lru_cache

import msal

from .config import Settings, get_settings


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    authority: str
    client_id: str
    client_secret: str


# Providers turned off for now: not shown on the login page and their sign-in routes answer 404.
# Remove a key from this set to turn it back on.
HIDDEN = {"entra"}


def providers(s: Settings) -> dict[str, Provider]:
    found: dict[str, Provider] = {}
    if s.entra_client_id and s.entra_client_secret and "entra" not in HIDDEN:
        found["entra"] = Provider(
            "entra",
            "Special Needs Children Login",
            f"https://login.microsoftonline.com/{s.entra_authority_tenant}",
            s.entra_client_id,
            s.entra_client_secret,
        )
    if s.external_tenant_name and s.external_client_id and s.external_client_secret:
        t = s.external_tenant_name
        found["external"] = Provider(
            "external",
            "Try our service",
            f"https://{t}.ciamlogin.com/{t}.onmicrosoft.com",
            s.external_client_id,
            s.external_client_secret,
        )
    return found


@lru_cache
def _client(key: str) -> msal.ConfidentialClientApplication:
    p = providers(get_settings())[key]
    return msal.ConfidentialClientApplication(
        p.client_id, client_credential=p.client_secret, authority=p.authority
    )


def redirect_uri(s: Settings, key: str) -> str:
    return f"{s.base_url.rstrip('/')}/auth/callback/{key}"


def start_flow(s: Settings, key: str) -> dict:
    # Force a fresh External ID sign-in after local sign-out. Without this, an existing
    # Microsoft SSO session can silently sign the user back in immediately.
    extra = {"prompt": "login"} if key == "external" else {"prompt": "select_account"}
    return _client(key).initiate_auth_code_flow(
        scopes=[], redirect_uri=redirect_uri(s, key), **extra
    )


def finish_flow(key: str, flow: dict, query: dict) -> dict:
    return _client(key).acquire_token_by_auth_code_flow(flow, query)
