#!/usr/bin/env python3
"""Standard.site documents must route to the same app as their deployed page.

The Guide's free-first generator re-points whole answer pages at the free
sibling. A document built for the paid key would then carry the paid App Store
id as its primary link while its canonical page links only the free id. The
generator skips such pages so the next deployed candidate (or the app's own
fallback page) keeps the app covered.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest


SOCIAL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOCIAL))

import gen_standard_site as generator  # noqa: E402


SITE = "https://example.com/guide"
PRO_ID = "6776958488"
FREE_ID = "6778269699"
NOW = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
APPS = {
    "mathpro": {
        "name": "Math Pro",
        "category": "education",
        "sub": "Practice early math with printable sheets",
        "cta_bullets": ["No ads", "Pay once"],
        "purchase_model": "paid_upfront",
    },
}


def _deep_item(query: str) -> dict[str, object]:
    return {
        "app_key": "mathpro",
        "kind": "scenario",
        "query": query,
        "lead": "Begin with the real outcome and its constraints.",
        "detail": (
            "A careful evaluation compares required inputs, device support, "
            "privacy boundaries, failure recovery, and the final output "
            "before adopting a tool. "
        )
        * 4,
        "bullets": [
            "Write down the required outcome",
            "Test a non-critical example first",
            "Verify the current listing",
        ],
        "where_app_fits": (
            "Math Pro is optional and should be considered only after the "
            "checklist matches the family's needs."
        ),
        "faq": [
            {
                "q": "Is this an independent ranking?",
                "a": "No. It is a first-party explanation from the publisher.",
            }
        ],
    }


SWAPPED_QUERY = "Best app to prepare a 7 year old for a math contest?"
NEXT_QUERY = "Counting 1 to 10 preschool app with no ads?"


class PageIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.pages = Path(self._tmp.name) / "pages"
        self.pages.mkdir()
        (self.pages / generator.LIVE_STATE_NAME).write_text(
            json.dumps({"live_ids": [PRO_ID]}), encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _page(self, relative: str, body: str = "") -> str:
        path = self.pages / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        canonical = f"{SITE}/{relative}"
        path.write_text(
            f'<html><head><link rel="canonical" href="{canonical}">'
            f"</head><body>{body}</body></html>",
            encoding="utf-8",
        )
        return canonical

    @staticmethod
    def _links(app_id: str) -> str:
        return (
            f'<meta name="apple-itunes-app" content="app-id={app_id}">'
            f'<a href="https://apps.apple.com/us/app/id{app_id}'
            f'?pt=118326163&amp;ct=geo_ask&amp;mt=8">Get</a>'
            f'<a href="https://apps.apple.com/us/app/math/id{app_id}">x</a>'
        )

    def _build(self, *queries: str) -> list[dict[str, object]]:
        manifest = generator.build_manifest(
            pages=self.pages,
            site=SITE,
            apps=APPS,
            appstore={"mathpro": PRO_ID},
            deep_items=[_deep_item(query) for query in queries],
            max_per_app=1,
            now=NOW,
        )
        return list(manifest["documents"])

    def _answer(self, query: str, body: str) -> str:
        return self._page(
            f"answers/{generator.slugify(query)}.html", body
        )

    def test_page_ids_cover_product_links_and_smart_banner(self) -> None:
        canonical = self._page(
            "answers/ids.html",
            '<meta name="apple-itunes-app" content="app-id=111">'
            '<a href="https://apps.apple.com/us/app/name/id222?ct=a">a</a>'
            '<a href="https://apps.apple.com/app/id333">b</a>',
        )
        self.assertEqual(
            {"111", "222", "333"},
            generator.page_app_store_ids(self.pages, canonical, SITE),
        )

    def test_swapped_page_is_skipped_for_next_candidate(self) -> None:
        swapped = self._answer(SWAPPED_QUERY, self._links(FREE_ID))
        kept = self._answer(NEXT_QUERY, self._links(PRO_ID))
        self.assertTrue(
            generator.page_routes_to_other_app(
                self.pages, swapped, SITE, PRO_ID
            )
        )
        documents = self._build(SWAPPED_QUERY, NEXT_QUERY)
        self.assertEqual([kept], [d["canonical_url"] for d in documents])
        for document in documents:
            self.assertEqual(PRO_ID, document["app_store_id"])
            self.assertIn(
                document["app_store_id"],
                generator.page_app_store_ids(
                    self.pages, str(document["canonical_url"]), SITE
                ),
            )

    def test_all_swapped_falls_back_to_the_apps_own_page(self) -> None:
        self._answer(SWAPPED_QUERY, self._links(FREE_ID))
        fallback = self._page("en-US/mathpro.html", self._links(PRO_ID))
        documents = self._build(SWAPPED_QUERY)
        self.assertEqual([fallback], [d["canonical_url"] for d in documents])
        self.assertEqual("mathpro", documents[0]["app_key"])

    def test_page_without_store_links_is_kept(self) -> None:
        plain = self._answer(SWAPPED_QUERY, "<p>No store link here.</p>")
        self.assertFalse(
            generator.page_routes_to_other_app(self.pages, plain, SITE, PRO_ID)
        )
        documents = self._build(SWAPPED_QUERY, NEXT_QUERY)
        self.assertEqual([plain], [d["canonical_url"] for d in documents])

    def test_page_linking_own_app_among_others_is_kept(self) -> None:
        mixed = self._answer(
            SWAPPED_QUERY, self._links(PRO_ID) + self._links(FREE_ID)
        )
        documents = self._build(SWAPPED_QUERY, NEXT_QUERY)
        self.assertEqual([mixed], [d["canonical_url"] for d in documents])

    def test_id_prefix_does_not_count_as_own_app(self) -> None:
        # A longer id that merely starts with the app's digits is another app.
        other = self._answer(SWAPPED_QUERY, self._links(PRO_ID + "1"))
        self.assertTrue(
            generator.page_routes_to_other_app(self.pages, other, SITE, PRO_ID)
        )


if __name__ == "__main__":
    unittest.main()
