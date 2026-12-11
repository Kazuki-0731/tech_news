import os
import requests
from datetime import datetime

_SENT_ENDINGS = ("。", "！", "？", ".", "!", "?")
# X は URL を t.co の 23 文字として数える。
_X_URL_WEIGHT = 23
_X_LIMIT = 280

# カテゴリ → 送信チャンネル。該当しないカテゴリは tech-news に流す。
_SECURITY_CATEGORIES = {"cve", "security", "package", "os"}


def _truncate_at_sentence(text, limit):
    """limit 文字以内に収まるように文の区切りで切る。収まるなら無変更。"""
    if not text or len(text) <= limit:
        return text
    head = text[:limit]
    # 文末記号のうち、全体の半分を超える位置にある一番後ろのものを採用
    best = -1
    for sep in _SENT_ENDINGS:
        idx = head.rfind(sep)
        if idx > best:
            best = idx
    if best > limit * 0.5:
        return head[: best + 1]
    if limit == 1:
        return "…"
    return head[: limit - 1].rstrip() + "…"


def compose_tweet(title, summary, link):
    """Discord と同じくタイトル、概要、URL。長い概要は文の区切りで切る。"""
    title = " ".join((title or "").split())
    summary = " ".join((summary or "").split())
    link = (link or "").strip()
    sep = "\n\n"
    body_budget = _X_LIMIT - (_X_URL_WEIGHT + len(sep) if link else 0)

    if summary:
        summary_budget = body_budget - len(title) - len(sep)
        if summary_budget >= 1:
            summary = _truncate_at_sentence(summary, summary_budget)
            body = f"{title}{sep}{summary}" if summary else _truncate_at_sentence(title, body_budget)
        else:
            body = _truncate_at_sentence(title, body_budget)
    else:
        body = _truncate_at_sentence(title, body_budget)

    if link:
        return f"{body}{sep}{link}"
    return body


def is_notifiable(entry):
    """security 系は priority 8 以上だけ送る。それ以外はフィルタ通過分を送る。"""
    if entry.get("category") in _SECURITY_CATEGORIES:
        return (entry.get("priority") or 0) >= 8
    return True


def x_post_enabled():
    """1 のときだけ、このマシンの X API トークンで投稿する。課金される。

    0 のときはチケットに残す。投稿は Grok チャットの X 接続が行う。
    """
    return os.environ.get("X_POST_ENABLED", "0") == "1"


def _x_poster():
    """有料 API ではなく、grok が保存した X ユーザー許可で投稿する。"""
    if not x_post_enabled():
        return None
    from x_mcp import XPoster

    poster = XPoster()
    if not poster.available():
        return None
    return poster


class DiscordNotifier:
    def __init__(self):
        # DISCORD_WEBHOOK_URL は後方互換 (security 用として扱う)
        self.webhook_security = (
            os.environ.get("DISCORD_WEBHOOK_URL_SECURITY")
            or os.environ.get("DISCORD_WEBHOOK_URL")
        )
        self.webhook_tech = os.environ.get("DISCORD_WEBHOOK_URL_TECH")
        self._x = _x_poster()

    def _webhook_for(self, entry):
        if entry.get("category") in _SECURITY_CATEGORIES:
            return self.webhook_security, "security"
        return self.webhook_tech, "tech"

    def send_batch(self, entries, batch_size=5):
        """category でチャンネル振り分け:
          - security 系 (cve/security/package/os): priority >= 8 のみ
          - それ以外: フィルタを通過したものを全部"""
        security_items = [
            e for e in entries
            if e.get("category") in _SECURITY_CATEGORIES and is_notifiable(e)
        ]
        tech_items = [
            e for e in entries
            if e.get("category") not in _SECURITY_CATEGORIES and is_notifiable(e)
        ]
        security_skipped = sum(
            1 for e in entries
            if e.get("category") in _SECURITY_CATEGORIES and not is_notifiable(e)
        )

        if security_items:
            print(f"Sending {len(security_items)} security notifications")
        if tech_items:
            print(f"Sending {len(tech_items)} tech notifications")
        if security_skipped:
            print(f"Skipped {security_skipped} lower priority security entries (priority < 8)")

        notified = []
        for entry in security_items + tech_items:
            webhook, kind = self._webhook_for(entry)
            sent = False
            if not webhook:
                print(f"No webhook configured for {kind}: {entry['title'][:60]}")
            else:
                sent = self._send_single(entry, webhook_url=webhook, is_priority=(entry["priority"] >= 8))
            if x_post_enabled():
                self._post_to_x(entry)
            elif sent:
                notified.append(entry)
        return notified

    def _send_single(self, entry, webhook_url=None, is_priority=False):
        color = 0xFF0000 if is_priority else 0x00FF00  # 赤 or 緑

        description = _truncate_at_sentence(entry["summary"] or "", 700)

        fields = [
            {"name": "Source", "value": entry["feed_name"], "inline": True},
            {"name": "Category", "value": entry["category"], "inline": True},
            {"name": "Matched", "value": ", ".join(entry["matched_keywords"][:5]), "inline": False},
        ]
        if entry.get("title_original"):
            fields.append({"name": "原題", "value": entry["title_original"][:200], "inline": False})

        embed = {
            "title": f"{'🚨 ' if is_priority else ''}{entry['title'][:200]}",
            "url": entry["link"],
            "description": description[:2000],  # Discord limit
            "color": color,
            "fields": fields,
            "timestamp": entry["published"].isoformat() if entry["published"] else None
        }

        return self._post({"embeds": [embed]}, webhook_url=webhook_url)

    def _send_batch_embed(self, entries):
        if not entries:
            return

        description_lines = []
        for e in entries:
            line = f"• [{e['title'][:60]}...]({e['link']}) ({e['feed_name']})"
            description_lines.append(line)

        embed = {
            "title": f"📰 New Security Updates ({len(entries)} items)",
            "description": "\n".join(description_lines),
            "color": 0x0099FF,
            "timestamp": datetime.now().isoformat()
        }

        self._post({"embeds": [embed]})

    def _post(self, payload, webhook_url=None):
        url = webhook_url or self.webhook_security
        if not url:
            print("No webhook URL available for post")
            return False
        try:
            resp = requests.post(url, json=payload, timeout=10)
            resp.raise_for_status()
            return True
        except Exception as e:
            print(f"Discord notification failed: {e}")
            return False

    def _post_to_x(self, entry):
        if self._x is None:
            print(f"X posting skipped (no credentials): {entry['title'][:60]}")
            return
        text = compose_tweet(entry.get("title", ""), entry.get("summary", ""), entry.get("link", ""))
        try:
            tweet_id = self._x.post(text)
            print(f"Posted to X: id={tweet_id} title={entry['title'][:60]}")
        except Exception as e:
            print(f"X post failed: {e}")
            self._notify_x_failure(entry, e)

    def notify_x_failure(self, entry, error):
        self._notify_x_failure(entry, error)

    def _notify_x_failure(self, entry, error):
        webhook, kind = self._webhook_for(entry)
        if not webhook:
            print(f"X failure has no Discord webhook for {kind}: {entry['title'][:60]}")
            return
        detail = " ".join(str(error).split())[:500]
        self._post(
            {
                "content": (
                    "Xへの投稿に失敗しました\n"
                    f"{entry.get('title', '')[:200]}\n"
                    f"{detail}\n"
                    f"{entry.get('link', '')}"
                )
            },
            webhook_url=webhook,
        )
