"""K1 停新增網址：aeo_answers_i18n 源頭不寫新在地化答案頁，既有頁照常更新。"""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

GEO = Path(__file__).resolve().parents[1]
if str(GEO) not in sys.path:
    sys.path.insert(0, str(GEO))

import aeo_answers_i18n  # noqa: E402
import new_url_freeze  # noqa: E402


class I18nNewUrlFreezeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.pages = root / "site"
        self.trans = root / "trans"
        self.trans.mkdir()
        (self.pages / "answers").mkdir(parents=True)
        (self.pages / "en-GB" / "answers").mkdir(parents=True)
        (self.pages / "answers" / "q.html").write_text(
            "<html><head><title>Question</title></head><body><p>Body</p></body></html>",
            encoding="utf-8",
        )
        self.existing = self.pages / "en-GB" / "answers" / "q.html"
        self.existing.write_text("old", encoding="utf-8")
        self.new = self.pages / "ja" / "answers" / "q.html"
        self.sitemap = mock.Mock()
        new_url_freeze.reset_listing_cache()

    def tearDown(self):
        new_url_freeze.reset_listing_cache()
        self.tmp.cleanup()

    def commit(self):
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "init", "-q"], cwd=self.pages, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.pages, check=True)
        subprocess.run([*git, "commit", "-qm", "base"], cwd=self.pages, check=True)

    def run_main(self, frozen: bool, *extra: str) -> dict:
        argv = ["aeo_answers_i18n.py", "q", "--trans", str(self.trans),
                "--langs", "en-GB,ja", "--allow-partial", *extra]
        out = io.StringIO()
        with mock.patch.object(aeo_answers_i18n, "ROOT", self.pages), \
                mock.patch.object(aeo_answers_i18n, "ANSWERS", self.pages / "answers"), \
                mock.patch.object(aeo_answers_i18n, "require_translation_quality"), \
                mock.patch.object(aeo_answers_i18n, "render_localized",
                                  side_effect=lambda s, lang, *a, **k: f"new {lang}"), \
                mock.patch.object(new_url_freeze, "is_frozen", return_value=frozen), \
                mock.patch.dict(sys.modules, {"aeo_answers": types.SimpleNamespace(
                    write_sitemap=self.sitemap)}), \
                mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(aeo_answers_i18n.main(), 0)
        return json.loads(out.getvalue().strip().splitlines()[-1])

    def test_frozen_new_page_not_written_and_not_counted(self):
        self.commit()
        summary = self.run_main(True)
        self.assertEqual(summary, {"created": 0, "skipped": 2, "failed": 0})
        self.assertFalse(self.new.exists())
        self.assertEqual(self.existing.read_text(encoding="utf-8"), "old")
        self.assertEqual(new_url_freeze.untracked_url_files(self.pages), [])
        # 擋下也照跑共用刷新（既有頁 hreflang／答案網站地圖）
        self.sitemap.assert_called_once_with()

    def test_frozen_existing_page_still_updates(self):
        self.commit()
        summary = self.run_main(True, "--force")
        self.assertEqual(summary["created"], 1)
        self.assertEqual(self.existing.read_text(encoding="utf-8").split("\n")[0], "new en-GB")
        self.assertFalse(self.new.exists())

    def test_freeze_off_writes_new_page(self):
        self.commit()
        summary = self.run_main(False)
        self.assertEqual(summary["created"], 1)
        self.assertTrue(self.new.exists())

    def test_non_git_site_is_not_judged(self):
        summary = self.run_main(True)
        self.assertEqual(summary["created"], 1)
        self.assertTrue(self.new.exists())


if __name__ == "__main__":
    unittest.main()
