import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from db import SeenDB
from story import canonical_link, same_story


NOW = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)


def _entry(entry_id, title, link):
    return {
        "id": entry_id,
        "title": title,
        "link": link,
        "summary": "summary",
        "feed_name": "CNET Japan",
        "category": "tech",
        "published": NOW,
        "priority": 5,
        "matched_keywords": ["python"],
    }


class StoryTests(unittest.TestCase):
    def test_tracking_params_do_not_make_a_new_url(self):
        left = canonical_link("https://www.example.com/news/1?utm_source=x&id=9")
        right = canonical_link("http://example.com/news/1/?id=9")
        self.assertEqual(left, right)

    def test_same_headline_matches_and_different_products_do_not(self):
        self.assertTrue(same_story(
            "Android 16の正式版を公開",
            "Android 16正式版を公開",
        ))
        self.assertTrue(same_story(
            "Android 16の正式版を公開",
            "グーグル、Android 16の正式版を公開",
        ))
        self.assertFalse(same_story(
            "Android 16の正式版を公開",
            "iOS 19の正式版を公開",
        ))
        self.assertFalse(same_story(
            "MySQLの脆弱性を修正",
            "OpenSSLの脆弱性を修正",
        ))

    def test_index_suppresses_the_second_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = SeenDB(Path(tmp) / "seen.db")
            first = _entry("a", "Python 3.13を公開", "https://example.com/a?utm_source=feed")
            second = _entry("b", "Python 3.13を公開", "https://other.example/b")
            self.assertIsNone(db.find_duplicate(first, NOW))
            db.index_news(first, "queued")
            self.assertEqual(db.find_duplicate(second, NOW), "a")
            db.index_news(second, "duplicate", duplicate_of="a")
            # まだ送っていないコピーは、送信済みの重複判定には使わない。
            self.assertIsNone(db.find_duplicate(
                _entry("c", "Python 3.13を公開", "https://third.example/c"),
                NOW,
                dispositions=("delivered",),
            ))


if __name__ == "__main__":
    unittest.main()
