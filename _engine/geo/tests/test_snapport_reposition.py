import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

GEO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEO))
import snapport_doc_gate as gate  # noqa: E402
import snapport_reposition as repo  # noqa: E402

CONTENT = json.loads(repo.CONTENT.read_text(encoding="utf-8"))
APPLE = "https://apps.apple.com/jp/app/id6792856304?pt=1&amp;ct=x&amp;mt=8"
PLAY = "https://play.google.com/store/apps/details?id=com.alice51849.SnapportLite&amp;referrer=a"


def lang_page(download):
    return ('<!DOCTYPE html>\n<html lang="ja"><head><title>Snapport Lite: パスポート</title>'
            '<link rel="canonical" href="https://open.cait518.cc/ios-app-guide/ja/snapportlite.html">'
            '</head><body><p class="first-party-disclosure">開示</p><main>'
            '<h1>Snapport Lite: パスポート</h1><p>ビザ写真</p><h2>価格</h2>\n<p>買い切り。</p>\n'
            f'<h2>ダウンロード</h2>\n{download}\n'
            '<p class="publisher-disclosure">発行者</p></main></body></html>')


BUTTON = (f'<p><a href="{APPLE}">App Store で Snapport Lite: パスポート を入手</a></p>'
          f'<p class="android-play"><a href="{PLAY}">Google Play</a></p>')


class ContentTests(unittest.TestCase):
    def test_fifty_locales_without_document_words_or_trial_claims(self):
        for key in repo.APPS:
            self.assertEqual(50, len(CONTENT[key]))
            for locale, copy in CONTENT[key].items():
                lines = [copy["tagline"], *copy["price_items"]]
                for section in copy["sections"]:
                    lines += [section["heading"], *section["items"]]
                self.assertEqual(5 if key == "snapport" else 4, len(copy["sections"]), locale)
                for line in lines:
                    self.assertFalse(repo.has_intent(line), (key, locale, line))
                    self.assertIsNone(re.search(r"free trial|try free|免費試用|免费试用", line, re.I),
                                      (key, locale, line))


    def test_lite_matches_1_0_10_without_removed_features(self):
        live = json.loads((GEO.parent / "data" / "snapportlite_live_desc.json")
                          .read_text(encoding="utf-8")) if (GEO.parent / "data" /
                          "snapportlite_live_desc.json").is_file() else None
        for locale, copy in CONTENT["snapportlite"].items():
            items = [item for section in copy["sections"] for item in section["items"]]
            self.assertEqual(7, len(items), locale)
            self.assertEqual(2, len(copy["price_items"]), locale)
            if live:  # 快照只在 00;指南站鏡像沒有。
                for line in items + copy["price_items"]:
                    self.assertIn(line, live["locales"][locale]["description"], locale)

    def test_no_apple_only_proper_nouns(self):
        banned = re.compile(r"Apple|Vision\b|iPhone|iPad|\biOS\b|Face ID|iCloud|AirDrop|Core ML|"
                            r"অ্যাপল|ಆಪಲ್|アップル|애플|苹果|蘋果")
        for key in repo.APPS:
            for locale, copy in CONTENT[key].items():
                lines = [copy["tagline"], *copy["price_items"]]
                for section in copy["sections"]:
                    lines += [section["heading"], *section["items"]]
                for line in lines:
                    self.assertIsNone(banned.search(line), (key, locale, line))


class ApplyTests(unittest.TestCase):
    def run_tree(self, download):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ja/stories").mkdir(parents=True)
            (root / "ja/snapportlite.html").write_text(lang_page(download), encoding="utf-8")
            (root / "ja/stories/snapportlite.html").write_text(lang_page(download), encoding="utf-8")
            first = repo.apply_tree(root, CONTENT)
            self.assertEqual(lang_page(download),
                             (root / "ja/stories/snapportlite.html").read_text(encoding="utf-8"))
            out = (root / "ja/snapportlite.html").read_text(encoding="utf-8")
            second = repo.apply_tree(root, CONTENT)
            (root / "ja/stories/snapportlite.html").unlink()
            gate_stats = gate.apply_tree(root)
            self.assertEqual(out, (root / "ja/snapportlite.html").read_text(encoding="utf-8"))
            return first, second, gate_stats, out

    def test_rewrite_keeps_buttons_past_the_gate_and_is_idempotent(self):
        first, second, gate_stats, out = self.run_tree(BUTTON)
        self.assertEqual((1, []), (first["changed"], first["failed"]))
        self.assertEqual((0, 1), (second["changed"], second["unchanged"]))
        self.assertEqual(0, gate_stats["targets"])
        import portfolio_app_catalog_api as catalog
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "p.html"
            page.write_text(out, encoding="utf-8")
            self.assertEqual("Snapport Lite", catalog._search_terms(page)[0])
            self.assertTrue(catalog._localized_summary(page, "6792856304"))
        for kept in (repo.PLATFORM_NOTE, APPLE, PLAY, "<h1>Snapport Lite</h1>", "買い切り。", "開示", "発行者",
                     'content="1"', "App Store で Snapport Lite を入手"):
            self.assertIn(kept, out)
        for gone in ("パスポート", "ビザ"):
            self.assertNotIn(gone, out)

    def test_paid_page_is_left_to_the_generators(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ja").mkdir()
            (root / "ja/snapport.html").write_text(lang_page(BUTTON), encoding="utf-8")
            self.assertEqual({"changed": 0, "unchanged": 0, "failed": []}, repo.apply_tree(root, CONTENT))
            self.assertEqual(lang_page(BUTTON), (root / "ja/snapport.html").read_text(encoding="utf-8"))

    def test_market_without_app_store_keeps_notice_and_gets_no_button(self):
        first, _, _, out = self.run_tree('<p class="market-availability">Not available.</p>')
        self.assertEqual([], first["failed"])
        self.assertIn("Not available.", out)
        self.assertNotIn("apps.apple.com", out)

    def test_unreadable_source_page_is_left_for_the_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ja").mkdir()
            source = f'<html><body><a href="{APPLE}">get</a></body></html>'
            (root / "ja/snapportlite.html").write_text(source, encoding="utf-8")
            stats = repo.apply_tree(root, CONTENT)
            self.assertTrue(stats["failed"])
            self.assertEqual(source, (root / "ja/snapportlite.html").read_text(encoding="utf-8"))
            self.assertEqual(1, gate.apply_tree(root)["changed"])


if __name__ == "__main__":
    unittest.main()
