from __future__ import annotations

import copy
import io
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
from owned_feed_fixtures import (
    APPS, FeedFixture, GEO, OLD, NEW, build_pages_i18n, feeds, market,
    OFFICIAL_LOCALES, reseal_catalog, write_json,
)
import owned_feed_locale_gate as locale_gate
from live_app_manifest import canonical_manifest
import purchase_types


class LocaleGateTests(unittest.TestCase):
    def test_every_official_locale_has_an_explicit_script_contract(self):
        self.assertEqual(set(OFFICIAL_LOCALES), set(locale_gate.SCRIPTS))
        copy = feeds.load_copy(GEO)
        for locale in OFFICIAL_LOCALES:
            with self.subTest(locale=locale):
                locale_gate.validate_text(locale, copy[locale]["disclosure"], "native")
                foreign = "中" if locale not in {"zh-Hans", "zh-Hant", "ja"} else "ಕ"
                with self.assertRaisesRegex(ValueError, "Cross-script"):
                    locale_gate.validate_text(locale, copy[locale]["disclosure"] + foreign, "mixed")

    def test_japanese_iteration_mark_is_native_cjk_not_unknown(self):
        locale_gate.validate_text("ja", "次々に表示し、求人ごとに別々に保存できます。", "summary")
        with self.assertRaisesRegex(ValueError, "Cross-script"):
            locale_gate.validate_text("en-US", "Show \u3005 one after another", "summary")

    def test_kannada_source_is_not_the_old_simplified_chinese_sentence(self):
        value = build_pages_i18n.external_localized_values("lumimathpro", "kn-IN")
        locale_gate.validate_summary("kn-IN", value["description"], "paid_upfront")
        self.assertNotIn("与你", value["description"])
        with self.assertRaisesRegex(ValueError, "Cross-script"):
            locale_gate.validate_summary("kn-IN", "Lumi ಕರಡಿ与你一起探索数学的宇宙。", "paid_upfront")

    def test_english_fallback_and_literal_prices_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Missing native"):
            locale_gate.validate_text("bn-BD", "Explore mathematical adventures", "summary")
        for price in ("$4.99", "₹999", "৳300", "9.99 EUR", "9,99 €", "99 kr", "9.99 PKR"):
            with self.subTest(price=price), self.assertRaisesRegex(ValueError, "Literal price"):
                locale_gate.validate_summary("en-US", "Buy now for " + price, "paid_upfront")

    def test_paid_free_claims_are_rejected_in_all_locales(self):
        self.assertEqual(
            {loc.split("-")[0] for loc in OFFICIAL_LOCALES}, set(locale_gate.FREE_TERMS)
        )
        for locale, claim in (("en-US", "Free math puzzles"), ("kn-IN", "ಉಚಿತ ಗಣಿತ ಆಟಗಳು"),
                              ("zh-Hant", "免費數學遊戲")):
            with self.subTest(locale=locale), self.assertRaisesRegex(ValueError, "Free claim"):
                locale_gate.validate_summary(locale, claim, "paid_upfront")
        locale_gate.validate_summary("en-US", "Ad-free math puzzles", "paid_upfront")


# The roster is the single source of truth for how many public Apps exist;
# spelling the count out here goes stale the day a new App ships.
ROSTER_APP_COUNT = len(canonical_manifest()["apps"])
# 真資料裡已是 neutral（有訂閱）的款，例如 Kumo；假資料測試要扣掉它們再算。
REAL_NEUTRAL_KEYS = frozenset(
    key for key in canonical_manifest()["apps"]
    if APPS.get(key, {}).get("purchase_model") == "neutral"
)


class OwnedFeedTests(FeedFixture):
    def test_exact_150_feeds_every_app_locale_record_and_cross_format_identity(self):
        manifest = feeds.read_manifest(self.pages)
        self.assertEqual(
            (ROSTER_APP_COUNT, 50, ROSTER_APP_COUNT * 50, 150, 147),
            tuple(manifest[k] for k in (
                "app_count", "locale_count", "record_count", "feed_count",
                "notification_feed_count",
            )),
        )
        # 捷運時間助手 1.1.1（11-10 上線）改付費下載，11-15 讀回確認：付費 15、免費開始 44。
        # JellyDay（免費下載＋一次性內購、無訂閱）2026-11-23 iTunes Lookup 讀回後
        # 免費開始改 45；證據收據 reports/test_health/reviews/
        # jellyday_itunes_purchase_readback_2026-11-23.md（成長引擎）。寫死數字是絆線：
        # 名冊再多一款就要重新讀回、改這裡並附收據。
        # Keymochi（免費下載＋一次性內購、無訂閱）2026-12-17 iTunes Lookup GB 讀回與 Play
        # 12-16 讀回後免費開始改 46；收據 reports/test_health/reviews/
        # keymochi_itunes_purchase_readback_2026-12-17.md（成長引擎）。
        # 名冊沒有 keymochi 的副本維持 45（反方 2.7 12-17：不讓別份副本誤判）。
        expected_models = {
            "paid_upfront": 15,
            "free_with_lifetime_unlock": 46 if "keymochi" in canonical_manifest()["apps"] else 45,
        }
        # Kumo（自動續訂＋一次性買斷並存）上架後登錄為 neutral，只有 1 款。
        if "kumo" in canonical_manifest()["apps"]:
            expected_models["neutral"] = 1
        self.assertEqual(expected_models, manifest["purchase_models"])
        # 跨來源核對：名冊裡 free_with_lifetime_unlock 的款＝已驗證購買模式
        # （verified_purchase_types.json）的 one_time_unlock 款扣掉付費下載款。
        roster = set(canonical_manifest()["apps"])
        roster_free_unlock = {
            key for key in roster
            if APPS[key]["purchase_model"] == "free_with_lifetime_unlock"
        }
        roster_paid = {
            key for key in roster
            if APPS[key]["purchase_model"] == "paid_upfront"
        }
        verified_one_time = {
            key for key, record in purchase_types.load().items()
            if record["type"] == purchase_types.ONE_TIME_UNLOCK
        }
        self.assertEqual(roster_free_unlock, verified_one_time - roster_paid)
        self.assertEqual(
            len(roster_free_unlock),
            manifest["purchase_models"]["free_with_lifetime_unlock"],
        )
        paths, pairs = set(), set()
        for locale in OFFICIAL_LOCALES:
            document = feeds.read_json(self.pages / feeds.feed_path(locale, "json_feed"))
            atom = ET.parse(self.pages / feeds.feed_path(locale, "atom"))
            rss = ET.parse(self.pages / feeds.feed_path(locale, "rss"))
            ids = [i["id"] for i in document["items"]]
            self.assertEqual(ids, [n.text for n in atom.findall(f"{{{feeds.ATOM}}}entry/{{{feeds.ATOM}}}id")])
            self.assertEqual(ids, [n.text for n in rss.findall("channel/item/guid")])
            for item in document["items"]:
                self.assertIn("<p>", item["content_html"])
                self.assertIn(item["_owned_app"]["publisher_disclosure"], item["content_text"])
                self.assertNotIn("price", item["_owned_app"])
                pairs.add((locale, item["_owned_app"]["app_store_id"]))
            paths.update(feeds.feed_path(locale, fmt) for fmt in feeds.FORMATS)
        actual = {p.relative_to(self.pages) for locale in OFFICIAL_LOCALES
                  for p in (self.pages / locale).iterdir()
                  if p.name in {spec[0] for spec in feeds.FORMATS.values()}}
        self.assertEqual(paths, actual)
        self.assertEqual(ROSTER_APP_COUNT * 50, len(pairs))

    def test_normal_generator_twice_and_next_day_are_byte_and_mtime_identical(self):
        before = self.fingerprints()
        for now in (OLD, NEW):
            result = feeds.build(self.pages, now=now)
            self.assertEqual(0, result["changed_files"])
            self.assertEqual(before, self.fingerprints())
        self.assertEqual(0, feeds.build(self.pages, now=NEW, check=True)["changed_files"])

    def test_unchanged_catalog_clock_does_not_change_any_owned_output(self):
        path = self.pages / feeds.CATALOG / "index.json"
        index = feeds.read_json(path)
        index.update(date_modified="2026-09-02", generated_at=NEW)
        write_json(path, index)
        for locale in OFFICIAL_LOCALES:
            p = self.pages / feeds.CATALOG / "locales" / f"{locale}.json"
            d = feeds.read_json(p)
            d.update(date_modified="2026-09-02", generated_at=NEW)
            write_json(p, d)
        before = self.fingerprints()
        self.assertEqual(0, feeds.build(self.pages, now=NEW)["changed_files"])
        self.assertEqual(before, self.fingerprints())

    def test_only_a_true_content_change_advances_one_item_date(self):
        path, document, app = self.catalog_app()
        app["summary"] += " Practice number patterns."
        desired = app["summary"]
        write_json(path, document)
        reseal_catalog(self.pages)
        original = build_pages_i18n.external_localized_values
        def values(key, locale, *args, **kwargs):
            result = original(key, locale, *args, **kwargs)
            if key == "lumimathpro" and locale == "en-US":
                result = {**result, "description": desired}
            return result
        with patch.object(build_pages_i18n, "external_localized_values", side_effect=values):
            result = feeds.build(self.pages, now=NEW)
            self.assertGreater(result["changed_files"], 0)
            self.assertEqual(0, feeds.build(self.pages, now=NEW)["changed_files"])
        updated = []
        for locale in OFFICIAL_LOCALES:
            for item in feeds.read_json(self.pages / feeds.feed_path(locale, "json_feed"))["items"]:
                self.assertEqual(OLD, item["date_published"])
                if item["date_modified"] == NEW:
                    updated.append((locale, item["_owned_app"]["app_key"]))
        self.assertEqual([("en-US", "lumimathpro")], updated)

    def test_all_bengali_content_is_retained_without_any_store_url_or_facts(self):
        for fmt in feeds.FORMATS:
            raw = (self.pages / feeds.feed_path("bn-BD", fmt)).read_text()
            self.assertNotIn("apps.apple.com", raw)
            self.assertNotIn("storefront_facts", raw)
            self.assertNotIn("formatted_price", raw)
            self.assertNotIn('rel="hub"', raw)
            self.assertNotIn("<cloud", raw)
        document = feeds.read_json(self.pages / "bn-BD/feed.json")
        self.assertEqual(ROSTER_APP_COUNT, len(document["items"]))
        for item in document["items"]:
            self.assertNotIn("external_url", item)
            self.assertEqual(
                market.record_fields("bn-BD")["market_availability"],
                item["_owned_app"]["market_availability"],
            )

    def test_null_store_url_is_allowed_only_with_the_exact_bengali_contract(self):
        for locale in ("bn-BD", "en-US"):
            path, doc, app = self.catalog_app(locale)
            app["app_store_url"] = None
            app.pop("market_availability", None)
            write_json(path, doc)
        with self.assertRaisesRegex(ValueError, "market state|requires App Store"):
            feeds.build(self.pages, now=NEW)

    def test_bengali_fallback_urls_and_storefront_facts_fail_closed(self):
        path, original, _ = self.catalog_app("bn-BD")
        for value in (
            {"app_store_url": "https://apps.apple.com/us/app/id6776958488"},
            {"app_store_url": "https://apps.apple.com/in/app/id6776958488"},
            {"app_store_url": "https://apps.apple.com/app/id6776958488"},
            {"app_store_url": "https://apps.apple.com/bd/app/id6776958488"},
            {"storefront_facts": {"price": 0}},
        ):
            with self.subTest(value=value):
                doc = copy.deepcopy(original)
                app = next(a for a in doc["apps"] if a["key"] == "lumimathpro")
                app.update(value)
                write_json(path, doc)
                with self.assertRaises(ValueError):
                    feeds.build(self.pages, now=NEW)

    def test_mutated_identity_purchase_canonical_and_duplicate_apps_are_rejected(self):
        path, original, _ = self.catalog_app()
        mutations = (
            {"app_store_id": "123"}, {"purchase_model": "free_with_lifetime_unlock"},
            {"one_time_option": False}, {"guide_url": "https://example.org/"},
            {"app_store_url": "https://apps.apple.com/jp/app/id6776958488?pt=118326163&ct=bad&mt=8"},
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                doc = copy.deepcopy(original)
                next(a for a in doc["apps"] if a["key"] == "lumimathpro").update(mutation)
                write_json(path, doc)
                with self.assertRaises(ValueError):
                    feeds.build(self.pages, now=NEW)
        doc = copy.deepcopy(original)
        doc["apps"][-1] = doc["apps"][0]
        write_json(path, doc)
        with self.assertRaises(ValueError):
            feeds.build(self.pages, now=NEW)

    def set_catalog_model(self, key, model, *, drop=False):
        for locale in OFFICIAL_LOCALES:
            path = self.pages / feeds.CATALOG / "locales" / f"{locale}.json"
            doc = feeds.read_json(path)
            if drop:
                doc["apps"] = [a for a in doc["apps"] if a["key"] != key]
                doc["record_count"] = len(doc["apps"])
            else:
                app = next(a for a in doc["apps"] if a["key"] == key)
                app["purchase_model"] = model
                app["one_time_option"] = model in feeds.ONE_TIME_MODELS
            write_json(path, doc)
        reseal_catalog(self.pages)
        if drop:
            index_path = self.pages / feeds.CATALOG / "index.json"
            index = feeds.read_json(index_path)
            index["record_count"] -= 1
            write_json(index_path, index)

    def owned_item(self, key, locale="en-US"):
        document = feeds.read_json(self.pages / feeds.feed_path(locale, "json_feed"))
        return next(
            (i for i in document["items"] if i["_owned_app"]["app_key"] == key), None
        )

    def test_neutral_subscription_app_is_published_without_one_time_claim(self):
        self.set_catalog_model("lumimathpro", "neutral")
        with patch.dict(APPS["lumimathpro"], {"purchase_model": "neutral"}):
            manifest_result = feeds.build(self.pages, now=NEW)
            feeds.build(self.pages, now=NEW, check=True)
        self.assertEqual(ROSTER_APP_COUNT * 50, manifest_result["record_count"])
        copies = feeds.load_copy(GEO)
        for locale in ("en-US", "ja", "zh-Hant", "ar-SA"):
            with self.subTest(locale=locale):
                facts = self.owned_item("lumimathpro", locale)["_owned_app"]
                self.assertEqual("neutral", facts["purchase_model"])
                self.assertIs(False, facts["one_time_option"])
                self.assertEqual(copies[locale]["neutral"], facts["purchase_label"])
        text = self.owned_item("lumimathpro")["content_text"]
        self.assertIn("Check current listing", text)
        self.assertNotIn("one-time unlock", text)
        self.assertNotIn("Paid download", text)
        manifest = feeds.read_manifest(self.pages)
        # 假資料只改了一款；真資料裡原本就是 neutral 的款另外算。
        self.assertNotIn("lumimathpro", REAL_NEUTRAL_KEYS)
        self.assertEqual(
            1 + len(REAL_NEUTRAL_KEYS), manifest["purchase_models"]["neutral"]
        )
        self.assertNotIn("skipped_apps", manifest["source"])

    def test_neutral_app_cannot_claim_a_one_time_option(self):
        self.set_catalog_model("lumimathpro", "neutral")
        path, doc, app = self.catalog_app()
        app["one_time_option"] = True
        write_json(path, doc)
        reseal_catalog(self.pages)
        with patch.dict(APPS["lumimathpro"], {"purchase_model": "neutral"}):
            with self.assertRaisesRegex(ValueError, "App identity/purchase drift"):
                feeds.build(self.pages, now=NEW)

    def test_unknown_purchase_model_skips_only_that_app_with_an_error(self):
        for drop in (True, False):
            with self.subTest(dropped_from_catalog=drop):
                self.tearDown()
                self.setUp()
                self.set_catalog_model("lumimathpro", "free", drop=drop)
                with patch.dict(APPS["lumimathpro"], {"purchase_model": "mystery"}), \
                        patch("sys.stderr", new_callable=io.StringIO) as err:
                    result = feeds.build(self.pages, now=NEW)
                self.assertIn("::error::Owned feeds skipped lumimathpro", err.getvalue())
                self.assertIn("mystery", err.getvalue())
                self.assertEqual((ROSTER_APP_COUNT - 1) * 50, result["record_count"])
                manifest = feeds.read_manifest(self.pages)
                self.assertNotIn("lumimathpro", manifest["apps"])
                self.assertIn("lumimathpro", manifest["source"]["skipped_apps"])
                self.assertIsNone(self.owned_item("lumimathpro"))
                self.assertIsNotNone(self.owned_item("snapport"))

    def test_existing_purchase_models_keep_their_one_time_option(self):
        feeds.build(self.pages, now=NEW)
        document = feeds.read_json(self.pages / feeds.feed_path("en-US", "json_feed"))
        copies = feeds.load_copy(GEO)
        existing = [
            item for item in document["items"]
            if item["_owned_app"]["app_key"] not in REAL_NEUTRAL_KEYS
        ]
        self.assertEqual(ROSTER_APP_COUNT - len(REAL_NEUTRAL_KEYS), len(existing))
        for item in document["items"]:
            facts = item["_owned_app"]
            if facts["app_key"] in REAL_NEUTRAL_KEYS:
                # 真資料的 neutral 款照樣不可宣稱一次性選項。
                with self.subTest(neutral_app=facts["app_key"]):
                    self.assertEqual("neutral", facts["purchase_model"])
                    self.assertIs(False, facts["one_time_option"])
                    self.assertEqual(copies["en-US"]["neutral"], facts["purchase_label"])
        for item in existing:
            facts = item["_owned_app"]
            with self.subTest(app=facts["app_key"]):
                self.assertIn(facts["purchase_model"], feeds.ONE_TIME_MODELS)
                self.assertIs(True, facts["one_time_option"])
                self.assertEqual(copies["en-US"][facts["purchase_model"]], facts["purchase_label"])

    def test_foreign_script_is_rejected_even_when_declared_catalog_digest_is_resealed(self):
        path, doc, app = self.catalog_app("kn-IN")
        app["summary"] = "Lumi ಕರಡಿ与你一起探索数学的宇宙。"
        write_json(path, doc)
        reseal_catalog(self.pages)
        with self.assertRaisesRegex(ValueError, "Cross-script"):
            feeds.build(self.pages, now=NEW)

    def test_catalog_content_drift_and_mixed_generations_fail_closed(self):
        path, doc, app = self.catalog_app()
        app["untracked_fact"] = "changed"
        write_json(path, doc)
        with self.assertRaisesRegex(ValueError, "Catalog content digest"):
            feeds.build(self.pages, now=NEW)
        doc["content_digest"] = "0" * 64
        write_json(path, doc)
        with self.assertRaisesRegex(ValueError, "Mixed catalog generation"):
            feeds.build(self.pages, now=NEW)

    def test_native_source_drift_is_rejected_without_regenerating_catalog(self):
        original = build_pages_i18n.external_localized_values
        def values(key, locale, *args, **kwargs):
            result = original(key, locale, *args, **kwargs)
            if key == "lumimathpro" and locale == "en-US":
                result = {**result, "description": "New number practice with Lumi Math Pro."}
            return result
        with patch.object(build_pages_i18n, "external_localized_values", side_effect=values):
            with self.assertRaisesRegex(ValueError, "Stale catalog localization"):
                feeds.build(self.pages, now=NEW, check=True)

    def test_partial_output_fails_closed_before_publication(self):
        path = self.pages / "kn-IN/rss.xml"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "Partial or mixed"):
            feeds.read_manifest(self.pages)
        before = self.fingerprints()
        with self.assertRaisesRegex(ValueError, "source/output drift"):
            feeds.build(self.pages, now=NEW, check=True)
        self.assertEqual(before, self.fingerprints())

    def test_duplicate_json_keys_are_never_silently_accepted(self):
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            feeds.decode(b'{"locale":"en-US","locale":"kn-IN"}')

    def test_an_extra_locale_feed_cannot_be_hidden_outside_the_manifest(self):
        path = self.pages / "xx" / "feed.json"
        write_json(path, {"items": []})
        with self.assertRaisesRegex(ValueError, "exact 150-path set"):
            feeds.read_manifest(self.pages)
        before = self.fingerprints()
        with self.assertRaisesRegex(ValueError, "exact 150-path set"):
            feeds.build(self.pages, now=NEW)
        self.assertEqual(before, self.fingerprints())

    def test_sitemap_and_discovery_are_scoped_and_do_not_rewrite_foreign_dates(self):
        root = ET.parse(self.pages / feeds.SITEMAP)
        locations = {n.text for n in root.findall(f"{{{feeds.SITEMAP_NS}}}url/{{{feeds.SITEMAP_NS}}}loc")}
        expected = {feeds.url(feeds.DIRECTORY)} | {
            feeds.url(feeds.feed_path(loc, fmt)) for loc in OFFICIAL_LOCALES for fmt in feeds.FORMATS
        }
        self.assertEqual(expected, locations)
        global_index = (self.pages / "sitemap_index.xml").read_text()
        self.assertIn("<lastmod>2026-08-01</lastmod>", global_index)
        self.assertEqual(1, global_index.count(feeds.url(feeds.SITEMAP)))
        for locale in OFFICIAL_LOCALES:
            source = (self.pages / locale / "index.html").read_text()
            self.assertEqual(1, source.count(feeds.HEAD_START))
            for fmt, (_, mime) in feeds.FORMATS.items():
                self.assertIn(f'type="{mime}"', source)
                self.assertIn(feeds.url(feeds.feed_path(locale, fmt)), source)

    def test_broken_previous_dates_or_digests_cannot_silently_reset_ids(self):
        path = self.pages / "en-US/feed.json"
        doc = feeds.read_json(path)
        doc["items"][0]["date_published"] = NEW
        write_json(path, doc)
        with self.assertRaisesRegex(ValueError, "Reversed"):
            feeds.build(self.pages, now=NEW)

    def test_pair_source_gate_rejects_a_single_drifted_mirror(self):
        reference = self.root / "reference" / "geo"
        for name in feeds.SOURCE_FILES:
            target = reference / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(GEO / name, target)
        feeds.require_parity(GEO, reference)
        path = reference / "market_availability.py"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "Paired source drift"):
            feeds.require_parity(GEO, reference)


class PipelineContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = Path(os.environ.get(
            "OWNED_FEED_GUIDE_ROOT",
            GEO.parents[1] if GEO.parent.name == "_engine" else GEO / "pages",
        ))

    def test_regular_catalog_main_generates_owned_feeds_after_catalog(self):
        import portfolio_app_catalog_api as api
        calls = []
        with patch.object(api, "live_app_keys", return_value={"lumimathpro"}), \
             patch.object(api, "build", side_effect=lambda **kw: calls.append("catalog") or []), \
             patch.object(feeds, "build", side_effect=lambda *a, **kw: calls.append("feeds")):
            api.main()
        self.assertEqual(["catalog", "feeds"], calls)

    def test_both_daily_commits_and_both_rebase_paths_require_catalog_feed_closure(self):
        workflow = (self.guide / ".github/workflows/geo-daily.yml").read_text()
        english = workflow.split("- name: Commit English content first", 1)[1].split("git add -A", 1)[0]
        localized = workflow.split("- name: Verify localized output before commit", 1)[1].split("git add -A", 1)[0]
        for segment in (english, localized):
            self.assertIn("owned_app_feeds.py", segment)
            self.assertIn("--refresh-catalog", segment)
            self.assertIn("--check", segment)
        for function in ("reconcile_english_phase()", "reconcile_localized_phase()"):
            segment = workflow.split(function, 1)[1].split("parallel_unittest.py", 1)[0]
            self.assertIn("owned_app_feeds.py", segment)
            self.assertIn("--refresh-catalog", segment)
            self.assertIn("--check", segment)

    def test_upload_gate_binds_external_source_and_notifiers_use_durable_state(self):
        workflow = (self.guide / ".github/workflows/pages.yml").read_text()
        before_upload = workflow.split("actions/upload-pages-artifact@", 1)[0]
        self.assertIn('--reference-source "$source_dir/geo"', before_upload)
        self.assertIn("owned_feed_delivery.py prepare", before_upload)
        self.assertIn("actions/cache/restore@", before_upload)
        self.assertIn("--include-legacy", before_upload)
        for protocol in ("websub", "rsscloud"):
            self.assertIn(f"--protocol {protocol} --execute", workflow)
            self.assertNotIn(f'python3 "$RUNNER_TEMP/notify_{protocol}.py"', workflow)
        self.assertIn("if: always() && steps.prepare_owned_feeds.outcome == 'success'", workflow)
        self.assertIn("actions/cache/save@", workflow)
        self.assertIn("branches: [main]", workflow)

    def test_global_lastmod_stamper_leaves_owned_feed_dates_to_their_generator(self):
        import gen_sitemap_lastmod
        with patch.object(Path, "glob", return_value=[
            Path("sitemap_owned_feeds.xml"), Path("sitemap_apps.xml")
        ]):
            self.assertEqual([Path("sitemap_apps.xml")], gen_sitemap_lastmod._sitemap_paths(Path(".")))

    def test_pair_gate_rejects_backward_or_sideways_guide_gitlinks(self):
        import owned_feed_pair_gate as pair
        with patch.object(pair.subprocess, "run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, "backwards or sideways"):
                pair.require_ancestor(Path("guide"), "a" * 40, "b" * 40)
            run.return_value.returncode = 0
            pair.require_ancestor(Path("guide"), "a" * 40, "b" * 40)
        with patch.object(pair, "git", return_value="100644 blob abc geo/pages"):
            with self.assertRaisesRegex(ValueError, "canonical Guide gitlink"):
                pair.gitlink(Path("growth"), "HEAD")


def _committed_owned_feed_index() -> Path | None:
    # In the Guide this file sits two levels above _engine/geo; from a
    # GrowthEngine checkout it is found through an explicit Guide checkout.
    candidates = [GEO.parents[1] / feeds.INDEX]
    guide = os.environ.get("HIGH_INTENT_GUIDE_REPOSITORY")
    if guide:
        candidates.append(Path(guide) / feeds.INDEX)
    return next((path for path in candidates if path.is_file()), None)


class CommittedOwnedFeedSourceTests(unittest.TestCase):
    """Editing an owned-feed source file must regenerate feeds/owned-apps.json.

    Pages deploys run owned_app_feeds.py --check, which fails on any source
    digest drift (78a993b93a changed app_store_storefronts.py only). Catch it
    in the same change instead of at deploy time.
    """

    def test_committed_index_records_current_source_digests(self):
        index = _committed_owned_feed_index()
        if index is None:
            self.skipTest("Guide feeds/owned-apps.json is not mounted")
        recorded = json.loads(index.read_text(encoding="utf-8"))["source"][
            "source_files"
        ]
        current = feeds.source_hashes(GEO)
        drift = sorted(
            name for name in current if recorded.get(name) != current[name]
        )
        self.assertEqual(
            [],
            drift,
            "Owned-feed sources changed; run python3 _engine/geo/"
            "owned_app_feeds.py --pages-dir <guide> and commit "
            "feeds/owned-apps.json with the source change",
        )


if __name__ == "__main__":
    unittest.main()
