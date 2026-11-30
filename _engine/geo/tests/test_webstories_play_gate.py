#!/usr/bin/env python3
"""Web Story Google Play direct link: generator and publish gate share one app set and fail closed (rule 6.2)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

GEO = Path(__file__).resolve().parents[1]
for path in (GEO, GEO.parent / "social"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import android_play  # noqa: E402
import gen_webstories  # noqa: E402
import gen_webstories_i18n  # noqa: E402
import validate_webstories  # noqa: E402

KEY = "lumimath"          # squad C app, in the Android-live snapshot
OTHER = "mochi"           # in the snapshot, outside squad C
LOCALE = "ja"


def play_link(key, package=None, source="iag_story"):
    package = package or android_play.load_snapshot()[key]["package"]
    return (
        f"https://play.google.com/store/apps/details?id={package}"
        f"&amp;referrer=utm_source%3D{source}%26utm_campaign%3D{key}"
    )


class WebStoryPlayGateTests(unittest.TestCase):
    def setUp(self):
        # The fixture is the raw generator output validated with provider=None, i.e. the
        # no-attribution world.  appstore_url() reads APP_STORE_PROVIDER_TOKEN from the
        # environment, so on a runner that exports it (Daily GEO does) the Smart App Banner
        # and CTA pick up ?pt=&ct=&mt=8 while the MobileApplication JSON-LD stays canonical
        # until gen_store_attribution.rewrite() stamps it -- a half-stamped Story that the
        # identity check rightly refuses.  Pin the token absent so the fixture is a whole,
        # final Story and these tests exercise only the Google Play gate.
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("APP_STORE_PROVIDER_TOKEN", None)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.localizations = {
            key: gen_webstories_i18n.validated_localizations(key)[LOCALE] for key in (KEY, OTHER)
        }

    def story(self, key=KEY):
        return gen_webstories_i18n.story_html(key, LOCALE, self.localizations[key])

    def validate(self, document, key=KEY):
        path = self.root / f"{key}.html"
        path.write_text(document, encoding="utf-8")
        validate_webstories.validate_story(path, key, LOCALE, self.localizations[key])

    def assertRejected(self, document, key=KEY, message="Google Play link"):
        with self.assertRaisesRegex(ValueError, message):
            self.validate(document, key)

    # --- the generated Story passes and carries exactly one Play link, on the CTA page, outside the CTA layer
    def test_generated_story_passes_with_one_play_link_in_grid_layer(self):
        document = self.story()
        self.validate(document)
        self.assertEqual(1, document.count(play_link(KEY)))
        self.assertEqual(1, document.count("play.google.com"))
        cta_layer = validate_webstories.CTA_LAYER_RE.search(document).group(1)
        self.assertNotIn("play.google.com", cta_layer)
        cta_page = validate_webstories.CTA_PAGE_RE.search(document).group(1)
        self.assertIn(play_link(KEY), cta_page)

    # --- counter-examples: each one must be refused by the gate
    def test_missing_link_is_refused(self):
        document = self.story()
        stripped = document.replace(gen_webstories.play_story_anchor(KEY), "")
        self.assertNotEqual(document, stripped)
        self.assertRejected(stripped)

    def test_wrong_package_is_refused(self):
        document = self.story()
        pro_package = android_play.load_snapshot()["lumimathpro"]["package"]
        self.assertRejected(document.replace(play_link(KEY), play_link(KEY, package=pro_package)))

    def test_wrong_utm_is_refused(self):
        document = self.story()
        self.assertRejected(document.replace("utm_source%3Diag_story", "utm_source%3Diag_other"))
        self.assertRejected(document.replace(f"utm_campaign%3D{KEY}", "utm_campaign%3Dlumimathpro"))
        self.assertRejected(document.replace("&amp;referrer=utm_source%3Diag_story%26utm_campaign%3Dlumimath", ""))

    def test_duplicate_link_is_refused(self):
        document = self.story()
        anchor = gen_webstories.play_story_anchor(KEY)
        self.assertRejected(document.replace(anchor, anchor + anchor))

    def test_link_off_the_cta_page_is_refused(self):
        document = self.story()
        anchor = gen_webstories.play_story_anchor(KEY)
        moved = document.replace(anchor, "", 1).replace("</amp-story-page>", anchor + "</amp-story-page>", 1)
        self.assertRejected(moved, message="must sit on the CTA page")

    def test_link_inside_cta_layer_is_refused(self):
        document = self.story()
        anchor = gen_webstories.play_story_anchor(KEY)
        moved = document.replace(anchor, "", 1).replace("<amp-story-cta-layer>", "<amp-story-cta-layer>" + anchor, 1)
        self.assertRejected(moved, message="direct App Store CTA differs")

    def test_app_outside_the_snapshot_must_not_carry_a_link(self):
        document = self.story()  # generated while KEY is in the snapshot
        snapshot = {key: entry for key, entry in android_play.load_snapshot().items() if key != KEY}
        with mock.patch.object(gen_webstories, "android_snapshot_apps", return_value=snapshot):
            self.assertRejected(document)
            self.assertRejected(document.replace(play_link(KEY), f"market://details?id=com.example.{KEY}"))
            clean = self.story()
            self.assertNotIn("play.google.com", clean)
            self.validate(clean)

    def test_squad_c_scope_requires_inside_and_forbids_outside(self):
        all_scope_other = self.story(OTHER)
        self.assertIn("play.google.com", all_scope_other)
        with mock.patch.object(gen_webstories, "STORY_PLAY_SCOPE", gen_webstories.STORY_PLAY_SQUAD_C_KEYS):
            self.assertRejected(all_scope_other, key=OTHER)
            scoped_other = self.story(OTHER)
            self.assertNotIn("play.google.com", scoped_other)
            self.validate(scoped_other, key=OTHER)
            inside = self.story(KEY)
            self.validate(inside)
            self.assertRejected(inside.replace(gen_webstories.play_story_anchor(KEY), ""))

    # --- an unreadable Android-live snapshot raises in the generator and in the gate (never "no Play link")
    def snapshot_file(self, content):
        path = self.root / "android_live_snapshot.json"
        path.write_text(content, encoding="utf-8")
        return path

    def assertSnapshotFailsClosed(self, path, error):
        document = self.story()
        with mock.patch.object(android_play, "SNAPSHOT_PATH", path):
            with self.assertRaises(error):
                gen_webstories.play_story_url(KEY)
            with self.assertRaises(error):
                gen_webstories.play_story_anchor(KEY)
            with self.assertRaises(error):
                self.story()
            with self.assertRaises(error):
                self.validate(document)

    def test_missing_snapshot_raises(self):
        self.assertSnapshotFailsClosed(self.root / "absent.json", FileNotFoundError)

    def test_unparsable_snapshot_raises(self):
        self.assertSnapshotFailsClosed(self.snapshot_file("{not json"), ValueError)

    def test_tampered_snapshot_raises(self):
        document = json.loads(Path(android_play.SNAPSHOT_PATH).read_text(encoding="utf-8"))
        document["apps"][KEY]["package"] = "com.example.tampered"
        self.assertSnapshotFailsClosed(self.snapshot_file(json.dumps(document)), android_play.SnapshotError)

    def test_empty_snapshot_raises(self):
        body = {"apps": {}, "unmapped": [], "baseline_first_seen": None}
        document = {"schema": android_play.SCHEMA, "count": 0, "content_sha256": android_play._digest(body), **body}
        self.assertEqual({}, android_play.validate_snapshot(document, {}))
        self.assertSnapshotFailsClosed(self.snapshot_file(json.dumps(document)), android_play.SnapshotError)

    # --- generator and gate use the same set
    def test_scope_constants(self):
        snapshot = android_play.load_snapshot()
        self.assertIsNone(gen_webstories.STORY_PLAY_ALL_SNAPSHOT_APPS)
        self.assertIs(gen_webstories.STORY_PLAY_SCOPE, gen_webstories.STORY_PLAY_ALL_SNAPSHOT_APPS)
        self.assertEqual(10, len(gen_webstories.STORY_PLAY_SQUAD_C_KEYS))
        self.assertLessEqual(gen_webstories.STORY_PLAY_SQUAD_C_KEYS, set(snapshot))
        self.assertEqual(set(snapshot), set(gen_webstories.story_play_apps()))
        self.assertEqual(
            set(gen_webstories.STORY_PLAY_SQUAD_C_KEYS),
            set(gen_webstories.story_play_apps(gen_webstories.STORY_PLAY_SQUAD_C_KEYS)),
        )
        for key in snapshot:
            self.assertEqual(
                android_play.tracked_play_url(snapshot[key]["play_url"], "iag_story", key),
                gen_webstories.play_story_url(key),
            )
            inside = key in gen_webstories.STORY_PLAY_SQUAD_C_KEYS
            scoped = gen_webstories.play_story_url(key, gen_webstories.STORY_PLAY_SQUAD_C_KEYS)
            self.assertEqual(inside, scoped is not None, key)
        self.assertIs(validate_webstories.play_story_url, gen_webstories.play_story_url)


if __name__ == "__main__":
    unittest.main()
