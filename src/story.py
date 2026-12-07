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
_DICE_THRESHOLD = 0.72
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


def same_story(left_title, right_title):
    """見出しが同じ、片方がもう片方を含む、または二字の重なりが大きい。"""
    left = title_key(left_title)
    right = title_key(right_title)
    if not left or not right:
        return False
    if left == right:
        return True
    short, long = (left, right) if len(left) <= len(right) else (right, left)
    if len(short) >= 12 and short in long:
        return True
    left_grams = _bigrams(left)
    right_grams = _bigrams(right)
    if not left_grams or not right_grams:
        return False
    overlap = sum((Counter(left_grams) & Counter(right_grams)).values())
    dice = 2 * overlap / (len(left_grams) + len(right_grams))
    return dice >= _DICE_THRESHOLD
