import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.export_sqlite_to_d1 import export_database, load_target_schema

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "cloudflare" / "migrations"


class SqliteToD1ExportTests(unittest.TestCase):
    def test_export_preserves_rows_and_escapes_text(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            source_path = temp / "source.db"
            output_path = temp / "import.sql"

            source = load_target_schema(MIGRATIONS)
            source.execute(
                "INSERT INTO users (user_id, username, coins, created_at) VALUES (?, ?, ?, ?)",
                ("1001", "O'Reilly", 1234, 1700000000),
            )
            source.execute(
                "INSERT INTO plates (owner_id, number, rarity, created_at) VALUES (?, ?, ?, ?)",
                ("1001", "А777АА 77", "Epic", 1700000001),
            )
            source.commit()
            backup = sqlite3.connect(source_path)
            source.backup(backup)
            backup.close()
            source.close()

            counts = export_database(source_path, output_path, MIGRATIONS)
            self.assertEqual(counts["users"], 1)
            self.assertEqual(counts["plates"], 1)

            target = load_target_schema(MIGRATIONS)
            target.executescript(output_path.read_text(encoding="utf-8"))
            user = target.execute(
                "SELECT username, coins FROM users WHERE user_id='1001'"
            ).fetchone()
            plate = target.execute(
                "SELECT number, rarity FROM plates WHERE owner_id='1001'"
            ).fetchone()
            self.assertEqual(tuple(user), ("O'Reilly", 1234))
            self.assertEqual(tuple(plate), ("А777АА 77", "Epic"))
            target.close()

    def test_export_rejects_columns_missing_from_d1_schema(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            source_path = temp / "source.db"
            source = load_target_schema(MIGRATIONS)
            source.execute("ALTER TABLE users ADD COLUMN legacy_extra TEXT")
            source.commit()
            backup = sqlite3.connect(source_path)
            source.backup(backup)
            backup.close()
            source.close()

            with self.assertRaisesRegex(ValueError, "columns absent from D1 migrations"):
                export_database(source_path, temp / "import.sql", MIGRATIONS)


if __name__ == "__main__":
    unittest.main()
