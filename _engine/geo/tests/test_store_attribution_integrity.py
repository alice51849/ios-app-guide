"""Offline attribution matrix: full live roster × 50 locales × public formats."""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import re
import market_availability as market
import market_surface_policy
from market_contract_assertions import assert_blocked_page, assert_blocked_record
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.parse
import zipfile


GEO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(GEO), str(GEO.parent / "social")]

import app_store_storefronts as stores
import audit_store_attribution as audit
import gen_app_store_qr_ctas as qr
import gen_store_attribution as attribution
from live_app_manifest import canonical_manifest
from official_locales import OFFICIAL_LOCALES
from videogen.registry import APPSTORE


PROVIDER = "123456789"
# Availability below is synthetic test data, never a new Apple availability claim.
LIVE_APPS = {
    key: app["app_id"] for key, app in canonical_manifest()["apps"].items()
}
APP_LOCALE_COUNT = len(LIVE_APPS) * len(OFFICIAL_LOCALES)
PUBLISHABLE_CELL_COUNT = sum(
    not market.is_unavailable(locale, app_id)
    for app_id in LIVE_APPS.values() for locale in OFFICIAL_LOCALES
)
AVAILABILITY = {
    country: frozenset(LIVE_APPS.values())
    for country in stores.LOCALE_STOREFRONTS.values()
}
APP_ID = LIVE_APPS["lumibopomofo"]


def store_url(app_id=APP_ID, locale="en-US", campaign="geo_pick"):
    return stores.required_campaign_app_store_url(
        stores.localized_app_store_url(f"https://apps.apple.com/app/id{app_id}", locale),
        campaign, provider_token=PROVIDER, expected_locale=locale,
        expected_app_id=app_id, availability=AVAILABILITY,
    )


def record(app_id=APP_ID, locale="en-US"):
    return {
        "app_store_id": app_id, "locale": locale,
        "canonical_app_store_url": None if market.is_unavailable(locale, app_id) else f"https://apps.apple.com/app/id{app_id}",
        "app_store_url": None if market.is_unavailable(locale, app_id) else store_url(app_id, locale),
        **market.record_fields(locale, app_id),
    }


def document(url, locale="en-US", key="app", app_id=None):
    canonical = f"https://example.com/{locale}/{key}.html"
    if url is None:
        return (
            f'<html lang="{locale}"><head><link rel="canonical" href="{canonical}"></head>'
            f'<body>{market.note_html(locale, app_id=app_id)}</body></html>'
        )
    return (
        f'<html lang="{locale}"><head><link rel="canonical" href="{canonical}">'
        f'<link rel="alternate" hreflang="{locale}" href="{canonical}"></head>'
        f'<body><a href="{html.escape(url, quote=True)}">App Store</a></body></html>'
    )


class AttributionIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.environment = mock.patch.dict(os.environ, {stores.PROVIDER_TOKEN_ENV: PROVIDER})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        (GEO / "pages").mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="attribution-test-")
        self.addCleanup(self.directory.cleanup)
        self.pages = Path(self.directory.name)

    def audit(self, source, relative, **kwargs):
        return audit.audit_source(
            source, relative, provider=PROVIDER, availability=AVAILABILITY, **kwargs
        )

    def test_croissant_qualified_identity_stays_clean_but_cta_is_required(self):
        canonical = f"https://apps.apple.com/app/id{APP_ID}"
        example = {
            "publisher_intents/canonical_app_store_url": canonical,
            "publisher_intents/app_store_url": store_url(),
        }
        payload = {"recordSet": [{"examples": [example]}]}
        relative = "data/publisher.croissant.jsonld"
        self.audit(json.dumps(payload), relative)
        example["publisher_intents/app_store_url"] = canonical
        with self.assertRaises(ValueError):
            self.audit(json.dumps(payload), relative)
        example["publisher_intents/app_store_url"] = store_url()
        example["publisher_intents/canonical_app_store_url"] = store_url()
        with self.assertRaises(ValueError):
            self.audit(json.dumps(payload), relative)

    def test_zhuyin_dataset_related_app_has_real_campaign_attribution(self):
        import gen_data_hub

        payload = gen_data_hub.zhuyin_json()
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(payload["relatedApp"]).query)
        self.assertEqual([PROVIDER], query["pt"])
        self.assertEqual(["geo_pick"], query["ct"])
        self.audit(json.dumps(payload), "data/zhuyin-bopomofo.json")

    def test_app_page_campaign_is_page_specific_and_bound_to_its_app(self):
        # 裁定 2026-11-21_rescue 第 111 項第 3 點：Trip Planet en-US 既有 App 頁一頁一碼。
        trip_id = "6787193643"
        code = "iag_tripplanet_us_kidsgames"
        self.assertEqual(code, attribution.campaign_token("en-US/tripplanet.html"))
        self.assertEqual(code, attribution.campaign_token("/en-US/tripplanet.html"))
        self.assertEqual("geo_pick", attribution.campaign_token("en-GB/tripplanet.html"))
        self.assertEqual("geo_pick", attribution.campaign_token("en-US/hubs/tripplanet.html"))
        self.assertLessEqual(len(code), attribution.MAX_TOKEN)
        self.assertTrue(attribution.app_bound_campaign(code, trip_id))
        self.assertFalse(attribution.app_bound_campaign(code, APP_ID))
        trip = attribution.final_store_url(
            f"https://apps.apple.com/us/app/id{trip_id}?pt={PROVIDER}&mt=8",
            code, PROVIDER, locale="en-US", availability=AVAILABILITY, app_id=trip_id,
        )
        self.assertEqual(f"https://apps.apple.com/us/app/id{trip_id}?pt={PROVIDER}&ct={code}&mt=8", trip)
        other = attribution.final_store_url(
            f"https://apps.apple.com/us/app/id{APP_ID}?pt={PROVIDER}&mt=8",
            code, PROVIDER, locale="en-US", availability=AVAILABILITY, app_id=APP_ID,
        )
        self.assertEqual(f"https://apps.apple.com/us/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8", other)

    # 交辦 G5（2026-11-23）：JellyDay 指南站七頁的頁專屬碼由資料表 data/app_page_campaigns.json 保留，
    # 每日重產不再蓋成 geo_pick；同目錄其他頁照舊 geo_pick。
    JELLYDAY_PAGE_CAMPAIGNS = {
        "apps/jellyday/index.html": ("sup_jellyday_en_1122", "us"),
        "apps/jellyday/l/ja/index.html": ("sup_jellyday_ja_1122", "jp"),
        "apps/jellyday/l/ko/index.html": ("sup_jellyday_ko_1122", "kr"),
        "apps/jellyday/l/zh-Hans/index.html": ("sup_jellyday_zhhans_1122", "cn"),
        "apps/jellyday/l/zh-Hant/index.html": ("sup_jellyday_zhhant_1122", "tw"),
        "apps/jellyday/visual-daily-planner-timeline.html": ("sqb1121_jellyday_us_timeline", "us"),
        "apps/jellyday/l/zh-Hant/visual-daily-planner-timeline.html": ("sqb1121_jellyday_tw_timeline", "tw"),
        # 小組 B 誠實比較頁（11-27 部署後被重產蓋成 geo_pick，11-28 補表）。
        "apps/jellyday/visual-planner-apps-compared.html": ("sqb1127_jellyday_cmp", "us"),
    }

    # 誠實比較頁（data/honest_compare_v1.json，2026-11-29）：既有 App 頁改成比較頁，頁專屬碼也進資料表。
    HONEST_COMPARE_PAGE_CAMPAIGNS = {
        "fr-FR/duowallpaperstudio.html": ("iag_cmp_duo_fr_1129", "6824946559"),
        "fr-FR/snapportlite.html": ("iag_cmp_snapl_fr_1129", "6792856304"),
    }

    def test_jellyday_guide_pages_keep_page_specific_campaign_from_data_table(self):
        jelly_id = LIVE_APPS["jellyday"]
        table = attribution.load_app_page_campaigns()
        self.assertEqual(
            {**{page: (code, jelly_id) for page, (code, _) in self.JELLYDAY_PAGE_CAMPAIGNS.items()},
             **self.HONEST_COMPARE_PAGE_CAMPAIGNS,
             "ja/mochi.html": ("iag_mochi_ja_buy1225", "6785004775")}, table,
        )
        for page, (code, _) in self.JELLYDAY_PAGE_CAMPAIGNS.items():
            self.assertEqual((code, jelly_id), attribution.APP_PAGE_CAMPAIGNS[page])
            self.assertEqual(code, attribution.campaign_token(page))
            self.assertTrue(attribution.app_bound_campaign(code, jelly_id))
            self.assertFalse(attribution.app_bound_campaign(code, APP_ID))
        # 只動表內這八頁：同款其他頁、決策頁、別款頁照舊。
        for page in (
            "apps/jellyday/privacy.html", "apps/jellyday/l/ja/support.html",
            "apps/jellyday/decision/l/en-US/index.html", "apps/mochi/index.html",
            "apps/jellyday/l/en-GB/index.html",
        ):
            self.assertEqual("geo_pick", attribution.campaign_token(page))
        # 既有 Trip Planet 頁專屬碼不受資料表影響。
        self.assertEqual("iag_tripplanet_us_kidsgames", attribution.campaign_token("en-US/tripplanet.html"))

    def test_jellyday_guide_pages_survive_daily_restamp(self):
        jelly_id = LIVE_APPS["jellyday"]
        availability = {country: frozenset(LIVE_APPS.values()) for country in stores.LOCALE_STOREFRONTS.values()}
        for page, (code, country) in self.JELLYDAY_PAGE_CAMPAIGNS.items():
            # 重產前已被蓋成 geo_pick 的線上樣子，與一條別款連結。
            source = (
                '<html lang="en"><body>'
                f'<a href="https://apps.apple.com/{country}/app/id{jelly_id}?pt={PROVIDER}&amp;ct=geo_pick&amp;mt=8">Get</a>'
                f'<a href="https://apps.apple.com/{country}/app/id{APP_ID}?pt={PROVIDER}&amp;ct=geo_pick&amp;mt=8">Other</a>'
                '</body></html>'
            )
            target = self.pages / page
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source)
        decision = self.pages / "apps/jellyday/decision/l/en-US/index.html"
        decision.parent.mkdir(parents=True)
        decision.write_text(
            '<html lang="en-US"><body>'
            f'<a href="https://apps.apple.com/us/app/id{jelly_id}?pt={PROVIDER}&amp;mt=8">Get</a>'
            '</body></html>'
        )
        with mock.patch.object(attribution, "load_storefront_availability", return_value=availability):
            attribution.generate(self.pages, check=False)
            for page, (code, country) in self.JELLYDAY_PAGE_CAMPAIGNS.items():
                stamped = (self.pages / page).read_text()
                self.assertIn(f"id{jelly_id}?pt={PROVIDER}&amp;ct={code}&amp;mt=8", stamped, page)
                self.assertIn(f"id{APP_ID}?pt={PROVIDER}&amp;ct=geo_pick&amp;mt=8", stamped, page)
                self.assertEqual(1, stamped.count("ct=geo_pick"), page)
            # 同款決策頁（不在表內）照舊出 geo_pick。
            self.assertIn("ct=geo_pick", decision.read_text())
            self.assertNotIn("sup_jellyday", decision.read_text())
            # 第二次重產不變（冪等）。
            before = {page: (self.pages / page).read_text() for page in self.JELLYDAY_PAGE_CAMPAIGNS}
            attribution.generate(self.pages, check=False)
            self.assertEqual(before, {page: (self.pages / page).read_text() for page in before})

    def test_app_page_campaign_table_rejects_bad_entries(self):
        for entry in (
            {"campaign": "bad-code", "app_id": "6835673714"},
            {"campaign": "x" * (attribution.MAX_TOKEN + 1), "app_id": "6835673714"},
            {"campaign": "ok_code", "app_id": "jellyday"},
        ):
            path = self.pages / "table.json"
            path.write_text(json.dumps({"pages": {"apps/x/index.html": entry}}))
            with self.assertRaises(ValueError):
                attribution.load_app_page_campaigns(path)
        path.write_text(json.dumps({"pages": {"apps/x/": {"campaign": "ok_code", "app_id": "6835673714"}}}))
        with self.assertRaises(ValueError):
            attribution.load_app_page_campaigns(path)

    def test_full_live_roster_50_locales_across_all_text_delivery_formats(self):
        import portfolio_app_catalog_api as api
        import gen_github_discovery_readmes as discovery

        self.assertEqual({
            key: str(APPSTORE[key]) for key in canonical_manifest()["apps"]
        }, LIVE_APPS)
        self.assertIn("zipbox", LIVE_APPS)
        self.assertEqual(len(LIVE_APPS), len(set(LIVE_APPS.values())))
        self.assertEqual(50, len(OFFICIAL_LOCALES))
        cells = 0
        for key, app_id in LIVE_APPS.items():
            for locale in OFFICIAL_LOCALES:
                payload = record(app_id, locale)
                if market.is_unavailable(locale, app_id):
                    assert_blocked_record(self, payload)
                    app = {**payload, "key": key, "name": key, "summary": "Verified app.",
                           "search_terms": ["app"], "guide_url": f"https://example.com/{locale}/{key}.html"}
                    feed = api.feed_payload(locale, "Catalog", [app], "2026-09-05", "a" * 64)
                    self.assertEqual(len(feed["items"]), 0 if locale == "bn-BD" else 1)
                    self.assertTrue(all("external_url" not in item for item in feed["items"]))
                    if locale == "zh-Hans":
                        self.assertEqual(
                            f"urn:apple:app:id{app_id}",
                            feed["items"][0]["id"],
                        )
                    csv_file = io.StringIO()
                    writer = csv.DictWriter(csv_file, fieldnames=list(payload))
                    writer.writeheader()
                    writer.writerow({**payload, "market_availability": json.dumps(payload["market_availability"])})
                    note = market.note(locale, app_id=app_id) + "\nmarket_availability: " + json.dumps(payload["market_availability"])
                    documents = {
                        f"{locale}/apps/app.html": document(None, locale, app_id=app_id),
                        f"api/v1/catalog/locales/{locale}.json": json.dumps(api.catalog_payload(locale, [app], "2026-09-05", "a" * 64)),
                        f"api/v1/catalog/feeds/{locale}.json": json.dumps(feed),
                        f"{locale}/feed.jsonl": json.dumps(payload) + "\n",
                        f"{locale}/feed.csv": csv_file.getvalue(),
                        f"{locale}/feed.xml": "<feed><availability>" + html.escape(json.dumps(payload["market_availability"])) + "</availability></feed>",
                        f"{locale}/rss.xml": "<rss><channel><description>" + html.escape(note) + "</description></channel></rss>",
                        f"{locale}/downloads/plan.txt": note,
                        f"{locale}/downloads/plan.md": note,
                        f"{locale}/README.md": note,
                        f"{locale}/downloads/plan.ics": "BEGIN:VCALENDAR\nDESCRIPTION:" + note + "\nEND:VCALENDAR",
                        f"{locale}/tools/result.js": "const result=" + json.dumps(payload) + ";",
                    }
                    for relative, source in documents.items():
                        with self.subTest(app=app_id, locale=locale, output=relative):
                            self.assertNotIn("apps.apple.com", source)
                            self.assertIn("MARKET_UNAVAILABLE_OR_UNVERIFIED", source)
                            refs = self.audit(source, relative)
                            self.assertTrue(all(ref.identity for ref in refs))
                    cells += 1
                    continue
                url = payload["app_store_url"]
                canonical = payload["canonical_app_store_url"]
                escaped = html.escape(url, quote=True)
                csv_file = io.StringIO()
                writer = csv.DictWriter(csv_file, fieldnames=list(payload))
                writer.writeheader()
                writer.writerow(payload)
                app = {**payload, "key": key, "name": key, "summary": "Verified app.",
                       "search_terms": ["app"], "guide_url": f"https://example.com/{locale}/{key}.html"}
                feed = api.feed_payload(
                    locale, "Catalog", [app], "2026-09-05", "a" * 64,
                    timestamp="2026-09-05T00:00:00Z",
                )
                documents = {
                    f"{locale}/apps/app.html": document(url, locale),
                    f"api/v1/catalog/locales/{locale}.json": json.dumps(api.catalog_payload(locale, [app], "2026-09-05", "a" * 64)),
                    f"api/v1/catalog/feeds/{locale}.json": json.dumps(feed),
                    f"{locale}/feed.jsonl": json.dumps(payload) + "\n",
                    f"{locale}/feed.csv": csv_file.getvalue(),
                    f"{locale}/feed.xml": (
                        f'<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="{locale}">'
                        f"<entry><id>{canonical}</id><link rel=\"enclosure\" href=\"{escaped}\"/>"
                        f'<content type="html">{html.escape(f"<a href={chr(34)}{escaped}{chr(34)}>Get</a>")}</content>'
                        "</entry></feed>"
                    ),
                    f"{locale}/rss.xml": (
                        f"<rss><channel><item><guid>{canonical}</guid><link>{escaped}</link>"
                        f"<description>{html.escape(f'<a href={chr(34)}{escaped}{chr(34)}>Get</a>')}</description>"
                        "</item></channel></rss>"
                    ),
                    f"{locale}/downloads/plan.txt": f"App Store: {url}\n",
                    f"{locale}/downloads/plan.md": f"[App Store]({url})\n",
                    f"{locale}/README.md": f"[App Store]({discovery.github_store_url(payload)})\n",
                    f"{locale}/downloads/plan.ics": f"BEGIN:VCALENDAR\nURL:{url}\nEND:VCALENDAR\n",
                    f"{locale}/tools/result.js": "const result=" + json.dumps(payload).replace("&", r"\u0026") + ";",
                }
                for relative, source in documents.items():
                    with self.subTest(app=app_id, locale=locale, output=relative):
                        refs = self.audit(source, relative)
                        self.assertTrue(any(not ref.identity for ref in refs))
                        for ref in refs:
                            if not ref.identity:
                                self.assertEqual(url, ref.url)
                cells += 1
        self.assertEqual(APP_LOCALE_COUNT, cells)

    def test_qr_urls_cover_all_app_locale_pairs(self):
        for app_id in LIVE_APPS.values():
            for locale in OFFICIAL_LOCALES:
                with self.subTest(app=app_id, locale=locale):
                    if market.is_unavailable(locale, app_id):
                        country = stores.LOCALE_STOREFRONTS[locale]
                        url = f"https://apps.apple.com/{country}/app/id{app_id}?pt={PROVIDER}&ct=geo_pick&mt=8"
                        with self.assertRaises(ValueError):
                            self.audit(document(url, locale), f"{locale}/apps/app.html")
                        self.assertEqual(self.audit(document(None, locale, app_id=app_id), f"{locale}/apps/app.html"), [])
                        if locale == "zh-Hans":
                            with self.assertRaises(ValueError):
                                store_url(app_id, locale)
                        continue
                    url = store_url(app_id, locale)
                    relative = qr.qr_asset_relative(app_id, url)
                    digest = hashlib.sha256(url.encode()).hexdigest()[:20]
                    self.assertEqual(f"id{app_id}-{digest}.svg", relative.name)
                    source = (
                        f'<a class="app-store-qr-card__link" href="{html.escape(url)}">'
                        f'<img class="app-store-qr-card__image" src="/{relative}"></a>'
                    )
                    self.audit(source, f"{locale}/apps/app.html")

    def test_required_helper_rejects_missing_provider_or_invalid_destinations(self):
        with mock.patch.dict(os.environ, {stores.PROVIDER_TOKEN_ENV: ""}):
            with self.assertRaisesRegex(ValueError, "Missing App Store campaign"):
                stores.required_campaign_app_store_url(
                    f"https://apps.apple.com/app/id{APP_ID}", "geo_pick"
                )
        for value in (
            "", "https://example.com/app/id" + APP_ID,
            f"https://apps.apple.com.evil/app/id{APP_ID}",
            f"http://apps.apple.com/us/app/id{APP_ID}",
            f"https://apps.apple.com/bd/app/id{APP_ID}",
            store_url().replace("/us/", "/jp/"),
            store_url().replace("mt=8", "mt=9"),
            store_url() + "&ct=geo_ask",
            store_url() + "&unknown=value",
            store_url().replace(APP_ID, "1111111111"),
        ):
            with self.subTest(url=value), self.assertRaises(ValueError):
                stores.required_campaign_app_store_url(
                    value, "geo_pick", provider_token=PROVIDER,
                    expected_locale="en-US", expected_app_id=APP_ID,
                    availability=AVAILABILITY,
                )

    def test_partial_or_foreign_provider_never_passes_read_only_audit(self):
        complete = store_url()
        for invalid in (
            complete.split("?")[0],
            complete.replace("&ct=geo_pick", ""),
            complete.replace("&mt=8", ""),
            complete.replace(f"pt={PROVIDER}&", ""),
            complete.replace(PROVIDER, "987654321"),
            complete.replace("geo_pick", "iag_api_en_us"),
        ):
            with self.subTest(url=invalid), self.assertRaises(ValueError):
                self.audit(document(invalid), "apps/app.html")

    def test_missing_record_and_cta_links_fail_closed(self):
        cases = (
            ("api/v1/catalog/en-US.json", json.dumps({"apps": [{"app_store_id": APP_ID}]})),
            ("api/v1/catalog/en-US.json", json.dumps({**record(), "app_store_url": ""})),
            ("api/v1/catalog/en-US.json", json.dumps({**record(), "app_store_url": None})),
            ("api/v1/feed/en-US.json", json.dumps({"items": [{"id": f"https://apps.apple.com/app/id{APP_ID}"}]})),
            ("en-US/app.html", '<a class="app-store-cta">App Store</a>'),
            ("en-US/app.html", '<button data-app-store-url="">Share</button>'),
            ("en-US/app.html", '<button data-app-store-url="https://example.com">Share</button>'),
            ("en-US/app.html", '<button data-app-store-url="https://apps.apple.com/developer/id1136144960">Share</button>'),
            ("en-US/app.html", '<section class="app-store-qr-card"></section>'),
            ("en-US/tools/result.js", 'const data={"app_store_url":""};'),
        )
        for relative, source in cases:
            with self.subTest(output=relative), self.assertRaises(ValueError):
                self.audit(source, relative)

    def test_wrong_storefront_and_wrong_feed_app_fail_closed(self):
        payload = record(locale="ja")
        payload["app_store_url"] = store_url(locale="zh-Hant")
        with self.assertRaisesRegex(ValueError, "storefront mismatch"):
            self.audit(json.dumps(payload), "api/v1/catalog/ja.json")
        payload = {"items": [{"id": f"https://apps.apple.com/app/id{APP_ID}", "external_url": store_url().replace(APP_ID, "1111111111")}]}
        with self.assertRaises(ValueError):
            self.audit(json.dumps(payload), "api/v1/feed/en-US.json")

    def test_canonical_hreflang_and_entity_identifiers_are_never_tracked(self):
        for source in (
            '<link rel="canonical" href="https://example.com/app?ct=geo_pick">',
            '<link rel="alternate" hreflang="ja" href="https://example.com/ja?utm_source=geo">',
            f'<script type="application/ld+json">{json.dumps({"@id": store_url()})}</script>',
            f'<script type="application/ld+json">{json.dumps({"sameAs": store_url()})}</script>',
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.audit(source, "en-US/app.html")

    def test_developer_identity_is_clean_but_cannot_replace_an_app_cta(self):
        developer = "https://apps.apple.com/developer/id1136144960"
        source = f'<a href="{developer}">Publisher</a>' + document(store_url())
        updated, changes = attribution.rewrite(source, "geo_pick", PROVIDER)
        self.assertEqual(0, changes)
        refs = self.audit(updated, "en-US/app.html")
        self.assertEqual(1, sum(ref.identity for ref in refs))
        self.assertIn(f'href="{developer}"', updated)
        self.assertEqual([True], [
            ref.identity for ref in self.audit(f"[Publisher]({developer})", "llms.txt")
        ])
        with self.assertRaisesRegex(ValueError, "developer profile"):
            self.audit(json.dumps({**record(), "app_store_url": developer}), "api/app.json")
        self.audit(json.dumps({
            "id": f"https://apps.apple.com/app/id{APP_ID}", "app_store_url": store_url()
        }), "api/app.json")

    def test_non_cta_manifest_feed_metadata_and_runtime_selectors_are_distinguished(self):
        manifest = {
            "schemaVersion": "1", "appStoreId": APP_ID,
            "urlPattern": "https://example.com/{locale}/", "pagesPerLocale": 2,
        }
        self.assertEqual([], self.audit(json.dumps(manifest), "apps/app/site-manifest.json"))
        item = {
            "id": "https://example.com/guide", "external_url": store_url(locale="ar-SA"),
            "content_text": "Verified app.",
            "_lumi_install": {"app_store_id": APP_ID},
        }
        refs = self.audit(
            json.dumps({"language": "ar-SA", "items": [item]}),
            "data/feeds/ar-SA.feed.json",
        )
        self.assertEqual([store_url(locale="ar-SA")], [ref.url for ref in refs])
        item.pop("external_url")
        with self.assertRaisesRegex(ValueError, "Missing App Store link"):
            self.audit(json.dumps({"items": [item]}), "data/feeds/ar-SA.feed.json")
        source = (
            'const selector=\'main a[href^="https://apps.apple.com/"]\';'
            'if (href.startsWith("https://apps.apple.com/")) show();'
        )
        self.assertEqual([], self.audit(source, "assets/cta.js"))
        script = f"<script>{source}</script>"
        self.assertEqual((script, 0), attribution.rewrite(script, "geo_pick", PROVIDER))
        with self.assertRaises(ValueError):
            self.audit('const data={app_store_url:"https://apps.apple.com/"};', "assets/cta.js")

    def test_stamper_moves_foreign_storefront_links_onto_the_page_locale(self):
        foreign = f"https://apps.apple.com/tw/app/id{APP_ID}"
        source = f'<html lang="en"><body><a href="{foreign}">Get</a></body></html>'
        updated, changes = attribution.rewrite(
            source, "geo_pick", PROVIDER, locale="en-US", availability=AVAILABILITY
        )
        self.assertEqual(1, changes)
        self.assertIn(f"https://apps.apple.com/us/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8", updated)
        self.assertNotIn("/tw/app/", updated)
        self.assertEqual(1, sum(not ref.identity for ref in self.audit(updated, "answers/compare.html")))
        self.assertEqual((updated, 0), attribution.rewrite(
            updated, "geo_pick", PROVIDER, locale="en-US", availability=AVAILABILITY
        ))
        # Not verified on the page storefront: fall back to the global link.
        limited = {"tw": frozenset({APP_ID})}
        fallback, _ = attribution.rewrite(
            source, "geo_pick", PROVIDER, locale="en-US", availability=limited
        )
        self.assertIn(f"https://apps.apple.com/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8", fallback)
        # The page's own storefront and supplemental-language pages are untouched.
        own, _ = attribution.rewrite(
            source.replace('lang="en"', 'lang="zh-Hant"'), "geo_pick", PROVIDER,
            locale="zh-Hant", availability=AVAILABILITY,
        )
        self.assertIn(f"https://apps.apple.com/tw/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8", own)
        self.assertEqual(foreign, attribution.align_storefront(foreign, None, AVAILABILITY))
        # Root pages (no locale directory) declare their locale on <html lang>.
        root_page, root_changes = attribution.rewrite(
            source, "geo_pick", PROVIDER, locale=None, availability=AVAILABILITY
        )
        self.assertEqual(1, root_changes)
        self.assertIn(f"https://apps.apple.com/us/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8", root_page)
        self.audit(root_page, "answers/compare.html")
        self.assertEqual(foreign, attribution.align_storefront(foreign, "aa", AVAILABILITY))

    def test_declared_hk_and_mo_storefronts_survive_attribution_on_evidence(self):
        # The Hong Kong / Macau zh-Hant pages deliberately link their own
        # storefront (gen_search_reality_g3.EXTRA_STOREFRONTS). Synthetic
        # availability below, never a new Apple availability claim.
        verified = {
            **AVAILABILITY,
            "hk": frozenset({APP_ID}),
            "mo": frozenset({APP_ID}),
        }
        for country in ("hk", "mo"):
            with self.subTest(country=country):
                url = f"https://apps.apple.com/{country}/app/id{APP_ID}?pt={PROVIDER}&mt=8"
                final = attribution.final_store_url(
                    url, "geo_pick", PROVIDER, locale="zh-Hant",
                    availability=verified, app_id=APP_ID,
                )
                self.assertEqual(
                    f"https://apps.apple.com/{country}/app/id{APP_ID}"
                    f"?pt={PROVIDER}&ct=geo_pick&mt=8",
                    final,
                )
                self.assertEqual(final, stores.validated_app_store_url(
                    final, APP_ID, expected_locale="zh-Hant",
                    require_campaign=True, provider_token=PROVIDER,
                    availability=verified,
                ))
                # An ordinary zh-Hant link still lands on the tw storefront.
                self.assertEqual(
                    f"https://apps.apple.com/tw/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8",
                    attribution.final_store_url(
                        f"https://apps.apple.com/jp/app/id{APP_ID}", "geo_pick",
                        PROVIDER, locale="zh-Hant", availability=verified,
                        app_id=APP_ID,
                    ),
                )

    def test_unverified_or_foreign_locale_extra_storefront_fails_closed(self):
        hk = f"https://apps.apple.com/hk/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8"
        verified = {**AVAILABILITY, "hk": frozenset({APP_ID})}
        # The validator never keeps an extra storefront without evidence.
        for availability in (None, AVAILABILITY, {**AVAILABILITY, "hk": frozenset({"1"})}):
            with self.subTest(availability=availability is not None), \
                    self.assertRaisesRegex(ValueError, "Unverified App Store storefront"):
                stores.validated_app_store_url(
                    hk, APP_ID, expected_locale="zh-Hant", availability=availability,
                )
        # An extra storefront only belongs to its own guide locale.
        for locale in ("en-US", "ja", "zh-Hans"):
            with self.subTest(locale=locale), self.assertRaises(ValueError):
                stores.validated_app_store_url(
                    hk, APP_ID, expected_locale=locale, availability=verified,
                )
        # Unknown storefronts stay invalid everywhere.
        with self.assertRaisesRegex(ValueError, "Invalid direct App Store URL"):
            stores.validated_app_store_url(
                hk.replace("/hk/", "/sg/"), APP_ID, expected_locale="zh-Hant",
                availability={**verified, "sg": frozenset({APP_ID})},
            )
        # The stamper never keeps an unverified hk link: it is re-homed like
        # any known foreign storefront (tw when verified, else global).
        clean = f"https://apps.apple.com/hk/app/id{APP_ID}"
        self.assertEqual(
            f"https://apps.apple.com/tw/app/id{APP_ID}",
            attribution.align_storefront(clean, "zh-Hant", AVAILABILITY),
        )
        self.assertEqual(
            f"https://apps.apple.com/app/id{APP_ID}",
            attribution.align_storefront(clean, "zh-Hant", {"us": frozenset({APP_ID})}),
        )
        self.assertEqual(
            f"https://apps.apple.com/us/app/id{APP_ID}",
            attribution.align_storefront(clean, "en-US", verified),
        )
        self.assertEqual(clean, attribution.align_storefront(clean, "zh-Hant", verified))

    def test_storefront_snapshot_loader_keeps_only_known_storefronts(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / stores.STATE_FILE).write_text(json.dumps({
                "countries": {"tw": [APP_ID], "hk": [APP_ID], "mo": [APP_ID], "sg": [APP_ID]},
                "details": {},
            }), encoding="utf-8")
            loaded = stores.load_storefront_availability(directory)
        self.assertEqual({"tw", "hk", "mo"}, set(loaded))

    def test_embedded_app_language_does_not_override_the_page_storefront(self):
        url = store_url(locale="en-US")
        schema = {
            "@type": "SoftwareApplication",
            "inLanguage": "zh-Hant",
            "url": url,
        }
        source = (
            '<html lang="en"><script type="application/ld+json">'
            f"{json.dumps(schema)}</script></html>"
        )
        refs = self.audit(source, "tools/zhuyin-bopomofo-chart.html")
        self.assertEqual([url], [ref.url for ref in refs])
        self.assertEqual(["en-US"], [ref.locale for ref in refs])

    def test_unavailable_page_allows_identity_without_a_fake_destination(self):
        app = {
            "@type": "SoftwareApplication",
            "@id": f"urn:apple:app:id{APP_ID}",
            "identifier": {
                "@type": "PropertyValue",
                "propertyID": "Apple App Store ID",
                "value": APP_ID,
            },
        }
        source = (
            '<html lang="bn-BD"><head>'
            '<script type="application/ld+json">'
            f"{json.dumps(app)}</script></head><body></body></html>"
        )
        source = market_surface_policy.enforce_html(
            source,
            "bn-BD",
            app_id=APP_ID,
        )
        assert_blocked_page(self, source)
        self.assertEqual(
            [],
            self.audit(source, "bn-BD/app-with-identity-only.html"),
        )

    def test_supplemental_languages_use_only_global_verified_app_fallback(self):
        global_url = f"https://apps.apple.com/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8"
        source = f'<html lang="aa"><a href="{html.escape(global_url)}">Get</a></html>'
        self.audit(source, "aa/app.html")
        with self.assertRaisesRegex(ValueError, "Unsupported App Store locale"):
            self.audit(source.replace(global_url.split("?")[0], store_url().split("?")[0]), "aa/app.html")
        self.assertEqual("ar-SA", audit.locale_of("data/feeds/ar-SA.rss.xml"))
        self.audit(
            f'<rss><channel><language>ar-SA</language><item><link>{html.escape(store_url(locale="ar-SA"))}</link></item></channel></rss>',
            "data/feeds/ar-SA.rss.xml",
        )
        with self.assertRaisesRegex(ValueError, "storefront mismatch"):
            self.audit(document(store_url(), "en"), "ar-SA/app.html")

    def test_stamper_handles_single_unquoted_entities_json_and_download_scripts(self):
        canonical = f"https://apps.apple.com/app/id{APP_ID}"
        payload = {"app_store_id": APP_ID, "app_store_url": canonical, "canonical_app_store_url": canonical}
        source = (
            '<html lang="en-US"><head><link rel="canonical" href="https://example.com/app">'
            '<link rel="alternate" hreflang="ja" href="https://example.com/ja">'
            f'<meta name="apple-itunes-app" content="app-id={APP_ID}"></head><body>'
            f"<a href='{canonical}'>Get</a><a href={canonical}>Get</a>"
            f'<button data-app-store-url="{canonical}">Share</button>'
            f'<script data-app-store-url="{canonical}" src="/share.js"></script>'
            f'<script type="application/json">{json.dumps(payload)}</script>'
            f'<script>const result={json.dumps(payload)};const output=new Blob([result.app_store_url]);</script>'
            f'<script type="application/ld+json">{json.dumps({"@type": "SoftwareApplication", "sameAs": canonical, "url": canonical, "installUrl": canonical})}</script>'
            "</body></html>"
        )
        updated, changes = attribution.rewrite(source, "geo_pick", PROVIDER)
        self.assertGreater(changes, 5)
        refs = self.audit(updated, "en-US/app.html")
        self.assertTrue(any(ref.surface == "tool" for ref in refs))
        self.assertTrue(any(ref.field == "Smart App Banner" for ref in refs))
        for ref in refs:
            self.assertEqual(not ref.identity, bool(urllib.parse.urlsplit(ref.url).query))
        self.assertEqual((updated, 0), attribution.rewrite(updated, "geo_pick", PROVIDER))
        self.assertIn(
            f'data-app-store-url="{canonical}?pt={PROVIDER}&ct=geo_pick&mt=8"',
            updated,
        )
        self.assertIn('rel="canonical" href="https://example.com/app"', updated)

    def test_stories_keep_one_protected_campaign_and_visuals_stay_untouched(self):
        clean = f"https://apps.apple.com/app/id{APP_ID}"
        story_cta = f"{clean}?pt={PROVIDER}&ct=iag_story&mt=8"
        story = (
            '<html lang="en-US"><body>'
            f'<a href="{html.escape(story_cta)}">Get</a>'
            '<script type="application/ld+json">'
            + json.dumps({"@type": "MobileApplication", "@id": clean, "url": clean,
                          "installUrl": clean, "downloadUrl": clean})
            + "</script></body></html>"
        )
        (self.pages / "stories").mkdir()
        (self.pages / "stories" / "app.html").write_text(story)
        visual = f'<html lang="en-US"><body><a href="{html.escape(clean)}?pt={PROVIDER}&amp;ct=iag_visual_en_us&amp;mt=8">Get</a></body></html>'
        (self.pages / "visuals").mkdir()
        (self.pages / "visuals" / "app.html").write_text(visual)
        with mock.patch.object(attribution, "load_storefront_availability", return_value=AVAILABILITY):
            stats = attribution.generate(self.pages, check=False)
        stamped = (self.pages / "stories" / "app.html").read_text()
        self.assertEqual(4, stamped.count("ct=iag_story"))
        banner = (
            f'<meta name="apple-itunes-app" content="app-id={APP_ID}, '
            f'app-argument={html.escape(story_cta)}">'
        )
        attributed = banner.replace('">', f', affiliate-data=pt={PROVIDER}&amp;ct=iag_story&amp;mt=8">')
        for meta in (banner, attributed):
            healed, _ = attribution.rewrite(
                f'<html lang="en-US"><head>{meta}</head><body><a href="{html.escape(story_cta)}">Get</a></body></html>',
                attribution.STORY_CAMPAIGN, PROVIDER, locale="en-US", availability=AVAILABILITY,
            )
            self.assertIn(attributed, healed)
            self.assertEqual(1, sum(ref.field == "Smart App Banner" for ref in self.audit(healed, "stories/app.html")))
        self.assertIn(f'"@id":"{clean}"', stamped)
        self.assertNotIn("ct=geo_", stamped)
        self.assertEqual(visual, (self.pages / "visuals" / "app.html").read_text())
        self.assertEqual({"iag_story": 4, "iag_visual_en_us": 1}, {k: v for k, v in stats["links_by_campaign"].items()})
        self.assertIsNone(attribution.page_token("visuals/app.html", visual))
        self.assertEqual("iag_story", attribution.page_token("ja/stories/app.html", story))

    def test_qr_cards_are_minted_from_the_final_stamped_link(self):
        foreign = f"https://apps.apple.com/tw/app/id{APP_ID}"
        final = attribution.final_store_url(
            foreign, "geo_pick", PROVIDER, locale="en-US", availability=AVAILABILITY, app_id=APP_ID
        )
        self.assertEqual(f"https://apps.apple.com/us/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8", final)
        relative = qr.qr_asset_relative(APP_ID, final)
        card = (
            f'<html lang="en-US"><body><a class="app-store-qr-card__link" href="{html.escape(foreign)}">'
            f'<img class="app-store-qr-card__image" src="/{relative}"></a></body></html>'
        )
        stamped, changes = attribution.rewrite(
            card, "geo_pick", PROVIDER, locale="en-US", availability=AVAILABILITY
        )
        self.assertEqual(1, changes)
        self.assertIsNone(attribution.qr_card_desync(stamped))
        self.assertEqual(final, attribution.final_store_url(
            final, "geo_pick", PROVIDER, locale="en-US", availability=AVAILABILITY, app_id=APP_ID
        ))

    def test_invalid_input_never_partially_rewrites_the_tree(self):
        first = self.pages / "a.html"
        original = document(f"https://apps.apple.com/app/id{APP_ID}")
        first.write_text(original)
        # A known foreign storefront (/jp/) is re-homed by align_storefront, so
        # the poison page must carry an unknown storefront, which stays invalid.
        (self.pages / "z.html").write_text(document(store_url().replace("/us/", "/xx/")))
        with self.assertRaises(ValueError):
            attribution.generate(self.pages, check=False)
        self.assertEqual(original, first.read_text())

    def test_preexisting_stale_or_missing_qr_is_blocking(self):
        href = store_url()
        relative = qr.qr_asset_relative(APP_ID, href)
        source = (
            f'<a class="app-store-qr-card__link" href="{html.escape(href)}">'
            f'<img class="app-store-qr-card__image" src="/{relative}"></a>'
        )
        for invalid in (
            source.replace(relative.stem.split("-")[-1], "0" * 20),
            source.replace(f'<img class="app-store-qr-card__image" src="/{relative}">', ""),
        ):
            with self.subTest(source=invalid), self.assertRaises(ValueError):
                self.audit(invalid, "en-US/app.html")
        with self.assertRaisesRegex(ValueError, "Missing QR asset"):
            self.audit(source, "en-US/app.html", root=self.pages)
        asset = self.pages / relative
        asset.parent.mkdir(parents=True)
        asset.write_text(qr.qr_svg(APP_ID, href))
        self.audit(source, "en-US/app.html", root=self.pages)
        asset.write_text(asset.read_text().replace('stroke="#000"', 'stroke="#fff"'))
        with self.assertRaisesRegex(ValueError, "QR pixels"):
            self.audit(source, "en-US/app.html", root=self.pages)

    def test_publishable_tree_requires_every_surface_and_app_locale(self):
        (self.pages / stores.STATE_FILE).write_text(json.dumps({
            "countries": {key: sorted(value) for key, value in AVAILABILITY.items()}
        }))
        for locale in OFFICIAL_LOCALES:
            payload = {"locale": locale, "apps": [record(app_id, locale) for app_id in LIVE_APPS.values()]}
            path = self.pages / "api" / "v1" / "ios-app-catalog" / "locales" / f"{locale}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload))
        with self.assertRaisesRegex(ValueError, "Missing attribution surfaces"):
            audit.audit_tree(self.pages, provider=PROVIDER, expected_app_ids=set(LIVE_APPS.values()))
        self.assertEqual(PUBLISHABLE_CELL_COUNT, audit.audit_tree(
            self.pages, provider=PROVIDER, expected_app_ids=set(LIVE_APPS.values()),
            required_surfaces=frozenset({"api"}),
        )["app_locale_cells"])
        url = store_url()
        relative = qr.qr_asset_relative(APP_ID, url)
        asset = self.pages / relative
        asset.parent.mkdir(parents=True)
        asset.write_text(qr.qr_svg(APP_ID, url))
        (self.pages / "app.html").write_text(
            f'<a class="app-store-qr-card__link" href="{html.escape(url)}">'
            f'<img class="app-store-qr-card__image" src="/{relative}"></a>'
        )
        (self.pages / "feed.jsonl").write_text(json.dumps(record()) + "\n")
        (self.pages / "tool.js").write_text("const result=" + json.dumps(record()) + ";")
        (self.pages / "download.txt").write_text(url)
        report = audit.audit_tree(self.pages, provider=PROVIDER, expected_app_ids=set(LIVE_APPS.values()))
        self.assertEqual(audit.REQUIRED_SURFACES, set(report["links_by_surface"]))
        self.assertEqual(PUBLISHABLE_CELL_COUNT, report["app_locale_cells"])
        self.assertEqual(report, audit.audit_tree(
            self.pages, provider=PROVIDER, expected_app_ids=set(LIVE_APPS.values()), workers=2,
        ))
        (self.pages / "api/v1/ios-app-catalog/locales/ja.json").unlink()
        with self.assertRaisesRegex(ValueError, "Missing App/locale CTA coverage"):
            audit.audit_tree(self.pages, provider=PROVIDER, expected_app_ids=set(LIVE_APPS.values()),
                             required_surfaces=frozenset({"api"}))

    def test_check_mode_and_missing_provider_return_failure_without_writing(self):
        path = self.pages / "app.html"
        source = document(f"https://apps.apple.com/app/id{APP_ID}")
        path.write_text(source)
        for provider in (PROVIDER, ""):
            env = {**os.environ, stores.PROVIDER_TOKEN_ENV: provider}
            result = subprocess.run(
                [sys.executable, str(GEO / "gen_store_attribution.py"),
                 "--check", "--pages-dir", str(self.pages)],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(0, result.returncode)
            self.assertEqual(source, path.read_text())

    def test_unexpected_checker_failure_cannot_leave_a_stale_pass_report(self):
        report = self.pages / "audit.json"
        report.write_text('{"status":"PASS"}')
        with (
            mock.patch.object(sys, "argv", ["audit", "--pages-dir", str(self.pages), "--report", str(report)]),
            mock.patch.object(audit, "audit_tree", side_effect=TypeError("malformed record")),
            mock.patch.object(sys, "stderr", io.StringIO()),
            self.assertRaises(SystemExit) as caught,
        ):
            audit.main()
        self.assertEqual(1, caught.exception.code)
        self.assertEqual("FAIL", json.loads(report.read_text())["status"])

    def test_pdf_and_epub_download_links_are_verified_without_extraction(self):
        from pypdf import PdfWriter
        from pypdf.annotations import Link

        path = self.pages / "plan.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.add_annotation(page_number=0, annotation=Link(rect=(0, 0, 100, 100), url=store_url()))
        writer.write(path)
        refs = list(audit._download_references(path, "en-US/plan.pdf", PROVIDER, AVAILABILITY, self.pages))
        self.assertEqual([store_url()], [ref.url for ref in refs])
        epub = self.pages / "plan.epub"
        with zipfile.ZipFile(epub, "w") as archive:
            archive.writestr("book.xhtml", document(store_url()))
        refs = list(audit._download_references(epub, "en-US/plan.epub", PROVIDER, AVAILABILITY, self.pages))
        self.assertEqual([store_url()], [ref.url for ref in refs if not ref.identity])
        bundle = self.pages / "plan.zip"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("result.json", json.dumps(record()))
            archive.write(path, "plan.pdf")
        refs = list(audit._download_references(bundle, "en-US/plan.zip", PROVIDER, AVAILABILITY, self.pages))
        self.assertEqual(2, len([ref for ref in refs if not ref.identity]))
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("result.json", json.dumps({**record(), "app_store_url": ""}))
        with self.assertRaisesRegex(ValueError, "Missing App Store link"):
            list(audit._download_references(bundle, "en-US/plan.zip", PROVIDER, AVAILABILITY, self.pages))

    def test_legacy_json_pwa_and_well_known_api_links_remain_attributed(self):
        import portfolio_app_finder as finder

        key = "lumibopomofo"
        directory = self.pages / "en-US"
        directory.mkdir()
        (directory / f"{key}.html").write_text("<html></html>")
        app = {
            "key": key, "name": key, "purchase_labels": {"en": "Pay once"},
            "features": [], "capabilities": {}, "summaries": {"en": "Verified app."},
            "category_labels": {"en": "Education"},
            "canonical_app_store_url": f"https://apps.apple.com/app/id{APP_ID}",
        }
        payload = json.loads(finder.legacy_apps_json([app], self.pages))
        self.assertEqual(
            f"https://apps.apple.com/app/id{APP_ID}?pt={PROVIDER}&ct=geo_pick&mt=8",
            payload[0]["appStoreUrl"],
        )
        self.audit(json.dumps(payload), "apps.json")
        pwa = {"related_applications": [{"platform": "itunes", "id": APP_ID, "url": store_url()}]}
        self.audit(json.dumps(pwa), "en-US/tools/app.webmanifest")
        pwa["related_applications"][0]["url"] = ""
        with self.assertRaisesRegex(ValueError, "Missing PWA"):
            self.audit(json.dumps(pwa), "en-US/tools/app.webmanifest")
        self.assertEqual(
            {"api"},
            {ref.surface for ref in self.audit(json.dumps(record()), ".well-known/api-catalog")},
        )
        with self.assertRaisesRegex(ValueError, "Missing App Store campaign"):
            self.audit(f'<button data-store-url="https://apps.apple.com/app/id{APP_ID}">Get</button>', "en-US/tool.html")

    def test_api_finder_and_publisher_campaigns_do_not_fragment_by_app_or_locale(self):
        import portfolio_app_catalog_api as api
        import portfolio_app_finder as finder
        import publisher_intent_catalog as publisher

        self.assertEqual({"geo_pick"}, {api._campaign(locale) for locale in OFFICIAL_LOCALES})
        self.assertEqual({"geo_pick"}, {api._feed_campaign(locale) for locale in OFFICIAL_LOCALES})
        self.assertEqual({"geo_pick"}, {publisher.campaign_token(locale) for locale in OFFICIAL_LOCALES})
        self.assertEqual({"geo_learn"}, {finder.finder_campaign_token(locale) for locale in OFFICIAL_LOCALES})
        self.assertEqual({"geo_learn"}, {
            urllib.parse.parse_qs(urllib.parse.urlsplit(finder._campaign_url(key)).query)["ct"][0]
            for key in LIVE_APPS
        })

    def test_decision_matrix_keeps_identity_clean_and_install_links_attributed(self):
        import app_decision_matrix as matrix

        row = {
            "app_key": "lumibopomofo", "app_name": "Lumi", "purchase_model": "free_with_iap",
            "one_time_option": True, "choose_when": "Learning", "consider_instead_when": "Other needs",
            "verified_storefront_count": 1, "guide_url": "https://example.com/app",
            "app_store_url": store_url(), "category_label": "EducationApplication",
            "decision_context": "Verified app.", "us_price": "0", "us_price_currency": "USD",
            "free_to_download": True,
        }
        source = json.dumps(matrix.jsonld_payload([row], "2026-09-05"))
        refs = self.audit(source, "data/ios-app-decision-matrix.jsonld")
        self.assertEqual([store_url().split("?")[0]], [ref.url for ref in refs if ref.identity])
        self.assertEqual({store_url()}, {ref.url for ref in refs if not ref.identity})

    def test_catalog_api_docs_name_apps_by_identity_and_attribute_only_anchors(self):
        # owned_app_feeds --refresh-catalog re-renders these pages after the
        # stamper, so the generator's own output must pass the audit: a bare
        # JSON-LD ``url`` is a download CTA to it, an ``@id`` is identity.
        import portfolio_app_catalog_api as api
        import portfolio_app_finder as finder

        records = finder.catalog_records(
            set(LIVE_APPS), self.pages, allow_unknown_summaries=True
        )
        self.assertEqual(len(LIVE_APPS), len(records))
        app_ids = [str(record["app_store_id"]) for record in records]
        canonical = [f"https://apps.apple.com/app/id{app_id}" for app_id in app_ids]
        for locale, relative in (
            ("en", f"{api.API_PATH.as_posix()}/index.html"),
            ("zh-Hant", f"zh-Hant/{api.API_PATH.as_posix()}/index.html"),
        ):
            with self.subTest(locale=locale):
                page = api.render_docs(locale, records, "2026-09-28")
                refs = self.audit(page, relative)
                self.assertEqual(canonical, [ref.url for ref in refs if ref.identity])
                ctas = [urllib.parse.urlsplit(ref.url) for ref in refs if not ref.identity]
                self.assertEqual(
                    app_ids,
                    [stores.APP_STORE_PATH_RE.fullmatch(url.path)["app_id"] for url in ctas],
                )
                self.assertEqual(
                    {("geo_pick", PROVIDER)},
                    {(dict(urllib.parse.parse_qsl(url.query))["ct"],
                      dict(urllib.parse.parse_qsl(url.query))["pt"]) for url in ctas},
                )
                script = r'<script type="application/ld\+json">(.*?)</script>'
                blocks = re.findall(script, page, flags=re.S)
                self.assertEqual(1, len(blocks))
                (item_list,) = [
                    node for node in json.loads(blocks[0])["@graph"]
                    if node["@type"] == "ItemList"
                ]
                elements = item_list["itemListElement"]
                self.assertEqual(len(records), item_list["numberOfItems"])
                self.assertEqual(list(range(1, len(records) + 1)), [e["position"] for e in elements])
                self.assertEqual({"ListItem"}, {e["@type"] for e in elements})
                self.assertEqual({"MobileApplication"}, {e["item"]["@type"] for e in elements})
                self.assertEqual(canonical, [e["item"]["@id"] for e in elements])
                self.assertEqual([record["name"] for record in records], [e["item"]["name"] for e in elements])
                self.assertFalse([e for e in elements if "url" in e or "url" in e["item"]])
                # The final stamper treats @id as identity and must leave the
                # structured data byte-identical; its output passes too.
                stamped, _ = attribution.rewrite(
                    page, attribution.page_token(relative, page), PROVIDER,
                    locale=audit.locale_of(relative), availability=AVAILABILITY,
                )
                self.assertEqual(blocks, re.findall(script, stamped, flags=re.S))
                self.audit(stamped, relative)

    def test_public_finder_dataset_exposes_an_attributed_link_separate_from_identity(self):
        import portfolio_app_finder as finder
        from jsonschema import Draft202012Validator, FormatChecker

        # Finder v1 has its own versioned persona roster, not an implicit adoption of new apps.
        roster = finder.contract.live_roster()
        finder_apps = {key: app["track_id"] for key, app in roster.items()}
        self.assertEqual({key: LIVE_APPS[key] for key in roster}, finder_apps)
        records = [
            {
                "key": key, "app_store_id": app_id, "name": key, "category": "education",
                "category_labels": {"en": "Education", "zh-Hant": "教育"},
                "summaries": {"en": "Verified fixture.", "zh-Hant": "已驗證測試資料。"},
                "purchase_model": "paid_upfront",
                "purchase_labels": {"en": "Pay once", "zh-Hant": "一次付費"},
                "one_time_option": True, "features": [], "keywords": [],
                "capabilities": {name: False for name in (
                    "offline", "no_account", "no_ads", "no_tracking",
                    "private_or_on_device", "widget", "apple_watch",
                )},
                "canonical_app_store_url": f"https://apps.apple.com/app/id{app_id}",
                "verified_live": True,
            }
            for key, app_id in finder_apps.items()
        ]
        payload = finder.dataset_payload(records, roster=roster)
        schema = json.loads(finder.dataset_schema())
        self.assertEqual(len(roster), schema["properties"]["record_count"]["const"])
        self.assertEqual(len(roster), schema["properties"]["apps"]["minItems"])
        self.assertEqual(len(roster), schema["properties"]["apps"]["maxItems"])
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)
        refs = self.audit(json.dumps(payload), "data/verified-ios-app-finder-catalog.json")
        self.assertEqual(len(roster), sum(not ref.identity for ref in refs))
        self.assertCountEqual(roster, [app["key"] for app in payload["apps"]])
        self.assertTrue(all("app_store_url" not in record for record in records))
        for app in payload["apps"]:
            self.assertNotIn("?", app["canonical_app_store_url"])
            self.assertIn(f"?pt={PROVIDER}&ct=geo_learn&mt=8", app["app_store_url"])
        for key in set(LIVE_APPS) - set(roster):
            unreviewed = {
                **records[0], "key": key, "name": key, "app_store_id": LIVE_APPS[key],
                "canonical_app_store_url": f"https://apps.apple.com/app/id{LIVE_APPS[key]}",
            }
            with self.subTest(unreviewed=key), self.assertRaisesRegex(
                finder.contract.ContractError, "finder_producer_roster_invalid",
            ):
                finder.dataset_payload([*records, unreviewed], roster=roster)
        with mock.patch.dict(os.environ, {stores.PROVIDER_TOKEN_ENV: ""}):
            with self.assertRaisesRegex(ValueError, "Missing App Store campaign"):
                finder.dataset_payload(records, roster=roster)

    def test_all_live_apps_50_locales_have_working_attributed_browser_tools(self):
        import gen_webmcp_install_tools as tools

        (self.pages / stores.STATE_FILE).write_text(json.dumps({
            "countries": {key: sorted(value) for key, value in AVAILABILITY.items()}
        }))
        for locale in OFFICIAL_LOCALES:
            directory = self.pages / locale
            directory.mkdir()
            for key in LIVE_APPS:
                (directory / f"{key}.html").write_text(
                    f'<html lang="{locale}"><head><meta name="description" content="Verified app.">'
                    f'<link rel="canonical" href="https://example.com/{locale}/{key}.html">'
                    "</head><body></body></html>"
                )
        stats = tools.generate(self.pages, live_keys=set(LIVE_APPS), site="https://example.com")
        self.assertEqual(APP_LOCALE_COUNT, stats["pages"])
        self.assertEqual(0, stats["fallbacks"])
        payloads = []
        for locale in OFFICIAL_LOCALES:
            for key, app_id in LIVE_APPS.items():
                source = (self.pages / locale / f"{key}.html").read_text()
                refs = self.audit(source, f"{locale}/{key}.html")
                if market.is_unavailable(locale, app_id):
                    assert_blocked_page(self, source, locale)
                    self.assertEqual(refs, [])
                    block = re.search(r'<script[^>]*id="iag-webmcp-install-data"[^>]*>(.*?)</script>', source, re.S)
                    self.assertIsNotNone(block)
                    data = json.loads(block[1])
                    assert_blocked_record(self, data, ("app_store_url",))
                    continue
                # 既有 App 頁的頁專屬碼（gen_store_attribution.APP_PAGE_CAMPAIGNS）照該頁出碼。
                expected_campaign = attribution.campaign_token(f"{locale}/{key}.html")
                self.assertEqual(
                    [store_url(app_id, locale, campaign=expected_campaign)],
                    [ref.url for ref in refs],
                )
                payloads.append({
                    "app_store_id": app_id, "app_name": key,
                    "page_language": locale, "app_store_url": refs[0].url,
                    "page_url": f"https://example.com/{locale}/{key}.html",
                    "localized_description": "Verified app.",
                })
        invalid = []
        invalid.extend({
            "page_language": locale, "app_store_id": app_id,
            "app_store_url": None, **market.record_fields(locale, app_id),
        } for app_id in LIVE_APPS.values() for locale in OFFICIAL_LOCALES
          if market.is_unavailable(locale, app_id))
        for bad_url in (
            store_url().split("?")[0],
            store_url().replace("&ct=geo_pick", ""),
            store_url().replace("&mt=8", ""),
            store_url() + "&ct=geo_ask",
            store_url().replace("/us/", "/jp/"),
            store_url().replace("apps.apple.com", "apps.apple.com.evil"),
        ):
            invalid.append({**payloads[0], "app_store_id": APP_ID, "page_language": "en-US", "app_store_url": bad_url})
        harness = r"""
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const script = new vm.Script(input.source);
(async () => {
  let verified = 0;
  for (const [shouldPass, rows] of [[true, input.valid], [false, input.invalid]]) {
    for (const data of rows) {
      const registered = [];
      const context = {
        URL, console: {error() {}},
        document: {
          currentScript: {dataset: {webmcpInstall: "payload"}},
          getElementById: () => ({textContent: JSON.stringify(data)}),
          modelContext: {registerTool: tool => registered.push(tool)}
        },
        window: {location: {assign() {throw new Error("No navigation during tests");}}}
      };
      script.runInNewContext(context);
      await new Promise(resolve => setImmediate(resolve));
      assert.equal(registered.length, shouldPass ? 2 : 0);
      if (shouldPass) {
        const tool = registered.find(tool => tool.name === "get_verified_ios_app_install_link");
        const output = await tool.execute({});
        assert.ok(JSON.stringify(output).includes(data.app_store_url));
        verified++;
      }
    }
  }
  process.stdout.write(String(verified));
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
        result = subprocess.run(
            ["node", "-e", harness],
            input=json.dumps({"source": tools.ASSET_SOURCE, "valid": payloads, "invalid": invalid}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(str(PUBLISHABLE_CELL_COUNT), result.stdout)

    def test_xml_language_inheritance_calendar_folding_and_template_literals(self):
        with self.assertRaisesRegex(ValueError, "storefront mismatch"):
            self.audit(
                f'<feed xml:lang="ja"><entry><link href="{html.escape(store_url())}"/></entry></feed>',
                "feed.xml",
            )
        url = store_url()
        split = url.index("&ct=")
        refs = self.audit(f"URL:{url[:split]}\r\n {url[split:]}\r\n", "en-US/plan.ics")
        self.assertEqual([url], [ref.url for ref in refs])
        self.assertEqual([url], [
            ref.url for ref in self.audit(f"const link=`{url}`;", "en-US/tools/result.js")
        ])
        with self.assertRaisesRegex(ValueError, "dynamic interpolation"):
            self.audit(f"const link=`{url}&extra=${{unverified}}`;", "en-US/tools/result.js")

    def test_install_decision_feed_contract_covers_all_apps_and_locales(self):
        import app_install_decision_feeds as feeds

        records = [
            {
                **record(app_id, locale), "app_key": key, "app_name": key,
                "record_id": f"{locale}:{key}",
                "decision_page_url": f"https://example.com/{locale}/{key}.html",
                "verified_live": True, "is_ranking": False, "measured_search_volume": False,
                "publisher_query": "Find an app", "decision_context": "A reviewed workflow",
                "app_store_cta_label": "App Store", "publisher_disclosure": "First-party catalog",
            }
            for locale in OFFICIAL_LOCALES for key, app_id in LIVE_APPS.items()
        ]
        grouped = feeds._group_records(records)
        self.assertEqual(set(OFFICIAL_LOCALES), set(grouped))
        for locale, rows in grouped.items():
            with self.subTest(locale=locale):
                self.assertCountEqual(LIVE_APPS, [row["app_key"] for row in rows])
        country = stores.LOCALE_STOREFRONTS[records[0]["locale"]]
        other = "jp" if country != "jp" else "tw"
        for bad in (
            "", records[0]["app_store_url"].split("?")[0],
            records[0]["app_store_url"].replace(f"/{country}/", f"/{other}/"),
            records[0]["app_store_url"] + "&mt=8",
        ):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                feeds._group_records([{**records[0], "app_store_url": bad}, *records[1:]])

    def test_final_gate_runs_after_late_generators_and_before_publication(self):
        source = (GEO / "publish.py").read_text()
        main = source[source.index("def main():"):]
        gate = main.index('"audit_store_attribution.py"')
        self.assertGreater(gate, main.index('"gen_feed.py"'))
        self.assertGreater(gate, main.index('"publisher_intent_visuals.py"'))
        self.assertLess(gate, main.index('if "--no-push" in sys.argv:'))

    def test_text_boundaries_keep_cjk_thai_and_sentence_marks_out_of_the_link(self):
        clean = f"https://apps.apple.com/app/id{APP_ID}"
        stamped = store_url()
        for text, expected in (
            (f"下載：{stamped}。之後", stamped),
            (f"ดาวน์โหลด {stamped}ครับ", stamped),
            (f"Install {stamped}.", stamped),
            (f"Install ({stamped})!", stamped),
            (f"Really? {stamped}?", stamped),
            (f'"{clean}"', clean),
            (f"{clean}\\n", clean),
        ):
            with self.subTest(text=text):
                self.assertEqual([expected], audit.STORE_TEXT_RE.findall(text))
        # Read-only audit: prose around a campaign link in JSON, JS, Markdown and
        # calendar text must not turn a complete link into a broken one.
        payload = {
            "app_store_id": APP_ID, "app_store_url": stamped,
            "note": f"請到 App Store 下載：{stamped}。ดาวน์โหลดได้ที่ {stamped}ครับ",
        }
        refs = self.audit(json.dumps(payload, ensure_ascii=False), "zh-Hant/data.json".replace("zh-Hant", "en-US"))
        self.assertEqual({stamped}, {ref.url for ref in refs})
        self.assertEqual(3, len(refs))
        self.audit(f"安裝請至 {stamped}。", "en-US/notes.md")
        self.audit(f"BEGIN:VCALENDAR\nDESCRIPTION:下載 {stamped}。\nEND:VCALENDAR\n", "en-US/plan.ics")
        # Stamper: the token is rewritten in place and the neighbouring prose,
        # full-width punctuation and Thai letters survive untouched.
        source = (
            '<html lang="en-US"><head><link rel="canonical" href="https://example.com/a"></head><body>'
            f'<a href="{clean}">Get</a>'
            f'<script type="application/json">{json.dumps({"app_store_id": APP_ID, "app_store_url": clean, "note": f"下載：{clean}。ครับ"}, ensure_ascii=False)}</script>'
            f'<script>const hint = "安裝：{clean}。";</script>'
            "</body></html>"
        )
        updated, changes = attribution.rewrite(source, "geo_pick", PROVIDER)
        # A global (country-less) link stays global; only the campaign is added.
        restamped = f"{clean}?pt={PROVIDER}&ct=geo_pick&mt=8"
        self.assertEqual(4, changes)
        self.assertIn(f"下載：{restamped}。ครับ", updated)
        self.assertIn(f"安裝：{restamped}。", updated)
        self.assertNotIn(f'{clean}"', updated)
        self.assertEqual((updated, 0), attribution.rewrite(updated, "geo_pick", PROVIDER))
        self.assertEqual({restamped}, {ref.url for ref in self.audit(updated, "en-US/app.html") if not ref.identity})

    def test_provenance_fields_are_identity_and_never_require_a_campaign(self):
        clean = f"https://apps.apple.com/app/id{APP_ID}"
        record = {
            "app_store_id": APP_ID, "app_store_url": store_url(),
            "source_url": clean, "isBasedOn": [clean], "mainEntityOfPage": clean,
            "dc:source": clean, "dcterms:source": clean,
        }
        payload = {"license": "https://creativecommons.org/licenses/by/4.0/", "source_url": clean, "records": [record]}
        refs = self.audit(json.dumps(payload), "data/dataset.json")
        self.assertEqual(6, sum(ref.identity for ref in refs))
        self.assertEqual([store_url()], [ref.url for ref in refs if not ref.identity])
        for field in ("source_url", "isBasedOn", "mainEntityOfPage", "dc:source", "dcterms:source"):
            tracked = {**record, field: store_url()}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Tracking parameters"):
                self.audit(json.dumps({"records": [tracked]}), "data/dataset.json")
        # The stamper mirrors the audit: provenance stays a clean canonical URL.
        script = f'<script type="application/ld+json">{json.dumps(record | {"app_store_url": clean})}</script>'
        updated, changes = attribution.rewrite(
            f'<html lang="en-US"><body><a href="{clean}">Get</a>{script}</body></html>', "geo_pick", PROVIDER
        )
        self.assertEqual(2, changes)
        self.assertEqual(5, updated.count(f'"{clean}"'))
        # Exactly the anchor and the JSON-LD app_store_url carry the campaign.
        self.assertEqual(2, updated.count("&ct=geo_pick&mt=8\""))

    def test_schema_sample_and_pattern_keywords_are_opaque_but_records_are_not(self):
        clean = f"https://apps.apple.com/app/id{APP_ID}"
        pattern = r"^https://apps\\.apple\\.com/[a-z]{2}/app/id\\d{9,12}\\?pt=\\d+&ct=[a-z_]+&mt=8$"
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
            "properties": {
                "source_url": {"const": clean},
                "app_store_url": {
                    "type": "string", "pattern": pattern, "default": clean,
                    "examples": [clean, f"https://apps.apple.com/us/app/id{APP_ID}?ct=iag_pick"],
                    "enum": [clean, "https://apps.apple.com/jp/app/id000000001?pt=1&ct=x&mt=8"],
                },
                "records": {"type": "array", "items": {"$ref": "#/$defs/record"}},
            },
            "$defs": {"record": {"type": "object", "properties": {"app_store_url": {"example": clean}}}},
        }
        openapi = {"openapi": "3.1.0", "components": {"schemas": {"App": {"type": "object", "properties": {"install": {"example": f"https://apps.apple.com/us/app/id{APP_ID}?ct=iag_pick"}}}}}}
        for relative, document in (("api/v1/x/catalog.schema.json", schema), ("api/v1/x/openapi.json", openapi)):
            with self.subTest(relative=relative):
                self.assertEqual([], self.audit(json.dumps(document), relative))
                source = f'<script type="application/json">{json.dumps(document)}</script>'
                self.assertEqual((source, 0), attribution.rewrite(source, "geo_pick", PROVIDER))
        # Outside a schema node the same key names are ordinary data and a bare
        # App Store link there is still an unattributed CTA.
        plain = {"app_store_id": APP_ID, "app_store_url": store_url(), "default": clean}
        with self.assertRaisesRegex(ValueError, "Missing App Store campaign"):
            self.audit(json.dumps(plain), "data/plain.json")
        plain_source = f'<script type="application/json">{json.dumps(plain)}</script>'
        updated, changes = attribution.rewrite(plain_source, "geo_pick", PROVIDER)
        self.assertEqual(1, changes)
        self.assertNotIn(f'"{clean}"', updated)

    def test_generate_failures_name_the_relative_page_and_write_nothing(self):
        page = self.pages / "en-US" / "tool.html"
        page.parent.mkdir()
        original = (
            '<html lang="en-US"><body>'
            f'<a href="https://apps.apple.com/app/id{APP_ID}">Get</a>'
            '<script>const link = `https://apps.apple.com/app/id${appId}`;</script>'
            "</body></html>"
        )
        page.write_text(original)
        with self.assertRaisesRegex(ValueError, r"^en-US/tool\.html: .*dynamic interpolation"):
            attribution.generate(self.pages, check=False)
        self.assertEqual(original, page.read_text())
        bad_card = (
            f'<a class="app-store-qr-card__link" href="https://apps.apple.com/app/id{APP_ID}"></a>'
        )
        page.write_text(f'<html lang="en-US"><body>{bad_card}</body></html>')
        with self.assertRaisesRegex(attribution.QrCardDesyncError, r"^en-US/tool\.html: "):
            attribution.generate(self.pages, check=False)

    def test_generate_refuses_to_overwrite_a_page_changed_after_preflight(self):
        page = self.pages / "en-US" / "app.html"
        page.parent.mkdir()
        page.write_text(document(f"https://apps.apple.com/app/id{APP_ID}"))
        real = attribution.qr_card_desync

        def racing(text):
            page.write_text(page.read_text() + "<!-- edited concurrently -->")
            return real(text)

        with mock.patch.object(attribution, "qr_card_desync", side_effect=racing):
            with self.assertRaisesRegex(ValueError, r"^Page changed during attribution preflight: en-US/app\.html$"):
                attribution.generate(self.pages, check=False)
        self.assertNotIn("pt=", page.read_text())
        result = attribution.generate(self.pages, check=False)
        self.assertEqual(1, result["pages_changed"])
        self.assertEqual(result | {"anchors_stamped": 0, "pages_changed": 0}, attribution.generate(self.pages, check=False))

    def test_legacy_page_families_cannot_reintroduce_nonlive_ctas_through_attribution(self):
        import live_app_guard

        dead_id = "9999999998"
        # These persisted page shapes come from the old full-coverage writers,
        # which intentionally are no longer shipped in the cloud engine.
        def legacy_page(app_ids, *, review=False):
            items = [
                {"@type": "ListItem", "position": position,
                 "url": f"https://apps.apple.com/app/id{app_id}?ct=iag_bf_aa"}
                for position, app_id in enumerate(app_ids, 1)
            ]
            schema = (
                {"@type": "Review", "itemReviewed": {
                    "@type": "SoftwareApplication", "name": "Retired App",
                }}
                if review else {"@type": "ItemList", "itemListElement": items}
            )
            return (
                '<html lang="aa"><head><meta name="robots" content="index,follow">'
                f'<script type="application/ld+json">{json.dumps(schema)}</script>'
                '</head><body>'
                + "".join(f'<a href="{item["url"]}">Get</a>' for item in items)
                + "</body></html>"
            )

        mixed = [dead_id, LIVE_APPS["maskmyfile"]]
        rendered = {
            "aa/best-for/mixed.html": legacy_page(mixed),
            "aa/best-for/dead.html": legacy_page([dead_id]),
            "aa/reviews/dead.html": legacy_page([dead_id], review=True),
            "aa/seasonal/mixed.html": legacy_page(mixed + [LIVE_APPS["scanto"]]),
        }
        for relative, source in rendered.items():
            self.assertIn(dead_id, source)
            path = self.pages / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source)
        before = {relative: (self.pages / relative).read_bytes() for relative in rendered}
        with mock.patch.object(attribution, "load_storefront_availability", return_value=AVAILABILITY):
            checked = attribution.generate(self.pages, check=True)
            self.assertEqual(4, checked["pages_changed"])
            self.assertEqual(before, {
                relative: (self.pages / relative).read_bytes() for relative in rendered
            })
            applied = attribution.generate(self.pages, check=False)
            self.assertEqual(4, applied["pages_changed"])
            self.assertEqual(0, attribution.generate(self.pages, check=False)["pages_changed"])
        for relative in rendered:
            source = (self.pages / relative).read_text()
            self.assertNotIn(dead_id, source)
            refs = self.audit(source, relative)
            self.assertTrue(all(
                stores.APP_STORE_PATH_RE.fullmatch(urllib.parse.urlsplit(ref.url).path)["app_id"]
                in LIVE_APPS.values() for ref in refs if not ref.identity
            ))
            if "dead.html" in relative:
                self.assertIn(live_app_guard.QUARANTINE_META, source)
                self.assertIn("noindex,nofollow", source)
                self.assertEqual([], refs)
            else:
                self.assertNotIn(live_app_guard.QUARANTINE_META, source)
                self.assertGreater(len(refs), 0)
        # Legacy templates can be replayed indefinitely; the common producer
        # must converge again rather than rely on a one-off generated edit.
        for relative, source in rendered.items():
            (self.pages / relative).write_text(source)
        with mock.patch.object(attribution, "load_storefront_availability", return_value=AVAILABILITY):
            self.assertEqual(4, attribution.generate(self.pages, check=False)["pages_changed"])


class ParallelAttributionEquivalenceTests(unittest.TestCase):
    """Process fan-out must be byte-for-byte identical to the serial pass."""

    def setUp(self):
        self.environment = mock.patch.dict(os.environ, {stores.PROVIDER_TOKEN_ENV: PROVIDER})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        (GEO / "pages").mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="attribution-parallel-", dir=GEO / "pages")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def build_tree(self, root, *, poison=False):
        apps = sorted(LIVE_APPS.values())
        clean = lambda app_id: f"https://apps.apple.com/app/id{app_id}"
        pages = {}
        # Equal counts per campaign make the census order observable.
        for index, app_id in enumerate(apps[:3]):
            pages[f"en-US/answers/a{index}.html"] = document(clean(app_id), key=f"a{index}")
            pages[f"ja/hubs/h{index}.html"] = document(clean(app_id), locale="ja", key=f"h{index}")
        pages["en-US/guides/stamped.html"] = document(store_url(campaign="geo_learn"), key="stamped")
        pages["de-DE/compare/foreign.html"] = document(
            f"https://apps.apple.com/jp/app/id{APP_ID}", locale="de-DE", key="foreign",
        )
        pages["en-US/plain.html"] = '<html lang="en-US"><body>No store link.</body></html>'
        pages["bn-BD/answers/blocked.html"] = document(None, locale="bn-BD", key="blocked", app_id=APP_ID)
        story_cta = f"{clean(APP_ID)}?pt={PROVIDER}&ct=iag_story&mt=8"
        pages["stories/app.html"] = (
            '<html lang="en-US"><body>'
            f'<a href="{html.escape(story_cta)}">Get</a>'
            '<script type="application/ld+json">'
            + json.dumps({"@type": "MobileApplication", "@id": clean(APP_ID), "url": clean(APP_ID),
                          "installUrl": clean(APP_ID), "downloadUrl": clean(APP_ID)})
            + "</script></body></html>"
        )
        pages["visuals/app.html"] = (
            f'<html lang="en-US"><body><a href="{html.escape(clean(APP_ID))}?pt={PROVIDER}'
            '&amp;ct=iag_visual_en_us&amp;mt=8">Get</a></body></html>'
        )
        final = attribution.final_store_url(
            clean(APP_ID), "geo_pick", PROVIDER, locale="en-US", availability=AVAILABILITY, app_id=APP_ID,
        )
        pages["en-US/apps/qr.html"] = (
            f'<html lang="en-US"><body><a class="app-store-qr-card__link" href="{html.escape(final)}">'
            f'<img class="app-store-qr-card__image" src="/{qr.qr_asset_relative(APP_ID, final)}"></a></body></html>'
        )
        if poison:
            unknown = store_url().replace("/us/", "/xx/")
            pages["en-US/answers/poison-a.html"] = document(unknown, key="poison-a")
            pages["ja/hubs/poison-b.html"] = document(unknown, locale="ja", key="poison-b")
        for relative, source in pages.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")

    def snapshot(self, root):
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()
        }

    def run_mode(self, root, *, workers, check=False):
        patches = [
            mock.patch.dict(os.environ, {attribution.ATTRIBUTION_WORKERS_ENV: str(workers)}),
            mock.patch.object(attribution, "load_storefront_availability", return_value=AVAILABILITY),
            mock.patch.object(attribution, "PARALLEL_MIN_PAGES", 1),
            mock.patch.object(attribution, "PARALLEL_CHUNK_PAGES", 2),
        ]
        for patch in patches:
            patch.start()
        try:
            return attribution.generate(root, check=check)
        finally:
            for patch in reversed(patches):
                patch.stop()

    def test_parallel_output_and_statistics_match_serial(self):
        serial, parallel = self.root / "serial", self.root / "parallel"
        for root in (serial, parallel):
            self.build_tree(root)
        self.assertEqual(self.snapshot(serial), self.snapshot(parallel))
        for check in (True, False):
            with self.subTest(check=check):
                expected = self.run_mode(serial, workers=1, check=check)
                actual = self.run_mode(parallel, workers=2, check=check)
                self.assertEqual(expected, actual)
                self.assertEqual(
                    list(expected["links_by_campaign"].items()),
                    list(actual["links_by_campaign"].items()),
                )
                self.assertEqual(self.snapshot(serial), self.snapshot(parallel))
        self.assertGreater(expected["pages_changed"], 1)
        self.assertEqual(
            self.run_mode(serial, workers=1), self.run_mode(parallel, workers=2),
        )

    def test_parallel_reports_the_same_first_failure_and_writes_nothing(self):
        serial, parallel = self.root / "serial", self.root / "parallel"
        for root in (serial, parallel):
            self.build_tree(root, poison=True)
        before = self.snapshot(parallel)
        with self.assertRaises(ValueError) as expected:
            self.run_mode(serial, workers=1)
        with self.assertRaises(ValueError) as actual:
            self.run_mode(parallel, workers=2)
        self.assertIs(type(expected.exception), type(actual.exception))
        self.assertEqual(str(expected.exception), str(actual.exception))
        self.assertIn("poison-", str(actual.exception))
        self.assertEqual(before, self.snapshot(parallel))

    def test_worker_setting_is_validated_and_capped_by_default(self):
        with mock.patch.dict(os.environ, {attribution.ATTRIBUTION_WORKERS_ENV: ""}):
            self.assertLessEqual(attribution.attribution_workers(), attribution.DEFAULT_MAX_WORKERS)
            self.assertGreaterEqual(attribution.attribution_workers(), 1)
            with mock.patch.object(attribution.sys, "platform", "darwin"):
                self.assertEqual(1, attribution.attribution_workers())
            with mock.patch.object(attribution.sys, "platform", "linux"), \
                    mock.patch.object(attribution.os, "cpu_count", return_value=16):
                self.assertEqual(attribution.DEFAULT_MAX_WORKERS, attribution.attribution_workers())
                self.assertEqual("fork", attribution._pool_context().get_start_method())
        with mock.patch.dict(os.environ, {attribution.ATTRIBUTION_WORKERS_ENV: "3"}), \
                mock.patch.object(attribution.sys, "platform", "darwin"):
            self.assertEqual(3, attribution.attribution_workers())
        for bad in ("0", "-1", "two"):
            with self.subTest(bad=bad), mock.patch.dict(os.environ, {attribution.ATTRIBUTION_WORKERS_ENV: bad}):
                with self.assertRaisesRegex(ValueError, attribution.ATTRIBUTION_WORKERS_ENV):
                    attribution.attribution_workers()


class AtomicCampaignTaxonomyTests(unittest.TestCase):
    """The atomic JSON endpoints are inside the taxonomy; neighbours are not.

    ``gen_store_attribution`` only re-stamps ``*.html``, so an oEmbed document,
    the linkset, the video-lesson collection and the result-image gallery keep
    the campaign their own generator minted.  Enumerating them must not turn
    the check into ``startswith("iag_")``: every case below pairs an accepted
    campaign with the nearest campaign that still has to fail.
    """

    def setUp(self):
        self.environment = mock.patch.dict(
            os.environ, {stores.PROVIDER_TOKEN_ENV: PROVIDER}
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def campaign(self, campaign, locale="en-US", app_id=APP_ID):
        url = store_url(app_id=app_id, locale=locale, campaign=campaign)
        audit.audit_source(
            document(url, locale=locale, app_id=app_id),
            f"{locale}/app.html",
            provider=PROVIDER,
            availability=AVAILABILITY,
        )

    def test_every_atomic_generator_campaign_is_inside_the_taxonomy(self):
        for campaign, locale in (
            ("iag_linkset", "en-US"),          # gen_linkset.py
            ("iag_oembed_en", "en-US"),        # gen_social_previews.py, root tree
            ("iag_oembed_en_us", "en-US"),
            ("iag_oembed_ar_sa", "ar-SA"),
            ("iag_oembed_zh_hant", "zh-Hant"),
            ("iag_video_de_de", "de-DE"),      # app_video_lessons.py
            ("iag_video_ja", "ja"),
            ("iag_visual_fr_fr", "fr-FR"),     # publisher_intent_visuals.py
            ("geo_pick", "en-US"),             # the unchanged bucket contract
            ("geo_ask", "ja"),
            ("geo_learn", "de-DE"),
            ("iag_story", "en-US"),            # the pre-existing protected token
        ):
            with self.subTest(campaign=campaign, locale=locale):
                self.campaign(campaign, locale=locale)

    def test_result_image_campaign_is_bound_to_the_app_it_links_to(self):
        key, app_id = next(iter(LIVE_APPS.items()))
        other = next(k for k in LIVE_APPS if k != key)
        self.campaign(attribution.atomic_app_campaign(key), app_id=app_id)
        with self.assertRaises(audit.AttributionError):
            # Control: another App's result-image campaign on this App's link.
            self.campaign(attribution.atomic_app_campaign(other), app_id=app_id)

    def test_app_bound_campaign_is_kept_and_allowed_only_on_its_own_app(self):
        own = LIVE_APPS["duowallpaperstudio"]
        self.campaign("duo_img", locale="ko", app_id=own)  # app_image_gallery.py
        with self.assertRaises(audit.AttributionError):
            self.campaign("duo_img", app_id=APP_ID)
        kept = attribution.final_store_url(
            store_url(app_id=own, campaign="duo_img"), "geo_pick", PROVIDER,
            locale="en-US", availability=AVAILABILITY, app_id=own,
        )
        self.assertIn("ct=duo_img", kept)
        restamped = attribution.final_store_url(
            store_url(app_id=APP_ID, campaign="duo_img"), "geo_pick", PROVIDER,
            locale="en-US", availability=AVAILABILITY, app_id=APP_ID,
        )
        self.assertIn("ct=geo_pick", restamped)

    def test_campaigns_outside_the_enumerated_patterns_still_fail(self):
        for campaign, locale in (
            ("iag_oembed", "en-US"),           # prefix alone is not a campaign
            ("iag_oembed_", "en-US"),
            ("iag_oembed_xx_yy", "en-US"),     # not an official locale
            ("iag_oembed_ja", "ar-SA"),        # right family, wrong locale
            ("iag_visual_en", "en-US"),        # bare subtag is oEmbed-only
            ("iag_video_en", "en-US"),
            ("iag_linkset_extra", "en-US"),    # not the single linkset
            ("iag_linkse", "en-US"),
            ("img_", "en-US"),                 # not a canonical App key
            ("img_notanapp", "en-US"),
            ("iag_ans_en", "en-US"),           # legacy tokens are re-stamped
            ("iag_anything", "en-US"),
            ("geo_pickk", "en-US"),
            ("geo", "en-US"),
        ):
            with self.subTest(campaign=campaign, locale=locale):
                with self.assertRaises(audit.AttributionError):
                    self.campaign(campaign, locale=locale)

    def test_atomic_locale_campaigns_stay_within_the_token_budget(self):
        for locale in OFFICIAL_LOCALES:
            for token in attribution.atomic_locale_campaigns(locale):
                with self.subTest(token=token):
                    self.assertLessEqual(len(token), attribution.MAX_TOKEN)
                    self.assertRegex(token, r"^[a-z0-9_]+$")
        for key in LIVE_APPS:
            token = attribution.atomic_app_campaign(key)
            with self.subTest(token=token):
                self.assertLessEqual(len(token), attribution.MAX_TOKEN)
                self.assertRegex(token, r"^[a-z0-9_]+$")


if __name__ == "__main__":
    unittest.main()
