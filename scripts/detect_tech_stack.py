#!/usr/bin/env python3
"""
GitHubユーザーのリポジトリを解析して利用技術を検出し、config/user_stack.yaml を生成する。

依存: gh コマンドが認証済みであること (`gh auth status`)

Usage:
    python3 scripts/detect_tech_stack.py --user YOUR_GITHUB_USER
    python3 scripts/detect_tech_stack.py --user someone --output /tmp/stack.yaml
    python3 scripts/detect_tech_stack.py --user someone --dry-run        # 標準出力のみ
    python3 scripts/detect_tech_stack.py --user someone --include go,rust  # 検出結果に追加
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

# GitHub Linguist 言語名 → セキュリティフィードでマッチさせたいキーワード群
LANG_TO_KEYWORDS = {
    "Python":       ["python", "pip", "pypi"],
    "JavaScript":   ["javascript", "node", "nodejs", "npm"],
    "TypeScript":   ["typescript", "node", "nodejs", "npm"],
    "Dart":         ["dart", "flutter", "pub"],
    "Kotlin":       ["kotlin", "java", "android", "gradle"],
    "Java":         ["java", "maven", "gradle", "spring"],
    "Ruby":         ["ruby", "gem", "rubygems", "rails"],
    "Swift":        ["swift", "cocoapods", "ios"],
    "Go":           ["go", "golang"],
    "Rust":         ["rust", "cargo"],
    "C++":          ["c++", "cpp"],
    # "c" の1文字は本文のどこにでもマッチするので入れない。
    "C":            [],
    "C#":           ["csharp", "dotnet"],
    "Objective-C":  ["objective-c", "ios"],
    "Vue":          ["vue", "javascript"],
    "Jupyter Notebook": ["python", "jupyter"],
    "Shell":        ["bash", "shell", "zsh"],
    # Windows 自体は tech ニュースの対象外。PowerShell 名だけ残す。
    "PowerShell":   ["powershell"],
    "Dockerfile":   ["docker", "container"],
    "HCL":          [],  # Terraform — no direct security feed
    "HTML":         [],
    "CSS":          [],
    "Makefile":     [],
    "Vim Script":   [],
}


def run_gh(*args):
    result = subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def fetch_repos(user, limit):
    out = run_gh(
        "repo", "list", user,
        "--limit", str(limit),
        "--json", "name,primaryLanguage,languages",
    )
    return json.loads(out)


def detect_keywords(repos):
    """
    Returns:
        keywords: set[str]
        lang_counts: dict[str, int]  # 言語→検出リポ数
        unmapped: set[str]           # LANG_TO_KEYWORDS に載っていない言語
    """
    keywords = set()
    lang_counts = {}
    unmapped = set()

    for repo in repos:
        seen_langs = set()
        pl = repo.get("primaryLanguage") or {}
        pl_name = pl.get("name") or (pl.get("node") or {}).get("name")
        if pl_name:
            seen_langs.add(pl_name)
        for lang_entry in repo.get("languages") or []:
            entry = lang_entry or {}
            name = entry.get("name") or (entry.get("node") or {}).get("name")
            if name:
                seen_langs.add(name)

        for lang in seen_langs:
            lang_counts[lang] = lang_counts.get(lang, 0) + 1
            if lang in LANG_TO_KEYWORDS:
                keywords.update(LANG_TO_KEYWORDS[lang])
            else:
                unmapped.add(lang)

    return keywords, lang_counts, unmapped


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user", required=True, help="GitHub username or org")
    ap.add_argument("--output", default=None,
                    help="出力ファイル (デフォルト: config/user_stack.yaml)")
    ap.add_argument("--limit", type=int, default=200, help="取得リポジトリ数上限 (default: 200)")
    ap.add_argument("--include", default="",
                    help="カンマ区切りで追加キーワードを強制追加 (例: go,rust)")
    ap.add_argument("--exclude", default="",
                    help="カンマ区切りで検出結果から除外するキーワード")
    ap.add_argument("--dry-run", action="store_true", help="ファイル書き込みせず標準出力のみ")
    args = ap.parse_args()

    print(f"Fetching repos for '{args.user}' (limit={args.limit})...", file=sys.stderr)
    repos = fetch_repos(args.user, args.limit)
    print(f"  → {len(repos)} repos", file=sys.stderr)

    keywords, lang_counts, unmapped = detect_keywords(repos)

    # --include / --exclude 反映
    for kw in filter(None, (s.strip().lower() for s in args.include.split(","))):
        keywords.add(kw)
    for kw in filter(None, (s.strip().lower() for s in args.exclude.split(","))):
        keywords.discard(kw)

    print("", file=sys.stderr)
    print("検出言語（repo数）:", file=sys.stderr)
    for lang, n in sorted(lang_counts.items(), key=lambda x: -x[1]):
        marker = "" if lang in LANG_TO_KEYWORDS else "  (未対応 — --include で手動追加可)"
        print(f"  {lang:<15} {n:>3}{marker}", file=sys.stderr)
    if unmapped:
        print(f"\n未マッピング言語: {', '.join(sorted(unmapped))}", file=sys.stderr)

    sorted_keywords = sorted(keywords)
    yaml_body = (
        "# scripts/detect_tech_stack.py が自動生成。手動編集可。\n"
        f"# 対象ユーザー: {args.user} ({len(repos)} repos)\n"
        f"# 検出言語: {', '.join(sorted(lang_counts.keys()))}\n"
        "#\n"
        "# OSの脆弱性 (Linux/macOS/Windows) は filters.yaml の os_keywords で常時配信。\n"
        "\n"
        "tech_keywords:\n"
        + "\n".join(f"  - {kw}" for kw in sorted_keywords)
        + "\n"
    )

    print("", file=sys.stderr)
    print(f"生成キーワード ({len(sorted_keywords)}個): {', '.join(sorted_keywords)}", file=sys.stderr)

    if args.dry_run:
        print("\n--- generated YAML ---", file=sys.stderr)
        print(yaml_body)
        return

    if args.output:
        out_path = Path(args.output)
    else:
        out_path = Path(__file__).parent.parent / "config" / "user_stack.yaml"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(yaml_body, encoding="utf-8")
    print(f"\n書き込み完了: {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
