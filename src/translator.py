"""英語記事の日本語翻訳。deep-translator の MyMemory バックエンド経由。

- Google Translate の無料エンドポイントはレートリミット厳しすぎて使い物にならず、
  MyMemory (translated.net) に切替。匿名で 1000 words/day、メール指定で 50k words/day。
- 既に日本語 (ひらがな/カタカナを含む) のテキストはスキップ。
- 失敗時は原文を返す (通知が止まらないように)。
- 1 リクエスト 500 文字制限なのでチャンク分割。
"""
import logging
import os
import re

logger = logging.getLogger(__name__)

try:
    from deep_translator import MyMemoryTranslator
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False
    logger.warning("deep-translator not installed; translation disabled")

_KANA_RE = re.compile(r"[぀-ゟ゠-ヿ]")
_CHUNK_LIMIT = 480  # MyMemory 500 文字制限から余裕を見て
_MYMEMORY_EMAIL = os.environ.get("MYMEMORY_EMAIL")  # 任意。指定で 50k words/day


def is_japanese(text):
    """ひらがな / カタカナが含まれていれば日本語とみなす (漢字単独は中国語との区別不可)。"""
    return bool(text and _KANA_RE.search(text))


def _chunks(text, size):
    """文の区切り (。.!?) を優先しつつ size 文字以内に分割。"""
    out = []
    buf = ""
    for part in re.split(r"([。．.!?！？])", text):
        if len(buf) + len(part) <= size:
            buf += part
        else:
            if buf:
                out.append(buf)
            buf = part
    if buf:
        out.append(buf)
    # それでも長すぎるチャンクは単純カット
    final = []
    for c in out:
        while len(c) > size:
            final.append(c[:size])
            c = c[size:]
        if c:
            final.append(c)
    return final


def translate_to_ja(text):
    """英語 (または非日本語) のテキストを日本語に翻訳。失敗したら原文を返す。"""
    if not _AVAILABLE or not text:
        return text
    if is_japanese(text):
        return text
    try:
        kwargs = {"source": "en-US", "target": "ja-JP"}
        if _MYMEMORY_EMAIL:
            kwargs["email"] = _MYMEMORY_EMAIL
        t = MyMemoryTranslator(**kwargs)
        parts = [t.translate(c) or c for c in _chunks(text, _CHUNK_LIMIT)]
        return "".join(parts)
    except Exception as e:
        logger.warning(f"translation failed: {e}")
        return text


def translate_entry(entry):
    """entry dict の title / summary を破壊的に日本語化する。
    原文の title は title_original に退避 (通知で参考表示できるように)。"""
    if not _AVAILABLE:
        return
    title = entry.get("title", "")
    summary = entry.get("summary", "")
    if not is_japanese(title):
        ja = translate_to_ja(title)
        if ja and ja != title:
            entry["title_original"] = title
            entry["title"] = ja
    if not is_japanese(summary):
        ja = translate_to_ja(summary)
        if ja and ja != summary:
            entry["summary"] = ja
