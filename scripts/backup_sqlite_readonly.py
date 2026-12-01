#!/usr/bin/env python3
"""Create and verify a consistent, read-only backup of the Amvera SQLite DB.

The SQLite backup API includes committed WAL data and does not modify the source.
The output contains private player/payment data: keep it out of Git and logs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=None,
                        help="Source DB (defaults to DATABASE_PATH or ./number_rush.db)")
    parser.add_argument("--output", type=Path,
                        default=Path("/tmp/number-rush-production-backup.sqlite3"))
    args = parser.parse_args()

    source_path = (args.database or Path(os.environ.get("DATABASE_PATH", "number_rush.db"))).resolve()
    output_path = args.output.resolve()
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite source database not found: {source_path}")
    if source_path == output_path:
        raise ValueError("Backup output must not overwrite the source database")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing backup: {output_path}")

    source = sqlite3.connect(f"file:{source_path.as_posix()}?mode=ro", uri=True, timeout=30)
    destination = sqlite3.connect(output_path, timeout=30)
    try:
        source.backup(destination)
        check = destination.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"Backup integrity_check failed: {check}")
        tables = [
            row[0] for row in destination.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        counts = {
            table: int(destination.execute(
                'SELECT COUNT(*) FROM "' + table.replace('"', '""') + '"'
            ).fetchone()[0])
            for table in tables
        }
    finally:
        destination.close()
        source.close()

    os.chmod(output_path, 0o600)
    digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
    print(json.dumps({
        "backup_path": str(output_path),
        "size_bytes": output_path.stat().st_size,
        "sha256": digest,
        "integrity_check": "ok",
        "tables": counts,
        "total_rows": sum(counts.values()),
        "source_modified": False,
    }, ensure_ascii=False, indent=2))
    print("WARNING: backup contains private player/payment data; do not commit or share publicly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
