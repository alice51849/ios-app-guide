import json
import unittest

import duo_clip_fix as F


class DuoClipFixTests(unittest.TestCase):
    def setUp(self):
        self.data = F.load()

    def test_targets_are_complete_and_short_enough(self):
        self.assertEqual((10, 4), (len(self.data["telegram"]), len(self.data["whitewind"])))
        for t in self.data["telegram"]:
            self.assertLessEqual(len(t["new"]), 1024, t["link"])
            if t["kind"] == "photo":
                self.assertTrue((F.HERE / t["image"]).is_file(), t["image"])
            else:
                self.assertTrue(t["video"].endswith(".mp4") and len(t["sha"]) == 16, t["link"])

    def test_no_store_link_is_lost(self):
        for t in self.data["telegram"] + self.data["whitewind"]:
            for word in t["old"].split():
                if "apps.apple.com" in word or "play.google.com" in word:
                    self.assertIn(word, t["new"], t["link"])

    def test_a_changed_live_post_is_refused(self):
        t = self.data["telegram"][0]
        with self.assertRaises(F.T.Refused):
            F.tg_state(t, {"text": "something else", "buttons": [b["url"] for b in t["buttons"]]})

    def test_apply_needs_the_digest(self):
        with self.assertRaises(F.T.Refused):
            F.run("apply", confirm="nope", env={})


if __name__ == "__main__":
    unittest.main()
