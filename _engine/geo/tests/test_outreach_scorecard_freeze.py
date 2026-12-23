"""（b′）停增網址凍結時的完整度閘門豁免：只豁免凍結家族，coverage_score 不變（審核員 12-22 必改 5）。"""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "geo"))
import live_app_manifest as manifest
import outreach_scorecard as scorecard


THREE_LANGUAGES = ("en", "ja", "zh-Hant")


class OutreachFreezeGateTests(unittest.TestCase):
    """真的 git 站台：三款舊款頁面齊全，新款只有不受凍結的項目。"""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.pages = root / "site"
        self.pages.mkdir()
        self.flag = root / "flag.json"
        self.set_flag(True)
        apps = manifest.canonical_manifest()["apps"]
        self.keys = sorted(apps)[:6]
        self.document = manifest.create_manifest(apps)
        self.languages = {key: THREE_LANGUAGES for key in apps}
        self.manifest_path = root / "manifest.json"
        self.manifest_path.write_text(json.dumps(self.document), encoding="utf-8")
        for target, name, value in (
            (scorecard, "APPS", apps),
            (scorecard, "PAGES", str(self.pages)),
            (scorecard, "REPORTS", str(root / "reports")),
            (scorecard, "JSON_OUT", str(root / "reports" / "report.json")),
            (scorecard, "MD_OUT", str(root / "reports" / "report.md")),
            (scorecard.new_url_freeze, "FLAG_PATH", self.flag),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(scorecard, "_social_posts", side_effect=lambda _keys: [
            {"app": apps[key]["app_id"], "lang": language}
            for key, languages in self.languages.items() for language in languages
        ])
        patch.start()
        self.addCleanup(patch.stop)
        self.apps = apps
        self.write("apps/index.html")

    def set_flag(self, frozen):
        self.flag.write_text(json.dumps({"freeze_new_urls": frozen}), encoding="utf-8")

    def write(self, relative):
        path = self.pages / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<p>page</p>", encoding="utf-8")
        return path

    def family(self, key):
        return [
            f"hubs/{key}.html", f"guides/{key}.html", f"stories/{key}.html",
            f"alternatives/{key}-a.html", f"alternatives/{key}-b.html",
            *(f"answers/{slug}.html" for slug in scorecard._planned_answer_slugs(key)),
        ]

    def site(self, *new_keys, commit=True):
        for key in self.apps:
            self.write(f"en-US/{key}.html")
            if key not in new_keys:
                for relative in self.family(key):
                    self.write(relative)
        if commit:
            for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "base")):
                subprocess.run(
                    ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                    cwd=self.pages, check=True, capture_output=True,
                )

    def gate(self):
        stderr = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
            code = scorecard.main(["--manifest", str(self.manifest_path), "--require-complete"])
        report = json.loads(Path(scorecard.JSON_OUT).read_text(encoding="utf-8"))
        return code, stderr.getvalue(), {row["key"]: row for row in report["rows"]}, report

    def test_frozen_new_app_passes_and_coverage_score_stays_factual(self):
        new = self.keys[0]
        self.site(new)
        code, stderr, rows, report = self.gate()
        self.assertEqual(0, code, stderr)
        self.assertIn(new, stderr)
        self.assertEqual(0.35, rows[new]["coverage_score"])
        self.assertEqual(1.0, rows[new]["gate_score"])
        self.assertEqual([new], report["frozen_k1"])
        for key, row in rows.items():
            if key != new:
                self.assertFalse(row["frozen_k1"])
                self.assertEqual(row["coverage_score"], row["gate_score"])
                self.assertEqual(1.0, row["coverage_score"])

    def test_working_tree_only_guide_does_not_change_the_result(self):
        new = self.keys[0]
        self.site(new)
        self.write(f"guides/{new}.html")
        code, _, rows, _ = self.gate()
        self.assertEqual(0, code)
        self.assertEqual(0.4, rows[new]["coverage_score"])
        self.assertTrue(rows[new]["frozen_k1"])

    def test_established_app_missing_one_page_still_fails(self):
        old = self.keys[1]
        self.site(self.keys[0])
        for relative in (f"hubs/{old}.html", f"stories/{old}.html", f"guides/{old}.html"):
            with self.subTest(page=relative):
                (self.pages / relative).unlink()  # HEAD 曾有、工作樹掉了
                code, stderr, rows, _ = self.gate()
                self.assertEqual(1, code)
                self.assertIn(f"{old}=", stderr.splitlines()[-1])
                self.assertFalse(rows[old]["frozen_k1"])
                self.write(relative)

    def test_all_tracked_pages_deleted_is_not_a_frozen_app(self):
        old = self.keys[1]
        self.site()
        for relative in self.family(old):
            (self.pages / relative).unlink()
        code, _, rows, _ = self.gate()
        self.assertEqual(1, code)
        self.assertFalse(rows[old]["frozen_k1"])

    def test_one_tracked_page_of_any_family_or_locale_removes_the_exemption(self):
        new = self.keys[0]
        slug = sorted(scorecard._planned_answer_slugs(new))[0]
        for relative in (f"hubs/{new}.html", f"ja/hubs/{new}.html", f"stories/{new}.html",
                         f"guides/{new}.html", f"alternatives/{new}-x.html",
                         f"answers/{slug}.html"):
            probe = scorecard._frozen_family_probe(new)
            with self.subTest(page=relative):
                self.assertTrue(any(pattern.fullmatch(relative) for pattern in probe))
        self.write(f"ja/hubs/{new}.html")
        self.site(new)
        code, _, rows, _ = self.gate()
        self.assertEqual(1, code)
        self.assertFalse(rows[new]["frozen_k1"])

    def test_flag_off_restores_the_full_gate(self):
        self.site(self.keys[0])
        self.set_flag(False)
        code, stderr, rows, _ = self.gate()
        self.assertEqual(1, code)
        self.assertIn(f"{self.keys[0]}=35.0%", stderr)
        self.assertFalse(rows[self.keys[0]]["frozen_k1"])

    def test_site_outside_a_git_root_is_not_exempt(self):
        self.site(self.keys[0], commit=False)
        self.assertEqual(1, self.gate()[0])

    def test_limit_two_and_over_the_limit_fails_for_all(self):
        self.assertEqual(2, scorecard.FROZEN_K1_LIMIT)
        self.site(*self.keys[:3])
        code, stderr, _, report = self.gate()
        self.assertEqual(1, code)
        self.assertEqual([], report["frozen_k1"])
        for key in self.keys[:3]:
            self.assertIn(f"{key}=35.0%", stderr)

    def test_two_new_apps_are_within_the_limit(self):
        self.site(*self.keys[:2])
        code, _, _, report = self.gate()
        self.assertEqual(0, code)
        self.assertEqual(self.keys[:2], report["frozen_k1"])

    def test_social_languages_english_page_and_catalog_are_never_exempt(self):
        new = self.keys[0]
        self.site(new)
        self.languages[new] = THREE_LANGUAGES[:2]
        code, stderr, rows, _ = self.gate()
        self.assertEqual(1, code)
        self.assertTrue(rows[new]["frozen_k1"])
        self.assertIn(f"{new}=81.0%", stderr)
        self.languages[new] = THREE_LANGUAGES
        for relative in (f"en-US/{new}.html", "apps/index.html"):
            with self.subTest(page=relative):
                (self.pages / relative).unlink()
                self.assertEqual(1, self.gate()[0])
                self.write(relative)
        self.assertEqual(0, self.gate()[0])


if __name__ == "__main__":
    unittest.main()
