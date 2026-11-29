import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "backup_sqlite_readonly.py"


class ReadOnlySQLiteBackupTests(unittest.TestCase):
    def test_backup_is_consistent_and_source_remains_unchanged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            source = temp / "production.sqlite3"
            backup = temp / "backup.sqlite3"
            with sqlite3.connect(source) as db:
                db.executescript("""
                    CREATE TABLE users(user_id TEXT PRIMARY KEY, coins INTEGER NOT NULL);
                    INSERT INTO users VALUES ('u-1', 12345);
                """)
            before = hashlib.sha256(source.read_bytes()).hexdigest()
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--database", str(source),
                 "--output", str(backup)],
                check=True, capture_output=True, text=True,
            )
            after = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            metadata = json.loads(result.stdout.split("WARNING:")[0])
            self.assertEqual(metadata["integrity_check"], "ok")
            self.assertEqual(metadata["tables"]["users"], 1)
            self.assertEqual(metadata["total_rows"], 1)
            self.assertEqual(metadata["source_modified"], False)
            self.assertEqual(metadata["sha256"], hashlib.sha256(backup.read_bytes()).hexdigest())
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            with sqlite3.connect(backup) as db:
                self.assertEqual(db.execute("SELECT coins FROM users WHERE user_id='u-1'").fetchone()[0], 12345)

    def test_refuses_to_overwrite_existing_backup(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            source = temp / "production.sqlite3"
            backup = temp / "backup.sqlite3"
            sqlite3.connect(source).close()
            backup.write_bytes(b"keep")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--database", str(source),
                 "--output", str(backup)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(backup.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
