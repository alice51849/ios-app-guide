"""K1 停新增網址守門：新網址 0、網站地圖不增、既有頁照產、14 天新款 en-* 例外。"""
from __future__ import annotations

import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import date
from pathlib import Path

GEO = Path(__file__).resolve().parents[1]
if str(GEO) not in sys.path:
    sys.path.insert(0, str(GEO))

import new_url_freeze  # noqa: E402

SITE = "https://open.cait518.cc/ios-app-guide"
TODAY = date(2026, 11, 23)


def sitemap(*paths: str) -> str:
    body = "".join(
        f"\n  <url>\n    <loc>{SITE}/{p}</loc>\n    <lastmod>2026-11-20</lastmod>\n  </url>"
        for p in paths
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{body}\n</urlset>\n"
    )


def locs(path: Path) -> set[str]:
    return set(new_url_freeze._LOC_RE.findall(path.read_text(encoding="utf-8")))


class NewUrlFreezeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.pages = root / "site"
        self.pages.mkdir()
        self.flag = root / "flag.json"
        self.flag.write_text(json.dumps({"freeze_new_urls": True}), encoding="utf-8")
        self.launch = root / "launch.json"
        self.launch.write_text(
            json.dumps({"apps": [
                {"key": "jellyday", "上架": "2026-11-21"},
                {"key": "oldapp", "上架": "2026-10-01"},
            ]}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.log = root / "freeze_log.json"
        (self.pages / "en-US").mkdir()
        (self.pages / "ja").mkdir()
        (self.pages / "en-US" / "snapport.html").write_text("<p>v1</p>", encoding="utf-8")
        (self.pages / "sitemap.xml").write_text(sitemap("en-US/snapport.html"), encoding="utf-8")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "init", "-q"], cwd=self.pages, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.pages, check=True)
        subprocess.run([*git, "commit", "-qm", "base"], cwd=self.pages, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def enforce(self):
        return new_url_freeze.enforce(
            self.pages, stage="test", today=TODAY, flag_path=self.flag,
            launch_list=self.launch, log_path=self.log,
        )

    def use_fixed_list(self, *paths):
        name = "base_20261101.txt.gz"
        with gzip.open(self.flag.parent / name, "wt", encoding="utf-8") as handle:
            handle.write("".join(f"{SITE}/{p}\n" for p in paths))
        self.flag.write_text(json.dumps(
            {"freeze_new_urls": True, "sitemap_baseline": name}), encoding="utf-8")

    def test_fixed_list_strips_off_list_rows_even_when_committed(self):
        self.use_fixed_list("ja/listed.html")  # HEAD 的 en-US/snapport.html 不在清單
        (self.pages / "ja" / "listed.html").write_text("back", encoding="utf-8")
        (self.pages / "sitemap.xml").write_text(
            sitemap("en-US/snapport.html", "ja/listed.html", "ja/off.html"), encoding="utf-8")
        self.enforce()
        self.assertEqual(locs(self.pages / "sitemap.xml"), {f"{SITE}/ja/listed.html"})
        self.assertTrue((self.pages / "ja" / "listed.html").exists())
        self.assertTrue((self.pages / "en-US" / "snapport.html").exists())  # 只剝列、不刪既有頁

    def test_fixed_list_leaves_subdirectory_sitemaps_on_head_rule(self):
        sub_map = self.pages / "apps" / "x" / "sitemap.xml"
        sub_map.parent.mkdir(parents=True)
        sub_map.write_text(sitemap("apps/x/l/ja/"), encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=self.pages, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-qm", "sub"], cwd=self.pages, check=True)
        self.use_fixed_list("en-US/snapport.html")
        self.enforce()
        self.assertEqual(locs(sub_map), {f"{SITE}/apps/x/l/ja/"})

    def test_fixed_list_keeps_index_rows_and_fails_closed_when_missing(self):
        self.use_fixed_list("en-US/snapport.html")
        index = self.pages / "sitemap.xml"
        index.write_text(
            f"<sitemapindex>\n  <sitemap>\n    <loc>{SITE}/sitemap_a.xml</loc>\n  </sitemap>\n</sitemapindex>\n",
            encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=self.pages, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-qm", "idx"], cwd=self.pages, check=True)
        self.enforce()
        self.assertEqual(locs(index), {f"{SITE}/sitemap_a.xml"})
        (self.flag.parent / "base_20261101.txt.gz").unlink()
        with self.assertRaises(RuntimeError):
            self.enforce()

    def test_new_url_blocked_sitemap_unchanged_existing_regenerated(self):
        before = locs(self.pages / "sitemap.xml")
        # 產生器本輪：重產既有頁、新增一頁、網站地圖加一條新網址、多一張新網站地圖
        (self.pages / "en-US" / "snapport.html").write_text("<p>v2</p>", encoding="utf-8")
        (self.pages / "ja" / "brand-new-guide.html").write_text("new", encoding="utf-8")
        (self.pages / "sitemap.xml").write_text(
            sitemap("en-US/snapport.html", "ja/brand-new-guide.html"), encoding="utf-8"
        )
        (self.pages / "sitemap_new.xml").write_text(sitemap("ja/x.html"), encoding="utf-8")
        result = self.enforce()
        # 新網址 0
        self.assertFalse((self.pages / "ja" / "brand-new-guide.html").exists())
        self.assertFalse((self.pages / "sitemap_new.xml").exists())
        self.assertEqual(new_url_freeze.untracked_url_files(self.pages), [])
        # 網站地圖不增
        self.assertEqual(locs(self.pages / "sitemap.xml"), before)
        # 既有頁照常重產
        self.assertEqual(
            (self.pages / "en-US" / "snapport.html").read_text(encoding="utf-8"), "<p>v2</p>"
        )
        self.assertEqual(sorted(result["blocked"]), ["ja/brand-new-guide.html", "sitemap_new.xml"])
        log = json.loads(self.log.read_text(encoding="utf-8"))
        self.assertEqual(log["blocked_new_urls"], 2)
        self.assertEqual(log["stripped_sitemap_url_count"], 1)
        # 冪等：再跑一次不再擋任何東西、累計不重複
        again = self.enforce()
        self.assertEqual(again["blocked"], [])
        self.assertEqual(json.loads(self.log.read_text(encoding="utf-8"))["blocked_new_urls"], 2)

    def test_structural_browse_pages_kept(self):
        # gen_link_hubs 在關口之後產生的分頁結構頁不可刪（避免既有頁死連結）
        (self.pages / "videos").mkdir()
        (self.pages / "videos" / "browse.html").write_text("hub", encoding="utf-8")
        (self.pages / "videos" / "browse-2.html").write_text("hub2", encoding="utf-8")
        (self.pages / "sitemap.xml").write_text(
            sitemap("en-US/snapport.html", "videos/browse.html"), encoding="utf-8"
        )
        result = self.enforce()
        self.assertTrue((self.pages / "videos" / "browse.html").exists())
        self.assertTrue((self.pages / "videos" / "browse-2.html").exists())
        self.assertEqual(result["blocked"], [])
        self.assertEqual(sorted(result["structural_kept"]), ["videos/browse-2.html", "videos/browse.html"])
        self.assertIn(f"{SITE}/videos/browse.html", locs(self.pages / "sitemap.xml"))

    def test_pages_not_repo_root_is_skipped(self):
        # 站台目錄是儲存庫子目錄時 git status 路徑會錯位：必須略過、不誤報
        sub = self.pages / "en-US"
        (sub / "new.html").write_text("n", encoding="utf-8")
        result = new_url_freeze.enforce(
            sub, stage="test", today=TODAY, flag_path=self.flag,
            launch_list=self.launch, log_path=self.log,
        )
        self.assertTrue(result.get("skipped"))
        self.assertTrue((sub / "new.html").exists())

    def test_new_app_exception_only_en_locales(self):
        self.assertTrue(new_url_freeze.allow_new_url(
            "en-US/jellyday.html", TODAY, flag_path=self.flag, launch_list=self.launch))
        self.assertTrue(new_url_freeze.allow_new_url(
            f"{SITE}/en-AU/jellyday.html", TODAY, flag_path=self.flag, launch_list=self.launch))
        self.assertFalse(new_url_freeze.allow_new_url(
            "ja/jellyday.html", TODAY, flag_path=self.flag, launch_list=self.launch))
        self.assertFalse(new_url_freeze.allow_new_url(
            "en-US/oldapp.html", TODAY, flag_path=self.flag, launch_list=self.launch))
        # 實際產生：en-US 留、ja 擋；網站地圖只多 en-US 那條
        for locale in ("en-US", "ja"):
            (self.pages / locale / "jellyday.html").write_text("j", encoding="utf-8")
        (self.pages / "sitemap.xml").write_text(
            sitemap("en-US/snapport.html", "en-US/jellyday.html", "ja/jellyday.html"),
            encoding="utf-8",
        )
        self.enforce()
        self.assertTrue((self.pages / "en-US" / "jellyday.html").exists())
        self.assertFalse((self.pages / "ja" / "jellyday.html").exists())
        self.assertEqual(
            locs(self.pages / "sitemap.xml"),
            {f"{SITE}/en-US/snapport.html", f"{SITE}/en-US/jellyday.html"},
        )
        # 滿 14 天後例外失效
        self.assertFalse(new_url_freeze.allow_new_url(
            "en-US/jellyday.html", date(2026, 12, 6), flag_path=self.flag,
            launch_list=self.launch))

    def test_flag_off_is_noop(self):
        self.flag.write_text(json.dumps({"freeze_new_urls": False}), encoding="utf-8")
        (self.pages / "ja" / "brand-new-guide.html").write_text("new", encoding="utf-8")
        self.assertEqual(self.enforce(), {"frozen": False})
        self.assertTrue((self.pages / "ja" / "brand-new-guide.html").exists())
        self.assertTrue(new_url_freeze.allow_new_url(
            "ja/anything.html", TODAY, flag_path=self.flag, launch_list=self.launch))

    def test_repo_flag_is_boolean(self):
        # 上線順序：先 false 跑一場讓新款全套頁進主線，再另提交改 true（2.7 反方 11-23）
        document = json.loads(new_url_freeze.FLAG_PATH.read_text(encoding="utf-8"))
        self.assertIsInstance(document["freeze_new_urls"], bool)
        self.assertEqual(new_url_freeze.is_frozen(), document["freeze_new_urls"])

    def frozen_out(self, keys, probe=lambda k: f"hubs/{k}.html"):
        return new_url_freeze.frozen_out_app_keys(
            self.pages, keys, probe, TODAY, flag_path=self.flag, launch_list=self.launch)

    def test_frozen_out_app_keys_blocks_untracked_keeps_tracked_and_exception(self):
        (self.pages / "hubs").mkdir()
        (self.pages / "hubs" / "oldapp.html").write_text("old", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=self.pages, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-qm", "hub"], cwd=self.pages, check=True)
        # oldapp 已在 HEAD 放行；newapp HEAD 沒有且非新款＝被擋
        self.assertEqual(self.frozen_out(["oldapp", "newapp"]), {"newapp"})
        # 14 天新款 jellyday 只有 en-* 例外：en-US 探針放行，hubs 探針被擋
        self.assertEqual(self.frozen_out(["jellyday"], lambda k: f"en-US/{k}.html"), set())
        self.assertEqual(self.frozen_out(["jellyday"]), {"jellyday"})

    def test_frozen_out_app_keys_head_tracked_none_releases_all(self):
        # _head_tracked 回 None（讀不到 HEAD 追蹤清單）＝全部放行，不是全部被擋
        with mock.patch.object(new_url_freeze, "_head_tracked", return_value=None):
            self.assertEqual(self.frozen_out(["oldapp", "newapp"]), set())

    def test_frozen_out_app_keys_unfrozen_or_non_root_site_releases_all(self):
        self.flag.write_text(json.dumps({"freeze_new_urls": False}), encoding="utf-8")
        self.assertEqual(self.frozen_out(["newapp"]), set())
        self.flag.write_text(json.dumps({"freeze_new_urls": True}), encoding="utf-8")
        with tempfile.TemporaryDirectory() as plain:  # 非 git 站台
            self.assertEqual(new_url_freeze.frozen_out_app_keys(
                plain, ["newapp"], lambda k: f"hubs/{k}.html", TODAY,
                flag_path=self.flag, launch_list=self.launch), set())

    def commit_all(self, msg="more"):
        subprocess.run(["git", "add", "-A"], cwd=self.pages, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-qm", msg], cwd=self.pages, check=True)

    def test_frozen_out_partial_locale_pages_in_head_not_blocked_not_deleted(self):
        # keymochi 現況：只有 ja 語系 hub／story 在 HEAD；根頁與 en-US 頁都沒有
        (self.pages / "ja" / "hubs").mkdir()
        (self.pages / "ja" / "hubs" / "partapp.html").write_text("ja", encoding="utf-8")
        (self.pages / "ja" / "stories").mkdir()
        (self.pages / "ja" / "stories" / "partapp.html").write_text("ja", encoding="utf-8")
        self.commit_all()
        for scope in ("hubs", "stories"):
            self.assertEqual(
                self.frozen_out(["partapp", "newapp"], new_url_freeze.app_page_scope(scope)),
                {"newapp"}, scope)
        # decision 家族：任一語系頁在 HEAD 即放行
        d = self.pages / "apps" / "partapp" / "decision" / "l" / "ja"
        d.mkdir(parents=True)
        (d / "index.html").write_text("d", encoding="utf-8")
        self.commit_all("decision")
        self.assertEqual(
            self.frozen_out(["partapp", "newapp"], new_url_freeze.app_page_scope("decision")),
            {"newapp"})
        # 沒有任何頁在 HEAD 才擋；不刪任何已追蹤頁
        self.assertTrue((self.pages / "ja" / "hubs" / "partapp.html").is_file())
        # 名稱含 regex 字元的款不會誤配：partapp 的頁不讓 part.pp 放行
        self.assertEqual(
            self.frozen_out(["part.pp"], new_url_freeze.app_page_scope("hubs")), {"part.pp"})

    def test_blocked_app_downstream_does_not_fail_publish_path(self):
        """有被擋款（HEAD 沒有它的 story／hub）時，linkset／hub 覆蓋／story 驗證都不因缺頁失敗。"""
        import gen_linkset
        import check_hub_coverage
        import validate_webstories

        root = Path(self.tmp.name) / "int"
        pages = root
        pages.mkdir()
        site = gen_linkset.SITE
        for rel in ("index.html", "feed.xml", "rss.xml", "feed.json", "llms-full.txt",
                    "apps/index.html", "guides/snapport.html", "guides/sononote.html",
                    "hubs/snapport.html", "hubs/index.html", "stories/snapport.html"):
            (pages / rel).parent.mkdir(parents=True, exist_ok=True)
            (pages / rel).write_text("x", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=pages, check=True)
        subprocess.run(["git", "add", "-A"], cwd=pages, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-qm", "base"], cwd=pages, check=True)
        live = {"snapport", "sononote"}  # sononote：HEAD 沒有 story／hub＝被擋

        def fake_collect(_pages, _site):
            return [(f"{site}/stories/snapport.html", f"{site}/stories/img/snapport-poster.jpg")]

        def fake_context(key, _pages, _site, story_map):
            if key not in story_map:
                raise ValueError(f"no story for {key}")
            return {"anchor": key}, {"key": key, "guide": key, "name": key}

        with mock.patch.object(new_url_freeze, "is_frozen", return_value=True), \
                mock.patch.object(gen_linkset.gen_image_sitemap, "collect", fake_collect), \
                mock.patch.object(gen_linkset, "_guide_context", fake_context), \
                mock.patch.object(gen_linkset, "_page_metadata") as meta, \
                mock.patch.object(gen_linkset, "ensure_discovery", return_value=False), \
                mock.patch.object(gen_linkset, "_write_if_changed", return_value=False):
            meta.return_value.canonicals = [f"{site}/index.html"]
            result = gen_linkset.generate(pages, set(live))
        self.assertEqual(result["apps"], 1)
        # 未凍結時同一組輸入會因缺 story 而失敗＝證明被擋款扣除真的在起作用
        with mock.patch.object(new_url_freeze, "is_frozen", return_value=False), \
                mock.patch.object(gen_linkset.gen_image_sitemap, "collect", fake_collect), \
                mock.patch.object(gen_linkset, "_guide_context", fake_context):
            with self.assertRaises(ValueError):
                gen_linkset.generate(pages, set(live))

        # check_hub_coverage：根 hubs 期望不含被擋款（不得報 Root topic hubs 不符）
        apps = {"snapport": {}, "sononote": {}}
        with mock.patch.object(new_url_freeze, "is_frozen", return_value=True), \
                mock.patch.object(check_hub_coverage.gen_hubs, "authority_apps", return_value=apps), \
                mock.patch.object(check_hub_coverage.gen_hubs, "official_locales", return_value=[]):
            try:
                check_hub_coverage.audit(pages)
            except check_hub_coverage.HubContractError as error:
                self.assertNotIn("Root topic hubs do not match", str(error))
            except Exception:
                pass  # 之後的逐頁驗證用的是簡化假頁；本測試只管根集合對齊

        # validate_webstories：根 stories 期望不含被擋款
        with mock.patch.object(new_url_freeze, "is_frozen", return_value=True), \
                mock.patch.object(validate_webstories, "PAGES", pages), \
                mock.patch.object(validate_webstories, "load_storefront_availability",
                                  return_value={}), \
                mock.patch.object(validate_webstories, "live_app_keys", return_value=live), \
                mock.patch.object(validate_webstories, "appstore_url", return_value="u"):
            try:
                validate_webstories.validate_site()
            except Exception as error:
                self.assertNotIn("Root Web Stories do not match", str(error))


class PerPageListingTest(unittest.TestCase):
    """丁案 A／B 逐頁（counter34 必改 1）：部分語系站台只產、只列、只驗證可列頁。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pages = Path(self.tmp.name) / "site"
        for rel in (
            "index.html",
            "hubs/oldapp.html", "hubs/index.html", "en-US/hubs/oldapp.html", "ja/hubs/oldapp.html",
            "ja/hubs/partapp.html", "en-US/hubs/gamma.html",
            "stories/oldapp.html", "ja/stories/partapp.html", "en-US/stories/gamma.html",
        ):
            path = self.pages / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=self.pages, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.pages, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-qm", "base"], cwd=self.pages, check=True)
        new_url_freeze.reset_listing_cache()
        self.patches = [
            mock.patch.object(new_url_freeze, "is_frozen", return_value=True),
            mock.patch.object(new_url_freeze, "new_app_keys", return_value=set()),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        new_url_freeze.reset_listing_cache()
        self.tmp.cleanup()

    def test_hub_presence_alternates_and_pills_only_listed(self):
        import gen_hubs
        with mock.patch.object(gen_hubs, "PAGES", self.pages):
            root, localized = gen_hubs.present_hubs(
                ["oldapp", "partapp", "gamma", "newapp"], ["en-US", "ja"])
            self.assertEqual(root, ["oldapp"])
            self.assertEqual(localized["en-US"], ["oldapp", "gamma"])
            self.assertEqual(localized["ja"], ["oldapp", "partapp"])
            # 只有 ja 的款：沒有根頁也沒有 en-US，x-default 省略、不指向 404
            self.assertEqual(
                gen_hubs.hub_alternates("partapp", ["en-US", "ja"]),
                [("ja", gen_hubs.hub_url("partapp", "ja"))])
            # 根頁不可列、en-US 可列：x-default 改指 en-US
            self.assertEqual(
                gen_hubs.hub_alternates("gamma", ["en-US", "ja"]),
                [("en-US", gen_hubs.hub_url("gamma", "en-US")),
                 ("x-default", gen_hubs.hub_url("gamma", "en-US"))])
            # 根頁可列：x-default 指根頁、列所有可列語系
            self.assertEqual(
                [h for h, _ in gen_hubs.hub_alternates("oldapp", ["en-US", "ja"])],
                ["en-US", "ja", "x-default"])
            self.assertEqual(gen_hubs.listed_hub_locales("partapp", ["en-US", "ja"]), ("ja",))
            # 每個 hreflang 連結的頁都存在（HEAD 追蹤）
            tracked = new_url_freeze._head_tracked(self.pages)
            for key in ("oldapp", "partapp", "gamma"):
                for _, url in gen_hubs.hub_alternates(key, ["en-US", "ja"]):
                    self.assertIn(url[len(gen_hubs.SITE) + 1:], tracked)

    def test_hub_prune_and_sitemap_targets_follow_listed_pages(self):
        import gen_hubs
        apps = {"oldapp": {}, "partapp": {}, "gamma": {}, "newapp": {}}
        (self.pages / "ja" / "hubs" / "newapp.html").write_text("n", encoding="utf-8")
        (self.pages / "hubs" / "newapp.html").write_text("n", encoding="utf-8")
        with mock.patch.object(gen_hubs, "PAGES", self.pages), \
                mock.patch.object(gen_hubs, "HUBS", self.pages / "hubs"):
            removed = gen_hubs._prune_stale(apps, ["en-US", "ja"])
            self.assertEqual(removed, 2)  # 只刪不在 HEAD 的 newapp 兩頁
            self.assertFalse((self.pages / "ja" / "hubs" / "newapp.html").exists())
            self.assertTrue((self.pages / "ja" / "hubs" / "partapp.html").is_file())
            self.assertTrue((self.pages / "hubs" / "oldapp.html").is_file())
            outputs = {
                self.pages / "hubs" / "oldapp.html": "", self.pages / "hubs" / "index.html": "",
                self.pages / "ja" / "hubs" / "oldapp.html": "",
                self.pages / "ja" / "hubs" / "partapp.html": "",
                self.pages / "en-US" / "hubs" / "oldapp.html": "",
                self.pages / "en-US" / "hubs" / "gamma.html": "",
            }
            targets = gen_hubs._sitemap_targets(apps, ["en-US", "ja"], outputs)
            self.assertEqual(
                sorted(url for url, _ in targets),
                sorted([gen_hubs.hub_url("oldapp"), f"{gen_hubs.SITE}/hubs/",
                        gen_hubs.hub_url("oldapp", "ja"), gen_hubs.hub_url("partapp", "ja"),
                        gen_hubs.hub_url("oldapp", "en-US"), gen_hubs.hub_url("gamma", "en-US")]))

    def test_story_alternates_listing_and_stale_cleanup(self):
        import gen_webstories_i18n as i18n
        import validate_webstories
        (self.pages / "ja" / "stories" / "newapp.html").write_text("n", encoding="utf-8")
        with mock.patch.object(i18n, "PAGES", self.pages), \
                mock.patch.object(validate_webstories, "PAGES", self.pages):
            for key in ("oldapp", "partapp", "gamma"):
                expected = validate_webstories.expected_alternates(f"/stories/{key}.html")
                self.assertEqual(
                    expected, i18n.alternate_map(f"/stories/{key}.html",
                                                 lambda locale, key=key: i18n.story_listed(key, locale)))
                tracked = new_url_freeze._head_tracked(self.pages)
                for href in expected.values():
                    self.assertIn(href[len(i18n.SITE) + 1:], tracked)
            self.assertEqual(
                set(validate_webstories.expected_alternates("/stories/partapp.html")), {"ja"})
            self.assertEqual(
                validate_webstories.expected_alternates("/stories/gamma.html")["x-default"],
                f"{i18n.SITE}/en-US/stories/gamma.html")
            i18n.cleanup_stale_stories(["oldapp", "partapp", "gamma", "newapp"])
            self.assertFalse((self.pages / "ja" / "stories" / "newapp.html").exists())
            self.assertTrue((self.pages / "ja" / "stories" / "partapp.html").is_file())

    def test_listing_is_total_when_freeze_off(self):
        import gen_hubs
        import gen_webstories_i18n as i18n
        with mock.patch.object(new_url_freeze, "is_frozen", return_value=False):
            new_url_freeze.reset_listing_cache()
            with mock.patch.object(gen_hubs, "PAGES", self.pages), \
                    mock.patch.object(i18n, "PAGES", self.pages):
                root, localized = gen_hubs.present_hubs(["a", "b"], ["en-US", "ja"])
                self.assertEqual((root, localized), (["a", "b"], {"en-US": ["a", "b"], "ja": ["a", "b"]}))
                self.assertTrue(i18n.story_listed("zzz", "ja"))
                self.assertIn("x-default", i18n.alternate_map("/stories/zzz.html", lambda _l: True))


if __name__ == "__main__":
    unittest.main()
