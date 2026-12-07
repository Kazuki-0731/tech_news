import json
import os
import re
from pathlib import Path

import yaml

# tech ニュースでは Windows を対象にしない。PowerShell 由来の windows も正向かない。
_TECH_STACK_IGNORE = {"windows", "powershell"}
_PLATFORM_TERMS = (
    "macos", "mac os", "macbook", "imac", "os x", "osx", "darwin", "ipados",
    "iphone", "ipad", "ios", "apple watch", "android",
    "マックブック", "アイフォン", "アイフォーン", "アイホン", "アイパッド", "アンドロイド",
)
_WINDOWS_TERMS = ("windows", "win32", "win64", "ウィンドウズ")
# 技術ニュースでも、Linux の脆弱性・セキュリティ記事は対象にする。
_LINUX_TERMS = (
    "linux", "ubuntu", "debian", "fedora", "redhat", "red hat", "rhel",
    "centos", "arch linux", "rocky linux", "almalinux", "リナックス",
)
_LINUX_SECURITY_TERMS = (
    "脆弱性", "脆弱", "vulnerability", "cve-", "セキュリティ", "security",
    "深刻", "緊急", "ゼロデイ", "zero-day", "exploit", "rce",
    "権限昇格", "privilege escalation",
)


def term_in_text(text, term):
    """英数字の語は語境界で探す。java が javascript にマッチしないようにする。"""
    term = (term or "").lower()
    if not term:
        return False
    if re.search(r"[a-z0-9]", term):
        pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z])"
        return re.search(pattern, text) is not None
    return term in text

# categoryごとの、ユーザースタックの縛り対象になるキーワード群。
# （filters.yaml の include_keywords のうち「言語・エコシステム・プラットフォーム」名のみ）
_STACK_SCOPED_KEYWORDS = {
    "npm", "node", "nodejs", "javascript", "typescript",
    "python", "pip", "pypi",
    "flutter", "dart", "pub",
    "kotlin", "java", "maven", "gradle", "spring",
    "ruby", "gem", "rubygems", "rails",
    "swift", "cocoapods",
    "bash", "shell", "zsh", "powershell",
    "docker", "container", "kubernetes",
    "android", "ios",
    "chrome", "safari", "firefox",
    "go", "golang", "rust", "cargo",
    "c++", "cpp",
}


def load_user_stack(default_path=None):
    """
    ユーザー技術スタックを読み込む。優先順位:
      1. USER_STACK_JSON 環境変数 (JSON文字列)
      2. USER_STACK_FILE 環境変数 (ファイルパス)
      3. default_path 引数
      4. 未設定 → None (全キーワードマッチ = 従来動作)

    Returns:
        dict | None: {"tech_keywords": [...]} 形式、または None
    """
    env_json = os.environ.get("USER_STACK_JSON")
    if env_json:
        return json.loads(env_json)

    env_file = os.environ.get("USER_STACK_FILE")
    path = Path(env_file) if env_file else default_path
    if path and Path(path).exists():
        with open(path) as f:
            return yaml.safe_load(f) or {}

    return None


class FilterEngine:
    def __init__(self, config_path, user_stack=None):
        with open(config_path) as f:
            self.config = yaml.safe_load(f)

        self.global_filters = self.config.get("global", {})
        self.category_filters = self.config.get("categories", {})
        self.per_feed_filters = self.config.get("per_feed", {})
        self.os_keywords = {k.lower() for k in self.config.get("os_keywords", [])}

        # user_stack: None → 従来動作、dict → 絞り込み有効
        self.user_tech = None
        if user_stack is not None:
            self.user_tech = {k.lower() for k in user_stack.get("tech_keywords", [])}

    def _keyword_allowed_by_stack(self, keyword, category):
        """
        キーワードがユーザースタックで許可されているか判定。
        - user_stack未設定: 常に許可（従来動作）
        - OSキーワード: 常に許可（共通リスク）
        - package/cveカテゴリの言語・エコシステム名: user_tech に含まれていれば許可
        - それ以外（severity/CVE/exploit等のセキュリティ用語）: 常に許可
        """
        if self.user_tech is None:
            return True

        kw_lower = keyword.lower()

        if kw_lower in self.os_keywords:
            return True

        # スタック縛りはpackage/cveカテゴリの技術名キーワードのみ
        if category in ("package", "cve") and kw_lower in _STACK_SCOPED_KEYWORDS:
            return kw_lower in self.user_tech

        return True

    def evaluate(self, entry):
        """
        Returns:
            {
                "passed": bool,
                "priority": int (0-10),
                "matched_keywords": list
            }
        """
        text = f"{entry['title']} {entry['summary']}".lower()
        category = entry.get("category", "")
        feed_name = entry.get("feed_name", "")

        matched_keywords = []
        priority = 5  # デフォルト優先度

        # 除外キーワードチェック
        exclude_keywords = self.global_filters.get("exclude_keywords", [])
        for kw in exclude_keywords:
            if kw.lower() in text:
                return {"passed": False, "priority": 0, "matched_keywords": []}

        # グローバルincludeキーワード
        global_include = self.global_filters.get("include_keywords", [])

        # カテゴリ別フィルタ
        cat_filters = self.category_filters.get(category, {})
        cat_include = cat_filters.get("include_keywords", [])
        cat_priority = cat_filters.get("priority_keywords", [])

        # フィード別フィルタ
        feed_filters = self.per_feed_filters.get(feed_name, {})
        feed_include = feed_filters.get("include_keywords", [])

        # 全キーワードをマージ
        all_include = global_include + cat_include + feed_include

        # マッチング
        security_keywords = ["vulnerability", "security", "cve-", "脆弱性", "セキュリティ",
                            "critical", "high", "severe", "exploit", "rce", "zero-day"]
        has_security_keyword = any(sk in text for sk in security_keywords)

        for kw in all_include:
            if kw.lower() in text:
                # ユーザースタック縛り: 対象外なら無視
                if not self._keyword_allowed_by_stack(kw, category):
                    continue
                # packageカテゴリの場合、言語名だけでなくセキュリティキーワードも必要
                if category == "package":
                    # セキュリティキーワードがない場合はスキップ
                    if not has_security_keyword and kw.lower() in _STACK_SCOPED_KEYWORDS:
                        continue
                matched_keywords.append(kw)

        # 優先キーワードチェック（High/Critical判定）
        feed_priority = feed_filters.get("priority_keywords", [])
        all_priority = cat_priority + feed_priority

        for kw in all_priority:
            if kw.lower() in text:
                priority = 10
                matched_keywords.append(f"[HIGH] {kw}")

        # CVE番号は自動的にパス
        if re.search(r'CVE-\d{4}-\d+', entry['title'], re.IGNORECASE):
            matched_keywords.append("CVE")
            priority = max(priority, 7)

        # High/Criticalキーワードの追加チェック
        high_severity_keywords = ["critical", "high", "severe", "9.", "10.0", "zero-day", "ゼロデイ"]
        for kw in high_severity_keywords:
            if kw in text:
                priority = max(priority, 8)
                if kw not in [k.lower() for k in matched_keywords]:
                    matched_keywords.append(f"severity:{kw}")

        # tech は macOS / Android / iOS、GitHub の技術、Linux のセキュリティ記事を通す。Windows 単体は落とす。
        if category == "tech":
            labels = self._tech_interest(text)
            if not labels:
                return {"passed": False, "priority": 0, "matched_keywords": []}
            for label in labels:
                if label not in matched_keywords:
                    matched_keywords.append(label)

        # security/cveカテゴリもキーワードマッチが必要
        if category in ["security", "cve"] and not matched_keywords:
            # キーワードなしでもCVEやsecurityという単語があれば通過
            if "cve-" in text or "security" in text or "脆弱性" in text:
                matched_keywords.append("category:security")
            else:
                return {"passed": False, "priority": 0, "matched_keywords": []}

        # ユーザースタック縛り: package/cveカテゴリは技術キーワード or OSキーワードのマッチが必須
        # （技術特定できないCVE/criticalだけのエントリを落とす）
        if self.user_tech is not None and category in ("package", "cve"):
            if not self._has_tech_or_os_match(matched_keywords, text):
                return {"passed": False, "priority": 0, "matched_keywords": []}

        passed = len(matched_keywords) > 0

        return {
            "passed": passed,
            "priority": priority,
            "matched_keywords": matched_keywords
        }

    def _has_tech_or_os_match(self, matched_keywords, text):
        """matched_keywords または本文中に、ユーザー技術スタックまたはOSキーワードが含まれるか"""
        # matched_keywords からセキュリティ系プレフィックスを除去して正規化
        normalized = set()
        for kw in matched_keywords:
            k = str(kw).lower()
            for prefix in ("[high] ", "severity:", "category:"):
                if k.startswith(prefix):
                    k = k[len(prefix):]
            normalized.add(k.strip())

        for kw in normalized:
            if kw in self.user_tech or kw in self.os_keywords:
                return True

        # matched_keywords にはなくても、本文中にユーザー技術/OSキーワードがあれば通す
        # （例: "critical RCE" だけがマッチしても本文に "python" があれば技術特定済み）
        for kw in self.user_tech:
            if term_in_text(text, kw):
                return True
        for kw in self.os_keywords:
            if term_in_text(text, kw):
                return True

        return False

    def _is_linux_security(self, text):
        if not any(term_in_text(text, term) for term in _LINUX_TERMS):
            return False
        return any(term_in_text(text, term) for term in _LINUX_SECURITY_TERMS)

    def _tech_interest(self, text):
        """対象なら見出し用ラベル、対象外なら空。Windows だけでプラットフォームが無い記事は対象外。"""
        platforms = [term for term in _PLATFORM_TERMS if term_in_text(text, term)]
        linux_security = self._is_linux_security(text)
        stack = []
        if self.user_tech is not None:
            for kw in sorted(self.user_tech):
                if kw in _TECH_STACK_IGNORE:
                    continue
                if term_in_text(text, kw):
                    stack.append(kw)
        if any(term_in_text(text, term) for term in _WINDOWS_TERMS):
            if not platforms and not linux_security:
                return []
        if not platforms and not stack and not linux_security:
            return []
        labels = []
        if platforms:
            labels.append(f"platform:{platforms[0]}")
        if linux_security:
            labels.append("linux:security")
        labels.extend(stack[:5])
        return labels
