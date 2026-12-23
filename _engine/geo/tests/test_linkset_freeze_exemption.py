"""替代路 A：停增網址凍結期間，凍結豁免款的 Linkset 項改用既有 en-US 錨點（審核員 12-22 21:5x）。"""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

GEO = Path(__file__).resolve().parents[1]
if str(GEO) not in sys.path:
    sys.path.insert(0, str(GEO))

import gen_linkset  # noqa: E402
import new_url_freeze  # noqa: E402
import outreach_scorecard  # noqa: E402

SITE = gen_linkset.SITE
OLD, NEW, SECOND, THIRD = "lumibopomofo", "keymochi", "kumo", "shotinbox"
LOCALES = ("en-US", "ja", "zh-Hant")


class LinksetFreezeExemptionTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.pages = Path(scratch.name) / "site"
        self.flag = Path(scratch.name) / "flag.json"
        self.launch = Path(scratch.name) / "launch.json"
        self.launch.write_text('{"apps": []}', encoding="utf-8")
        self.set_flag(True)
        # listable_live_keys 走預設旗標與 14 天名單：測試不得受真實旗標或日期影響。
        state = new_url_freeze._listing_state
        for name, value in (
            ("FLAG_PATH", self.flag),
            ("new_app_keys", lambda *_args, **_kwargs: set()),
            ("_listing_state", lambda pages, today, _flag, _launch: state(
                pages, today, self.flag, self.launch)),
        ):
            patch = mock.patch.object(new_url_freeze, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        new_url_freeze.reset_listing_cache()
        self.addCleanup(new_url_freeze.reset_listing_cache)

        self.write("index.html", self.head("index.html"))
        for relative in ("feed.xml", "rss.xml", "feed.json", "llms-full.txt", "apps/index.html"):
            self.write(relative)
        self.full(OLD)

    def set_flag(self, frozen):
        self.flag.write_text(json.dumps({"freeze_new_urls": frozen}), encoding="utf-8")

    def write(self, relative, text="x"):
        path = self.pages / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def head(self, relative, alternates=()):
        links = "".join(
            f'<link rel="alternate" hreflang="{language}" href="{SITE}/{target}">'
            for language, target in alternates
        )
        return f'<head><link rel="canonical" href="{SITE}/{relative}">{links}</head>'

    def full(self, key):
        guide = f"guides/{key}.html"
        self.write(guide, self.head(guide, [("en", guide), ("x-default", guide)]))
        self.write(f"hubs/{key}.html")
        self.write(f"stories/img/{key}-poster.jpg")
        self.write(
            f"stories/{key}.html",
            self.head(f"stories/{key}.html")
            + f'<amp-story poster-portrait-src="{SITE}/stories/img/{key}-poster.jpg">',
        )

    def locale_pages(self, key, locales=LOCALES, listed=None):
        listed = listed or locales
        alternates = [(locale, f"{locale}/{key}.html") for locale in listed]
        alternates.append(("x-default", f"en-US/{key}.html"))
        for locale in locales:
            relative = f"{locale}/{key}.html"
            self.write(relative, self.head(relative, alternates))

    def commit(self):
        for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "base")):
            subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                cwd=self.pages, check=True, capture_output=True,
            )
        new_url_freeze.reset_listing_cache()

    def generate(self, *keys):
        self.stderr = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(self.stderr):
            result = gen_linkset.generate(self.pages, set(keys))
        document = json.loads((self.pages / "linkset.json").read_text(encoding="utf-8"))
        root, *contexts = document["linkset"]
        return result, root["item"], {context["anchor"]: context for context in contexts}

    def test_frozen_app_uses_the_existing_english_page_as_anchor(self):
        self.locale_pages(NEW)
        self.commit()
        before = (self.pages / f"en-US/{NEW}.html").read_bytes()
        result, items, contexts = self.generate(OLD, NEW)
        anchor = f"{SITE}/en-US/{NEW}.html"
        self.assertEqual((2, 3, 2), (result["apps"], result["contexts"], result["discovery_pages"]))
        self.assertEqual([f"{SITE}/guides/{OLD}.html", anchor], [item["href"] for item in items])
        # 標記只掛豁免款；RFC 9264 擴充屬性的值是字串陣列。
        self.assertNotIn(gen_linkset.FROZEN_ITEM_ATTRIBUTE, items[0])
        self.assertEqual(["exempt"], items[1]["new-url-freeze"])
        context = contexts[anchor]
        self.assertEqual({"anchor", "alternate", "related"}, set(context))
        self.assertEqual(
            [gen_linkset.appstore_url(NEW, "iag_linkset")],
            [target["href"] for target in context["related"]],
        )
        self.assertEqual(
            {f"{SITE}/{locale}/{NEW}.html" for locale in LOCALES},
            {target["href"] for target in context["alternate"]},
        )
        self.assertNotRegex(json.dumps(context), r"/(guides|hubs|stories)/")
        # 不產新頁、不改 en-US 頁。
        self.assertEqual(before, (self.pages / f"en-US/{NEW}.html").read_bytes())
        self.assertFalse((self.pages / f"guides/{NEW}.html").exists())

    def test_store_link_carries_the_linkset_campaign(self):
        self.locale_pages(NEW)
        self.commit()
        url = f"https://apps.apple.com/app/id{gen_linkset.APPSTORE[NEW]}?pt=1&ct=iag_linkset&mt=8"
        with mock.patch.object(gen_linkset, "appstore_url", return_value=url) as store:
            context, _record = gen_linkset._frozen_context(NEW, self.pages, SITE)
        store.assert_called_once_with(NEW, "iag_linkset")
        self.assertEqual([url], [target["href"] for target in context["related"]])
        with mock.patch.object(gen_linkset, "appstore_url", return_value=url.replace("iag_linkset", "other")):
            with self.assertRaisesRegex(ValueError, "campaign"):
                gen_linkset._frozen_context(NEW, self.pages, SITE)

    def test_alternates_list_only_locale_pages_tracked_in_head(self):
        self.locale_pages(NEW, LOCALES, listed=(*LOCALES, "ko", "fr-FR"))
        self.commit()
        self.write(f"ko/{NEW}.html")  # 只在工作樹；fr-FR 完全不存在
        _result, _items, contexts = self.generate(OLD, NEW)
        self.assertEqual(
            {f"{SITE}/{locale}/{NEW}.html" for locale in LOCALES},
            {target["href"] for target in contexts[f"{SITE}/en-US/{NEW}.html"]["alternate"]},
        )

    def test_working_tree_only_guide_does_not_remove_the_exemption(self):
        self.locale_pages(NEW)
        self.commit()
        self.write(f"guides/{NEW}.html")
        _result, items, _contexts = self.generate(OLD, NEW)
        self.assertIn(f"{SITE}/en-US/{NEW}.html", [item["href"] for item in items])

    def test_flag_off_keeps_the_original_strict_behaviour(self):
        self.locale_pages(NEW)
        self.commit()
        self.set_flag(False)
        self.assertEqual([], gen_linkset.frozen_linkset_keys(self.pages, {NEW}))
        with self.assertRaisesRegex(ValueError, "Web Story/public app mismatch"):
            self.generate(OLD, NEW)

    def test_site_outside_a_git_root_is_not_exempt(self):
        self.locale_pages(NEW)
        self.assertEqual([], gen_linkset.frozen_linkset_keys(self.pages, {NEW}))

    def test_app_with_a_guide_in_head_keeps_the_guide_anchor(self):
        self.full(NEW)
        self.locale_pages(NEW)
        self.commit()
        _result, items, contexts = self.generate(OLD, NEW)
        self.assertEqual(
            {f"{SITE}/guides/{key}.html" for key in (OLD, NEW)}, {item["href"] for item in items},
        )
        self.assertTrue(all("new-url-freeze" not in item for item in items))
        self.assertEqual(
            {"anchor", "alternate", "related", "collection", "preview"},
            set(contexts[f"{SITE}/guides/{NEW}.html"]),
        )

    def test_any_tracked_page_of_a_frozen_family_removes_the_exemption(self):
        self.locale_pages(NEW)
        self.write(f"ja/hubs/{NEW}.html")
        self.commit()
        result, items, _contexts = self.generate(OLD, NEW)  # 照舊整款不收
        self.assertEqual((1, 1), (result["apps"], len(items)))

    def test_family_scope_covers_the_scorecard_families(self):
        probe = gen_linkset._frozen_family_probe(NEW)
        slugs = sorted(
            outreach_scorecard.slugify(question)
            for question in outreach_scorecard.queries.ALL[NEW]
            if outreach_scorecard.is_english_answer_question(question)
        )
        self.assertTrue(slugs)
        for relative in (f"guides/{NEW}.html", f"ja/guides/{NEW}.html", f"hubs/{NEW}.html",
                         f"stories/{NEW}.html", f"alternatives/{NEW}-x.html",
                         f"answers/{slugs[0]}.html"):
            with self.subTest(page=relative):
                self.assertTrue(any(pattern.fullmatch(relative) for pattern in probe))
        self.assertFalse(any(pattern.fullmatch(f"en-US/{NEW}.html") for pattern in probe))
        # (b′) 落地後兩道閘必須是同一套範圍，否則 Finder 與 Linkset 款集合會分岔。
        shared = getattr(outreach_scorecard, "_frozen_family_probe", None)
        if shared is not None:
            self.assertEqual(
                {pattern.pattern for pattern in shared(NEW)}, {pattern.pattern for pattern in probe},
            )
            self.assertEqual(outreach_scorecard.FROZEN_K1_LIMIT, gen_linkset.FROZEN_LINKSET_LIMIT)

    def test_two_apps_are_within_the_limit_and_three_fail(self):
        self.assertEqual(2, gen_linkset.FROZEN_LINKSET_LIMIT)
        for key in (NEW, SECOND, THIRD):
            self.locale_pages(key)
        self.commit()
        self.assertEqual(3, self.generate(OLD, NEW, SECOND)[0]["apps"])
        before = (self.pages / "linkset.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "exceed the limit of 2"):
            self.generate(OLD, NEW, SECOND, THIRD)
        self.assertEqual(before, (self.pages / "linkset.json").read_bytes())

    def test_english_page_missing_from_head_is_skipped_with_a_warning(self):
        self.commit()
        self.locale_pages(NEW)  # 只在工作樹，還沒上線
        result, items, _contexts = self.generate(OLD, NEW)
        self.assertEqual((1, 1), (result["apps"], len(items)))
        self.assertIn(NEW, self.stderr.getvalue())

    def test_tracked_english_page_deleted_from_the_working_tree_fails(self):
        self.locale_pages(NEW)
        self.commit()
        (self.pages / f"en-US/{NEW}.html").unlink()
        with self.assertRaises(FileNotFoundError):
            self.generate(OLD, NEW)

    def test_other_callers_of_build_document_keep_their_scope(self):
        self.locale_pages(NEW)
        self.commit()
        listed, unlisted = gen_linkset.listable_live_keys(self.pages, {OLD, NEW})
        self.assertEqual(({OLD}, {NEW}), (listed, unlisted))
        document, records = gen_linkset.build_document(self.pages, listed, SITE)
        self.assertEqual([OLD], [record["key"] for record in records])
        self.assertEqual(2, len(document["linkset"]))


if __name__ == "__main__":
    unittest.main()
