#!/usr/bin/env python3
"""honest_compare：誠實比較段的資料表、合規檢查與 App 頁重產（不連網）。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GEO = os.path.dirname(HERE)
sys.path.insert(0, GEO)

import honest_compare  # noqa: E402
import gen_store_attribution as attribution  # noqa: E402


class HonestCompareTableTest(unittest.TestCase):
    # 期望表：每加一頁誠實比較頁就加一列（頁 → (款, 語系, App ID, 頁專屬碼)）。
    EXPECTED = {
        "fr-FR/duowallpaperstudio.html": ("duowallpaperstudio", "fr-FR", "6824946559", "iag_cmp_duo_fr_1129"),
        "fr-FR/snapportlite.html": ("snapportlite", "fr-FR", "6792856304", "iag_cmp_snapl_fr_1129"),
    }

    def test_table_matches_expected_pages(self):
        got = {page: (e["key"], e["locale"], e["app_id"], e["campaign"]) for page, e in honest_compare.table().items()}
        self.assertEqual(self.EXPECTED, got)

    def test_every_entry_is_an_existing_app_page_with_registered_campaign(self):
        pages = honest_compare.table()
        self.assertTrue(pages)
        keys = [entry["key"] for entry in pages.values()]
        self.assertEqual(len(keys), len(set(keys)), "at most one honest comparison page per app")
        for page, entry in pages.items():
            self.assertEqual(f"{entry['locale']}/{entry['key']}.html", page)
            self.assertEqual((entry["campaign"], entry["app_id"]), attribution.APP_PAGE_CAMPAIGNS[page])
            self.assertEqual(entry["campaign"], attribution.campaign_token(page))
            # 片段沒有 <head>：用 .html 結尾會讓 sync_standard_site.py 判 head 不合法、擋住 geo-daily。
            self.assertTrue(entry["fragment"].endswith(".html.part"), entry["fragment"])
            self.assertFalse(entry["fragment"].endswith(".html"), entry["fragment"])

    def test_fragments_pass_their_own_gate_and_name_no_brand_in_url(self):
        for page, entry in honest_compare.table().items():
            section = honest_compare.section_html(entry["key"], entry["locale"])
            self.assertIn(honest_compare.START, section)
            self.assertIn(f"/id{entry['app_id']}?", section)
            self.assertIn(f"ct={entry['campaign']}", section)
            self.assertIn("play.google.com/store/apps/details?id=", section)
            # 網址＝既有 App 頁，不含任何對手品牌字樣。
            self.assertEqual(page, f"{entry['locale']}/{entry['key']}.html")
            head = honest_compare.head_override(entry["key"], entry["locale"])
            self.assertTrue(head["title"])
            self.assertTrue(head["description"])

    def test_pages_without_entry_are_untouched(self):
        self.assertEqual("", honest_compare.section_html("mochi", "en-US"))
        self.assertEqual({}, honest_compare.head_override("mochi", "en-US"))


class HonestCompareGateTest(unittest.TestCase):
    ENTRY = {"app_id": "6824946559", "campaign": "iag_cmp_duo_fr_1129", "fragment": "x.html"}
    OK = ('<p><a href="https://apps.apple.com/fr/app/id6824946559?pt=1&amp;ct=iag_cmp_duo_fr_1129&amp;mt=8">a</a>'
          '<a href="https://play.google.com/store/apps/details?id=com.x">b</a>'
          '<a href="https://itunes.apple.com/fr/app/id1638678612">c</a></p>')

    def test_ok_fragment_passes(self):
        honest_compare.validate_fragment(self.ENTRY, self.OK)

    def test_rejects_price_trial_missing_links_and_foreign_app_store_links(self):
        bad = [
            self.OK + "<p>12,99 €</p>",
            self.OK + "<p>$4.99</p>",
            self.OK + "<p>essai gratuit de 3 jours</p>",
            self.OK + "<p>49 zł</p>",
            self.OK + "<p>R$ 9,90</p>",
            self.OK + "<p>période d'essai</p>",
            self.OK + "<p>Probeabo</p>",
            self.OK.replace("ct=iag_cmp_duo_fr_1129", "ct=geo_pick"),
            self.OK.replace("play.google.com", "example.com"),
            self.OK + '<a href="https://apps.apple.com/fr/app/id1638678612">d</a>',
            self.OK + honest_compare.START,
        ]
        for fragment in bad:
            with self.assertRaises(ValueError, msg=fragment):
                honest_compare.validate_fragment(self.ENTRY, fragment)


if __name__ == "__main__":
    unittest.main()
