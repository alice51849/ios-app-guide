import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relax_video_embeds as relax  # noqa: E402

SERENO, LOCKHOUR, OTHER = "6788236641", "6780107485", "1111111111"


def page(app_id: str, tools: bool = True) -> str:
    link = f'<a href="https://apps.apple.com/us/app/id{app_id}?ct=geo_ask">x</a>'
    tail = '<section class="wrap related-tools"><h2>Free</h2></section>' if tools else ""
    return f"<html><body><main><h1>x</h1>{link}{link}{tail}</main></body></html>"


def public(_video_id):
    return True


class RelaxVideoEmbedsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pages = Path(self.tmp.name)

    def put(self, relative: str, text: str) -> Path:
        path = self.pages / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def build(self, today="2026-12-11", probe=public):
        return relax.build(self.pages, today=today, probe_video=probe)

    def schema(self, path: Path) -> dict:
        found = re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                           path.read_text(encoding="utf-8"), re.S)
        self.assertEqual(len(found), 1)
        return json.loads(found[0])

    def test_config_is_complete_and_says_ai(self):
        config = relax.load_config()
        for locale, texts in config["copy"].items():
            self.assertIn("MY Relax Life", texts[-1], locale)
            self.assertRegex(texts[-1], r"AI|IA|KI|ИИ|ШІ|yapay|ذكاء|مصنوعي|এআই|מלאכותית|"
                             r"νοημοσύνη|Tekoäly|umjetn|umetno|Mesterséges", locale)

    def test_app_page_gets_localized_video_after_download_and_is_idempotent(self):
        path = self.put("ja/sereno.html", page(SERENO, tools=False))
        original = path.read_text(encoding="utf-8")
        self.assertEqual(self.build(), {"app_pages": 1, "answer_pages": 0, "changed": 1, "pins": 0})
        text = path.read_text(encoding="utf-8")
        self.assertIn("youtube-nocookie.com/embed/Rq8-SazTxGM", text)
        self.assertIn('loading="lazy"', text)
        self.assertNotIn("autoplay", text)
        self.assertIn("AI 生成", text)
        self.assertTrue(text.endswith(relax.END + "</main></body></html>"))
        data = self.schema(path)
        self.assertEqual(data["@type"], "VideoObject")
        self.assertIn("Rq8-SazTxGM", data["embedUrl"])
        self.assertEqual(data["duration"], "PT10H")
        self.assertEqual(self.build()["changed"], 0)
        self.assertEqual(relax.inject(text, None, ("</main>",)), original)

    def test_answer_page_needs_topic_and_app(self):
        hit = self.put("de-DE/answers/white-noise-app-for-iphone.html", page(SERENO))
        focus = self.put("answers/best-focus-app-app.html", page(LOCKHOUR))
        rival = self.put("ja/answers/best-bedtime-app.html", page(OTHER))
        topic = self.put("ja/answers/best-scanner-app.html", page(SERENO))
        stale = self.put("ja/answers/sleep-x.html", page(OTHER).replace(
            "<h1>", f"{relax.START}old{relax.END}<h1>"))
        self.assertEqual(self.build()["answer_pages"], 2)
        self.assertIn(relax.END + '<section class="wrap related-tools">', hit.read_text())
        self.assertIn("0SAD1Z5fMKI", focus.read_text())
        for path in (rival, topic, stale):
            self.assertNotIn(relax.START, path.read_text())

    def test_focus_sound_keeps_focus_heading_with_no_music_video(self):
        path = self.put("answers/brown-noise-app-for-adhd-focus.html", page(SERENO))
        self.build()
        self.assertIn("studying and focusing", path.read_text())
        self.assertIn("Rq8-SazTxGM", path.read_text())

    def test_unavailable_videos(self):
        config = relax.load_config()
        long1, lapland = config["videos"]["long1"]["id"], config["videos"]["lapland"]["id"]
        usable = lambda probe, today="2026-12-11": relax.usable_videos(config, today, probe)
        self.assertEqual(usable(public), set(config["videos"]))
        self.assertEqual(usable(lambda _v: None), {"flagship", "long1"})
        self.assertEqual(usable(lambda _v: False), {"flagship", "long1"})
        self.assertEqual(usable(lambda v: v != lapland), set(config["videos"]) - {"lapland"})
        self.assertEqual(usable(lambda v: v != long1), set(config["videos"]) - {"long1"})
        self.assertEqual(usable(public, "2027-01-07"), {"flagship", "train", "cafe"})
        self.assertEqual(relax.choose(config, "focus", "x", {"flagship"}), "flagship")
        self.assertEqual(relax.choose(config, "rain", "x", {"flagship"}), "flagship")
        self.assertEqual(relax.choose(config, "sleep", "x", {"flagship", "cafe"}, {"x": "cafe"}), "cafe")
        self.assertEqual(relax.choose(config, "sleep", "x", {"flagship"}, {"x": "cafe"}), "flagship")

    def test_pin_feed_lists_only_due_items_on_pages_with_that_video(self):
        pins = json.loads(relax.PINS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len({i["id"] for i in pins["items"]}), len(pins["items"]))
        self.assertEqual(len({i["page"] for i in pins["items"]}), len(pins["items"]))
        for item in pins["items"]:
            self.assertIn("AI-generated", item["description"])
            self.put(f"relax-video/pins/{item['id']}.jpg", "x")
            topic = relax.topic_for_slug(Path(item["page"]).stem)
            self.assertIsNotNone(topic, item["page"])
            self.put(item["page"], page(SERENO if topic != "focus" else LOCKHOUR))
        self.assertEqual(self.build("2026-12-10")["pins"], 2)
        self.assertEqual(self.build("2026-12-31")["pins"], len(pins["items"]))
        feed = (self.pages / relax.FEED_RELATIVE).read_text(encoding="utf-8")
        self.assertEqual(feed.count("#relax-video"), len(pins["items"]))
        self.assertIn('width="1000" height="1500"', feed)
        # A page that stops embedding the video drops out of the feed.
        self.assertLess(self.build("2026-12-31", lambda v: v == "Rq8-SazTxGM")["pins"],
                        len(pins["items"]))


if __name__ == "__main__":
    unittest.main()
