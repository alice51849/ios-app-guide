import json
from pathlib import Path
import sys
import tempfile
import unittest

GEO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEO))
import snapport_doc_gate as gate  # noqa: E402
import android_play
import snapport_general_photo as general  # noqa: E402

APPLE = "https://apps.apple.com/us/app/id6780575828?pt=1&amp;ct=x&amp;mt=8"
LITE = "https://apps.apple.com/us/app/id6792856304"
OTHER = "https://apps.apple.com/us/app/id6785004775"
ROWS = general.copy_rows()


def page(title, body, head="", lang="en-US"):
    return (f'<!DOCTYPE html><html lang="{lang}"><head><title>{title}</title>{head}</head>'
            f"<body><main><h1>{title}</h1>{body}</main></body></html>")


HEAD = '<p class="first-party-disclosure">Run by Lumi Studio.</p>'
TAIL = '<p class="publisher-disclosure"><small>دستاویزات App names are trademarks of their owners.</small></p>'
PLAY = ('<p class="android-play" data-android-play="com.snapport.app"><a href="https://play.google.com/store/apps/'
        'details?id=com.snapport.app&amp;x=1">Google Play</a></p>')


def intro_page(locale, title="Snapport: old", extra=""):
    return (f'<!DOCTYPE html><html lang="{locale}"><head><title>old</title><meta name="description" content="old">'
            '<script type="application/ld+json">{"@type":"MobileApplication","name":"old","description":"Visa photos",'
            '"keywords":"visa photo","offers":null,"identifier":"6780575828"}</script></head><body>' + HEAD +
            f'<main>\n  <h1>{title}</h1>\n  <p><strong>old subtitle</strong></p>'
            f'<h2>What is {title}?</h2>\n  <p>{title} is an iOS app.</p>\n  <p>Face guides.</p>\n  <p>• Custom sizes</p>\n'
            '  <h2>Features</h2>\n  <ul>\n    <li>passport size</li>\n  </ul>\n  <h2>Download</h2>'
            f'\n  <p><a href="{APPLE}">Get</a></p>{PLAY}{TAIL}</main>{extra}</body></html>')


def story_page(locale):
    return (f'<!DOCTYPE html><html amp lang="{locale}"><head><title>old</title></head><body><amp-story standalone title="old">'
            '<amp-story-page id="hook"><h1>old</h1><p class="lead">old</p></amp-story-page>'
            '<amp-story-page id="what"><h2>old</h2><p class="lead">old</p></amp-story-page>'
            '<amp-story-page id="features"><h2>F</h2><p class="bullet">badge photo</p><p class="bullet"></p></amp-story-page>'
            f'<amp-story-page id="cta"><h2>old</h2><p class="lead">Get</p><a href="{APPLE}" class="cta">Get</a>'
            '</amp-story-page></amp-story></body></html>')


def hub_page(locale):
    article = f"https://open.cait518.cc/ios-app-guide/{locale}/answers/best-passport-photo-app.html"
    data = {"@type": "CollectionPage", "name": "old", "description": "xyz", "mainEntity": {
        "@type": "ItemList", "numberOfItems": 1, "itemListElement": [
            {"@type": "ListItem", "position": 1, "url": article, "name": "Kuva"}]}}
    return (f'<!DOCTYPE html><html lang="{locale}"><head><title>old · Q</title><meta name="description" content="xyz">'
            f'<script type="application/ld+json">{json.dumps(data)}</script></head><body>{HEAD}<main>'
            f'<h1>old</h1><p class="lead">old</p><p><a href="{APPLE}">Get</a></p>{PLAY}'
            f'<h2>Q</h2><div class="ll"><a href="{article}">Kuva</a></div>{TAIL}</main></body></html>')


class OwnPageTests(unittest.TestCase):
    """介紹、故事、主題三種自家頁 50 語整段重產。"""
    def test_every_locale_is_rebuilt_from_the_current_copy(self):
        for locale, row in ROWS.items():
            for name, source in ((f"{locale}/snapport.html", intro_page(locale)),
                                 (f"{locale}/stories/snapport.html", story_page(locale)),
                                 (f"{locale}/hubs/snapport.html", hub_page(locale))):
                out, kind = general.fix_file(name, source, ROWS)
                self.assertEqual("自家頁", kind)
                self.assertEqual("", general.own_page_problem(name, source, out, row), name)
                self.assertEqual(out, general.fix_file(name, out, ROWS)[0], name)
                self.assertNotIn("play.google", out)
                self.assertNotIn("xyz", out)
                self.assertIn(APPLE, out)
                self.assertFalse(gate.is_target(name, out), name)

    def test_intro_text_is_the_store_description(self):
        row = ROWS["cs"]
        out, _ = general.fix_file("cs/snapport.html", intro_page("cs"), ROWS)
        text = general.html.unescape(general._visible(out))
        for line in row["description"].split("\n"):
            self.assertIn(line.strip(), text)
        self.assertNotIn("Face guides", out)
        data = json.loads(general._LD_RE.search(out).group(2))
        self.assertEqual((row["name"], row["promotionalText"], None), (data["name"], data["description"], data["offers"]))
        self.assertNotIn("visa", data["keywords"])

    def test_hub_list_points_to_the_guide_page(self):
        out, _ = general.fix_file("fi/hubs/snapport.html", hub_page("fi"), ROWS)
        fixed = json.loads(general._LD_RE.search(out).group(2))
        self.assertEqual(["https://open.cait518.cc/ios-app-guide/fi/snapport.html"],
                         [i["url"] for i in fixed["mainEntity"]["itemListElement"]])
        self.assertIn(f'<title>{general.html.escape(ROWS["fi"]["name"])} · Q</title>', out)

    def test_problems_are_reported(self):
        row, name = ROWS["en-US"], "en-US/snapport.html"
        source = intro_page("en-US")
        out, _ = general.fix_file(name, source, ROWS)
        for bad, word in ((out.replace(TAIL, "<p>Crop.</p>"), "揭露"), (out.replace("</ul>", "<li> </li></ul>"), "空白"),
                          (out.replace("</main>", "<p>Visa photo</p></main>"), "證件"),
                          (out.replace("PICK A SIZE", "PICK"), "說明")):
            self.assertIn(word, general.own_page_problem(name, source, bad, row))
        story = "en-US/stories/snapport.html"
        out, _ = general.fix_file(story, story_page("en-US"), ROWS)
        self.assertIn("故事", general.own_page_problem(story, story_page("en-US"), out.replace("Export JPEG", "Save JPEG"), row))

    def test_changed_layout_stops_the_deploy(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "en-US/snapport.html"
            path.parent.mkdir()
            path.write_text(page("Snapport", f'<p><a href="{APPLE}">Get</a></p>'), encoding="utf-8")
            self.assertEqual(1, general.main(["apply", "--pages", tmp]))
            path.write_text(intro_page("en-US"), encoding="utf-8")
            self.assertEqual(0, general.main(["apply", "--pages", tmp]))
            self.assertEqual(0, general.main(["check", "--pages", tmp]))

    def test_disclosure_words_are_not_document_words(self):
        self.assertFalse(general.intent("دستاویزات، صحت اور تعلیم"))
        self.assertTrue(general.intent("ویزا فوٹو"))
        self.assertTrue(general.intent("صور الجواز والفيزا"))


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
        source = intro_page("en-US", extra=(
            '<section><h2>Read next</h2><ul><li><a href="../answers/passport-photo.html">Passport photo</a></li></ul></section>'))
        out, _ = general.fix_html("en-US/snapport.html", source, ROWS)
        self.assertNotIn("assport", out)
        self.assertNotIn("Read next", out)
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
        others = "".join(f'<li><a href="https://apps.apple.com/us/app/id67850047{n:02d}">A {n}</a></li>' for n in range(60, 85))
        source = page("アプリ", f'<ul><li><a href="{APPLE}">{row["old_name"]}</a> {row["old_subtitle"]}</li>{others}</ul>', lang="ja")
        out, _ = general.fix_file("ja/apps.html", source, ROWS)
        self.assertIn(row["subtitle"], out)
        self.assertNotIn(row["old_subtitle"], out)

    def test_old_copy_is_recognised_in_every_locale(self):
        for locale, row in ROWS.items():
            self.assertTrue(general.intent(row["old_promotionalText"]), locale)
        for text in ("30 dni", "idea ideas", "визуальный", "hình ảnh thể hiện", "contapassi", "visat med"):
            self.assertIsNone(general._MORE_LATIN_RE.search(general._plain(text)), text)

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
        self.assertTrue(general.retired("videos/ja/snapport.html"))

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

    def test_whole_section_question_and_paragraph_about_the_app_go(self):
        source = page("Passport photo for a baby", (
            "<h2>Short answer</h2><p>Use a plain sheet.</p><p>Snapport sizes it. Check the App Store page for the price.</p>"
            "<ol><li>Lay the baby down.</li><li>Shoot with Snapport.</li></ol>"
            '<h2>Where Snapport fits</h2><p>Good at home.</p><p><span class="pill">Pay once</span></p><p class="notice">Confirm details.</p>'
            f'<h2>More</h2><p>Keep a plain wall behind you. Snapport helps. It also prints.</p><p><a href="{APPLE}">Get</a></p>'
            "<h3>At home?</h3><p>Yes — Snapport makes it easy.</p>"
            "<h3>Accepted?</h3><p>The office decides on its own. Snapport is not a government app. It cannot promise.</p>"))
        out, _ = general.fix_html("answers/passport-photo.html", source, ROWS)
        for gone in ("Check the App Store", "Shoot with", "Where", "Good at home", "Pay once", "Confirm details", "It also", "At home?", "It cannot"):
            self.assertNotIn(gone, out)
        for kept in ("Use a plain sheet.", "Lay the baby down.", "Keep a plain wall behind you.", "Accepted?", "The office decides on its own."):
            self.assertIn(kept, out)

    def test_data_files_are_never_rewritten(self):
        source = json.dumps({"record_id": "snapport:best-passport-photo-app", "app_store_id": "6780575828",
                             "publisher_query": "passport photo", "ageBand": None})
        for name in ("data/catalog.json", "data/feeds/ja.rss.xml", "api/v1/x.json", "oembed/snapport.json", "llms.txt",
                     "feed.xml", "README.md", "data/hero/index.html"):
            self.assertEqual((source, ""), general.fix_file(name, source, ROWS))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data/verified-ios-app-finder-catalog.json"
            path.parent.mkdir()
            path.write_text(source, encoding="utf-8")
            self.assertEqual(0, general.main(["apply", "--pages", tmp]))
            self.assertEqual(source, path.read_text(encoding="utf-8"))
            self.assertEqual(1, general.main(["check", "--pages", tmp]))

    def test_fixed_keys_in_data_files_are_not_copy(self):
        row = {"record_id": "ja:snapport:best-passport-photo-app-for-babies-and-toddlers-at-home", "app_store_id": "6780575828",
               "source_persona_query": "best passport photo app for babies", "publisher_query": ROWS["ja"]["name"]}
        old = {**row, "publisher_query": "visa photo"}
        head = ",".join(row)
        for name, make in (("data/a.json", json.dumps), ("data/a.jsonl", json.dumps),
                           ("data/a.csv", lambda r: head + "\n" + ",".join(f'"{v}"' for v in r.values()))):
            self.assertEqual("", general.leftovers(name, make(row)), name)
            self.assertNotEqual("", general.leftovers(name, make(old)), name)
        item = "<item><guid>{}</guid><title>{}</title><link>https://apps.apple.com/app/id6780575828</link></item>"
        self.assertEqual("", general.leftovers("data/a.rss.xml", item.format(row["record_id"], "Crop")))
        self.assertNotEqual("", general.leftovers("data/a.rss.xml", item.format(row["record_id"], "Visa photo")))

    def test_index_cards_to_retired_pages_go_away_whole(self):
        site = "https://open.cait518.cc/ios-app-guide/"
        card = '<article class="card"><a class="poster" href="%s"></a><h2>%s</h2></article>'
        body = (card % (site + "videos/ja/snapport.html", "Visa photo") + card % (site + "videos/ja/picclear.html", "Free space")
                + f'<a class="lang-link" href="{site}review-hubs/snapport-review-all-languages.html">Review</a>')
        items = [{"@type": "ListItem", "position": i, "url": f"{site}videos/ja/{key}.html"} for i, key in enumerate(("snapport", "picclear"), 1)]
        body += '<script type="application/ld+json">%s</script>' % json.dumps(
            {"@type": "ItemList", "numberOfItems": 2, "itemListElement": items})
        out = general.fix_file("videos/index.html", page("Videos", body), ROWS)[0]
        self.assertEqual(1, out.count("<article"))
        self.assertIn("Free space", out)
        self.assertFalse(general.links_retired(out))
        self.assertIn('"numberOfItems":1', out)
        self.assertIn('"position":1,"url":"%svideos/ja/picclear.html"' % site, out)

    def test_android_note_on_other_pages_is_link_only(self):
        note = '<p class="android-play" data-android-play="com.snapport.app">Also on Android: <a href="https://play.google.com/x">Get Snapport on Google Play →</a>%s</p>'
        source = page("Reviews", f'<p><a href="{APPLE}">Snapport</a></p>' + note % " — Passport photo maker")
        self.assertIn("安卓列", general.leftovers("review-hubs/index.html", source))
        out = general.fix_file("review-hubs/index.html", source, ROWS)[0]
        self.assertIn(note % "", out)
        self.assertEqual("", general.leftovers("review-hubs/index.html", out))

    def test_swedish_download_button_is_not_a_visa(self):
        self.assertFalse(general.intent("Visa på App Store"))
        self.assertTrue(general.intent("Foto till visa"))

    def test_android_line_drops_the_old_short_description(self):
        entry = {"play_url": "https://play.google.com/x", "ios_name": "Snapport",
                 "copy": {"en-US": {"title": "Snapport: X", "short_description": "Passport photo maker"}}}
        line = android_play.llms_line("snapport", {"snapport": entry})
        self.assertIn("play.google.com", line)
        self.assertNotIn("Passport", line)
        self.assertIn("Passport", android_play.llms_line("snapportlite", {"snapportlite": entry}))

    def test_size_dataset_page_does_not_promote_the_paid_app(self):
        source = (GEO / "gen_data_hub.py").read_text(encoding="utf-8")
        self.assertNotIn("6780575828", source)
        self.assertIsNone(general.NAME_RE.search("".join(
            line for line in source.splitlines() if not line.lstrip().startswith("#"))))

    def test_embedded_data_keeps_nulls_and_drops_only_document_keywords(self):
        node = {"@id": "id6780575828", "keywords": ["visa photo", "print"], "offers": None, "description": "Visa photos"}
        out = general.fix_node(node, ROWS["en-US"], True)
        self.assertEqual((["print"], None, ROWS["en-US"]["promotionalText"]), (out["keywords"], out["offers"], out["description"]))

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
