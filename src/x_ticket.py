#!/usr/bin/env python3
"""ホストの loop が Discord 通知済みの投稿文を 1 件取り出す。"""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from db import SeenDB
from notifier import DiscordNotifier


def main(argv=None):
    parser = argparse.ArgumentParser(description="Discord 通知済みの X 投稿チケット")
    parser.add_argument("command", choices=("next", "ack", "release"))
    parser.add_argument("--id")
    parser.add_argument("--tweet-id")
    parser.add_argument("--error", default="")
    args = parser.parse_args(argv)

    base = Path(__file__).resolve().parent.parent
    db = SeenDB(base / "data" / "seen.db")

    if args.command == "next":
        ticket = db.claim_x_ticket()
        if ticket:
            json.dump(ticket, sys.stdout, ensure_ascii=False)
            sys.stdout.write("\n")
        return 0

    if not args.id:
        parser.error("--id が必要です")

    if args.command == "ack":
        if not args.tweet_id:
            parser.error("--tweet-id が必要です")
        db.ack_x_ticket(args.id, args.tweet_id)
        return 0

    pending = db.release_x_ticket(args.id, args.error)
    if pending:
        DiscordNotifier().notify_x_failure(pending, args.error or "Xへの投稿に失敗しました")
        db.mark_x_ticket_notified(pending["id"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
