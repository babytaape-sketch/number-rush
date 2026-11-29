#!/usr/bin/env python3
"""Restore a D1 export into an isolated remote D1 database and compare table counts."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

from verify_d1_backup import verify_backup

TABLES = (
    "users",
    "plates",
    "listings",
    "market_transactions",
    "auction_bids",
    "auction_bid_history",
    "star_payments",
    "daily_task_progress",
    "market_notifications",
    "app_migrations",
    "user_achievements",
    "auction_settlements",
)


def run(command: list[str]) -> str:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(
            "Command failed: " + " ".join(command)
            + "\\nstdout:\\n" + result.stdout
            + "\\nstderr:\\n" + result.stderr
        )
    return result.stdout.strip()


def json_rows(raw: str) -> list[dict]:
    payload = json.loads(raw)

    def visit(value):
        if isinstance(value, dict):
            rows = value.get("results")
            if isinstance(rows, list) and (not rows or isinstance(rows[0], dict)):
                return rows
            for child in value.values():
                found = visit(child)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = visit(child)
                if found is not None:
                    return found
        return None

    rows = visit(payload)
    if rows is None:
        raise ValueError("Wrangler JSON response did not contain a results array")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Name of the isolated remote D1 database")
    parser.add_argument("--backup", required=True, type=Path, help="Production D1 SQL export")
    args = parser.parse_args()

    backup = args.backup.resolve()
    expected = verify_backup(backup)["row_counts"]

    # D1 applies statements in managed batches; transaction wrappers and SQLite PRAGMAs
    # from a native SQLite export are not part of the D1 import protocol.
    sql = backup.read_text(encoding="utf-8")
    safe_sql = "\n".join(
        line for line in sql.splitlines()
        if not re.match(r"^\s*(?:BEGIN(?:\s+TRANSACTION)?|COMMIT|END(?:\s+TRANSACTION)?|PRAGMA)\b", line, re.I)
    ) + "\n"

    with tempfile.TemporaryDirectory(prefix="number-rush-d1-remote-restore-") as temp_dir:
        import_file = Path(temp_dir) / "restore.sql"
        import_file.write_text(safe_sql, encoding="utf-8")
        run(["wrangler", "d1", "execute", args.database, "--remote", "--yes", f"--file={import_file}"])

    actual = {}
    for table in TABLES:
        raw = run([
            "wrangler", "d1", "execute", args.database,
            "--remote", "--json", f'--command=SELECT COUNT(*) AS row_count FROM "{table}"',
        ])
        rows = json_rows(raw)
        if len(rows) != 1 or "row_count" not in rows[0]:
            raise ValueError(f"Unexpected count response for {table}: {rows!r}")
        actual[table] = int(rows[0]["row_count"])
    if set(actual) != set(TABLES):
        raise ValueError(f"Restored database table set mismatch: {sorted(actual)}")
    mismatches = {
        table: {"backup": expected[table], "restored": actual[table]}
        for table in TABLES if expected[table] != actual[table]
    }
    if mismatches:
        raise ValueError("Restored row counts differ from backup: " + json.dumps(mismatches, sort_keys=True))

    # Explicitly exercise columns introduced by later production migrations.
    run([
        "wrangler", "d1", "execute", args.database, "--remote", "--yes",
        "--command=SELECT claimed_at FROM market_notifications LIMIT 0; SELECT listing_id, settlement_token, settled_at FROM auction_settlements LIMIT 0",
    ])

    print(json.dumps({
        "status": "ok",
        "restore_target": args.database,
        "tables_verified": len(TABLES),
        "row_counts": actual,
        "row_counts_match_backup": True,
        "production_database_modified": False,
    }, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
