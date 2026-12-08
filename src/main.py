#!/usr/bin/env python3
import fcntl
import logging
from pathlib import Path
from datetime import datetime, timezone
from dotenv import load_dotenv

from feed_parser import FeedParser
from filter_engine import FilterEngine, load_user_stack
from notifier import DiscordNotifier, compose_tweet, is_notifiable, x_post_enabled
from db import SeenDB
from pacing import POST_WINDOW, feed_interval, is_fetch_due, post_block_reason
from translator import translate_entry

# .envファイルから環境変数を読み込み
load_dotenv()

# ログ設定
LOG_DIR = Path(__file__).parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "feed.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

def _check_feeds(parser, filter_engine, db):
    """期限が来たフィードだけ取得し、通知対象をキューに積む。"""
    now = datetime.now(timezone.utc)
    checked = 0
    queued = 0

    for feed in parser.get_feeds():
        if not feed.get("enabled", True):
            continue
        interval = feed_interval(feed)
        if not is_fetch_due(db.last_fetched(feed["name"]), now, interval):
            continue

        checked += 1
        logger.info(f"Fetching: {feed['name']}")
        for entry in parser.fetch(feed):
            if db.is_seen(entry["id"]):
                continue
            entry["category"] = feed["category"]
            entry["feed_name"] = feed["name"]
            result = filter_engine.evaluate(entry)
            if not result["passed"]:
                continue
            entry["priority"] = result["priority"]
            entry["matched_keywords"] = result["matched_keywords"]
            duplicate_of = db.find_duplicate(entry, now)
            if duplicate_of:
                db.remember(entry, enqueue=False)
                db.index_news(entry, "duplicate", duplicate_of=duplicate_of)
                logger.info(f"Duplicate of {duplicate_of}: {entry['title'][:80]}")
                continue
            notify = is_notifiable(entry)
            db.remember(entry, enqueue=notify)
            db.index_news(entry, "queued" if notify else "skipped")
            if notify:
                queued += 1
        db.mark_fetched(feed["name"], now)

    return checked, queued


def _deliver_one(db, notifier, filter_engine):
    """キューから 1 件だけ送る。間隔か件数の上限に達していれば送らない。"""
    now = datetime.now(timezone.utc)
    waiting = db.queue_size()
    if waiting == 0:
        logger.info("Outbox empty")
        return

    reason = post_block_reason(db.recent_posts(now - POST_WINDOW), now)
    if reason == "gap":
        logger.info(f"Holding for gap outbox={waiting}")
        return
    if reason == "window":
        logger.info(f"Holding for window outbox={waiting}")
        return

    while True:
        entry = db.pop_outbox()
        if entry is None:
            logger.info("Outbox empty")
            return
        result = filter_engine.evaluate(entry)
        entry["priority"] = result["priority"]
        entry["matched_keywords"] = result["matched_keywords"]
        if not result["passed"] or not is_notifiable(entry):
            db.index_news(entry, "dropped")
            logger.info(f"Dropped out of scope: {entry.get('title', '')[:80]}")
            continue
        duplicate_of = db.find_duplicate(entry, now, dispositions=("delivered",))
        if duplicate_of:
            db.index_news(entry, "duplicate", duplicate_of=duplicate_of)
            logger.info(f"Dropped duplicate of {duplicate_of}: {entry.get('title', '')[:80]}")
            continue
        if entry.get("priority", 0) >= 8:
            translate_entry(entry)
        for item in notifier.send_batch([entry]):
            db.enqueue_x_ticket(
                item,
                compose_tweet(item.get("title", ""), item.get("summary", ""), item.get("link", "")),
            )
            logger.info(f"X ticket ready title={item.get('title', '')[:80]}")
        db.record_post(now)
        db.index_news(entry, "delivered")
        logger.info(f"Delivered outbox={db.queue_size()} title={entry.get('title', '')[:80]}")
        return


def main():
    base_dir = Path(__file__).parent.parent
    lock_path = base_dir / "data" / "run.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = open(lock_path, "a")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.close()
        logger.info("Previous run still active")
        return

    try:
        parser = FeedParser(base_dir / "config" / "feeds.yaml")
        user_stack = load_user_stack(default_path=base_dir / "config" / "user_stack.yaml")
        filter_engine = FilterEngine(base_dir / "config" / "filters.yaml", user_stack=user_stack)
        db = SeenDB(base_dir / "data" / "seen.db")
        notifier = DiscordNotifier()

        if user_stack is not None:
            tech = user_stack.get("tech_keywords", [])
            logger.info(f"User stack filter enabled: {len(tech)} keywords ({', '.join(tech[:8])}{'...' if len(tech) > 8 else ''})")
        else:
            logger.info("User stack filter disabled (no config) — delivering all configured keywords")

        logger.info("Starting feed check...")
        checked, queued = _check_feeds(parser, filter_engine, db)
        if x_post_enabled():
            logger.info("X posting uses this machine")
        else:
            logger.info("X posting is queued for the host loop")
        logger.info(f"Checked {checked} feeds, queued {queued}, outbox {db.queue_size()}")
        _deliver_one(db, notifier, filter_engine)
        for expired in db.collect_expired_x_tickets():
            notifier.notify_x_failure(expired, "6時間以内に投稿できなかった")
            db.mark_x_ticket_notified(expired["id"])
            logger.info(f"X ticket expired title={expired.get('title', '')[:80]}")
        db.cleanup(days=30)
        logger.info("Done")
    finally:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        lock_file.close()

if __name__ == "__main__":
    main()
