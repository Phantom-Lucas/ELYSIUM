"""Prepare the single-site deployment; optional site-wide Key uses a hidden prompt."""
from __future__ import annotations

import argparse
import getpass
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def prepare_profile(path: Path) -> dict[str, str]:
    path = path.resolve()
    if not path.is_relative_to(ROOT.resolve()):
        raise ValueError("Configuration must stay inside the project directory")
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    defaults = {
        "APP_MODE": "unified", "APP_ENV_FILE": path.relative_to(ROOT.resolve()).as_posix(),
        "COMPOSE_PROJECT_NAME": "elysium", "POSTGRES_DB": "elysium",
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32), "SESSION_SECRET": secrets.token_urlsafe(48),
        "PUBLIC_BASE_URL": "http://localhost:8080", "SITE_ADDRESS": "http://localhost",
        "WEB_PORT": "8080", "HTTPS_PORT": "8443", "SECURE_COOKIES": "false",
        "STEAM_WEB_API_KEY": "", "STEAM_HTTP_TIMEOUT_SECONDS": "15", "STEAM_IMPORT_DEADLINE_SECONDS": "60",
    }
    result = {**defaults, **values}
    # Preserve existing database/volume names and encryption secrets during consolidation.
    result["APP_MODE"] = "unified"
    result["APP_ENV_FILE"] = defaults["APP_ENV_FILE"]
    return result


def write_profile(path: Path, values: dict[str, str]) -> None:
    # API keys and generated secrets are alphanumeric/URL-safe; no Compose expansion.
    path.write_text("# Local ELYSIUM environment. Do not commit or share.\n" +
                    "".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--prepare-only", action="store_true", help="Prepare without requesting a key")
    parser.add_argument("--update-key", action="store_true", help="Replace the current key using a hidden prompt")
    args = parser.parse_args()
    path = (ROOT / args.env_file).resolve()
    try:
        values = prepare_profile(path)
        if not args.prepare_only and (not values["STEAM_WEB_API_KEY"] or args.update_key):
            if not sys.stdin.isatty():
                raise ValueError("Run in an interactive local terminal to enter the key securely")
            print("Steam Key: https://steamcommunity.com/dev/apikey")
            key = getpass.getpass("Steam Web API Key (hidden input): ").strip()
            if not re.fullmatch(r"[a-zA-Z0-9]{16,128}", key):
                raise ValueError("Invalid key input; configuration was not changed")
            values["STEAM_WEB_API_KEY"] = key
        write_profile(path, values)
        print(f"Site profile: {path.name}; URL: {values['PUBLIC_BASE_URL']}")
        print("Steam key: " + ("configured" if values["STEAM_WEB_API_KEY"] else "not configured"))
        return 0
    except (ValueError, OSError, EOFError, KeyboardInterrupt) as error:
        print(f"Configuration not completed: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
