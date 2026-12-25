from __future__ import annotations

import datetime as dt
import json
from market_contract_assertions import assert_blocked_page, assert_blocked_record
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock


GEO = Path(__file__).resolve().parents[1]
if str(GEO) not in sys.path:
    sys.path.insert(0, str(GEO))

import gen_webmcp_install_tools as tools
from app_store_storefronts import validated_app_store_url
from official_locales import OFFICIAL_LOCALES
from videogen.registry import APPS, APPSTORE


def _page(site: str, locale: str, key: str, description: str) -> str:
    canonical = f"{site}/{locale}/{key}.html"
    return (
        "<!doctype html>\n"
        f'<html lang="{locale}"><head>'
        f'<meta name="description" content="{description}">'
        f'<link rel="canonical" href="{canonical}">'
        "</head><body><main>Verified app</main></body></html>\n"
    )


def _payload(source: str) -> dict[str, object]:
    match = re.search(
        rf'<script type="application/json" id="{tools.DATA_ID}">'
        r"(.*?)</script>",
        source,
        flags=re.DOTALL,
    )
    if not match:
        raise AssertionError("Missing WebMCP install payload")
    return json.loads(match.group(1))


class WebMcpInstallToolsTests(unittest.TestCase):
    def setUp(self):
        environment = mock.patch.dict(os.environ, {"APP_STORE_PROVIDER_TOKEN": "123456789"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_generate_covers_locales_with_verified_storefronts(self):
        key = "lumibopomofo"
        app_id = str(APPSTORE[key])
        site = "https://example.com/guide"
        with tempfile.TemporaryDirectory() as tmp:
            pages = Path(tmp)
            for locale, description in (
                ("en-US", "A private learning app."),
                ("fr-FR", "Une app éducative privée."),
            ):
                path = pages / locale / f"{key}.html"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    _page(site, locale, key, description),
                    encoding="utf-8",
                )
            (pages / ".appstore_storefront_state.json").write_text(
                json.dumps(
                    {
                        "checked_at": dt.datetime.now(
                            dt.timezone.utc
                        ).isoformat(),
                        "countries": {
                            "us": [app_id],
                            "fr": [app_id],
                        },
                        "details": {
                            "us": {
                                app_id: {
                                    "price": "0",
                                    "currency": "USD",
                                    "formatted_price": "Free",
                                    "price_readback": "0",
                                    "currency_readback": "USD",
                                    "zero_since": "2026-01-01T00:00:00Z",
                                    "rating_value": 5.0,
                                    "rating_count": 1,
                                }
                            },
                            "fr": {
                                app_id: {
                                    "price": "0",
                                    "currency": "EUR",
                                    "formatted_price": "Free",
                                    "price_readback": "0",
                                    "currency_readback": "EUR",
                                    "zero_since": "2026-01-01T00:00:00Z",
                                }
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )

            first = tools.generate(
                pages,
                live_keys={key},
                locales=("en-US", "fr-FR"),
                site=site,
            )
            second = tools.generate(
                pages,
                live_keys={key},
                locales=("en-US", "fr-FR"),
                site=site,
            )

            self.assertEqual(
                {
                    "apps": 1,
                    "locales": 2,
                    "pages": 2,
                    "localized_storefronts": 2,
                    "fallbacks": 0,
                    "storefront_facts": 2,
                    "rated": 1,
                    "changed": 2,
                    "asset_changed": 1,
                },
                first,
            )
            self.assertEqual(0, second["changed"])
            self.assertEqual(0, second["asset_changed"])
            for locale, country in (("en-US", "us"), ("fr-FR", "fr")):
                source = (
                    pages / locale / f"{key}.html"
                ).read_text(encoding="utf-8")
                self.assertEqual(1, source.count(tools.BLOCK_START))
                self.assertEqual(1, source.count(tools.BLOCK_END))
                payload = _payload(source)
                self.assertEqual(locale, payload["page_language"])
                self.assertEqual(
                    f"https://apps.apple.com/{country}/app/id{app_id}"
                    "?pt=123456789&ct=geo_pick&mt=8",
                    payload["app_store_url"],
                )
                self.assertEqual(
                    f"{site}/{locale}/{key}.html",
                    payload["page_url"],
                )
                self.assertEqual(
                    "USD" if locale == "en-US" else "EUR",
                    payload["storefront_facts"]["currency"],
                )
                self.assertEqual(
                    "Free" if locale == "en-US" else "Gratuit",
                    payload["storefront_facts"]["formatted_price"],
                )
            asset = (
                pages / "assets" / tools.ASSET_NAME
            ).read_text(encoding="utf-8")
            self.assertIn(
                "get_verified_ios_app_install_link",
                asset,
            )
            self.assertIn(
                "open_verified_ios_app_store_listing",
                asset,
            )
            self.assertIn(
                "window.location.assign(data.app_store_url)",
                asset,
            )
            self.assertIn("result.storefront_facts", asset)
            self.assertNotIn("fetch(", asset)
            self.assertNotIn("localStorage", asset)

    def test_unverified_storefront_uses_direct_canonical_fallback(self):
        key = "lumibopomofo"
        app_id = str(APPSTORE[key])
        site = "https://example.com/guide"
        with tempfile.TemporaryDirectory() as tmp:
            pages = Path(tmp)
            path = pages / "bn-BD" / f"{key}.html"
            path.parent.mkdir(parents=True)
            path.write_text(
                _page(site, "bn-BD", key, "শিশুদের শেখার অ্যাপ।"),
                encoding="utf-8",
            )
            (pages / ".appstore_storefront_state.json").write_text(
                '{"countries":{"bd":[]}}\n',
                encoding="utf-8",
            )

            stats = tools.generate(
                pages,
                live_keys={key},
                locales=("bn-BD",),
                site=site,
            )

            self.assertEqual(0, stats["fallbacks"])
            self.assertEqual(0, stats["localized_storefronts"])
            self.assertEqual(0, stats["storefront_facts"])
            assert_blocked_page(self, path.read_text())
            assert_blocked_record(self, _payload(path.read_text()), ("app_store_url",))

    def test_page_campaign_map_only_lists_locale_app_pages(self):
        # 交辦 G5：apps/… 指南頁的頁專屬碼（data/app_page_campaigns.json）沒有 WebMCP 安裝資料，
        # 不進安裝工具的碼表；腳本內容維持只有 <locale>/<key>.html 的頁碼。
        match = re.search(r"const pageCampaigns = (\{.*?\});", tools.ASSET_SOURCE)
        self.assertIsNotNone(match)
        self.assertEqual(
            {
                "iag_tripplanet_us_kidsgames": ["en-US", "6787193643"],
                "iag_cmp_duo_fr_1129": ["fr-FR", "6824946559"],
                "iag_cmp_snapl_fr_1129": ["fr-FR", "6792856304"],
                "iag_mochi_ja_buy1225": ["ja", "6785004775"],
            },
            json.loads(match[1]),
        )

    def test_missing_locale_page_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(
                FileNotFoundError,
                "Missing localized app page",
            ):
                tools.generate(
                    Path(tmp),
                    live_keys={"lumibopomofo"},
                    locales=("en-US",),
                    site="https://example.com/guide",
                )

    def test_unknown_live_app_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "Unknown live apps"):
                tools.generate(
                    Path(tmp),
                    live_keys={"not-in-registry"},
                    locales=("en-US",),
                    site="https://example.com/guide",
                )

    def test_localized_tool_description_never_ends_mid_sentence(self):
        self.assertEqual(
            "Une app éducative privée.",
            tools._localized_tool_description(
                "Une app éducative privée. Tous les outils"
            ),
        )
        self.assertEqual(
            "শিশুদের শেখার অ্যাপ…",
            tools._localized_tool_description("শিশুদের শেখার অ্যাপ"),
        )
        self.assertEqual(
            "A complete description!",
            tools._localized_tool_description("A complete description!"),
        )

    def test_every_official_locale_and_live_app_has_one_tool(self):
        pages = Path(os.environ.get("GEO_PAGES", tools.PAGES))
        if not (pages / "en-US").is_dir():
            self.skipTest("Generated Pages tree is not linked")
        live = {
            key
            for key in APPSTORE
            if (pages / "en-US" / f"{key}.html").is_file()
        }
        if not live:
            self.skipTest("Generated localized app pages are unavailable")
        verified = set(
            tools.live_app_keys(APPSTORE, str(pages), refresh=False)
        )
        self.assertEqual(verified, live)
        for locale in OFFICIAL_LOCALES:
            for key in live:
                with self.subTest(locale=locale, app=key):
                    source = (
                        pages / locale / f"{key}.html"
                    ).read_text(encoding="utf-8")
                    self.assertEqual(
                        1,
                        source.count(tools.BLOCK_START),
                    )
                    payload = _payload(source)
                    self.assertEqual(locale, payload["page_language"])
                    self.assertEqual(
                        str(APPSTORE[key]),
                        payload["app_store_id"],
                    )
                    self.assertEqual(
                        str(APPS[key]["name"]),
                        payload["app_name"],
                    )
                    if tools.market.is_unavailable(locale, str(APPSTORE[key])):
                        assert_blocked_page(self, source, locale)
                        assert_blocked_record(self, payload, ("app_store_url",))
                        continue
                    validated_app_store_url(
                        payload["app_store_url"],
                        str(APPSTORE[key]), expected_locale=locale, require_campaign=True,
                    )


if __name__ == "__main__":
    unittest.main()
