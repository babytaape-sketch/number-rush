#!/usr/bin/env python3
"""Export a Render SQLite database into SQL statements for an empty Cloudflare D1 database.

The generated SQL contains player data. Keep it private, do not commit it, and
delete it after the migration has been verified.
"""
from __future__ import annotations

import argparse
import math
import sqlite3
from pathlib import Path

TABLE_ORDER = (
    "users",
    "plates",
    "listings",
    "auction_bids",
    "auction_bid_history",
    "market_transactions",
    "star_payments",
    "daily_task_progress",
    "market_notifications",
    "user_achievements",
    "app_migrations",
)


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def quote_value(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return "X'" + value.hex() + "'"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Non-finite floating point value cannot be exported")
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def load_target_schema(migrations_dir: Path) -> sqlite3.Connection:
    migrations = sorted(migrations_dir.glob("*.sql"))
    if not migrations:
        raise FileNotFoundError(f"No D1 migration files found in {migrations_dir}")
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    try:
        for migration in migrations:
            connection.executescript(migration.read_text(encoding="utf-8"))
    except Exception:
        connection.close()
        raise
    return connection


def export_database(database_path: Path, output_path: Path, migrations_dir: Path) -> dict[str, int]:
    database_path = Path(database_path).resolve()
    output_path = Path(output_path).resolve()
    if not database_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {database_path}")
    if database_path == output_path:
        raise ValueError("Output SQL file must not overwrite the source database")

    source = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    target_schema = load_target_schema(Path(migrations_dir))
    try:
        source_tables = {
            row["name"]
            for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        target_tables = {
            row["name"]
            for row in target_schema.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }

        missing_tables = sorted(source_tables - target_tables)
        if missing_tables:
            raise ValueError(
                "Source database has tables missing from D1 migrations: "
                + ", ".join(missing_tables)
            )

        ordered_tables = [name for name in TABLE_ORDER if name in source_tables]
        ordered_tables.extend(sorted(source_tables - set(ordered_tables)))
        counts: dict[str, int] = {}

        with output_path.open("w", encoding="utf-8", newline="\n") as output:
            output.write("-- Generated from Render SQLite. Contains private player data.\n")
            output.write("-- Import only into an empty D1 database after applying migrations.\n")
            output.write("-- Do not commit this file to source control.\n\n")

            for table in ordered_tables:
                source_info = list(source.execute(f"PRAGMA table_info({quote_identifier(table)})"))
                target_info = list(target_schema.execute(f"PRAGMA table_info({quote_identifier(table)})"))
                source_columns = [row["name"] for row in source_info]
                target_columns = {row["name"] for row in target_info}

                extra_columns = sorted(set(source_columns) - target_columns)
                if extra_columns:
                    raise ValueError(
                        f"Table {table} has columns absent from D1 migrations: "
                        + ", ".join(extra_columns)
                    )

                source_column_set = set(source_columns)
                required_missing = [
                    row["name"] for row in target_info
                    if row["name"] not in source_column_set
                    and row["notnull"]
                    and row["dflt_value"] is None
                    and not row["pk"]
                ]
                if required_missing:
                    raise ValueError(
                        f"Table {table} is missing required D1 columns: "
                        + ", ".join(required_missing)
                    )

                quoted_table = quote_identifier(table)
                quoted_columns = ", ".join(quote_identifier(name) for name in source_columns)
                cursor = source.execute(f"SELECT * FROM {quoted_table}")
                count = 0
                output.write(f"-- {table}\n")
                while True:
                    row = cursor.fetchone()
                    if row is None:
                        break
                    values = ", ".join(quote_value(row[name]) for name in source_columns)
                    output.write(
                        f"INSERT INTO {quoted_table} ({quoted_columns}) VALUES ({values});\n"
                    )
                    count += 1
                counts[table] = count
                output.write("\n")

        return counts
    finally:
        source.close()
        target_schema.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Path to the downloaded Render SQLite database")
    parser.add_argument(
        "--output", type=Path, default=Path("number_rush_d1_import.sql"),
        help="Output SQL file (default: number_rush_d1_import.sql)",
    )
    parser.add_argument(
        "--migrations-dir", type=Path, default=Path("cloudflare/migrations"),
        help="D1 migrations directory (default: cloudflare/migrations)",
    )
    args = parser.parse_args()

    counts = export_database(args.database, args.output, args.migrations_dir)
    total = sum(counts.values())
    print(f"Exported {total} rows across {len(counts)} tables to {args.output}")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    print("The SQL file contains player data. Keep it private and delete it after verification.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
