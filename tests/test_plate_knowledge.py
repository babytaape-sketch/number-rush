import unittest

from app.plate_knowledge import analyze_standard_plate


class StructuralRarityCandidateTests(unittest.TestCase):
    def test_control_examples(self):
        expected = {
            "А314ВЕ 23": "Common",
            "А777ВЕ 23": "Rare",
            "Е911КХ 77": "Uncommon",
            "А070АА 70": "Legendary",
            "А456ВА 77": "Epic",
            "А123АА 77": "Legendary",
            "А001АА 77": "Legendary",
            "А777АА 77": "Legendary",
        }
        for number, tier in expected.items():
            with self.subTest(number=number):
                result = analyze_standard_plate(number)
                self.assertTrue(result["supported"])
                self.assertEqual(result["structural_rarity_candidate"], tier)
                self.assertEqual(result["structural_model"], "five_tier_exact_intersection_v2")

    def test_market_and_history_do_not_change_structural_tier(self):
        ordinary = analyze_standard_plate("А777ВЕ 23")
        special_context = analyze_standard_plate("Е777КХ 77")
        self.assertEqual(ordinary["structural_rarity_candidate"], "Rare")
        self.assertEqual(special_context["structural_rarity_candidate"], "Rare")

    def test_unsupported_format_has_no_candidate(self):
        result = analyze_standard_plate("AB123CD 77")
        self.assertFalse(result["supported"])
        self.assertEqual(result["assessment_status"], "not_assessed")


if __name__ == "__main__":
    unittest.main()
