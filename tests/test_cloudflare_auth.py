import hashlib
import hmac
import json
import unittest
from urllib.parse import urlencode
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cloudflare"))
from telegram_auth import validate_telegram_init_data


class TelegramInitDataTests(unittest.TestCase):
    def make_init_data(self, now=1_800_000_000, token="test-bot-token"):
        values = {
            "auth_date": str(now),
            "query_id": "AAE-test-query",
            "user": json.dumps({"id": 12345, "first_name": "Test"}, separators=(",", ":")),
        }
        check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        return urlencode(values)

    def test_valid_signature_returns_user(self):
        raw = self.make_init_data()
        self.assertEqual(validate_telegram_init_data(raw, "test-bot-token", now=1_800_000_000)["id"], 12345)

    def test_valid_signature_with_precomputed_webapp_secret(self):
        raw = self.make_init_data()
        secret = hmac.new(b"WebAppData", b"test-bot-token", hashlib.sha256).hexdigest()
        self.assertEqual(
            validate_telegram_init_data(
                raw, now=1_800_000_000, secret_key_hex=secret
            )["id"],
            12345,
        )

    def test_invalid_precomputed_secret_is_rejected(self):
        raw = self.make_init_data()
        with self.assertRaises(ValueError):
            validate_telegram_init_data(
                raw, now=1_800_000_000, secret_key_hex="not-a-valid-secret"
            )

    def test_tampered_data_is_rejected(self):
        raw = self.make_init_data().replace("Test", "Other")
        with self.assertRaises(ValueError):
            validate_telegram_init_data(raw, "test-bot-token", now=1_800_000_000)

    def test_expired_data_is_rejected(self):
        raw = self.make_init_data(now=1_700_000_000)
        with self.assertRaises(ValueError):
            validate_telegram_init_data(raw, "test-bot-token", now=1_800_100_000)

    def test_future_timestamp_is_rejected(self):
        raw = self.make_init_data(now=1_800_000_061)
        with self.assertRaises(ValueError):
            validate_telegram_init_data(raw, "test-bot-token", now=1_800_000_000)


if __name__ == "__main__":
    unittest.main()
