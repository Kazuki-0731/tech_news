import os
import requests
from datetime import datetime

_SENT_ENDINGS = ("。", "！", "？", ".", "!", "?")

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
    return head.rstrip() + "…"


class DiscordNotifier:
    def __init__(self):
        # DISCORD_WEBHOOK_URL は後方互換 (security 用として扱う)
        self.webhook_security = (
            os.environ.get("DISCORD_WEBHOOK_URL_SECURITY")
            or os.environ.get("DISCORD_WEBHOOK_URL")
        )
        self.webhook_tech = os.environ.get("DISCORD_WEBHOOK_URL_TECH")

    def _webhook_for(self, entry):
        if entry.get("category") in _SECURITY_CATEGORIES:
            return self.webhook_security, "security"
        return self.webhook_tech, "tech"

    def send_batch(self, entries, batch_size=5):
        """category でチャンネル振り分け:
          - security カテゴリ: priority >= 8 のみ (従来挙動)
          - tech カテゴリ (mobile/general): filter 通過を全件 (priority >= 5)"""
        security_items = [
            e for e in entries
            if e.get("category") in _SECURITY_CATEGORIES and e["priority"] >= 8
        ]
        tech_items = [
            e for e in entries
            if e.get("category") not in _SECURITY_CATEGORIES
        ]
        security_skipped = sum(
            1 for e in entries
            if e.get("category") in _SECURITY_CATEGORIES and e["priority"] < 8
        )

        if security_items:
            print(f"Sending {len(security_items)} security notifications")
        if tech_items:
            print(f"Sending {len(tech_items)} tech notifications")
        if security_skipped:
            print(f"Skipped {security_skipped} lower priority security entries (priority < 8)")

        for entry in security_items + tech_items:
            webhook, kind = self._webhook_for(entry)
            if not webhook:
                print(f"No webhook configured for {kind}: {entry['title'][:60]}")
                continue
            self._send_single(entry, webhook_url=webhook, is_priority=(entry["priority"] >= 8))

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

        self._post({"embeds": [embed]}, webhook_url=webhook_url)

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
            return
        try:
            resp = requests.post(url, json=payload, timeout=10)
            resp.raise_for_status()
        except Exception as e:
            print(f"Discord notification failed: {e}")
