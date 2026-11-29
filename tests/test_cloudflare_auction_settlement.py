import pathlib
import sqlite3
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "cloudflare" / "migrations"


class AuctionSettlementIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql")):
            self.connection.executescript(path.read_text(encoding="utf-8"))
        self.connection.executemany(
            "INSERT INTO users(user_id,username,coins,created_at) VALUES(?,?,?,?)",
            [("seller", "Seller", 100, 1), ("winner", "Winner", 100, 1),
             ("runner", "Runner", 100, 1)],
        )
        self.connection.execute(
            "INSERT INTO plates(id,owner_id,number,rarity,created_at) VALUES(1,'seller','A777AA 77','Epic',1)"
        )
        self.connection.execute(
            """INSERT INTO listings(id,plate_id,seller_id,price,created_at,listing_type,
               auction_started_at,auction_ends_at)
               VALUES(7,1,'seller',500,1,'auction',10,20)"""
        )
        self.connection.commit()

    def tearDown(self):
        self.connection.close()

    def settle(self, token, now=30):
        # Mirrors the ordered, atomic D1 batch in settle_due_auctions.
        with self.connection:
            self.connection.execute(
                """UPDATE plates SET owner_id='winner' WHERE id=1 AND owner_id='seller'
                   AND EXISTS(SELECT 1 FROM listings WHERE id=7 AND listing_type='auction'
                     AND auction_started_at IS NOT NULL AND auction_ends_at<=?)""",
                (now,),
            )
            self.connection.execute(
                """INSERT INTO market_transactions(plate_id,buyer_id,seller_id,price,created_at)
                   SELECT 1,'winner','seller',500,? WHERE changes()=1""",
                (now,),
            )
            self.connection.execute(
                """INSERT INTO auction_settlements(listing_id,settlement_token,settled_at)
                   SELECT 7,?,? WHERE changes()=1
                   ON CONFLICT(listing_id) DO NOTHING""",
                (token, now),
            )
            marker = """EXISTS(SELECT 1 FROM auction_settlements
                WHERE listing_id=7 AND settlement_token=?)"""
            self.connection.execute(
                f"UPDATE users SET coins=coins+475 WHERE user_id='seller' AND {marker}",
                (token,),
            )
            self.connection.execute(
                f"UPDATE users SET coins=coins+0 WHERE user_id='winner' AND {marker}",
                (token,),
            )
            self.connection.execute(
                f"DELETE FROM listings WHERE id=7 AND {marker}",
                (token,),
            )

    def test_second_overlapping_invocation_cannot_repeat_payout(self):
        self.settle("first-invocation")
        self.settle("overlapping-second-invocation")

        seller_coins = self.connection.execute(
            "SELECT coins FROM users WHERE user_id='seller'"
        ).fetchone()["coins"]
        self.assertEqual(seller_coins, 575)
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM market_transactions").fetchone()[0],
            1,
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM auction_settlements").fetchone()[0],
            1,
        )
        self.assertEqual(
            self.connection.execute("SELECT owner_id FROM plates WHERE id=1").fetchone()[0],
            "winner",
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM listings WHERE id=7").fetchone()[0],
            0,
        )


if __name__ == "__main__":
    unittest.main()
