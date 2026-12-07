import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from db import SeenDB
from notifier import is_notifiable
from pacing import (
    HOURLY_INTERVAL,
    MAX_POSTS_PER_WINDOW,
    MIN_POST_GAP,
    POST_WINDOW,
    RSS_INTERVAL,
    feed_interval,
    is_fetch_due,
    post_block_reason,
)


NOW = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)


class PacingTests(unittest.TestCase):
    def test_rss_feed_uses_short_interval(self):
        self.assertEqual(feed_interval({"url": "https://example.test/rss", "name": "A"}), RSS_INTERVAL)

    def test_hourly_schedule_and_missing_url_stay_hourly(self):
        self.assertEqual(
            feed_interval({"url": "https://example.test/page", "schedule": "hourly"}),
            HOURLY_INTERVAL,
        )
        self.assertEqual(feed_interval({"name": "no-rss"}), HOURLY_INTERVAL)

    def test_fetch_due_only_after_interval(self):
        self.assertTrue(is_fetch_due(None, NOW, RSS_INTERVAL))
        self.assertFalse(is_fetch_due(NOW - timedelta(minutes=4), NOW, RSS_INTERVAL))
        self.assertTrue(is_fetch_due(NOW - RSS_INTERVAL, NOW, RSS_INTERVAL))

    def test_post_gap_and_window(self):
        self.assertIsNone(post_block_reason([], NOW))
        recent = [NOW - timedelta(seconds=30)]
        self.assertEqual(post_block_reason(recent, NOW), "gap")
        self.assertIsNone(post_block_reason([NOW - MIN_POST_GAP], NOW))

        # 最短間隔は過ぎているが、10 分の件数だけ超えている。
        burst = [NOW - timedelta(minutes=9) + timedelta(seconds=i) for i in range(MAX_POSTS_PER_WINDOW)]
        self.assertEqual(post_block_reason(burst, NOW), "window")
        self.assertIsNone(post_block_reason(burst[:-1], NOW))


class OutboxTests(unittest.TestCase):
    def test_remember_orders_by_priority_and_skips_low_security(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = SeenDB(Path(tmp) / "seen.db")
            low = {
                "id": "low",
                "title": "low",
                "summary": "",
                "link": "https://example.test/low",
                "published": NOW,
                "category": "security",
                "feed_name": "piyolog",
                "priority": 5,
                "matched_keywords": ["x"],
            }
            self.assertFalse(is_notifiable(low))
            db.remember(low, enqueue=False)

            late = dict(low, id="late", title="late", category="tech", priority=3)
            early = dict(low, id="early", title="early", category="tech", priority=10)
            self.assertTrue(is_notifiable(late))
            db.remember(late, enqueue=True)
            db.remember(early, enqueue=True)

            self.assertEqual(db.queue_size(), 2)
            self.assertTrue(db.is_seen("low"))
            first = db.pop_outbox()
            self.assertEqual(first["id"], "early")
            self.assertEqual(first["published"], NOW.replace(microsecond=0))
            self.assertEqual(db.pop_outbox()["id"], "late")
            self.assertIsNone(db.pop_outbox())

    def test_fetch_and_post_log_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = SeenDB(Path(tmp) / "seen.db")
            self.assertIsNone(db.last_fetched("CNET Japan"))
            db.mark_fetched("CNET Japan", NOW)
            self.assertEqual(db.last_fetched("CNET Japan"), NOW)

            db.record_post(NOW - timedelta(minutes=2))
            recent = db.recent_posts(NOW - POST_WINDOW)
            self.assertEqual(recent, [NOW - timedelta(minutes=2)])
            self.assertEqual(db.recent_posts(NOW - timedelta(minutes=1)), [])


if __name__ == "__main__":
    unittest.main()
