import pathlib
import sqlite3
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cloudflare.leaderboard import (  # noqa: E402
    LEADERBOARD_QUERY,
    build_best_plate_ranking,
    build_rankings,
)


def fake_level_info(xp):
    return {"title": "Новичок" if int(xp or 0) < 1000 else "Эксперт"}


class LeaderboardTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.con.execute("""CREATE TABLE users (
            user_id TEXT PRIMARY KEY, username TEXT, photo_url TEXT,
            coins INTEGER, total_spins INTEGER, xp INTEGER
        )""")
        self.con.executemany(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("1", "Alpha", None, 500, 5, 50),
                ("2", "bravo", "b.png", 500, 8, 2000),
                ("3", "Charlie", None, 100, 10, 100),
                ("4", "Delta", None, 10, 1, 0),
            ],
        )

    def tearDown(self):
        self.con.close()

    def test_sql_returns_top_ten_and_full_my_rank_without_loading_every_player(self):
        rows = self.con.execute(LEADERBOARD_QUERY, ("4",)).fetchall()
        rankings, total = build_rankings(rows, "4", fake_level_info)
        self.assertEqual(total, 4)
        self.assertEqual([x["user_id"] for x in rankings["money"]["top"]], ["1", "2", "3", "4"])
        self.assertEqual(rankings["money"]["my_rank"]["rank"], 4)
        self.assertEqual(rankings["spins"]["my_rank"]["rank"], 4)
        self.assertEqual(rankings["xp"]["top"][0]["user_id"], "2")
        self.assertEqual(rankings["xp"]["top"][0]["title"], "Эксперт")

    def test_best_plate_ranking_keeps_one_best_plate_per_player(self):
        rows = [
            {"owner_id": "1", "number": "A111AA 77", "rarity": "Common", "username": "Alpha", "photo_url": None},
            {"owner_id": "1", "number": "A777AA 77", "rarity": "Rare", "username": "Alpha", "photo_url": None},
            {"owner_id": "2", "number": "B222BB 77", "rarity": "Epic", "username": "Bravo", "photo_url": "b.png"},
        ]
        scores = {"A111AA 77": 10, "A777AA 77": 30, "B222BB 77": 20}
        result = build_best_plate_ranking(rows, "1", lambda number, rarity: scores[number], {"Rare": "Редкая", "Epic": "Эпическая"})
        self.assertEqual(result["top"][0]["number"], "A777AA 77")
        self.assertEqual(result["top"][0]["rarity_ru"], "Редкая")
        self.assertEqual(result["my_rank"]["user_id"], "1")
        self.assertEqual(len(result["top"]), 2)


if __name__ == "__main__":
    unittest.main()
