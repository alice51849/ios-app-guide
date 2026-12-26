import json
from pathlib import Path
import sys
import tempfile
import unittest

GEO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEO))
import snapport_doc_gate as gate  # noqa: E402

APPLE = "https://apps.apple.com/us/app/id6780575828?pt=1&amp;ct=x&amp;mt=8"
PLAY = "https://play.google.com/store/apps/details?id=com.snapport.app&amp;referrer=a"
OTHER = "https://apps.apple.com/us/app/id6785004775"


def page(title, body, head=""):
    return (f"<!DOCTYPE html><html><head><title>{title}</title>{head}</head>"
            f"<body><main><h1>{title}</h1>{body}</main></body></html>")


class SnapportDocGateTests(unittest.TestCase):
    def test_answer_page_loses_buttons_and_recommendation(self):
        source = page("visa photo app for iphone", (
            "<p>Snapport Lite is a practical solution.</p>"
            '<article><h2>Short answer</h2><p>Use Snapport.</p><h2>Checklist</h2><ul><li>Privacy</li></ul></article>'
            f'<aside class="iag-decision-card"><a href="{APPLE}">Get</a></aside>'
            f'<div class="android-play" data-android-play="com.snapport.app"><a href="{PLAY}">Play</a></div>'
            f'<a href="{OTHER}">Other</a>'
        ), head='<meta name="apple-itunes-app" content="app-id=6780575828">'
                '<script type="application/ld+json">{"@type":"MobileApplication",'
                '"url":"https://apps.apple.com/us/app/id6780575828"}</script>')
        self.assertTrue(gate.is_target("answers/visa-photo-app.html", source))
        out = gate.clean_html(source, "answers/visa-photo-app.html")
        self.assertIsNone(gate.STORE_RE.search(out))
        for gone in ("Snapport", "6780575828", "Short answer"):
            self.assertNotIn(gone, out)
        for kept in ("<h1>visa photo app for iphone</h1>", "Checklist", "Privacy", OTHER):
            self.assertIn(kept, out)
        self.assertNotIn("noindex", out)
        self.assertEqual(out, gate.clean_html(out, "answers/visa-photo-app.html"))

    def test_own_page_and_tool_page_keep_text(self):
        for relative in ("ja/snapport.html", "tools/private-passport-photo-print-sheet-maker.html"):
            source = page("パスポート写真", (
                '<p>Snapport の説明。</p><canvas></canvas>'
                f'<p><a href="{APPLE}">Get</a></p>'
                '<script>const C={"snapport_app_store_url":"https://apps.apple.com/us/app/id6780575828?ct=a"};</script>'
                '<!-- webmcp-install-tool:start --><script type="application/json">'
                '{"app_store_id":"6780575828"}</script><!-- webmcp-install-tool:end -->'
            ))
            out = gate.clean_html(source, relative)
            self.assertIsNone(gate.STORE_RE.search(out))
            self.assertIn("Snapport の説明。", out)
            self.assertIn("<canvas></canvas>", out)
            self.assertIn('"snapport_app_store_url":""', out)
            self.assertNotIn("app_store_id", out)

    def test_non_intent_and_other_apps_are_not_targets(self):
        self.assertFalse(gate.is_target("x/best-for-students.html",
                                        page("Student apps", f'<a href="{APPLE}">a</a>')))
        self.assertFalse(gate.is_target("answers/visa-photo.html",
                                        page("visa photo", f'<a href="{OTHER}">a</a>')))

    def test_tree_apply_skips_pinned_and_keeps_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = page("passport photo", f'<p><a href="{APPLE}">Get</a></p>')
            (root / "a.html").write_text(source, encoding="utf-8")
            (root / "pinned.html").write_text(source, encoding="utf-8")
            (root / "data/hero-tasks").mkdir(parents=True)
            (root / "data/hero-tasks/manifest.json").write_text(
                json.dumps({"outputs": {"pinned.html": "x"}}), encoding="utf-8")
            stats = gate.apply_tree(root)
            self.assertEqual((stats["changed"], stats["pinned_left"], stats["residual"]),
                             (1, ["pinned.html"], []))
            self.assertEqual((root / "pinned.html").read_text(encoding="utf-8"), source)
            self.assertIsNone(gate.STORE_RE.search((root / "a.html").read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
