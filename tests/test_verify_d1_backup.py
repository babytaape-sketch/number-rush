import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.verify_d1_backup import verify_backup


SCHEMA = """
CREATE TABLE users (user_id TEXT PRIMARY KEY, coins INTEGER NOT NULL);
CREATE TABLE plates (id INTEGER PRIMARY KEY, owner_id TEXT);
CREATE TABLE listings (id INTEGER PRIMARY KEY);
CREATE TABLE market_transactions (id INTEGER PRIMARY KEY);
CREATE TABLE auction_bids (id INTEGER PRIMARY KEY);
CREATE TABLE auction_bid_history (id INTEGER PRIMARY KEY);
CREATE TABLE star_payments (telegram_charge_id TEXT PRIMARY KEY);
CREATE TABLE daily_task_progress (user_id TEXT, task_key TEXT);
CREATE TABLE market_notifications (id INTEGER PRIMARY KEY, claimed_at INTEGER);
CREATE TABLE app_migrations (migration_id TEXT PRIMARY KEY);
CREATE TABLE user_achievements (user_id TEXT, achievement_key TEXT);
CREATE TABLE auction_settlements (
    listing_id INTEGER PRIMARY KEY,
    settlement_token TEXT NOT NULL,
    settled_at INTEGER NOT NULL
);
INSERT INTO users VALUES ('synthetic-test-user', 1234);
"""


class D1BackupRestoreVerificationTests(unittest.TestCase):
    def write_sql(self, directory: str, sql: str) -> Path:
        path = Path(directory) / "backup.sql"
        path.write_text(sql, encoding="utf-8")
        return path

    def test_backup_restores_and_passes_integrity_check(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self.write_sql(temp_dir, SCHEMA)
            result = verify_backup(path)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["integrity_check"], "ok")
            self.assertEqual(result["row_counts"]["users"], 1)
            self.assertEqual(result["tables_verified"], 12)
            self.assertIn("source D1 unchanged", result["restore_target"])

    def test_backup_missing_required_table_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            sql = SCHEMA.replace("CREATE TABLE auction_settlements (\n    listing_id INTEGER PRIMARY KEY,\n    settlement_token TEXT NOT NULL,\n    settled_at INTEGER NOT NULL\n);", "")
            path = self.write_sql(temp_dir, sql)
            with self.assertRaisesRegex(ValueError, "missing required tables"):
                verify_backup(path)

    def test_invalid_sql_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self.write_sql(temp_dir, "CREATE TABL broken;")
            with self.assertRaises(sqlite3.Error):
                verify_backup(path)


if __name__ == "__main__":
    unittest.main()
