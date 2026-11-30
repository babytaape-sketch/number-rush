import pathlib
import sqlite3
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "cloudflare" / "migrations"


class CloudflareMigrationTests(unittest.TestCase):
    def test_migrations_have_unique_order_and_apply_cleanly(self):
        files = sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))
        versions = [path.name.split("_", 1)[0] for path in files]
        self.assertTrue(files)
        self.assertEqual(len(versions), len(set(versions)), "duplicate D1 migration version")
        connection = sqlite3.connect(":memory:")
        try:
            for path in files:
                connection.executescript(path.read_text(encoding="utf-8"))
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertTrue({"users", "plates", "listings", "market_transactions", "star_payments"} <= tables)
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(market_notifications)")
            }
            self.assertIn("claimed_at", columns)
            support_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(support_messages)")
            }
            self.assertTrue({"admin_message_id", "user_chat_id", "user_id", "created_at", "ticket_id"} <= support_columns)
            ticket_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(support_tickets)")
            }
            self.assertTrue({"id", "user_chat_id", "user_id", "username", "status", "created_at", "updated_at", "closed_at"} <= ticket_columns)
            indexes = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                )
            }
            self.assertIn("idx_market_notifications_claim", indexes)
            self.assertIn("idx_support_messages_user", indexes)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
