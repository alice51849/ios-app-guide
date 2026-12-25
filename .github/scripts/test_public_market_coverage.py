#!/usr/bin/env python3
"""Tests for the reviewed-App x 50-locale public coverage gate."""

from __future__ import annotations

import contextlib
import copy
import json
import sys
from pathlib import Path
import unittest
from unittest import mock


HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import public_market_coverage as coverage

GEO_ENGINE = coverage.GEO_ENGINE


SITE = coverage.DEFAULT_SITE
DIGEST = "a" * 64
COMMIT = "b" * 40
ENGINE_REVISION = "c" * 40
CONTRACT_DIGEST = "d" * 64
ROUTE_DIGEST = "e" * 64
DEPLOYMENT_ID = f"{coverage.DEPLOYMENT_ID_PREFIX}:{ROUTE_DIGEST}"


def deployment_manifest(app_count: int = 2) -> dict:
    candidate = app_count * 2
    return {
        "version": coverage.DEPLOYMENT_SCHEMA_VERSION,
        "generated_at": "2026-08-30T15:54:12Z",
        "deployment_id": DEPLOYMENT_ID,
        "source_commit": COMMIT,
        "engine_source_revision": ENGINE_REVISION,
        "source_contract_digest": CONTRACT_DIGEST,
        "route_manifest_digest": ROUTE_DIGEST,
        "route_count": candidate - 1,
        "app_count": app_count,
        "candidate_app_locale_pairs": candidate,
        "abstained_pairs": 1,
        "fallback_records": 0,
    }


def app(locale: str, key: str, app_id: str, summary: str) -> dict:
    slug = locale.lower().replace("-", "_")
    country = "us" if locale == "en-US" else "tw"
    return {
        "key": key,
        "app_store_id": app_id,
        "name": key.title(),
        "summary": summary,
        "app_store_url": (
            f"https://apps.apple.com/{country}/app/id{app_id}"
            f"?pt=118326163&ct=iag_api_{slug}&mt=8"
        ),
        "guide_url": f"{SITE}/{locale}/{key}.html",
        "verified_live": True,
    }


def fixture() -> dict[str, dict]:
    locales = ("en-US", "zh-Hant")
    summaries = {
        "en-US": ("Private notes", "Safer files"),
        "zh-Hant": ("私密筆記", "安全檔案"),
    }
    app_rows = {
        locale: [
            app(locale, "notes", "1234567", summaries[locale][0]),
            app(locale, "files", "7654321", summaries[locale][1]),
        ]
        for locale in locales
    }
    documents: dict[str, dict] = {
        f"{SITE}/.well-known/deployment.json": deployment_manifest(),
        f"{SITE}/api/v1/ios-app-catalog/index.json": {
            "record_count": 2,
            "locale_count": 2,
            "content_digest": DIGEST,
            "locales": [
                {
                    "locale": locale,
                    "url": (
                        f"{SITE}/api/v1/ios-app-catalog/locales/{locale}.json"
                    ),
                    "feed": (
                        f"{SITE}/api/v1/ios-app-catalog/feeds/{locale}.json"
                    ),
                }
                for locale in locales
            ],
        },
    }
    for locale in locales:
        slug = locale.lower().replace("-", "_")
        documents[
            f"{SITE}/api/v1/ios-app-catalog/locales/{locale}.json"
        ] = {
            "locale": locale,
            "record_count": 2,
            "content_digest": DIGEST,
            "apps": app_rows[locale],
        }
        documents[f"{SITE}/api/v1/ios-app-catalog/feeds/{locale}.json"] = {
            "language": locale,
            "_lumi_catalog": {
                "recordCount": 2,
                "contentDigest": DIGEST,
            },
            "items": [
                {
                    "id": f"https://apps.apple.com/app/id{row['app_store_id']}",
                    "url": row["guide_url"],
                    "external_url": (
                        "https://apps.apple.com/"
                        f"{'us' if locale == 'en-US' else 'tw'}"
                        f"/app/id{row['app_store_id']}"
                        f"?pt=118326163&ct=iag_feed_{slug}&mt=8"
                    ),
                    "title": row["name"],
                    "content_text": row["summary"],
                    "language": locale,
                }
                for row in app_rows[locale]
            ],
        }
    return documents


def replace_locale(
    documents: dict[str, dict],
    *,
    old: str,
    new: str,
    country: str,
) -> None:
    index = documents[f"{SITE}/api/v1/ios-app-catalog/index.json"]
    row = next(item for item in index["locales"] if item["locale"] == old)
    old_catalog_url = row["url"]
    old_feed_url = row["feed"]
    new_catalog_url = (
        f"{SITE}/api/v1/ios-app-catalog/locales/{new}.json"
    )
    new_feed_url = f"{SITE}/api/v1/ios-app-catalog/feeds/{new}.json"
    row.update(locale=new, url=new_catalog_url, feed=new_feed_url)
    catalog = documents.pop(old_catalog_url)
    catalog["locale"] = new
    for item in catalog["apps"]:
        item["guide_url"] = item["guide_url"].replace(f"/{old}/", f"/{new}/")
        item["app_store_url"] = item["app_store_url"].replace(
            "/tw/",
            f"/{country}/",
        ).replace(
            f"iag_api_{old.lower().replace('-', '_')}",
            f"iag_api_{new.lower().replace('-', '_')}",
        )
    documents[new_catalog_url] = catalog
    feed = documents.pop(old_feed_url)
    feed["language"] = new
    for item in feed["items"]:
        item["language"] = new
        item["url"] = item["url"].replace(f"/{old}/", f"/{new}/")
        item["external_url"] = item["external_url"].replace(
            "/tw/",
            f"/{country}/",
        ).replace(
            f"iag_feed_{old.lower().replace('-', '_')}",
            f"iag_feed_{new.lower().replace('-', '_')}",
        )
    documents[new_feed_url] = feed


# Real portfolio identities: the first is sold in the CN storefront, the
# second is verified not sold there (market_availability MARKET_APP_NOT_SOLD).
# 6778748533 left the CN list on 2026-12-13 and 6778269699 on 2026-12-25;
# 6775773117 is the remaining N/A App. setUp pins the list to this fixture so
# a further App going on sale does not break the gate's own tests.
SOLD_APP_ID = "6791658210"
NA_APP_ID = "6775773117"


def mixed_market_documents() -> dict[str, dict]:
    """zh-Hans locale with one available App and one verified N/A App."""
    documents = json.loads(
        json.dumps(fixture())
        .replace("1234567", SOLD_APP_ID)
        .replace("7654321", NA_APP_ID)
    )
    replace_locale(documents, old="zh-Hant", new="zh-Hans", country="cn")
    catalog = documents[f"{SITE}/api/v1/ios-app-catalog/locales/zh-Hans.json"]
    feed = documents[f"{SITE}/api/v1/ios-app-catalog/feeds/zh-Hans.json"]
    row = next(r for r in catalog["apps"] if r["app_store_id"] == NA_APP_ID)
    row["app_store_url"] = None
    row.update(coverage.market.record_fields("zh-Hans", NA_APP_ID))
    item = next(i for i in feed["items"] if i["id"].endswith(NA_APP_ID))
    item["id"] = f"urn:apple:app:id{NA_APP_ID}"
    del item["external_url"]
    item["_market_availability"] = row["market_availability"]
    item["content_text"] = f"{row['summary']} 公開查詢未返回此 App，這裡保留產品介紹。"
    return documents


class PublicMarketCoverageTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(
            coverage.market.UNAVAILABLE_APP_MARKETS,
            {"zh-Hans": frozenset({NA_APP_ID})},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def audit_mixed(self, documents: dict[str, dict]) -> dict:
        return coverage.audit_public_market_coverage(
            expected_apps=2,
            expected_locales=2,
            reviewed_app_ids=frozenset({SOLD_APP_ID, NA_APP_ID}),
            official_locales=frozenset({"en-US", "zh-Hans"}),
            workers=2,
            fetcher=lambda url: copy.deepcopy(documents[url]),
        )

    def test_unavailable_app_in_available_locale_uses_urn_feed_identity(self):
        report = self.audit_mixed(mixed_market_documents())
        self.assertEqual(3, report["native_public_cells"])
        self.assertEqual(1, report["not_applicable_public_cells"])
        self.assertEqual(4, report["total_public_cells"])

    def test_available_app_cannot_use_urn_feed_identity(self):
        documents = mixed_market_documents()
        feed = documents[f"{SITE}/api/v1/ios-app-catalog/feeds/zh-Hans.json"]
        item = next(i for i in feed["items"] if i["id"].endswith(SOLD_APP_ID))
        item["id"] = f"urn:apple:app:id{SOLD_APP_ID}"
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "contradicts market availability",
        ):
            self.audit_mixed(documents)

    def test_unavailable_app_cannot_expose_store_url_identity(self):
        documents = mixed_market_documents()
        feed = documents[f"{SITE}/api/v1/ios-app-catalog/feeds/zh-Hans.json"]
        item = next(i for i in feed["items"] if i["id"].endswith(NA_APP_ID))
        item["id"] = f"https://apps.apple.com/app/id{NA_APP_ID}"
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "contradicts market availability",
        ):
            self.audit_mixed(documents)

    def audit(
        self,
        documents: dict[str, dict],
        official_locales: frozenset[str] = frozenset({"en-US", "zh-Hant"}),
    ) -> dict:
        return coverage.audit_public_market_coverage(
            expected_apps=2,
            expected_locales=len(official_locales),
            reviewed_app_ids=frozenset({"1234567", "7654321"}),
            official_locales=official_locales,
            workers=2,
            fetcher=lambda url: copy.deepcopy(documents[url]),
        )

    def test_exact_native_public_matrix_is_ready(self):
        report = self.audit(fixture())
        self.assertEqual("READY", report["status"])
        self.assertEqual(4, report["native_public_cells"])
        self.assertEqual(0, report["not_applicable_public_cells"])
        self.assertEqual(4, report["total_public_cells"])
        self.assertEqual(6, report["verified_public_endpoints"])
        self.assertEqual(COMMIT, report["deployment_source_commit"])
        self.assertEqual(DEPLOYMENT_ID, report["deployment_id"])
        self.assertEqual(ENGINE_REVISION, report["engine_source_revision"])
        self.assertEqual(CONTRACT_DIGEST, report["source_contract_digest"])
        self.assertEqual(ROUTE_DIGEST, report["route_manifest_digest"])

    def test_verified_unavailable_locale_keeps_content_without_outbound_links(self):
        documents = fixture()
        replace_locale(
            documents,
            old="zh-Hant",
            new="bn-BD",
            country="in",
        )
        catalog = documents[
            f"{SITE}/api/v1/ios-app-catalog/locales/bn-BD.json"
        ]
        for row, summary in zip(
            catalog["apps"],
            ("ব্যক্তিগত নোট", "নিরাপদ ফাইল"),
        ):
            row["summary"] = summary
            row["locale"] = "bn-BD"
            row["app_store_url"] = None
            row.update(
                coverage.market.record_fields("bn-BD", row["app_store_id"])
            )
        feed = documents[
            f"{SITE}/api/v1/ios-app-catalog/feeds/bn-BD.json"
        ]
        feed["_lumi_catalog"].update(
            coverage.market.record_fields("bn-BD")
        )
        feed["items"] = []

        report = self.audit(
            documents,
            frozenset({"en-US", "bn-BD"}),
        )

        self.assertEqual(2, report["native_public_cells"])
        self.assertEqual(2, report["not_applicable_public_cells"])
        self.assertEqual(4, report["total_public_cells"])

    def test_null_store_url_without_verified_market_contract_fails_closed(self):
        documents = fixture()
        documents[
            f"{SITE}/api/v1/ios-app-catalog/locales/zh-Hant.json"
        ]["apps"][0]["app_store_url"] = None

        with self.assertRaisesRegex(
            coverage.CoverageError,
            "market availability is invalid",
        ):
            self.audit(documents)

    def test_missing_feed_cell_fails_closed(self):
        documents = fixture()
        feed = documents[
            f"{SITE}/api/v1/ios-app-catalog/feeds/zh-Hant.json"
        ]
        feed["items"].pop()
        with self.assertRaisesRegex(coverage.CoverageError, "incomplete"):
            self.audit(documents)

    def test_wrong_app_identity_fails_closed(self):
        documents = fixture()
        feed = documents[
            f"{SITE}/api/v1/ios-app-catalog/feeds/zh-Hant.json"
        ]
        feed["items"][0]["external_url"] = (
            "https://apps.apple.com/tw/app/id9999999"
            "?pt=118326163&ct=iag_feed_zh_hant&mt=8"
        )
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "identity is missing or repeated",
        ):
            self.audit(documents)

    def test_english_fallback_in_non_english_cell_fails_closed(self):
        documents = fixture()
        feed = documents[
            f"{SITE}/api/v1/ios-app-catalog/feeds/zh-Hant.json"
        ]
        documents[
            f"{SITE}/api/v1/ios-app-catalog/locales/zh-Hant.json"
        ]["apps"][0]["summary"] = "Private notes"
        feed["items"][0]["content_text"] = "Private notes"
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "native-script",
        ):
            self.audit(documents)

    def test_cross_origin_catalog_url_fails_before_fetch(self):
        documents = fixture()
        documents[
            f"{SITE}/api/v1/ios-app-catalog/index.json"
        ]["locales"][0]["url"] = "https://attacker.example/catalog.json"
        with self.assertRaisesRegex(coverage.CoverageError, "untrusted"):
            self.audit(documents)

    def test_locale_app_denominators_cannot_diverge(self):
        documents = fixture()
        catalog = documents[
            f"{SITE}/api/v1/ios-app-catalog/locales/zh-Hant.json"
        ]
        catalog["apps"][0]["key"] = "other"
        catalog["apps"][0]["guide_url"] = f"{SITE}/zh-Hant/other.html"
        documents[
            f"{SITE}/api/v1/ios-app-catalog/feeds/zh-Hant.json"
        ]["items"][0]["url"] = f"{SITE}/zh-Hant/other.html"
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "reviewed App denominator",
        ):
            self.audit(documents)

    def _reviewed_manifest(self, urls):
        import json
        import tempfile
        from pathlib import Path

        directory = tempfile.mkdtemp()
        path = Path(directory) / "apps.json"
        path.write_text(
            json.dumps([{"appStoreUrl": url} for url in urls]),
            encoding="utf-8",
        )
        return path

    def test_reviewed_manifest_accepts_own_campaign_attribution(self):
        path = self._reviewed_manifest(
            [
                "https://apps.apple.com/app/id1234567",
                "https://apps.apple.com/app/id7654321"
                "?pt=118326163&ct=geo_pick&mt=8",
            ]
        )
        self.assertEqual(
            frozenset({"1234567", "7654321"}),
            coverage.load_reviewed_app_ids(path),
        )

    def test_reviewed_manifest_rejects_foreign_or_partial_campaign(self):
        for url in (
            "https://apps.apple.com/app/id1234567?pt=999&ct=geo_pick&mt=8",
            "https://apps.apple.com/app/id1234567?pt=118326163&mt=8",
            "https://apps.apple.com/app/id1234567"
            "?pt=118326163&ct=geo_pick&mt=8&utm_source=x",
            "https://apps.apple.com/app/id1234567?ct=a&ct=b&pt=118326163&mt=8",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(
                coverage.CoverageError, "invalid App Store URL"
            ):
                coverage.load_reviewed_app_ids(self._reviewed_manifest([url]))

    def test_new_reviewed_app_grows_matrix_without_manual_sla_edit(self):
        documents = fixture()
        app_id = "3333333"
        for locale, summary in (
            ("en-US", "Focused tasks"),
            ("zh-Hant", "專注任務"),
        ):
            catalog = documents[
                f"{SITE}/api/v1/ios-app-catalog/locales/{locale}.json"
            ]
            catalog["record_count"] = 3
            row = app(locale, "tasks", app_id, summary)
            catalog["apps"].append(row)
            feed = documents[
                f"{SITE}/api/v1/ios-app-catalog/feeds/{locale}.json"
            ]
            feed["_lumi_catalog"]["recordCount"] = 3
            slug = locale.lower().replace("-", "_")
            feed["items"].append(
                {
                    "id": f"https://apps.apple.com/app/id{app_id}",
                    "url": row["guide_url"],
                    "external_url": (
                        "https://apps.apple.com/"
                        f"{'us' if locale == 'en-US' else 'tw'}"
                        f"/app/id{app_id}"
                        f"?pt=118326163&ct=iag_feed_{slug}&mt=8"
                    ),
                    "title": row["name"],
                    "content_text": summary,
                    "language": locale,
                }
            )
        documents[
            f"{SITE}/api/v1/ios-app-catalog/index.json"
        ]["record_count"] = 3
        documents[f"{SITE}/.well-known/deployment.json"] = (
            deployment_manifest(app_count=3)
        )
        report = coverage.audit_public_market_coverage(
            expected_locales=2,
            reviewed_app_ids=frozenset({"1234567", "7654321", app_id}),
            official_locales=frozenset({"en-US", "zh-Hant"}),
            workers=2,
            fetcher=lambda url: copy.deepcopy(documents[url]),
        )
        self.assertEqual(3, report["apps"])
        self.assertEqual(3, report["minimum_apps"])
        self.assertEqual(6, report["native_public_cells"])

    def test_locale_count_cannot_hide_wrong_locale_identity(self):
        documents = fixture()
        index = documents[f"{SITE}/api/v1/ios-app-catalog/index.json"]
        index["locales"][1] = {
            "locale": "en-IN",
            "url": f"{SITE}/api/v1/ios-app-catalog/locales/en-IN.json",
            "feed": f"{SITE}/api/v1/ios-app-catalog/feeds/en-IN.json",
        }
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "official Apple locales",
        ):
            coverage._validate_index(
                index,
                site=SITE,
                expected_apps=2,
                expected_locales=2,
                official_locales=frozenset({"en-US", "zh-Hant"}),
            )

    def test_latin_locale_reusing_english_copy_fails_closed(self):
        documents = fixture()
        replace_locale(
            documents,
            old="zh-Hant",
            new="fr-FR",
            country="fr",
        )
        catalog = documents[
            f"{SITE}/api/v1/ios-app-catalog/locales/fr-FR.json"
        ]
        feed = documents[
            f"{SITE}/api/v1/ios-app-catalog/feeds/fr-FR.json"
        ]
        catalog["apps"][0]["summary"] = "Private notes"
        feed["items"][0]["content_text"] = "Private notes"
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "reuses the en-US feed copy",
        ):
            coverage.audit_public_market_coverage(
                expected_apps=2,
                expected_locales=2,
                reviewed_app_ids=frozenset({"1234567", "7654321"}),
                official_locales=frozenset({"en-US", "fr-FR"}),
                workers=2,
                fetcher=lambda url: copy.deepcopy(documents[url]),
            )


    def test_legacy_v1_deployment_manifest_fails_closed(self):
        documents = fixture()
        documents[f"{SITE}/.well-known/deployment.json"] = {
            "version": 1,
            "source_commit": COMMIT,
        }
        with self.assertRaisesRegex(coverage.CoverageError, "schema v4"):
            self.audit(documents)

    def test_superseded_v3_deployment_manifest_fails_closed(self):
        documents = fixture()
        manifest = documents[f"{SITE}/.well-known/deployment.json"]
        manifest["version"] = 3
        manifest["deployment_id"] = (
            f"github-pages:{COMMIT}:{ENGINE_REVISION}:{ROUTE_DIGEST[:16]}"
        )
        with self.assertRaisesRegex(coverage.CoverageError, "schema v4"):
            self.audit(documents)

    def test_deployment_id_must_match_producer_contract(self):
        """The gate speaks the same identity dialect as the producer."""
        sys.path.insert(0, str(GEO_ENGINE))
        try:
            import high_intent_decision_routes as producer
        finally:
            sys.path.pop(0)
        self.assertEqual(
            producer.DEPLOYMENT_SCHEMA_VERSION,
            coverage.DEPLOYMENT_SCHEMA_VERSION,
        )
        self.assertEqual(
            producer.deployment_identity(ROUTE_DIGEST),
            DEPLOYMENT_ID,
        )

    def test_unbound_deployment_id_fails_closed(self):
        documents = fixture()
        manifest = documents[f"{SITE}/.well-known/deployment.json"]
        manifest["deployment_id"] = (
            f"{coverage.DEPLOYMENT_ID_PREFIX}:{'f' * 64}"
        )
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "deployment_id does not bind",
        ):
            self.audit(documents)

    def test_broken_route_abstention_arithmetic_fails_closed(self):
        documents = fixture()
        manifest = documents[f"{SITE}/.well-known/deployment.json"]
        manifest["abstained_pairs"] = manifest["abstained_pairs"] + 1
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "arithmetic does not close",
        ):
            self.audit(documents)

    def test_candidate_pairs_must_match_locale_denominator(self):
        documents = fixture()
        manifest = documents[f"{SITE}/.well-known/deployment.json"]
        manifest["candidate_app_locale_pairs"] = 6
        manifest["route_count"] = 5
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "App/locale denominator",
        ):
            self.audit(documents)

    def test_nonzero_fallback_records_fail_closed(self):
        documents = fixture()
        documents[f"{SITE}/.well-known/deployment.json"][
            "fallback_records"
        ] = 1
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "fallback_records must be exactly 0",
        ):
            self.audit(documents)

    def test_deployment_app_count_must_match_catalog(self):
        documents = fixture()
        manifest = deployment_manifest(app_count=3)
        documents[f"{SITE}/.well-known/deployment.json"] = manifest
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "differs from the catalog",
        ):
            self.audit(documents)

    def _audit_with_trailing_manifest(self, app_count, exempt):
        documents = fixture()
        documents[f"{SITE}/.well-known/deployment.json"] = deployment_manifest(
            app_count=app_count
        )
        return coverage.audit_public_market_coverage(
            site=SITE,
            expected_apps=2,
            expected_locales=2,
            reviewed_app_ids=frozenset({"1234567", "7654321"}),
            official_locales=frozenset({"en-US", "zh-Hant"}),
            fetcher=lambda url: copy.deepcopy(documents[url]),
            frozen_exempt=lambda keys: exempt,
        )

    def test_freeze_exempt_app_explains_trailing_manifest(self):
        report = self._audit_with_trailing_manifest(1, ["files"])
        self.assertEqual(report["apps"], 2)
        self.assertEqual(report["frozen_route_exempt_app_keys"], ["files"])

    def test_trailing_manifest_without_exemption_fails_closed(self):
        with self.assertRaisesRegex(coverage.CoverageError, "differs from the catalog"):
            self._audit_with_trailing_manifest(1, [])

    def test_exemption_must_close_the_gap_exactly(self):
        with self.assertRaisesRegex(coverage.CoverageError, "differs from the catalog"):
            self._audit_with_trailing_manifest(1, ["files", "notes"])

    def test_ceiling_mirrors_producer_limit(self):
        import high_intent_decision_routes as routes

        self.assertEqual(
            coverage.ROUTE_EXEMPT_CEILING, routes.FROZEN_ROUTE_EXEMPT_LIMIT
        )

    def _audit_with_contract(self, contracted):
        documents = fixture()
        return coverage.audit_public_market_coverage(
            site=SITE,
            expected_apps=2,
            expected_locales=2,
            reviewed_app_ids=frozenset({"1234567", "7654321"}),
            official_locales=frozenset({"en-US", "zh-Hant"}),
            fetcher=lambda url: copy.deepcopy(documents[url]),
            contracted_keys=lambda: set(contracted),
        )

    def test_contracted_apps_all_present_passes_with_equal_counts(self):
        self.assertEqual(self._audit_with_contract({"notes", "files"})["apps"], 2)

    def test_contracted_app_missing_fails_even_with_equal_counts(self):
        with self.assertRaisesRegex(coverage.CoverageError, "missing contracted route Apps: gone"):
            self._audit_with_contract({"notes", "gone"})

    def test_command_line_run_checks_the_real_contract(self):
        seen = {}

        def fake(**kwargs):
            seen.update(kwargs)
            raise coverage.CoverageError("stop")

        original = coverage.audit_public_market_coverage
        coverage.audit_public_market_coverage = fake
        try:
            with mock.patch.object(sys, "argv", ["public_market_coverage.py"]):
                with contextlib.suppress(Exception, SystemExit):
                    coverage.main()
        finally:
            coverage.audit_public_market_coverage = original
        self.assertIs(seen.get("contracted_keys"), coverage.contracted_route_app_keys)
        self.assertTrue(coverage.contracted_route_app_keys())

    def test_short_lineage_commit_fails_closed(self):
        documents = fixture()
        manifest = documents[f"{SITE}/.well-known/deployment.json"]
        manifest["engine_source_revision"] = "c" * 39
        with self.assertRaisesRegex(
            coverage.CoverageError,
            "lineage commits are invalid",
        ):
            self.audit(documents)


if __name__ == "__main__":
    unittest.main()
