"""取得間隔と投稿レート。

RSS は配信側から押し出されない。短い間隔で取りに行き、
見つかった記事はキューに積んで、単位時間の件数を超えないように送る。
"""
from datetime import timedelta

# RSS があるフィードの再取得間隔。
RSS_INTERVAL = timedelta(minutes=5)
# RSS を持たないフィードの再取得間隔。
HOURLY_INTERVAL = timedelta(hours=1)

# 1 件送ったあと、次を送るまで空ける時間。
MIN_POST_GAP = timedelta(seconds=120)
# この時間内に送ってよい件数。1 分に 10 件のような連投を避ける。
POST_WINDOW = timedelta(minutes=10)
MAX_POSTS_PER_WINDOW = 5


def feed_interval(feed):
    """schedule: hourly、または URL がないフィードは 1 時間。それ以外は RSS 間隔。"""
    schedule = str(feed.get("schedule") or "").strip().lower()
    if schedule == "hourly" or not feed.get("url"):
        return HOURLY_INTERVAL
    return RSS_INTERVAL


def is_fetch_due(last_fetched, now, interval):
    if last_fetched is None:
        return True
    return now - last_fetched >= interval


def post_block_reason(posted_at, now, min_gap=MIN_POST_GAP, window=POST_WINDOW, limit=MAX_POSTS_PER_WINDOW):
    """送ってよいときは None。空け方が足りなければ 'gap'、件数超過なら 'window'。"""
    if any((now - sent) < min_gap for sent in posted_at):
        return "gap"
    in_window = [sent for sent in posted_at if (now - sent) < window]
    if len(in_window) >= limit:
        return "window"
    return None
