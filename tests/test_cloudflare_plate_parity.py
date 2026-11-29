import sys
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cloudflare"))
from telegram_auth import validate_telegram_init_data  # noqa: F401
from plate_knowledge import analyze_standard_plate as cloudflare_analyze, market_plate_tags
from app.plate_knowledge import analyze_standard_plate as app_analyze


class CloudflarePlateParityTests(unittest.TestCase):

    def test_market_tags_are_research_backed_and_deduplicated(self):
        tags = market_plate_tags("А777АА 77")
        self.assertTrue(tags)
        self.assertEqual(len(tags), len(set(tags)))
        self.assertTrue(any(tag.startswith("Регион: Москва") for tag in tags))

    def test_market_tags_skip_unsupported_formats(self):
        self.assertEqual(market_plate_tags("AB123CD 77"), [])

    def test_representative_plate_analysis_matches_render(self):
        examples = [
            "А314ВЕ 23", "А777ВЕ 23", "Е911КХ 77", "А070АА 70",
            "А456ВА 77", "А123АА 77", "А001АА 77", "А777АА 77",
            "Е777КХ 77", "AB123CD 77",
        ]
        for number in examples:
            with self.subTest(number=number):
                self.assertEqual(cloudflare_analyze(number), app_analyze(number))


if __name__ == "__main__":
    unittest.main()
