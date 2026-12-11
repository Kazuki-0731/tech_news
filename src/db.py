import json
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta, timezone

from story import canonical_link, same_story, title_key

def _iso(dt):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _serialize_entry(entry):
    data = dict(entry)
    published = data.get("published")
    if isinstance(published, datetime):
        data["published"] = _iso(published)
    return json.dumps(data, ensure_ascii=False)


def _deserialize_entry(raw):
    data = json.loads(raw)
    published = data.get("published")
    if published:
        data["published"] = datetime.fromisoformat(published)
    return data


class SeenDB:
    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS seen (
                    id TEXT PRIMARY KEY,
                    seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_seen_at ON seen(seen_at)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS outbox (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    enqueued_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS feed_fetch (
                    name TEXT PRIMARY KEY,
                    fetched_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS post_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    posted_at TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_post_log_at ON post_log(posted_at)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS news (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    title_key TEXT NOT NULL,
                    link TEXT,
                    link_key TEXT,
                    feed_name TEXT,
                    category TEXT,
                    summary TEXT,
                    published TEXT,
                    indexed_at TEXT NOT NULL,
                    disposition TEXT NOT NULL,
                    duplicate_of TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_news_indexed ON news(indexed_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_news_link ON news(link_key)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS x_ticket (
                    id TEXT PRIMARY KEY,
                    text TEXT NOT NULL,
                    title TEXT,
                    link TEXT,
                    category TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    claimed_until TEXT,
                    tweet_id TEXT,
                    error TEXT,
                    failure_notified INTEGER NOT NULL DEFAULT 0
                )
            """)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(x_ticket)")}
            if "posted_at" not in columns:
                conn.execute("ALTER TABLE x_ticket ADD COLUMN posted_at TEXT")
                conn.execute(
                    """
                    UPDATE x_ticket
                    SET posted_at = ?
                    WHERE id = (
                        SELECT id FROM x_ticket
                        WHERE status = 'posted'
                        ORDER BY created_at DESC, rowid DESC
                        LIMIT 1
                    )
                    """,
                    (_iso(datetime.now(timezone.utc)),),
                )

    def is_seen(self, entry_id):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute("SELECT 1 FROM seen WHERE id = ?", (entry_id,))
            return cur.fetchone() is not None

    def mark_seen(self, entry_id):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO seen (id) VALUES (?)",
                (entry_id,)
            )

    def cleanup(self, days=30):
        cutoff = datetime.now() - timedelta(days=days)
        news_cutoff = _iso(datetime.now(timezone.utc) - timedelta(days=90))
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM seen WHERE seen_at < ?", (cutoff,))
            conn.execute("DELETE FROM news WHERE indexed_at < ?", (news_cutoff,))
            conn.execute(
                """
                DELETE FROM x_ticket
                WHERE status IN ('posted', 'expired') AND created_at < ?
                """,
                (news_cutoff,),
            )

    def remember(self, entry, enqueue):
        """フィルタ通過分を既読にする。通知対象だけ送信キューに積む。"""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO seen (id) VALUES (?)",
                (entry["id"],),
            )
            if enqueue:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO outbox (id, payload, priority, enqueued_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        entry["id"],
                        _serialize_entry(entry),
                        int(entry.get("priority") or 0),
                        _iso(datetime.now(timezone.utc)),
                    ),
                )

    def last_fetched(self, name):
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT fetched_at FROM feed_fetch WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        return datetime.fromisoformat(row[0])

    def mark_fetched(self, name, when):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO feed_fetch (name, fetched_at) VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE SET fetched_at = excluded.fetched_at
                """,
                (name, _iso(when)),
            )

    def queue_size(self):
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT COUNT(*) FROM outbox").fetchone()
        return row[0]

    def pop_outbox(self):
        """優先度が高く、同じ優先度では先に積まれたものを 1 件取り出す。"""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT id, payload FROM outbox
                ORDER BY priority DESC, enqueued_at ASC, rowid ASC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM outbox WHERE id = ?", (row[0],))
        return _deserialize_entry(row[1])

    def recent_posts(self, since):
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT posted_at FROM post_log WHERE posted_at >= ?",
                (_iso(since),),
            ).fetchall()
        return [datetime.fromisoformat(row[0]) for row in rows]

    def record_post(self, when):
        posted = _iso(when)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("INSERT INTO post_log (posted_at) VALUES (?)", (posted,))
            conn.execute(
                "DELETE FROM post_log WHERE posted_at < ?",
                (_iso(when - timedelta(hours=1)),),
            )

    def enqueue_x_ticket(self, entry, text, now=None):
        """Discord に届いた投稿文を、ホストの loop が取り出すまで残す。"""
        now = now or datetime.now(timezone.utc)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO x_ticket (
                    id, text, title, link, category, status, created_at, failure_notified
                ) VALUES (?, ?, ?, ?, ?, 'ready', ?, 0)
                """,
                (
                    entry["id"],
                    text,
                    entry.get("title") or "",
                    entry.get("link") or "",
                    entry.get("category") or "",
                    _iso(now),
                ),
            )

    def claim_x_ticket(self, now=None, lease=timedelta(minutes=3), max_age=timedelta(hours=6)):
        """ready を 1 件貸し出す。期限切れと、貸し出しが切れたものは先に片付ける。"""
        now = now or datetime.now(timezone.utc)
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._release_stale_claims(conn, now)
            conn.execute(
                """
                UPDATE x_ticket SET status = 'expired'
                WHERE status = 'ready' AND created_at < ?
                """,
                (_iso(now - max_age),),
            )
            row = conn.execute(
                """
                SELECT id, text, title, link, category FROM x_ticket
                WHERE status = 'ready'
                ORDER BY created_at ASC, rowid ASC
                LIMIT 1
                """
            ).fetchone()
            ticket = None
            if row is not None:
                conn.execute(
                    """
                    UPDATE x_ticket SET status = 'claimed', claimed_until = ?
                    WHERE id = ?
                    """,
                    (_iso(now + lease), row["id"]),
                )
                ticket = dict(row)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return ticket

    def ack_x_ticket(self, ticket_id, tweet_id, now=None):
        now = now or datetime.now(timezone.utc)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE x_ticket
                SET status = 'posted', tweet_id = ?, posted_at = ?, claimed_until = NULL, error = NULL
                WHERE id = ?
                """,
                (tweet_id, _iso(now), ticket_id),
            )

    def retire_duplicate_x_tickets(self):
        """投稿済みと同じニュースの待ちチケットは、投稿せず duplicate にする。"""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            posted = conn.execute(
                "SELECT title, text FROM x_ticket WHERE status = 'posted'"
            ).fetchall()
            ready = conn.execute(
                "SELECT id, title, text FROM x_ticket WHERE status = 'ready'"
            ).fetchall()
            for row in ready:
                if any(
                    same_story(row["title"], prev["title"], row["text"] or "", prev["text"] or "")
                    for prev in posted
                ):
                    conn.execute(
                        """
                        UPDATE x_ticket
                        SET status = 'duplicate', claimed_until = NULL, error = NULL
                        WHERE id = ? AND status = 'ready'
                        """,
                        (row["id"],),
                    )

    def has_ready_x_ticket(self):
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT 1 FROM x_ticket WHERE status = 'ready' LIMIT 1"
            ).fetchone()
        return row is not None

    def x_post_hold_seconds(self, now=None, min_gap=timedelta(seconds=120)):
        """直前の X 投稿から min_gap 経つまで、次を出さない秒数。0 なら出してよい。"""
        now = now or datetime.now(timezone.utc)
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT MAX(posted_at) FROM x_ticket WHERE posted_at IS NOT NULL"
            ).fetchone()
        if row is None or not row[0]:
            return 0
        posted = datetime.fromisoformat(row[0])
        if posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
        remain = (posted + min_gap - now).total_seconds()
        if remain <= 0:
            return 0
        return int(remain + 0.999)

    def release_x_ticket(self, ticket_id, error):
        """投稿に失敗したチケットを ready に戻す。未通知なら Discord 用の内容を返す。"""
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT id, title, link, category, failure_notified FROM x_ticket
                WHERE id = ?
                """,
                (ticket_id,),
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            conn.execute(
                """
                UPDATE x_ticket
                SET status = 'ready', claimed_until = NULL, error = ?
                WHERE id = ? AND status != 'posted'
                """,
                ((error or "")[:500], ticket_id),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        if row["failure_notified"]:
            return None
        return dict(row)

    def collect_expired_x_tickets(self, now=None, max_age=timedelta(hours=6)):
        """6 時間を過ぎた未投稿を expired にし、まだ通知していなければ返す。"""
        now = now or datetime.now(timezone.utc)
        cutoff = _iso(now - max_age)
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._release_stale_claims(conn, now)
            rows = conn.execute(
                """
                SELECT id, title, link, category FROM x_ticket
                WHERE failure_notified = 0
                  AND created_at < ?
                  AND status IN ('ready', 'expired')
                """,
                (cutoff,),
            ).fetchall()
            if rows:
                conn.executemany(
                    "UPDATE x_ticket SET status = 'expired' WHERE id = ?",
                    [(row["id"],) for row in rows],
                )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return [dict(row) for row in rows]

    def mark_x_ticket_notified(self, ticket_id):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE x_ticket SET failure_notified = 1 WHERE id = ?",
                (ticket_id,),
            )

    def _release_stale_claims(self, conn, now):
        conn.execute(
            """
            UPDATE x_ticket
            SET status = 'ready', claimed_until = NULL
            WHERE status = 'claimed' AND (claimed_until IS NULL OR claimed_until <= ?)
            """,
            (_iso(now),),
        )

    def find_duplicate(self, entry, now=None, within_days=7, dispositions=("queued", "delivered")):
        """直近の同じニュースがあればその id を返す。送信時は delivered だけを見る。"""
        now = now or datetime.now(timezone.utc)
        link = canonical_link(entry.get("link"))
        marks = tuple(dispositions) or ("delivered",)
        placeholders = ",".join("?" for _ in marks)
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                f"""
                SELECT id, title, link_key, summary FROM news
                WHERE disposition IN ({placeholders})
                  AND indexed_at >= ?
                  AND id != ?
                """,
                (*marks, _iso(now - timedelta(days=within_days)), entry["id"]),
            ).fetchall()
        for row_id, title, row_link, summary in rows:
            if link and row_link and link == row_link:
                return row_id
            if same_story(entry.get("title", ""), title, entry.get("summary", ""), summary or ""):
                return row_id
        return None

    def index_news(self, entry, disposition, duplicate_of=None):
        published = entry.get("published")
        if isinstance(published, datetime):
            published = _iso(published)
        elif published:
            published = str(published)
        else:
            published = ""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO news (
                    id, title, title_key, link, link_key, feed_name, category,
                    summary, published, indexed_at, disposition, duplicate_of
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    disposition = excluded.disposition,
                    duplicate_of = excluded.duplicate_of
                """,
                (
                    entry["id"],
                    entry.get("title") or "",
                    title_key(entry.get("title")),
                    entry.get("link") or "",
                    canonical_link(entry.get("link")),
                    entry.get("feed_name") or "",
                    entry.get("category") or "",
                    (entry.get("summary") or "")[:500],
                    published,
                    _iso(datetime.now(timezone.utc)),
                    disposition,
                    duplicate_of,
                ),
            )
