"""K1 源頭擋：凍結時指南頁產生器不寫 HEAD 沒有的 guides/<key>.html；既有頁與解凍後照舊。"""
from __future__ import annotations

from contextlib import ExitStack, redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

GEO = Path(__file__).resolve().parents[1]
if str(GEO) not in sys.path:
    sys.path.insert(0, str(GEO))

import aeo_guide  # noqa: E402
import ensure_live_guides  # noqa: E402
import new_url_freeze  # noqa: E402


class FrozenGuideSourceTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.pages = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.guides = self.pages / "guides"
        self.guides.mkdir()
        (self.guides / "tracked.html").write_text("tracked", encoding="utf-8")
        for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "base")):
            subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                cwd=self.pages, check=True, capture_output=True,
            )
        (self.guides / "tracked.html").unlink()
        apps = {key: {"name": key} for key in ("tracked", "brandnew")}
        for module in (aeo_guide, ensure_live_guides):
            for name, value in (("GUIDES", str(self.guides)), ("PAGES", str(self.pages)), ("APPS", apps)):
                self.stack.enter_context(mock.patch.object(module, name, value))
            self.stack.enter_context(mock.patch.object(module, "live_app_keys", return_value=set(apps)))
            self.stack.enter_context(mock.patch.object(module, "render", return_value="guide"))
            self.stack.enter_context(mock.patch.object(module, "write_sitemap"))
        self.stack.enter_context(mock.patch.object(ensure_live_guides, "CURATED_CONTENT", {key: {} for key in apps}))
        self.stack.enter_context(mock.patch.object(ensure_live_guides, "fallback_content", return_value={}))
        self.stack.enter_context(mock.patch.object(ensure_live_guides, "reconcile_hreflang"))
        self.stack.enter_context(mock.patch.object(aeo_guide, "deterministic_content", return_value={}))
        self.stack.enter_context(mock.patch.object(sys, "argv", ["aeo_guide.py", "--missing"]))
        new_url_freeze.reset_listing_cache()
        self.addCleanup(new_url_freeze.reset_listing_cache)

    def written(self, run, frozen):
        state = (frozen, new_url_freeze._head_tracked(self.pages) if frozen else None, frozenset())
        output = io.StringIO()
        with (
            mock.patch.object(new_url_freeze, "_listing_state", return_value=state),
            mock.patch.object(new_url_freeze, "is_frozen", return_value=frozen),
            redirect_stdout(output),
        ):
            run()
        return sorted(path.name for path in self.guides.iterdir()), output.getvalue()

    def test_new_guides_are_not_written_while_frozen(self):
        for run in (aeo_guide.main, ensure_live_guides.ensure_live_guides):
            with self.subTest(generator=run.__module__):
                names, output = self.written(run, True)
                self.assertEqual(["tracked.html"], names)  # HEAD 有的頁照樣補回
                self.assertIn("FROZEN guides/brandnew", output)
                (self.guides / "tracked.html").unlink()

    def test_unfrozen_site_still_creates_missing_guides(self):
        for run in (aeo_guide.main, ensure_live_guides.ensure_live_guides):
            with self.subTest(generator=run.__module__):
                names, _ = self.written(run, False)
                self.assertEqual(["brandnew.html", "tracked.html"], names)
                for path in self.guides.iterdir():
                    path.unlink()


if __name__ == "__main__":
    unittest.main()
