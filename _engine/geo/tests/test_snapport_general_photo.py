import json
from pathlib import Path
import sys
import tempfile
import unittest

GEO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEO))
import snapport_doc_gate as gate  # noqa: E402
import snapport_general_photo as general  # noqa: E402

APPLE = "https://apps.apple.com/us/app/id6780575828?pt=1&amp;ct=x&amp;mt=8"
LITE = "https://apps.apple.com/us/app/id6792856304"
OTHER = "https://apps.apple.com/us/app/id6785004775"
ROWS = general.copy_rows()


def page(title, body, head="", lang="en-US"):
    return (f'<!DOCTYPE html><html lang="{lang}"><head><title>{title}</title>{head}</head>'
            f"<body><main><h1>{title}</h1>{body}</main></body></html>")


class CopyTests(unittest.TestCase):
    def test_fifty_locales_have_no_document_words(self):
        self.assertEqual(50, len(ROWS))
        for locale, row in ROWS.items():
            for field in ("name", "subtitle", "description", "keywords", "promotionalText"):
                self.assertTrue(row[field].strip(), (locale, field))
                self.assertFalse(general.intent(row[field]), (locale, field))
            self.assertGreaterEqual(len(general.bullets(row)), 3, locale)


class PageTests(unittest.TestCase):
    def test_article_stays_without_the_paid_app(self):
        source = page("How to print a passport photo", (
            '<h2>What the paid download includes</h2><p>One purchase includes size templates, face-alignment guides.</p>'
            '<p>Keep a plain wall behind you.</p>'
            f'<div class="card"><h3>Snapport</h3><p>Passport sizes.</p><a href="{APPLE}">Get</a></div>'
            '<ul><li><a href="/ios-app-guide/en-US/snapport.html">Snapport</a> details</li>'
            f'<li><a href="{OTHER}">Other</a></li></ul>'
            '<p>See the <a href="../en-US/snapport.html">photo size page</a> first.</p>'
        ), head='<meta name="apple-itunes-app" content="app-id=6780575828">')
        out, kind = general.fix_html("answers/passport-photo.html", source, ROWS)
        self.assertEqual("文章", kind)
        for gone in ("6780575828", "Snapport", "snapport.html", "paid download", "face-alignment"):
            self.assertNotIn(gone, out)
        for kept in ("How to print a passport photo", "Keep a plain wall behind you.", "photo size page", OTHER):
            self.assertIn(kept, out)
        self.assertNotIn("noindex", out)
        self.assertEqual(out, general.fix_html("answers/passport-photo.html", out, ROWS)[0])

    def test_own_page_drops_article_links_and_keeps_buttons_past_the_gate(self):
        row = ROWS["en-US"]
        source = page(row["name"], (
            f'<p>{row["promotionalText"]}</p><p><a href="{APPLE}">Get</a></p>'
            '<h2>Read next</h2><ul><li><a href="../answers/passport-photo.html">Passport photo</a></li></ul>'))
        out, _ = general.fix_html("en-US/snapport.html", source, ROWS)
        self.assertNotIn("assport", out)
        self.assertNotIn("Read next", out)
        self.assertIn(APPLE, out)
        self.assertFalse(gate.is_target("en-US/snapport.html", out))
        self.assertTrue(gate.is_target("en-US/snapport.html", source))

    def test_directory_changes_only_the_paid_entry(self):
        others = "".join(f'<li><a href="https://apps.apple.com/us/app/id67850047{n:02d}">Resume photo {n}</a></li>'
                         for n in range(60, 85))
        source = page("All apps", (
            f'<ul><li><a href="{APPLE}">Snapport</a> Passport and visa photos</li>'
            f'<li><a href="{LITE}">Snapport Lite</a> Passport size crops</li>{others}</ul>'))
        out, _ = general.fix_html("index.html", source, ROWS)
        self.assertNotIn("visa photos", out)
        self.assertIn("Passport size crops", out)
        self.assertIn("Resume photo 70", out)
        self.assertEqual("", general.leftovers("index.html", out))

    def test_short_index_with_document_articles_loses_the_paid_app(self):
        source = page("Answers", (
            f'<ul><li><a href="{APPLE}">Snapport</a> print sizes</li><li><a href="{OTHER}">Other</a></li>'
            '<li><a href="passport-photo.html">Passport photo at home</a></li></ul>'))
        out, _ = general.fix_html("en-US/answers/index.html", source, ROWS)
        self.assertNotIn("6780575828", out)
        self.assertIn("Passport photo at home", out)
        self.assertIn(OTHER, out)

    def test_market_without_store_link_loses_the_app_object(self):
        head = ('<script type="application/ld+json">{"@type":"MobileApplication","description":"Visa photos",'
                '"identifier":{"value":"6780575828"}}</script>')
        out, _ = general.fix_html("bn-BD/answers/visa.html", page("Visa photo", "<p>Tips.</p>", head), ROWS)
        self.assertNotIn("6780575828", out)
        self.assertIn("Tips.", out)

    def test_decision_page_keeps_its_button_past_the_gate(self):
        row = ROWS["ja"]
        source = page(row["name"], f'<p>{row["promotionalText"]}</p><p><a href="{APPLE}">Get</a></p>', lang="ja")
        self.assertFalse(gate.is_target("apps/snapport/decision/l/ja/index.html", source))

    def test_old_subtitle_outside_the_word_list_is_swapped(self):
        row = ROWS["ja"]
        source = page(f'{row["old_name"]} · 質問', (
            f'<p>{row["old_subtitle"]}</p><p><a href="{APPLE}">入手</a></p><h2>質問</h2>'
            '<div class="ll"><a href="/ios-app-guide/ja/answers/passport-photo.html">写真</a></div>'), lang="ja")
        out, _ = general.fix_file("ja/hubs/snapport.html", source, ROWS)
        self.assertIn(f'<title>{row["name"]} · 質問</title>', out)
        self.assertIn(row["subtitle"], out)
        self.assertNotIn("学生証", out)
        self.assertIn('/ja/snapport.html">' + row["name"], out)

    def test_old_copy_is_recognised_in_every_locale(self):
        for locale, row in ROWS.items():
            self.assertTrue(general.intent(row["old_promotionalText"]), locale)
        for text in ("30 dni", "idea ideas", "визуальный", "hình ảnh thể hiện", "contapassi", "visat med"):
            self.assertIsNone(general._MORE_LATIN_RE.search(general._plain(text)), text)

    def test_hub_description_and_lists_do_not_depend_on_words(self):
        row = ROWS["fi"]
        article = "https://open.cait518.cc/ios-app-guide/fi/answers/best-passport-photo-app.html"
        data = {"@type": "CollectionPage", "name": row["name"], "description": "xyz", "mainEntity": {
            "@type": "ItemList", "numberOfItems": 1, "itemListElement": [
                {"@type": "ListItem", "position": 1, "url": article, "name": "Kuva"}]}}
        source = page(row["name"], f'<p><a href="{APPLE}">Get</a></p><a class="android-play" '
                      'data-android-play="com.snapport.app" href="https://play.google.com/store/apps/details?id='
                      'com.snapport.app&amp;x=1">Google Play</a>', lang="fi",
                      head='<meta name="description" content="xyz"><script type="application/ld+json">'
                      + json.dumps(data) + "</script>")
        out, _ = general.fix_html("fi/hubs/snapport.html", source, ROWS)
        fixed = json.loads(general._LD_RE.search(out).group(2))
        self.assertEqual(row["promotionalText"], fixed["description"])
        items = fixed["mainEntity"]["itemListElement"]
        self.assertEqual(["https://open.cait518.cc/ios-app-guide/fi/snapport.html"], [i["url"] for i in items])
        self.assertNotIn("xyz", out)
        self.assertNotIn("play.google", out)
        self.assertIn(APPLE, out)

    def test_retired_review_redirects_home_and_leaves_sitemaps(self):
        name = "ja/reviews/snapport-passport-photo-review-ja.html"
        out, kind = general.fix_html(name, page("Snapport", f'<a href="{APPLE}">x</a>', lang="ja"), ROWS)
        self.assertEqual("不索引", kind)
        self.assertIn('content="noindex,follow"', out)
        self.assertIn("/ios-app-guide/ja/index.html", out)
        self.assertNotIn("6780575828", out)
        self.assertFalse(general.retired("ja/reviews/snapport-lite-review.html"))
        self.assertFalse(general.retired("ja/hubs/snapport.html"))
        url = "https://open.cait518.cc/ios-app-guide/"
        xml = f"<urlset><url><loc>{url}{name}</loc></url><url><loc>{url}ja/snapport.html</loc></url></urlset>"
        self.assertEqual(f"<urlset><url><loc>{url}ja/snapport.html</loc></url></urlset>",
                         general.fix_file("sitemap.xml", xml, ROWS)[0])
        self.assertEqual("- [a](b)", general.fix_file("llms.txt", f"- [Snapport]({url}{name})\n- [a](b)", ROWS)[0])

    def test_pages_with_impressions_stay_indexed_with_content(self):
        for name in general.policy()["retained_pages"]:
            self.assertFalse(general.retired(name))
            out, _ = general.fix_html(name, page("Snapport", ""), ROWS)
            self.assertIn('content="index,follow"', out)
            self.assertGreater(len(general._visible(out).split()), 250, name)
            self.assertEqual("", general.leftovers(name, out))
            self.assertFalse(gate.is_target(name, out), name)
        self.assertNotIn("6780575828", general.fix_html(
            "reviews/snapport-passport-photo-app-review-2026.html", page("x", ""), ROWS)[0])

    def test_article_without_the_name_still_reads(self):
        self.assertEqual("A baby&#x27;s passport photo: prepare",
                         general.without_name("Snapport for a baby&#x27;s photo: prepare"))
        self.assertEqual("How to print", general.without_name("How to print | Snapport"))
        self.assertEqual("Choose a crop.", general.without_name("Snapport is a paid download. Choose a crop."))
        self.assertEqual("Try Snapport Lite.", general.without_name("Try Snapport and Snapport Lite."))
        script = '<script>if(a<b&&C.snapport_url){x=C.snapport_url>1}</script>'
        self.assertIn(script, general.neutral_article(page("Passport photo", script)))

    def test_question_answered_by_the_app_goes_away_in_page_and_data(self):
        data = {"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": "Pay once?", "acceptedAnswer": {"text": "Yes. Snapport is paid once. Check it."}},
            {"@type": "Question", "name": "Worth it?", "acceptedAnswer": {"text": "Sometimes, for updates."}}]}
        out, _ = general.fix_html("answers/passport-photo.html", page("Passport photo", (
            "<h3>Pay once?</h3><p>Yes. Snapport is paid once. Check it.</p><h3>Worth it?</h3><p>Sometimes, for updates.</p>"
            f'<p><a href="{APPLE}">Get</a></p><script type="application/ld+json">{json.dumps(data)}</script>')), ROWS)
        self.assertNotIn("Pay once?", out)
        self.assertNotIn("Yes.", out)
        self.assertEqual(2, out.count("Worth it?"))

    def test_llms_children_follow_their_entry(self):
        out = general.fix_file("llms.txt", (
            "- [Snapport](https://apps.apple.com/app/id6780575828): Crop.\n"
            "  - Who it's for: a passport photo of a baby\n"
            "  - Android: [Google Play](https://play.google.com/store/apps/details?id=com.snapport.app) — Passport maker\n"
            "- [Other](https://apps.apple.com/app/id1): Scan a passport"), ROWS)[0]
        self.assertEqual((
            "- [Snapport](https://apps.apple.com/app/id6780575828): Crop.\n"
            "  - Android: [Google Play](https://play.google.com/store/apps/details?id=com.snapport.app)\n"
            "- [Other](https://apps.apple.com/app/id1): Scan a passport"), out)

    def test_json_entry(self):
        source = json.dumps({"apps": [
            {"name": "Snapport: Passport Photo", "app_store_id": "6780575828", "summary": "Visa photos"},
            {"name": "Snapport Lite", "app_store_id": "6792856304", "summary": "Passport size"}]})
        out = json.loads(general.fix_file("data/apps.json", source, ROWS)[0])
        self.assertFalse(general.intent(json.dumps(out["apps"][0])))
        self.assertEqual("Passport size", out["apps"][1]["summary"])

    def test_apply_then_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "answers").mkdir()
            path = root / "answers/visa.html"
            path.write_text(page("Visa photo size", f'<p>Tips.</p><p><a href="{APPLE}">Snapport</a></p>'),
                            encoding="utf-8")
            self.assertEqual(1, general.main(["check", "--pages", tmp]))
            self.assertEqual(0, general.main(["apply", "--pages", tmp]))
            self.assertEqual(0, general.main(["check", "--pages", tmp]))


if __name__ == "__main__":
    unittest.main()
