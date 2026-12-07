import unittest
from pathlib import Path

from filter_engine import FilterEngine


ROOT = Path(__file__).resolve().parents[1]
STACK = {
    "tech_keywords": ["python", "java", "javascript", "kotlin", "swift", "go", "vue", "windows"],
}


def _entry(title, category="tech", summary=""):
    return {
        "title": title,
        "summary": summary,
        "category": category,
        "feed_name": "CNET Japan",
    }


class TechCategoryTests(unittest.TestCase):
    def setUp(self):
        self.engine = FilterEngine(ROOT / "config" / "filters.yaml", user_stack=STACK)
        self.platform_only = FilterEngine(ROOT / "config" / "filters.yaml", user_stack=None)

    def test_generic_tech_article_is_out_of_scope(self):
        result = self.engine.evaluate(_entry("新しいノートPCを発表", summary="薄型のモデルが店頭に並ぶ"))
        self.assertFalse(result["passed"])

    def test_macos_and_mobile_platforms_pass(self):
        for title in ("新しいMacBook Proを発表", "Android 16の正式版", "iPhone向けの新しいAPI"):
            result = self.platform_only.evaluate(_entry(title))
            self.assertTrue(result["passed"], title)

    def test_windows_is_excluded_even_with_stack_keyword(self):
        result = self.engine.evaluate(_entry("Windows 11向けのPython更新"))
        self.assertFalse(result["passed"])

    def test_windows_with_mac_stays(self):
        result = self.engine.evaluate(_entry("MacとWindowsの比較ではなくMacBook Proの話", summary="macOS向け"))
        self.assertTrue(result["passed"])

    def test_github_stack_passes_and_java_does_not_match_javascript(self):
        self.assertTrue(self.engine.evaluate(_entry("Python 3.13を公開"))["passed"])
        self.assertTrue(self.engine.evaluate(_entry("Vue 3.5の新しいAPI"))["passed"])
        self.assertTrue(self.engine.evaluate(_entry("JavaScriptの新しい構文"))["passed"])
        java_only = FilterEngine(
            ROOT / "config" / "filters.yaml",
            user_stack={"tech_keywords": ["java"]},
        )
        self.assertFalse(java_only.evaluate(_entry("JavaScriptの新しい構文"))["passed"])
        self.assertTrue(java_only.evaluate(_entry("Java 24を公開"))["passed"])

    def test_linux_security_passes_and_linux_release_does_not(self):
        self.assertTrue(self.platform_only.evaluate(_entry("Linuxカーネルに重大な脆弱性"))["passed"])
        self.assertTrue(self.platform_only.evaluate(_entry(
            "Ubuntuの権限昇格を許すsecurity update",
            summary="CVE-2026-2000",
        ))["passed"])
        self.assertFalse(self.platform_only.evaluate(_entry("Ubuntu 26.04 LTSを公開"))["passed"])

    def test_ads_still_drop(self):
        result = self.engine.evaluate(_entry("広告 Pythonの新しいサービス"))
        self.assertFalse(result["passed"])

    def test_security_windows_is_unchanged(self):
        result = self.engine.evaluate(_entry(
            "Windows 11 の脆弱性 CVE-2026-1000",
            category="security",
            summary="critical vulnerability",
        ))
        self.assertTrue(result["passed"])


if __name__ == "__main__":
    unittest.main()
