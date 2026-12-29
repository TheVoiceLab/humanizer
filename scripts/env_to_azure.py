"""Turn app_server/.env into Azure App Service settings JSON.

    python scripts/env_to_azure.py

Writes app_server/env.json (gitignored, because it contains secrets) in the format Azure accepts:
  - Portal: Web App -> Settings -> Environment variables -> App settings -> Advanced edit,
    paste the file's contents, OK, Apply, Confirm.
  - CLI:    az webapp config appsettings set -g essay-doctor_group -n essaydoctor
            --settings @app_server/env.json

Local-only values are replaced for Azure: BASE_URL points at the Azure site, COOKIE_SECURE is
true, and SESSION_SECRET is newly generated so the server doesn't share your local one.
"""
from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[1] / "app_server" / ".env"
OUT = ENV_FILE.with_name("env.json")  # app_server/env.json, gitignored: it contains secrets

AZURE_URL = "https://essaydoctor-cxbsf2btg2eqh9en.westus2-01.azurewebsites.net"
OVERRIDES = {
    "BASE_URL": AZURE_URL,
    "COOKIE_SECURE": "true",
    "APP_NAME": "Essay.Doctor",
    "SESSION_SECRET": secrets.token_urlsafe(48),
}
SKIP = {"STRIPE_SECRET_KEY_LIVE"}  # not used by the app; keep the live key out of Azure for now


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if not m or line.lstrip().startswith("#"):
            continue
        value = m.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[m.group(1)] = value
    return values


def main() -> None:
    if not ENV_FILE.is_file():
        raise SystemExit(f"Not found: {ENV_FILE}")
    values = read_env(ENV_FILE)
    values.update(OVERRIDES)
    settings = [{"name": k, "value": v, "slotSetting": False}
                for k, v in sorted(values.items()) if k not in SKIP and v != ""]
    OUT.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    print(f"Wrote {len(settings)} settings to {OUT}")
    print("Names:", ", ".join(s["name"] for s in settings))


if __name__ == "__main__":
    main()
