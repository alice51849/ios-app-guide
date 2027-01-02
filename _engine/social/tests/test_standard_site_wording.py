#!/usr/bin/env python3
"""Reader-facing wording and Google Play links of Standard.site documents."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest


SOCIAL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOCIAL))
sys.path.insert(0, str(SOCIAL.parent / "geo"))

import gen_standard_site as generator  # noqa: E402


INTERNAL = ("maintained", "catalog", "decision facts", "not asserted")
SITE = "https://guide.example/ios-app-guide"
PLAY = {"alpha": {"package": "com.example.Alpha"}}
APPS = {
    "alpha": {
        "name": "Alpha Notes", "sub": "Review short notes", "category": "study",
        "cta_bullets": ["Pay once", "No ads"], "purchase_model": "paid_upfront",
    },
}
ITEM = {
    "app_key": "alpha", "query": "How do I review notes?", "lead": "Lead. " * 30,
    "detail": "Detail. " * 60, "bullets": ["One", "Two"],
    "faq": [{"q": "Q?", "a": "A."}],
    "sources": [{"title": "Apple", "url": "https://www.apple.com/"}],
}


class WordingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pages = Path(folder.name)
        (self.pages / generator.LIVE_STATE_NAME).write_text(
            json.dumps({"live_ids": ["123456789"]}), encoding="utf-8"
        )
        for path in ("answers/how-do-i-review-notes.html", "en-US/alpha.html"):
            target = self.pages / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                f'<link rel="canonical" href="{SITE}/{path}">', encoding="utf-8"
            )

    def document(self, items=(ITEM,), play=PLAY, **kwargs):
        documents = generator.build_manifest(
            pages=self.pages, site=SITE, apps=APPS,
            appstore={"alpha": "123456789"}, deep_items=items,
            play_apps=play, **kwargs,
        )["documents"]
        self.assertEqual(1, len(documents))
        return documents[0]

    def test_new_documents_have_no_internal_wording_and_link_google_play(self):
        for items in ((ITEM,), ()):
            with self.subTest(deep=bool(items)):
                text = self.document(items, published_hashes={})["text_content"]
                for word in INTERNAL:
                    self.assertNotIn(word, text.casefold())
                self.assertEqual(1, text.count("https://play.google.com/"))
                self.assertIn(
                    "Also on Google Play: https://play.google.com/store/apps/"
                    "details?id=com.example.Alpha&referrer=utm_source%3D"
                    "standard_site%26utm_campaign%3Dalpha",
                    text,
                )
                self.assertIn("It is a paid download", text)

    def test_app_without_google_play_gets_no_link(self):
        text = self.document(play={}, published_hashes={})["text_content"]
        self.assertNotIn("Google Play", text)

    def test_published_document_keeps_its_text_until_the_article_changes(self):
        earlier = self.document()
        published = {earlier["canonical_url"]: earlier["content_hash"]}
        self.assertEqual(
            earlier["content_hash"],
            self.document(published_hashes=published)["content_hash"],
        )
        changed = self.document(
            ({**ITEM, "lead": "New lead. " * 20},), published_hashes=published
        )
        self.assertIn("Google Play", changed["text_content"])
        # Once republished, the current wording is stable.
        again = self.document(
            ({**ITEM, "lead": "New lead. " * 20},),
            published_hashes={changed["canonical_url"]: changed["content_hash"]},
        )
        self.assertEqual(changed["content_hash"], again["content_hash"])

    def test_every_purchase_model_reads_as_plain_copy(self):
        for model in ("paid_upfront", "free_with_lifetime_unlock", "free", "neutral"):
            for bullets in ([], ["Pay once"], ["Pay once", "No subscription"]):
                text = generator._purchase_copy(model, {"cta_bullets": bullets})
                for word in INTERNAL:
                    self.assertNotIn(word, text.casefold())

    def test_unreadable_publish_state_stops_the_manifest(self):
        path = self.pages / "state.json"
        for content in ("{", "{}", '{"documents": []}'):
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(generator.ManifestError):
                generator.load_published_hashes(path)
        path.write_text(
            '{"documents": {"u": {"published_hash": "h"}, "v": {}}}',
            encoding="utf-8",
        )
        self.assertEqual({"u": "h"}, generator.load_published_hashes(path))


if __name__ == "__main__":
    unittest.main()
