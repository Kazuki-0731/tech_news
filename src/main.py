#!/usr/bin/env python3
import logging
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

from feed_parser import FeedParser
from filter_engine import FilterEngine, load_user_stack
from notifier import DiscordNotifier
from db import SeenDB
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

def main():
    base_dir = Path(__file__).parent.parent

    # 初期化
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

    new_entries = []

    for feed in parser.get_feeds():
        if not feed.get("enabled", True):
            continue

        logger.info(f"Fetching: {feed['name']}")
        entries = parser.fetch(feed)

        for entry in entries:
            # 既読チェック
            if db.is_seen(entry["id"]):
                continue

            # フィルタリング
            entry["category"] = feed["category"]
            entry["feed_name"] = feed["name"]

            result = filter_engine.evaluate(entry)

            if result["passed"]:
                entry["priority"] = result["priority"]
                entry["matched_keywords"] = result["matched_keywords"]
                new_entries.append(entry)
                db.mark_seen(entry["id"])

    # 通知
    if new_entries:
        logger.info(f"Found {len(new_entries)} new entries")
        # 優先度でソート
        new_entries.sort(key=lambda x: x["priority"], reverse=True)
        # Discord送信対象 (priority>=8) のみ日本語化 (API呼び出し節約)
        for e in new_entries:
            if e["priority"] >= 8:
                translate_entry(e)
        notifier.send_batch(new_entries)
    else:
        logger.info("No new entries")

    # 古いレコードの掃除（30日以上前）
    db.cleanup(days=30)

    logger.info("Done")

if __name__ == "__main__":
    main()
