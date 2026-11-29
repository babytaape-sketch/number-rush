#!/usr/bin/env python3
"""Create/reuse the dedicated production D1 database and write production Wrangler config.

This runs only in the protected GitHub Actions production-deploy workflow.
It never reads, copies, or modifies the staging D1 database. It is safe to rerun:
an existing production database is reused by its exact name. The Worker is
explicitly tagged as production so health checks cannot misreport its role.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

DB_NAME = "number-rush-production-db"
CONFIG = Path("wrangler.jsonc")


def run(*args: str) -> str:
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return result.stdout + result.stderr


def find_database_id(value) -> str | None:
    if isinstance(value, dict):
        if value.get("name") == DB_NAME:
            candidate = value.get("uuid") or value.get("database_id") or value.get("id")
            if candidate:
                return str(candidate)
        for child in value.values():
            found = find_database_id(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = find_database_id(child)
            if found:
                return found
    return None


def main() -> None:
    if not os.environ.get("CLOUDFLARE_ACCOUNT_ID"):
        raise SystemExit("CLOUDFLARE_ACCOUNT_ID is required")
    listing = run("wrangler", "d1", "list", "--json")
    try:
        database_id = find_database_id(json.loads(listing))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Could not parse Wrangler D1 list JSON: {exc}") from exc

    if not database_id:
        # Wrangler's human-readable create output differs across releases.
        # Re-list and use the authoritative database UUID instead.
        run("wrangler", "d1", "create", DB_NAME)
        listing = run("wrangler", "d1", "list", "--json")
        try:
            database_id = find_database_id(json.loads(listing))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Could not parse Wrangler D1 list JSON after create: {exc}") from exc
        if not database_id:
            raise SystemExit("D1 create completed, but the new database was not found in the account's D1 list.")

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    config["name"] = "number-rush-production"
    config.setdefault("vars", {})["WEB_APP_URL"] = "https://number-rush-production.babytaape.workers.dev"
    config["vars"]["APP_ENV"] = "production"
    # Keep the support administrator routing setting in every production deploy.
    config["vars"]["SUPPORT_ADMIN_CHAT_ID"] = os.environ.get("SUPPORT_ADMIN_CHAT_ID", "1376027146")
    bindings = config.get("d1_databases", [])
    if len(bindings) != 1:
        raise SystemExit("Expected exactly one D1 binding in wrangler.jsonc")
    bindings[0]["database_name"] = DB_NAME
    bindings[0]["database_id"] = database_id
    CONFIG.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Configured production Worker with dedicated D1 database {DB_NAME} ({database_id}).")


if __name__ == "__main__":
    main()
