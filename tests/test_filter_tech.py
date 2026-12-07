import unittest
from pathlib import Path

from filter_engine import FilterEngine


class TechCategoryTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.engine = FilterEngine(root / "config" / "filters.yaml", user_stack=None)

    def test_tech_feed_passes_without_security_keywords(self):
        result = self.engine.evaluate({
            "title": "新しいノートPCを発表",
            "summary": "薄型のモデルが店頭に並ぶ",
            "category": "tech",
            "feed_name": "CNET Japan",
        })
        self.assertTrue(result["passed"])
        self.assertIn("category:tech", result["matched_keywords"])

    def test_tech_feed_still_drops_ads(self):
        result = self.engine.evaluate({
            "title": "広告 新しいサービス",
            "summary": "",
            "category": "tech",
            "feed_name": "CNET Japan",
        })
        self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
