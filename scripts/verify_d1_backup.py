#!/usr/bin/env python3
"""Safely validate a Cloudflare D1 SQL export by restoring it into a temporary SQLite DB."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path

REQUIRED_COLUMNS = {
    "market_notifications": {"claimed_at"},
    "auction_settlements": {"listing_id", "settlement_token", "settled_at"},
}
REQUIRED_TABLES = {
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
}


def verify_backup(path: Path) -> dict:
    sql = path.read_text(encoding="utf-8")
    if not sql.strip():
        raise ValueError("Backup SQL is empty")

    with tempfile.TemporaryDirectory(prefix="number-rush-d1-restore-") as temp_dir:
        restored_path = Path(temp_dir) / "restored.sqlite3"
        with sqlite3.connect(restored_path) as connection:
            connection.executescript(sql)
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise ValueError(f"SQLite integrity_check failed: {integrity}")

            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            missing = sorted(REQUIRED_TABLES - tables)
            if missing:
                raise ValueError("Backup is missing required tables: " + ", ".join(missing))

            for table, required in REQUIRED_COLUMNS.items():
                columns = {
                    row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')
                }
                absent = sorted(required - columns)
                if absent:
                    raise ValueError(
                        f"Backup table {table} is missing required columns: {', '.join(absent)}"
                    )

            row_counts = {
                table: int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                for table in sorted(REQUIRED_TABLES)
            }

    return {
        "status": "ok",
        "integrity_check": integrity,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
        "tables_verified": len(REQUIRED_TABLES),
        "row_counts": row_counts,
        "restore_target": "temporary local SQLite database; source D1 unchanged",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path, help="D1 SQL export to validate")
    args = parser.parse_args()
    result = verify_backup(args.backup)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
