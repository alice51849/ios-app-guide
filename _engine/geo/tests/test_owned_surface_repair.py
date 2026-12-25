"""Edition identity and app-specific storefront regressions; no network."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

GEO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEO))

import app_store_storefronts as stores
import market_availability as market
import market_surface_policy as policy
import portfolio_app_catalog_api as catalog
import gen_store_attribution as attribution
import gen_social_previews as social
import publisher_intent_visuals as visuals
import app_install_decision_feeds as install_feeds
import queries
from official_locales import OFFICIAL_LOCALES

TARGET_IDS = {"6775773117"}
#: Trip Planet:2026-12-13 複查仍查無,2026-12-21 連查 3 次都查得到後移出名單。
TRIP_PLANET_ID = "6787193643"
#: Lumi 數學星球與 Pro:2026-12-13 複查仍查無,2026-12-25 連查 3 次都查得到後移出名單。
MATH_IDS = {"6778269699", "6776958488"}
CONTROL_ID = "6791658210"


class AppMarketContract(unittest.TestCase):
    def test_cn_exceptions_are_exactly_the_one_observed_app(self):
        self.assertEqual(TARGET_IDS, market.UNAVAILABLE_APP_MARKETS["zh-Hans"])
        self.assertEqual({"6775773117"}, set(market.APP_MARKET_LOOKUP_EVIDENCE_BY_APP))
        for app_id in TARGET_IDS:
            evidence = market.record_fields("zh-Hans", app_id)["market_availability"]["evidence"]
            self.assertIn(f"{app_id}", evidence["source_url"])
            self.assertIn(CONTROL_ID, evidence["source_url"])
            self.assertEqual(CONTROL_ID, evidence["lookup_control_app_id"])
        self.assertFalse(market.is_unavailable("zh-Hans"))
        self.assertFalse(market.is_unavailable("zh-Hans", CONTROL_ID))
        self.assertEqual(50, len(OFFICIAL_LOCALES))
        self.assertEqual("cn", stores.LOCALE_STOREFRONTS["zh-Hans"])

    def test_lumi_letters_lite_left_the_cn_list_on_recorded_lookups(self):
        """2026-12-13 country=cn 連查 3 次都查得到才移出;其餘四款同日複查仍查無。"""
        removed = "6778748533"
        self.assertFalse(market.is_unavailable("zh-Hans", removed))
        self.assertEqual({}, market.record_fields("zh-Hans", removed))
        self.assertEqual(
            f"https://apps.apple.com/cn/app/id{removed}",
            market.canonical_app_store_url_for(removed, "zh-Hans", "cn"),
        )
        rechecks = {
            (row["app_store_id"], row["observed_at"]): row
            for row in market.APP_MARKET_LOOKUP_RECHECKS
        }
        self.assertEqual(
            {(removed, "2026-12-13"), (TRIP_PLANET_ID, "2026-12-13"),
             (TRIP_PLANET_ID, "2026-12-21"),
             *((app_id, "2026-12-13") for app_id in TARGET_IDS | MATH_IDS),
             *((app_id, "2026-12-25") for app_id in MATH_IDS)},
            set(rechecks),
        )
        sold = {
            (removed, "2026-12-13"), (TRIP_PLANET_ID, "2026-12-21"),
            *((app_id, "2026-12-25") for app_id in MATH_IDS),
        }
        for (app_id, observed_at), row in rechecks.items():
            with self.subTest(app_id=app_id, observed_at=observed_at):
                self.assertEqual("CN", row["country"])
                self.assertIn(f"id={app_id}", row["source_url"])
                self.assertIn("country=cn", row["source_url"])
                if (app_id, observed_at) in sold:
                    self.assertEqual("REMOVED_NOW_SOLD", row["decision"])
                    self.assertEqual((1, 1, 1), row["lookup_results"])
                    self.assertIn("12 小時", row["rollback"])
                else:
                    self.assertEqual("STILL_NOT_SOLD", row["decision"])
                    self.assertEqual((0, 0, 0), row["lookup_results"])

    def test_trip_planet_left_the_cn_list_on_recorded_lookups(self):
        """2026-12-21 country=cn 連查 3 次都查得到才移出;當天其餘三款仍在名單。"""
        self.assertFalse(market.is_unavailable("zh-Hans", TRIP_PLANET_ID))
        self.assertEqual({}, market.record_fields("zh-Hans", TRIP_PLANET_ID))
        self.assertEqual(
            f"https://apps.apple.com/cn/app/id{TRIP_PLANET_ID}",
            market.canonical_app_store_url_for(TRIP_PLANET_ID, "zh-Hans", "cn"),
        )
        self.assertNotIn(TRIP_PLANET_ID, market.UNAVAILABLE_APP_MARKETS["zh-Hans"])
        self.assertEqual("cn", market.reinstated_storefront("zh-Hans", TRIP_PLANET_ID))

    def test_lumi_math_pair_left_the_cn_list_on_recorded_lookups(self):
        """2026-12-25 country=cn 連查 3 次都查得到才移出;只剩 Lumi 注音星球 Pro 在名單。"""
        for app_id in sorted(MATH_IDS):
            with self.subTest(app_id=app_id):
                self.assertFalse(market.is_unavailable("zh-Hans", app_id))
                self.assertEqual({}, market.record_fields("zh-Hans", app_id))
                self.assertEqual(
                    f"https://apps.apple.com/cn/app/id{app_id}",
                    market.canonical_app_store_url_for(app_id, "zh-Hans", "cn"),
                )
                self.assertNotIn(app_id, market.UNAVAILABLE_APP_MARKETS["zh-Hans"])
                self.assertEqual("cn", market.reinstated_storefront("zh-Hans", app_id))
                # 國家層級的孟加拉不受影響。
                self.assertTrue(market.is_unavailable("bn-BD", app_id))

    def test_every_listed_cn_cell_keeps_content_without_a_fallback(self):
        for app_id in TARGET_IDS:
            with self.subTest(app_id=app_id):
                fields = market.record_fields("zh-Hans", app_id)
                state = fields["market_availability"]
                self.assertEqual("N/A", state["value"])
                self.assertTrue(state["content_retained"])
                self.assertFalse(state["publishable"])
                self.assertFalse(state["facts_allowed"])
                self.assertEqual(0, state["outbox_count"])
                self.assertEqual(app_id, state["evidence"]["app_store_id"])
                self.assertEqual(0, state["evidence"]["lookup_app_results"])
                self.assertEqual(1, state["evidence"]["lookup_control_results"])
                direct = f"https://apps.apple.com/app/id{app_id}"
                self.assertIsNone(stores.verified_app_store_url(direct, "zh-Hans", {}))
                self.assertIsNone(stores.canonical_app_store_url_for(app_id, "zh-Hans"))
                for country in ("cn", "us", "in", None):
                    self.assertIsNone(
                        market.canonical_app_store_url_for(app_id, "zh-Hans", country)
                    )
                record = {
                    "locale": "zh-Hans", "app_store_id": app_id,
                    "app_store_url": None, **fields,
                }
                self.assertFalse(market.validate_record(record, url_fields=("app_store_url",)))
                for prefix in ("", "cn/", "us/"):
                    url = f"https://apps.apple.com/{prefix}app/id{app_id}"
                    with self.assertRaises(market.MarketUnavailable):
                        stores.validated_app_store_url(
                            url, expected_app_id=app_id, expected_locale="zh-Hans"
                        )

    def test_available_cn_control_uses_cn_and_other_locales_are_unchanged(self):
        availability = {"cn": frozenset({CONTROL_ID}), "us": frozenset(TARGET_IDS)}
        self.assertEqual(
            f"https://apps.apple.com/cn/app/id{CONTROL_ID}",
            stores.verified_app_store_url(
                f"https://apps.apple.com/app/id{CONTROL_ID}", "zh-Hans", availability
            ),
        )
        for app_id in TARGET_IDS:
            self.assertEqual(
                f"https://apps.apple.com/us/app/id{app_id}",
                stores.verified_app_store_url(
                    f"https://apps.apple.com/app/id{app_id}", "en-US", availability
                ),
            )
            self.assertIsNone(stores.verified_app_store_url(
                f"https://apps.apple.com/app/id{app_id}", "bn-BD", availability
            ))

    def test_stamper_localizes_verified_countryless_ctas_without_changing_app(self):
        for locale, country, app_id in [
            ("en-US", "us", "6776958488"),
            ("en-US", "us", "6778269699"),
            ("zh-Hans", "cn", CONTROL_ID),
        ]:
            source = f"https://apps.apple.com/app/id{app_id}?pt=118326163&ct=geo_ask&mt=8"
            self.assertEqual(
                source.replace("/app/", f"/{country}/app/"),
                attribution.final_store_url(
                    source, "geo_ask", "118326163", locale=locale,
                    availability={country: frozenset({app_id})}, app_id=app_id,
                ),
            )

    def test_na_requires_exact_evidence_not_an_unexplained_null(self):
        for app_id in TARGET_IDS:
            with self.assertRaises(ValueError):
                market.validate_record({
                    "locale": "zh-Hans", "app_store_id": app_id, "app_store_url": None
                }, url_fields=("app_store_url",))


class ExistingSurfaceContract(unittest.TestCase):
    def test_na_feed_xml_does_not_depend_on_global_namespace_registration(self):
        for format_name, source in (
            ("atom", '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'),
            ("rss", "<rss><channel></channel></rss>"),
        ):
            with self.subTest(format=format_name), patch.dict(ET._namespace_map):
                ET.register_namespace("first", "http://www.w3.org/2005/Atom")
                first = install_feeds._market_xml(source, "bn-BD", format_name)
                ET.register_namespace("second", "http://www.w3.org/2005/Atom")
                second = install_feeds._market_xml(source, "bn-BD", format_name)
                self.assertEqual(first, second)
                root = ET.fromstring(second)
                entries = root.findall(".//{" + install_feeds.SITE + "/market-availability}availability")
                self.assertEqual(1, len(entries))
                self.assertEqual("N/A", json.loads(entries[0].text)["value"])

    def test_gallery_date_changes_only_when_that_gallery_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"

            def render(locale, records, ui, modified, site):
                return f'<meta name="content-modified" content="{modified}">{records[0]}'

            previous = render("en-US", ["unchanged"], {}, "2026-09-11", "")
            path.write_text(previous)
            with patch.object(visuals, "render_gallery", side_effect=render), patch.object(
                visuals, "_final_gallery_content", side_effect=lambda path, source: source
            ):
                self.assertEqual("2026-09-11", visuals._gallery_modified(
                    path, "en-US", ["unchanged"], {}, "2026-09-12", ""
                ))
                self.assertEqual("2026-09-12", visuals._gallery_modified(
                    path, "en-US", ["changed"], {}, "2026-09-12", ""
                ))

    def test_cn_oembed_retains_preview_without_an_install_link(self):
        for app_id in TARGET_IDS:
            with self.subTest(app_id=app_id):
                document = social.oembed_document(
                    "数学学习", "https://open.cait518.cc/ios-app-guide/image.png",
                    "https://open.cait518.cc/ios-app-guide/zh-Hans/lumimathpro.html",
                    None, "zh-Hans", app_store_id=app_id,
                    buyer_intent_url="https://open.cait518.cc/ios-app-guide/preview.png",
                )
                self.assertEqual("rich", document["type"])
                self.assertIsNone(document["_lumi_app_store_url"])
                self.assertNotIn("apps.apple.com", document["html"])
                self.assertIn("preview.png", document["html"])
                self.assertFalse(document["market_availability"]["publishable"])
                ET.fromstring(
                    '<div xmlns="http://www.w3.org/1999/xhtml">'
                    f'{document["html"]}</div>'
                )

    def page(self, app_id):
        software = {
            "@type": "SoftwareApplication", "name": "数学学习",
            "url": f"https://apps.apple.com/app/id{app_id}",
            "offers": {"price": "4.99"},
        }
        return (
            '<html lang="zh-Hans"><head>'
            '<link rel="canonical" href="https://open.cait518.cc/ios-app-guide/zh-Hans/lumimathpro.html">'
            '<script type="application/ld+json">' + json.dumps(software) +
            '</script></head><body><main><p>保留完整的数学课程介绍。</p>'
            f'<a href="https://apps.apple.com/app/id{app_id}">下载</a>'
            '</main></body></html>'
        )

    def test_unavailable_single_app_html_is_idempotent_and_keeps_identity(self):
        for app_id in TARGET_IDS:
            with self.subTest(app_id=app_id):
                fixed = policy.enforce_html(self.page(app_id), "zh-Hans")
                self.assertIn("保留完整的数学课程介绍。", fixed)
                self.assertNotIn("apps.apple.com", fixed)
                self.assertNotIn('"offers"', fixed)
                self.assertIn(market.REASON_APP_NOT_SOLD, fixed)
                self.assertEqual({app_id}, policy.application_ids(fixed))
                self.assertEqual(fixed, policy.enforce_html(fixed, "zh-Hans"))

    def test_available_cn_page_is_not_quarantined(self):
        source = self.page(CONTROL_ID)
        self.assertEqual(source, policy.enforce_html(source, "zh-Hans"))

    def test_catalog_feed_retains_na_guid_content_and_date(self):
        app_id = "6775773117"
        app = {
            "app_store_id": app_id, "name": "注音学习", "summary": "完整的注音课程介绍。",
            "guide_url": "https://open.cait518.cc/ios-app-guide/zh-Hans/lumi.html",
            "search_terms": ["注音"], "app_store_url": None,
            **market.record_fields("zh-Hans", app_id),
        }
        first = catalog.feed_payload(
            "zh-Hans", "目录", [app], "2026-09-12", "a" * 64,
            timestamp="2026-09-12T12:00:00Z",
        )
        second = catalog.feed_payload(
            "zh-Hans", "目录", [app], "2026-09-12", "a" * 64,
            previous_items=first["items"], timestamp="2026-09-13T12:00:00Z",
        )
        self.assertEqual(first, second)
        self.assertEqual(1, len(first["items"]))
        item = first["items"][0]
        self.assertEqual(f"urn:apple:app:id{app_id}", item["id"])
        self.assertNotIn("external_url", item)
        self.assertIn(app["summary"], item["content_text"])
        self.assertEqual(app["market_availability"], item["_market_availability"])

    def test_math_complete_is_not_skipped_as_free_inheritance(self):
        question = "best complete math learning app for preschool and early grades"
        self.assertFalse(queries.is_inherited_query(
            "lumimathpro", question, {"lumimathpro", "lumimath"}
        ))



class ReinstatedCellContract(unittest.TestCase):
    """移出名單後的復原只動當初隔離寫下的痕跡;名單裡的格與 bn-BD 一律不碰。"""

    REINSTATED = "6778748533"

    def quarantined(self, app_id, *, locale="zh-Hans"):
        software = {
            "@type": "MobileApplication", "name": "Lumi Letters",
            "url": f"https://apps.apple.com/app/id{app_id}",
            "offers": {"price": "0"},
        }
        webpage = {
            "@type": "WebPage",
            "@id": f"https://open.cait518.cc/ios-app-guide/{locale}/lumiletters.html#webpage",
            "mainEntity": {"@id": f"https://apps.apple.com/app/id{app_id}"},
        }
        source = (
            f'<html lang="{locale}"><head>'
            f'<link rel="canonical" href="https://open.cait518.cc/ios-app-guide/{locale}/lumiletters.html">'
            '<script type="application/ld+json">' + json.dumps(software) + '</script>'
            '<script type="application/ld+json">' + json.dumps(webpage) + '</script>'
            '</head><body><main><p>保留完整的字母课程介绍。</p>'
            f'<a href="https://apps.apple.com/app/id{app_id}">下载</a>'
            '</main></body></html>'
        )
        listed = {**market.UNAVAILABLE_APP_MARKETS, "zh-Hans": market.UNAVAILABLE_APP_MARKETS["zh-Hans"] | {app_id}}
        with patch.dict(market.UNAVAILABLE_APP_MARKETS, listed):
            return policy.enforce_html(source, locale)

    def test_only_the_rechecked_removal_is_reinstated(self):
        self.assertEqual(
            {"zh-Hans": frozenset({self.REINSTATED, TRIP_PLANET_ID, *MATH_IDS})},
            market.reinstated_app_markets(),
        )
        self.assertEqual("cn", market.reinstated_storefront("zh-Hans", self.REINSTATED))
        for app_id in TARGET_IDS:
            with self.subTest(app_id=app_id):
                self.assertIsNone(market.reinstated_storefront("zh-Hans", app_id))
        self.assertEqual(frozenset(), policy.reinstated_ids("bn-BD"))
        self.assertEqual(frozenset(), policy.reinstated_ids("zh-Hant"))

    def test_rollback_to_the_list_stops_reinstatement(self):
        listed = {**market.UNAVAILABLE_APP_MARKETS, "zh-Hans": market.UNAVAILABLE_APP_MARKETS["zh-Hans"] | {self.REINSTATED}}
        page = self.quarantined(self.REINSTATED)
        with patch.dict(market.UNAVAILABLE_APP_MARKETS, listed):
            self.assertEqual(
                {"zh-Hans": frozenset({TRIP_PLANET_ID, *MATH_IDS})}, market.reinstated_app_markets()
            )
            self.assertIsNone(market.reinstated_storefront("zh-Hans", self.REINSTATED))
            self.assertEqual(page, policy.reinstate_html(page, "zh-Hans"))
            self.assertEqual(page, policy.enforce_html(page, "zh-Hans"))

    def test_quarantine_artifacts_are_reversed_to_the_cn_storefront(self):
        page = self.quarantined(self.REINSTATED)
        self.assertIn(f"urn:apple:app:id{self.REINSTATED}", page)
        self.assertIn('class="market-availability"', page)
        restored = policy.reinstate_html(page, "zh-Hans")
        self.assertNotIn("urn:apple:app:id", restored)
        self.assertNotIn("market-availability", restored)
        self.assertNotIn(market.REASON_APP_NOT_SOLD, restored)
        self.assertIn("保留完整的字母课程介绍。", restored)
        self.assertIn(f'"@id":"https://apps.apple.com/app/id{self.REINSTATED}"', restored)
        self.assertIn(f'"url":"https://apps.apple.com/cn/app/id{self.REINSTATED}"', restored)
        self.assertIn(f'"mainEntity":{{"@id":"https://apps.apple.com/app/id{self.REINSTATED}"}}', restored)
        self.assertEqual({self.REINSTATED}, policy.application_ids(restored))
        # enforce_html 把第一個商店連結換成「連結文字＋說明」;復原時把那段文字包回 cn 連結。
        self.assertIn(
            f'<a href="https://apps.apple.com/cn/app/id{self.REINSTATED}" rel="nofollow noopener">下载</a>',
            restored,
        )
        answer = policy.reinstate_html(page, "zh-Hans", "zh-Hans/answers/best-learn-letters-app.html")
        self.assertIn(f'<a class="cta" href="https://apps.apple.com/cn/app/id{self.REINSTATED}"', answer)
        self.assertEqual(restored, policy.reinstate_html(restored, "zh-Hans"))
        # 已可售的格不會被 enforce_html 再隔離。
        self.assertEqual(restored, policy.enforce_html(restored, "zh-Hans"))

    def test_listed_and_locale_level_cells_are_never_reinstated(self):
        for app_id in TARGET_IDS:
            with self.subTest(app_id=app_id):
                page = policy.enforce_html(ExistingSurfaceContract.page(None, app_id), "zh-Hans")
                self.assertEqual(page, policy.reinstate_html(page, "zh-Hans"))
        bengali = policy.enforce_html(ExistingSurfaceContract.page(None, self.REINSTATED).replace(
            'lang="zh-Hans"', 'lang="bn-BD"').replace("/zh-Hans/", "/bn-BD/"), "bn-BD")
        self.assertIn(f"urn:apple:app:id{self.REINSTATED}", bengali)
        self.assertEqual(bengali, policy.reinstate_html(bengali, "bn-BD"))

    def test_catalog_feed_item_regains_store_link_without_the_note(self):
        note = market.APP_NOT_SOLD_NOTES["zh-Hans"]
        item = {
            "id": f"urn:apple:app:id{self.REINSTATED}",
            "url": "https://open.cait518.cc/ios-app-guide/zh-Hans/lumiletters.html",
            "content_text": f"先试玩字母 A。 {note}",
            "language": "zh-Hans",
            "_market_availability": market.withdrawn_app_record(self.REINSTATED),
        }
        listed_id = sorted(TARGET_IDS)[0]
        listed = {
            **item, "id": f"urn:apple:app:id{listed_id}",
            "_market_availability": market.record_fields("zh-Hans", listed_id)["market_availability"],
        }
        restored = policy.reinstate_json([item, listed], "zh-Hans")
        self.assertEqual(
            {
                "id": f"https://apps.apple.com/app/id{self.REINSTATED}",
                "url": item["url"],
                "content_text": "先试玩字母 A。",
                "language": "zh-Hans",
                "external_url": f"https://apps.apple.com/cn/app/id{self.REINSTATED}",
            },
            restored[0],
        )
        self.assertEqual(listed, restored[1])

    def test_tree_pass_rewraps_with_the_final_attributed_link(self):
        import os
        import gen_market_availability as gen

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"APP_STORE_PROVIDER_TOKEN": "118326163"}):
            pages = Path(tmp)
            (pages / "zh-Hans/answers").mkdir(parents=True)
            target = pages / "zh-Hans/answers/best-learn-letters-app.html"
            target.write_text(self.quarantined(self.REINSTATED), encoding="utf-8")
            self.assertEqual(["zh-Hans/answers/best-learn-letters-app.html"], gen.reinstate(pages)["paths"])
            restored = target.read_text(encoding="utf-8")
            self.assertIn(
                f'<a class="cta" href="https://apps.apple.com/cn/app/id{self.REINSTATED}'
                '?pt=118326163&amp;ct=geo_ask&amp;mt=8" rel="nofollow noopener">下载</a>',
                restored,
            )
            self.assertEqual(0, gen.reinstate(pages)["changed"])

    def test_tree_pass_touches_only_reinstated_cells_and_is_idempotent(self):
        import gen_market_availability as gen

        listed_id = sorted(TARGET_IDS)[0]
        record = {
            "locale": "zh-Hans", "app_store_id": self.REINSTATED, "app_store_url": None,
            **{"market_availability": market.withdrawn_app_record(self.REINSTATED)},
        }
        still_listed = {
            "locale": "zh-Hans", "app_store_id": listed_id, "app_store_url": None,
            **market.record_fields("zh-Hans", listed_id),
        }
        with tempfile.TemporaryDirectory() as tmp:
            pages = Path(tmp)
            (pages / "zh-Hans").mkdir()
            (pages / "bn-BD").mkdir()
            (pages / "api").mkdir()
            (pages / "zh-Hans/lumiletters.html").write_text(self.quarantined(self.REINSTATED), encoding="utf-8")
            listed_page = policy.enforce_html(ExistingSurfaceContract.page(None, listed_id), "zh-Hans")
            (pages / "zh-Hans/lumi.html").write_text(listed_page, encoding="utf-8")
            bengali = self.quarantined(self.REINSTATED, locale="bn-BD")
            (pages / "bn-BD/lumiletters.html").write_text(bengali, encoding="utf-8")
            feed = json.dumps({"records": [record, still_listed]}, ensure_ascii=False, indent=4) + "\n"
            (pages / "api/zh-Hans.json").write_text(feed, encoding="utf-8")
            report = gen.reinstate(pages)
            self.assertEqual(
                {"zh-Hans": sorted([self.REINSTATED, TRIP_PLANET_ID, *MATH_IDS])}, report["reinstated"]
            )
            self.assertEqual(["api/zh-Hans.json", "zh-Hans/lumiletters.html"], sorted(report["paths"]))
            self.assertEqual(listed_page, (pages / "zh-Hans/lumi.html").read_text(encoding="utf-8"))
            self.assertEqual(bengali, (pages / "bn-BD/lumiletters.html").read_text(encoding="utf-8"))
            rewritten = (pages / "api/zh-Hans.json").read_text(encoding="utf-8")
            self.assertTrue(rewritten.startswith('{\n    "records": [\n        {'))  # 4-space indent kept
            records = json.loads(rewritten)["records"]
            self.assertEqual(f"https://apps.apple.com/cn/app/id{self.REINSTATED}", records[0]["app_store_url"])
            self.assertNotIn("market_availability", records[0])
            self.assertTrue(market.validate_record(records[0], url_fields=("app_store_url",)))
            self.assertEqual(still_listed, records[1])
            self.assertEqual(0, gen.reinstate(pages)["changed"])
            self.assertEqual(0, gen.reinstate(pages, check=True)["changed"])


if __name__ == "__main__":
    unittest.main()
