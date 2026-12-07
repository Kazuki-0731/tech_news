import json
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta, timezone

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
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM seen WHERE seen_at < ?", (cutoff,))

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
