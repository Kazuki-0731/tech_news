import html
import re
import socket
import feedparser
import yaml
import hashlib
from datetime import datetime, timezone, timedelta
from dateutil import parser as date_parser

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
# RSS 配信でよくある「本文の後ろに引っ付く定型文」。この位置以降を summary から切り落とす。
_BOILERPLATE_RE = re.compile(
    r"(Related Posts?\s*:|The post\s+.+?\s+first appeared on|Continue reading|Read\s+[Mm]ore|関連記事[：:]|続きを読む)",
    re.IGNORECASE | re.DOTALL,
)


def _strip_html(s):
    if not s:
        return ""
    s = _TAG_RE.sub("", s)
    s = html.unescape(s)
    return _WS_RE.sub(" ", s).strip()


def _trim_boilerplate(s):
    """RSS の定型ボイラープレート (Related Posts, 関連記事 ...) 以降をカット。"""
    if not s:
        return s
    m = _BOILERPLATE_RE.search(s)
    if m:
        s = s[: m.start()].rstrip(" \t　。.,，、;:：")
    return s

# タイムゾーン略語の定義（PST, PDT, EST, EDT, JST など）
TZINFOS = {
    'PST': -8 * 3600,   # Pacific Standard Time (UTC-8)
    'PDT': -7 * 3600,   # Pacific Daylight Time (UTC-7)
    'EST': -5 * 3600,   # Eastern Standard Time (UTC-5)
    'EDT': -4 * 3600,   # Eastern Daylight Time (UTC-4)
    'JST': 9 * 3600,    # Japan Standard Time (UTC+9)
    'GMT': 0,           # Greenwich Mean Time (UTC+0)
    'UTC': 0,           # Coordinated Universal Time
}

class FeedParser:
    def __init__(self, config_path):
        with open(config_path) as f:
            self.config = yaml.safe_load(f)

    def get_feeds(self):
        return self.config.get("feeds", [])

    def fetch(self, feed_config, limit=30):
        entries = []
        previous_timeout = socket.getdefaulttimeout()
        # 1 サイトの応答待ちで、毎分の実行が何分も止まらないようにする。
        socket.setdefaulttimeout(10)
        try:
            parsed = feedparser.parse(feed_config["url"])

            for entry in parsed.entries[:limit]:
                # 一意なIDを生成
                entry_id = entry.get("id") or entry.get("link") or entry.get("title")
                unique_id = hashlib.md5(entry_id.encode()).hexdigest()

                # 日付のパース
                published = None
                for date_field in ["published", "updated", "created"]:
                    if hasattr(entry, date_field):
                        try:
                            published = date_parser.parse(getattr(entry, date_field), tzinfos=TZINFOS)
                            break
                        except:
                            pass

                entries.append({
                    "id": unique_id,
                    "title": _strip_html(entry.get("title", "No title")),
                    "link": entry.get("link", ""),
                    "summary": _trim_boilerplate(_strip_html(entry.get("summary", "")))[:1000],
                    "published": published or datetime.now(),
                })

        except Exception as e:
            print(f"Error fetching {feed_config['name']}: {e}")
        finally:
            socket.setdefaulttimeout(previous_timeout)

        return entries
