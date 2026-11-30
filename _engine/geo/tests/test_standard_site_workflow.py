#!/usr/bin/env python3
"""Workflow wiring checks for Standard.site Guide reconciliation."""

import hashlib
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sys
import unittest


def _deployed_site_root() -> Path | None:
    """The published site checkout this file is deployed inside, if any.

    Unlike the other mirrored tests this one cannot be made layout-agnostic:
    it pins sha256 digests of ``_engine/social/*`` and imports the engine from
    ``ROOT/_engine``. Pointed at ``geo/pages`` from the 00_GrowthEngine
    checkout it would build a hybrid import graph (canon modules already on
    ``sys.path``, mirror data under ROOT) and fail for reasons that say
    nothing about the site. So it asserts only where it is deployed — the
    pages repo — and skips elsewhere, while the file itself stays
    byte-identical on both sides so the mirror audit keeps covering it.
    """
    root = Path(__file__).resolve().parents[3]
    if (root / ".github/workflows/geo-daily.yml").is_file():
        return root
    return None


DEPLOYED_ROOT = _deployed_site_root()
IS_DEPLOYED = DEPLOYED_ROOT is not None
# Placeholder keeps the module importable (and the engine resolvable) in the
# 00_GrowthEngine checkout; every assertion is skipped there.
ROOT = DEPLOYED_ROOT or Path(__file__).resolve().parents[1] / "pages"
WORKFLOW = ROOT / ".github/workflows/geo-daily.yml"
os.environ.setdefault("STANDARD_SITE_ENGINE_ROOT", str(ROOT / "_engine"))
os.environ.setdefault("GEO_PAGES", str(ROOT))
sys.path.insert(0, str(ROOT / "_engine/social"))
sys.path.insert(0, str(ROOT / "_engine/geo"))

from app_store_storefronts import (  # noqa: E402
    is_app_store_review_url,
    validated_app_store_review_url,
    validated_app_store_url,
)
import gen_standard_site as generator  # noqa: E402


MIRROR_SHA256 = {
    "_engine/social/gen_standard_site.py": (
        "32906489f7d1f1001d2379cd146bb78041b17afe0d8058eff4777e2531610af5"
    ),
    "_engine/social/standard_site_publish.py": (
        "a586accd957511e752b4c0552f766d545b83d8233a24e9550e33ab9bfde92b2e"
    ),
    "_engine/social/tests/test_standard_site.py": (
        "b4a217ce7255b35bab07b7bd8aa4977f48a4224500d31b6fa3b41ef993485a58"
    ),
}


@unittest.skipUnless(
    IS_DEPLOYED, "runs from the deployed pages checkout (<site>/_engine/geo/tests)"
)
class StandardSiteWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = WORKFLOW.read_text(encoding="utf-8")

    def test_uses_fixed_configurable_threads_contract_url(self):
        self.assertIn(
            "STANDARD_SITE_GUIDE_CONTRACT_URL: "
            "https://raw.githubusercontent.com/alice51849/alice51849.github.io/"
            "main/standard_site_guide_contract.json",
            self.source,
        )
        self.assertNotIn("github.event.inputs", self.source.split(
            "STANDARD_SITE_GUIDE_CONTRACT_URL:", 1
        )[1].splitlines()[0])

    def test_growth_candidate_is_published_as_byte_exact_mirror(self):
        for relative, expected in MIRROR_SHA256.items():
            with self.subTest(relative=relative):
                self.assertEqual(
                    expected,
                    hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(),
                )
        generator = (
            ROOT / "_engine/social/gen_standard_site.py"
        ).read_text(encoding="utf-8")
        self.assertIn('os.environ.get("STANDARD_SITE_ENGINE_ROOT", ROOT)', generator)
        self.assertIn(
            'STANDARD_SITE_ENGINE_ROOT="$GITHUB_WORKSPACE/_engine"',
            self.source,
        )
        self.assertIn(
            '-s _engine/social/tests \\\n'
            '              -p "test_standard_site.py"',
            self.source,
        )

    def test_ai_brief_has_three_deployed_deep_documents(self):
        manifest = generator.build_manifest(
            pages=ROOT,
            max_per_app=3,
            now=datetime(2026, 7, 30, tzinfo=timezone.utc),
        )
        documents = [
            document
            for document in manifest["documents"]
            if document["app_key"] == "aibriefpack"
            # hero result tools are extra Standard.site documents, not deep answers
            and document.get("editorial_kind") != "tool"
        ]
        self.assertEqual(3, len(documents))
        self.assertEqual(
            {
                "/answers/"
                "best-private-app-to-organize-screenshots-and-documents-"
                "into-context-before-using-ai.html",
                "/answers/best-organize-context-for-ai-app.html",
                "/answers/"
                "app-to-prepare-context-for-ai-prompts-from-screenshots-and-"
                "documents.html",
            },
            {document["path"] for document in documents},
        )
        combined = " ".join(
            document["text_content"] for document in documents
        ).casefold()
        self.assertIn("source and confidence", combined)
        self.assertIn("never removed automatically", combined)
        self.assertIn("does not promise anonymity", combined)
        self.assertIn("publisher disclosure:", combined)

    def test_gmoney_lite_has_three_deployed_deep_documents(self):
        manifest = generator.build_manifest(
            pages=ROOT,
            max_per_app=3,
            now=datetime(2026, 7, 30, tzinfo=timezone.utc),
        )
        documents = [
            document
            for document in manifest["documents"]
            if document["app_key"] == "gmoneylite"
            # hero result tools are extra Standard.site documents, not deep answers
            and document.get("editorial_kind") != "tool"
        ]
        self.assertEqual(3, len(documents))
        self.assertEqual(
            {
                "/answers/"
                "best-free-travel-expense-tracker-with-currency-conversion-"
                "for-iphone.html",
                "/answers/"
                "travel-expense-tracker-with-saved-or-manual-exchange-rates-"
                "offline.html",
                "/answers/"
                "budget-app-for-going-abroad-that-works-offline-with-saved-"
                "rates.html",
            },
            {document["path"] for document in documents},
        )
        combined = " ".join(
            document["text_content"] for document in documents
        ).casefold()
        self.assertIn("one trip and up to three saved expenses", combined)
        self.assertIn("saved or manually set exchange rate", combined)
        # 商店免費範圍只寫匯率、預算、摘要；不再宣稱分類統計免費
        self.assertIn(
            "rates, the budget and the summary are free for one trip and three expenses",
            combined,
        )
        self.assertNotIn("category statistics are free", combined)
        self.assertIn("one optional purchase", combined)
        self.assertIn("publisher disclosure:", combined)

    def test_mask_my_file_has_three_deployed_deep_documents(self):
        manifest = generator.build_manifest(
            pages=ROOT,
            max_per_app=3,
            now=datetime(2026, 7, 30, tzinfo=timezone.utc),
        )
        documents = [
            document
            for document in manifest["documents"]
            if document["app_key"] == "maskmyfile"
            # hero result tools are extra Standard.site documents, not deep answers
            and document.get("editorial_kind") != "tool"
        ]
        self.assertEqual(3, len(documents))
        self.assertEqual(
            {
                "/answers/"
                "best-on-device-file-redaction-app-for-freelancers-sharing-"
                "client-documents.html",
                "/answers/app-to-black-out-text-in-a-pdf-on-iphone.html",
                "/answers/"
                "app-to-blur-out-personal-data-in-screenshots-before-sharing."
                "html",
            },
            {document["path"] for document in documents},
        )
        combined = " ".join(
            document["text_content"] for document in documents
        ).casefold()
        self.assertIn("processed on the device", combined)
        self.assertIn("new protected copy", combined)
        self.assertIn("up to 100 files", combined)
        self.assertIn("one optional purchase", combined)
        self.assertIn("publisher disclosure:", combined)

    def test_tripbee_lite_has_three_deployed_deep_documents(self):
        manifest = generator.build_manifest(
            pages=ROOT,
            max_per_app=3,
            now=datetime(2026, 7, 30, tzinfo=timezone.utc),
        )
        documents = [
            document
            for document in manifest["documents"]
            if document["app_key"] == "tripbeelite"
            # hero result tools are extra Standard.site documents, not deep answers
            and document.get("editorial_kind") != "tool"
        ]
        self.assertEqual(3, len(documents))
        self.assertEqual(
            {
                "/answers/"
                "best-simple-trip-planner-app-for-one-upcoming-trip-iphone"
                ".html",
                "/answers/"
                "free-travel-planner-for-one-journey-with-a-packing-list"
                ".html",
                "/answers/"
                "travel-itinerary-app-with-a-one-time-unlock-instead-of-a-"
                "subscription.html",
            },
            {document["path"] for document in documents},
        )
        by_path = {
            document["path"]: document["text_content"].casefold()
            for document in documents
        }
        one_trip = by_path[
            "/answers/"
            "best-simple-trip-planner-app-for-one-upcoming-trip-iphone.html"
        ]
        self.assertIn("one complete journey", one_trip)
        self.assertIn("without a time limit", one_trip)
        self.assertIn("edited or replaced", one_trip)
        self.assertIn(
            "no account and has no ads, analytics or tracking",
            one_trip,
        )

        packing = by_path[
            "/answers/"
            "free-travel-planner-for-one-journey-with-a-packing-list.html"
        ]
        self.assertIn("packing workflow remains visible", packing)
        self.assertIn("requires the optional one-time unlock", packing)
        self.assertIn("sharing, backup and restore", packing)

        sharing = by_path[
            "/answers/"
            "travel-itinerary-app-with-a-one-time-unlock-instead-of-a-"
            "subscription.html"
        ]
        # The store listing names trip sharing but not the HTML/LINE export
        # mechanics, so the deployed answer states only what the store says.
        self.assertIn("unlimited saved journeys", sharing)
        self.assertIn("trip sharing", sharing)
        self.assertIn("complete backup and restore", sharing)
        self.assertIn("no subscription", sharing)
        self.assertNotIn("interactive single-day switch", sharing)
        self.assertNotIn("zip containing the html", sharing)
        for document in documents:
            self.assertIn(
                "publisher disclosure:",
                document["text_content"].casefold(),
            )

    def test_wifi_aid_has_three_deployed_deep_documents(self):
        manifest = generator.build_manifest(
            pages=ROOT,
            max_per_app=3,
            now=datetime(2026, 7, 30, tzinfo=timezone.utc),
        )
        documents = [
            document
            for document in manifest["documents"]
            if document["app_key"] == "wifiaid"
            # hero result tools are extra Standard.site documents, not deep answers
            and document.get("editorial_kind") != "tool"
        ]
        expected_paths = {
            "/answers/"
            "how-to-troubleshoot-wi-fi-connected-but-no-internet-on-"
            "iphone.html",
            "/answers/"
            "how-to-tell-if-one-website-is-down-or-my-whole-internet-"
            "connection-on-iphone.html",
            "/answers/"
            "how-to-document-intermittent-internet-problems-on-iphone-"
            "for-isp-support.html",
        }
        site = generator.DEFAULT_SITE.rstrip("/")
        # A document is published only for a page that still routes to the
        # paid app (its primary link); pages free-first re-pointed at Lite
        # are skipped so the document and its canonical page never disagree.
        routed = {
            path
            for path in expected_paths
            if not generator.page_routes_to_other_app(
                ROOT, site + path, site, "6790467886"
            )
        }
        self.assertEqual(routed, {document["path"] for document in documents})
        self.assertLessEqual(len(documents), 3)
        by_path = {
            document["path"]: document["text_content"].casefold()
            for document in documents
        }
        # The paid edition's editorial copy is still checked for skipped
        # pages, built exactly as the generator would build their document.
        items = {
            f"/answers/{generator.slugify(str(item['query']))}.html": item
            for item in generator._deep_candidates(
                generator.DEEP_ITEMS, "wifiaid"
            )
        }
        for path in expected_paths - routed:
            by_path[path] = generator._deep_document(
                key="wifiaid",
                app=generator.APPS["wifiaid"],
                app_store_id="6790467886",
                app_store_url=generator._store_url("6790467886"),
                item=items[path],
                canonical_url=site + path,
                site=site,
            )["text_content"].casefold()
        connected = by_path[
            "/answers/"
            "how-to-troubleshoot-wi-fi-connected-but-no-internet-on-"
            "iphone.html"
        ]
        self.assertIn("most likely explanation with confidence", connected)
        self.assertIn(
            "bounded tcp stability samples with variation",
            connected,
        )
        self.assertIn("numeric-ip tcp observation only", connected)
        self.assertIn("not a packet capture", connected)
        self.assertIn("no iap, subscription, trial", connected)

        destination = by_path[
            "/answers/"
            "how-to-tell-if-one-website-is-down-or-my-whole-internet-"
            "connection-on-iphone.html"
        ]
        self.assertIn("dns, tcp, tls, ttfb and http", destination)
        self.assertIn(
            "only a bounded numeric-ip tcp observation",
            destination,
        )
        self.assertIn("does not inspect the server", destination)
        self.assertIn("prove the site is globally down", destination)

        intermittent = by_path[
            "/answers/"
            "how-to-document-intermittent-internet-problems-on-iphone-"
            "for-isp-support.html"
        ]
        self.assertIn("bounded series of tcp samples", intermittent)
        self.assertIn("not icmp packet-loss measurement", intermittent)
        self.assertIn("not packet loss or rssi", intermittent)
        self.assertIn("numeric-ip tcp direct ip", intermittent)
        self.assertIn("private history stored on the device", intermittent)
        index = (ROOT / "answers/index.html").read_text(encoding="utf-8")
        sitemap = (ROOT / "sitemap_answers.xml").read_text(encoding="utf-8")
        self.assertIn(
            'title="iOS App Guide — latest answers &amp; guides (Atom)"',
            index,
        )
        for path in sorted(expected_paths):
            html = (ROOT / path.removeprefix("/")).read_text(encoding="utf-8")
            self.assertIn(path, index)
            self.assertEqual(
                1,
                sitemap.count(
                    f"https://open.cait518.cc/ios-app-guide{path}"
                ),
            )
            self.assertIn("publisher disclosure:", by_path[path])
            self.assertIn(
                f'<link rel="canonical" href="'
                f'https://open.cait518.cc/ios-app-guide{path}">',
                html,
            )
            # The Standard.site document carries the paid edition's editorial
            # copy, so its own link stays on the paid App. The *page* may have
            # been re-rendered on the free door by free-first ownership (its
            # copy then describes Lite); such a page gets no document (above),
            # and its Smart App Banner must open the same door the page's
            # direct links open — never a banner for one edition above copy
            # and links for the other.
            page_ids = re.findall(r"apps\.apple\.com/(?:[a-z]{2}/)?app/id(\d{9,12})", html)
            door = max(set(page_ids), key=page_ids.count)
            self.assertIn(door, {"6790467886", "6793414462"})
            self.assertEqual(door == "6790467886", path in routed)
            self.assertIn(f'content="app-id={door},', html)
            # Direct Apple links only; they carry this site's own campaign
            # attribution once a provider token is configured, so match the
            # target app and let the validator reject anything malformed.
            store_urls = re.findall(
                r'href="(https://apps\.apple\.com/'
                rf'(?:[a-z]{{2}}/)?app/id{door}(?:\?[^"]*)?)"',
                html,
            )
            self.assertTrue(store_urls)
            for url in store_urls:
                # "html" is the page source here, so unescape by hand.
                decoded = url.replace("&amp;", "&")
                if is_app_store_review_url(decoded):
                    # BM-13 / BM-47: the existing-user review link is its own
                    # narrow link class (exact ?action=write-review shape, no
                    # campaign), never a download CTA, so it is validated by
                    # its own contract against the same door.
                    self.assertEqual(
                        decoded,
                        validated_app_store_review_url(decoded, door),
                    )
                    continue
                self.assertEqual(decoded, validated_app_store_url(decoded))
            edition = "WiFi Aid Lite" if door == "6793414462" else "WiFi Aid"
            self.assertRegex(
                html,
                r'<a class="cta" href="https://apps\.apple\.com/us/app/'
                rf'id{door}(?:\?[^"]*)?" rel="nofollow noopener">'
                rf"Get {edition} on the App Store →</a>",
            )
            self.assertIn(
                "This is a publisher-authored buying guide from the app "
                "developer.",
                html,
            )
            self.assertNotIn(
                "Try WiFi Aid on a real example first",
                html,
            )
            if door == "6790467886":
                # Only the paid door states its own pricing model; the free
                # door page describes Lite and must not carry paid copy.
                self.assertIn("paid download with no free trial", html)
            else:
                self.assertNotIn("paid download with no free trial", html)
            self.assertNotIn(
                "alternatives/wifiaid-no-subscription.html",
                html,
            )

    def test_every_sync_has_timeout_retry_and_initial_404_policy(self):
        commands = re.findall(
            r"python3 _engine/geo/sync_standard_site\.py \\\n"
            r"(?P<arguments>(?:\s+--[^\n]+\n?)+)",
            self.source,
        )
        self.assertGreaterEqual(len(commands), 5)
        for arguments in commands:
            with self.subTest(arguments=arguments):
                self.assertIn('--site-root "$GITHUB_WORKSPACE"', arguments)
                self.assertIn(
                    '--contract-url "$STANDARD_SITE_GUIDE_CONTRACT_URL"',
                    arguments,
                )
                self.assertIn("--allow-initial-404", arguments)
                self.assertIn("--timeout 10", arguments)
                self.assertIn("--retries 3", arguments)
                self.assertIn("--retry-delay 2", arguments)

    def test_sync_runs_after_generation_and_each_remote_integration(self):
        first_generation = self.source.index("python3 gen_feed.py")
        first_sync = self.source.index(
            "python3 _engine/geo/sync_standard_site.py", first_generation
        )
        first_test = self.source.index(
            "Verify zero-cost growth infrastructure", first_sync
        )
        self.assertLess(first_generation, first_sync)
        self.assertLess(first_sync, first_test)

        refresh = self.source.index("Refresh AI indexes + hubs")
        english_commit = self.source.index("Commit English content first", refresh)
        self.assertIn(
            "python3 _engine/geo/sync_standard_site.py",
            self.source[refresh:english_commit],
        )

        final_cleanup = self.source.index("Final link and availability cleanup")
        localized_commit = self.source.index(
            "Commit localized pages if any", final_cleanup
        )
        self.assertIn(
            "python3 _engine/geo/sync_standard_site.py",
            self.source[final_cleanup:localized_commit],
        )

        phases = ("reconcile_english_phase", "reconcile_localized_phase")
        for phase in phases:
            start = self.source.index(f"{phase}()")
            end = self.source.index(
                f"remote_first_publish {phase} origin main 5",
                start,
            )
            with self.subTest(phase=phase):
                self.assertGreater(end, start)
                self.assertIn(
                    "python3 _engine/geo/sync_standard_site.py",
                    self.source[start:end],
                )

        helper = (
            ROOT / ".github/scripts/remote-first-publish.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("git fetch --no-tags", helper)
        self.assertIn("git merge --no-edit -X theirs", helper)
        self.assertIn("git merge-base --is-ancestor", helper)
        self.assertIn(
            'git push "$remote" "HEAD:refs/heads/${branch}"',
            helper,
        )
        for forbidden in ("rebase", "reset --hard", "--force"):
            self.assertNotIn(forbidden, helper)


@unittest.skipIf(
    IS_DEPLOYED, "canonical-side guard; the deployed copy checks the mirror itself"
)
class StandardSiteMirrorPinCanonicalTests(unittest.TestCase):
    """Fail in 00_GrowthEngine as soon as social/ drifts from MIRROR_SHA256.

    The deployed test above only runs inside the pages repo (geo-daily), so a
    canonical social/ edit that forgot to repin went unnoticed until the daily
    run failed and blocked every Pages deploy (10-23: twice). Editing
    social/{gen_standard_site,standard_site_publish}.py or its test now has
    to update MIRROR_SHA256 in the same commit.
    """

    def test_pins_match_canonical_social_sources(self):
        canon = Path(__file__).resolve().parents[2]
        for relative, expected in MIRROR_SHA256.items():
            source = canon / relative.removeprefix("_engine/")
            with self.subTest(relative=relative):
                self.assertEqual(
                    expected,
                    hashlib.sha256(source.read_bytes()).hexdigest(),
                    f"update MIRROR_SHA256 for {relative}",
                )


if __name__ == "__main__":
    unittest.main()
