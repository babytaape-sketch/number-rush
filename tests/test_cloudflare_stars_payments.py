import sqlite3
import unittest

from cloudflare.payment_logic import validate_star_payment


COIN_PACKAGE = {"type": "coins", "coins": 50000, "stars": 25}
PLATE_PACKAGE = {"type": "plate", "coins": 0, "stars": 300}


class TelegramStarsValidationTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "user_id": "12345",
            "package_id": "coins_5000",
            "coins": 50000,
            "nonce": "opaque-invoice-nonce",
        }

    def validate(self, **overrides):
        args = {
            "package_id": "coins_5000",
            "package": COIN_PACKAGE,
            "payload": self.payload,
            "sender_id": "12345",
            "currency": "XTR",
            "total_amount": 25,
        }
        args.update(overrides)
        return validate_star_payment(**args)

    def test_accepts_valid_pre_checkout(self):
        self.assertTrue(self.validate())

    def test_rejects_wrong_user(self):
        self.assertFalse(self.validate(sender_id="999"))

    def test_rejects_wrong_currency(self):
        self.assertFalse(self.validate(currency="USD"))

    def test_rejects_wrong_star_amount(self):
        self.assertFalse(self.validate(total_amount=24))

    def test_rejects_tampered_coin_amount(self):
        payload = dict(self.payload, coins=500000)
        self.assertFalse(self.validate(payload=payload))

    def test_rejects_package_id_mismatch(self):
        self.assertFalse(self.validate(package_id="coins_12000"))

    def test_successful_payment_requires_charge_id(self):
        self.assertFalse(self.validate(require_charge_id=True))
        self.assertTrue(self.validate(require_charge_id=True, charge_id="charge-1"))

    def test_accepts_legendary_package_with_zero_coin_credit(self):
        payload = {"user_id": "12345", "package_id": "plate_legendary", "coins": 0}
        self.assertTrue(validate_star_payment(
            "plate_legendary", PLATE_PACKAGE, payload,
            sender_id=12345, currency="XTR", total_amount="300",
            charge_id="charge-2", require_charge_id=True,
        ))

    def test_rejects_missing_or_malformed_payload(self):
        self.assertFalse(self.validate(payload=None))
        self.assertFalse(self.validate(payload=[]))
        self.assertFalse(self.validate(payload=dict(self.payload, coins="not-a-number")))


class TelegramStarsIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript("""
            CREATE TABLE users(user_id TEXT PRIMARY KEY, coins INTEGER NOT NULL);
            CREATE TABLE star_payments(
                telegram_charge_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                package_id TEXT NOT NULL,
                coins INTEGER NOT NULL,
                stars INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            INSERT INTO users(user_id, coins) VALUES ('12345', 1000);
        """)

    def tearDown(self):
        self.db.close()

    def process_coin_payment(self, charge_id):
        with self.db:
            inserted = self.db.execute("""
                INSERT OR IGNORE INTO star_payments
                (telegram_charge_id,user_id,package_id,coins,stars,created_at)
                VALUES (?, '12345', 'coins_5000', 50000, 25, 100)
            """, (charge_id,))
            if inserted.rowcount == 1:
                self.db.execute("""
                    UPDATE users SET coins=coins+50000
                    WHERE user_id='12345' AND changes()=1
                """)

    def test_duplicate_successful_payment_credits_once(self):
        self.process_coin_payment("charge-unique")
        self.process_coin_payment("charge-unique")
        balance = self.db.execute(
            "SELECT coins FROM users WHERE user_id='12345'"
        ).fetchone()[0]
        self.assertEqual(balance, 51000)
        self.assertEqual(self.db.execute(
            "SELECT COUNT(*) FROM star_payments"
        ).fetchone()[0], 1)

    def test_different_charges_are_independently_credited(self):
        self.process_coin_payment("charge-a")
        self.process_coin_payment("charge-b")
        balance = self.db.execute(
            "SELECT coins FROM users WHERE user_id='12345'"
        ).fetchone()[0]
        self.assertEqual(balance, 101000)


if __name__ == "__main__":
    unittest.main()
