"""同じニュースかどうかを、URL と見出しから判断する。"""
import re
import unicodedata
from collections import Counter
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_DROP_QUERY = {
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "utm_id",
    "ncid", "ref", "fbclid", "gclid", "mc_cid", "mc_eid", "spm", "ocid",
}
# 見出しの重なりがこの値以上なら、別サイトの同じ記事とみなす。
# 別件の直近記事は 0.47 前後で、言い換えた同一ニュースは 0.70 前後だった。
_DICE_THRESHOLD = 0.66
# 見出しが少し弱いときは、本文の重なりでも同一ニュースとみなす。
# 見出し 0.40 未満は、本文が近くても別件（修正情報の定型文など）とみなす。
_TITLE_SUPPORT = 0.40
_SUMMARY_SUPPORT = 0.55
_PUNCT_RE = re.compile(r"[^\w]+", re.UNICODE)


def title_key(title):
    text = unicodedata.normalize("NFKC", title or "").lower()
    return _PUNCT_RE.sub("", text)


def canonical_link(url):
    if not url:
        return ""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _DROP_QUERY
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def _bigrams(text):
    if len(text) < 2:
        return []
    return [text[i:i + 2] for i in range(len(text) - 1)]


def _dice(left, right):
    left_grams = _bigrams(left)
    right_grams = _bigrams(right)
    if not left_grams or not right_grams:
        return 0.0
    overlap = sum((Counter(left_grams) & Counter(right_grams)).values())
    return 2 * overlap / (len(left_grams) + len(right_grams))


def same_story(left_title, right_title, left_summary="", right_summary=""):
    """見出しが同じ、片方がもう片方を含む、または二字の重なりが大きい。

    見出しだけでは言い換えに届かないときは、本文の重なりも見る。
    """
    left = title_key(left_title)
    right = title_key(right_title)
    if not left or not right:
        return False
    if left == right:
        return True
    short, long = (left, right) if len(left) <= len(right) else (right, left)
    if len(short) >= 12 and short in long:
        return True
    title_dice = _dice(left, right)
    if title_dice >= _DICE_THRESHOLD:
        return True
    if title_dice < _TITLE_SUPPORT:
        return False
    return _dice(title_key(left_summary), title_key(right_summary)) >= _SUMMARY_SUPPORT
