import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from db import SeenDB
from notifier import x_post_enabled

NOW = datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)


def entry(entry_id="abc"):
    return {
        "id": entry_id,
        "title": "題名",
        "link": "https://example.com/a",
        "category": "tech",
    }


class XTicketTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = SeenDB(Path(self.tmp.name) / "seen.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_claim_then_ack_is_not_claimed_again(self):
        self.db.enqueue_x_ticket(entry(), "本文", now=NOW)
        ticket = self.db.claim_x_ticket(now=NOW)
        self.assertEqual(ticket["text"], "本文")
        self.assertIsNone(self.db.claim_x_ticket(now=NOW))
        self.db.ack_x_ticket(ticket["id"], "1234567890123456789")
        self.assertIsNone(self.db.claim_x_ticket(now=NOW + timedelta(minutes=5)))

    def test_release_returns_discord_payload_once(self):
        self.db.enqueue_x_ticket(entry(), "本文", now=NOW)
        ticket = self.db.claim_x_ticket(now=NOW)
        pending = self.db.release_x_ticket(ticket["id"], "timeout")
        self.assertEqual(pending["title"], "題名")
        self.db.mark_x_ticket_notified(ticket["id"])
        again = self.db.claim_x_ticket(now=NOW)
        self.db.release_x_ticket(again["id"], "timeout")
        self.assertIsNone(self.db.release_x_ticket(again["id"], "timeout"))

    def test_stale_claim_can_be_taken_again(self):
        self.db.enqueue_x_ticket(entry(), "本文", now=NOW)
        self.db.claim_x_ticket(now=NOW, lease=timedelta(minutes=3))
        ticket = self.db.claim_x_ticket(now=NOW + timedelta(minutes=4))
        self.assertEqual(ticket["id"], "abc")

    def test_old_ticket_is_not_posted(self):
        self.db.enqueue_x_ticket(entry(), "本文", now=NOW - timedelta(hours=7))
        self.assertIsNone(self.db.claim_x_ticket(now=NOW))
        expired = self.db.collect_expired_x_tickets(now=NOW)
        self.assertEqual(expired[0]["id"], "abc")
        self.db.mark_x_ticket_notified("abc")
        self.assertEqual(self.db.collect_expired_x_tickets(now=NOW), [])

    def test_x_post_is_off_unless_enabled(self):
        previous = os.environ.pop("X_POST_ENABLED", None)
        try:
            self.assertFalse(x_post_enabled())
            os.environ["X_POST_ENABLED"] = "1"
            self.assertTrue(x_post_enabled())
        finally:
            if previous is None:
                os.environ.pop("X_POST_ENABLED", None)
            else:
                os.environ["X_POST_ENABLED"] = previous


if __name__ == "__main__":
    unittest.main()
