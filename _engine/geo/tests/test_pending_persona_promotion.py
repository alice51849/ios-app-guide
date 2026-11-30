#!/usr/bin/env python3
"""Launch candidates: staged personas, catalog gate, promotion and honesty."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "geo", ROOT / "social"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import answer_personas  # noqa: E402
import catalog_audit  # noqa: E402

# key -> (App Store id, name catch-up derives from ASC: text before ":")
LAUNCH_CANDIDATES = {
    "dbhalo": ("6806826699", "dB Halo"),
    "qrcodehalo": ("6806779853", "QR Code Halo"),
    "ledmovingtext": ("6806639602", "LED Moving Text"),
    "countdaysnow": ("6807079789", "CountDaysNow"),
    "gbago": ("6804564400", "GBAGo"),
    "studydown": ("6807335593", "Studydown"),
    "claudeusagemini": ("6818607603", "UsageNow"),
    "duowallpaperstudio": ("6824946559", "Foldable Wallpaper Studio"),
    "foldparty": ("6829184924", "Meow Party"),
    "kumo": ("6830824515", "Kumo"),
    "jellyday": ("6835673714", "JellyDay"),
    "keymochi": ("6840740260", "Keymochi"),
}
FIELDS = {"query", "guide_title", "triggers", "persona", "lead", "paras",
          "look", "steps", "fits", "faq"}
# Claims the apps cannot back up (verified against each repository).
FORBIDDEN = {
    "dbhalo": ("free sound meter", "osha compliant", "osha-compliant",
               "class 1", "medical-grade", "diagnos", "hearing test"),
    "qrcodehalo": ("detects phishing", "blocks phishing", "protects you from",
                   "guarantee", "unlimited free", "reputation check",
                   "three free", "free successful scans"),
    "ledmovingtext": ("typefaces", "100 fonts", "hundred", "haptic",
                      "sound effect"),
    "countdaysnow": ("fully offline", "never leaves", "offline-only",
                     "standby", "every second"),
    "gbago": ("download roms", "free roms", "rewind", "remap", "keyboard",
              "time machine", "pokemon", "zelda", "mario", "game boy"),
    "studydown": ("proximity", "icloud", "in the background", "unlimited free",
                  "blocks apps", "screen time limit"),
    "claudeusagemini": ("unlimited free", "free forever", "android", "mac app",
                        "api key", "cursor", "perplexity", "official app",
                        "real-time"),
    "easyam": ("apple watch", "unlimited free", "android", "guaranteed",
               "never miss", "official holiday data from"),
    "duowallpaperstudio": ("4k", "live wallpaper", "animated", "android",
                           "unlimited free", "forever", "guaranteed",
                           "changes your wallpaper automatically",
                           "subscription required"),
    "foldparty": ("online multiplayer", "android", "vibration", "haptic",
                  "free to play", "unlimited free", "subscription required",
                  "1000 games", "iphone duo"),
    "kumo": ("ozempic", "wegovy", "mounjaro", "zepbound", "saxenda",
             "rybelsus", "semaglutide", "tirzepatide", "liraglutide",
             "lifetime", "forever", "trial", "no subscription", "pay once",
             "iphone duo", "duo", "fold", "android", "offline", "never leaves",
             "only on your phone", "guarantee", "cure", "treat", "diagnos",
             "prescri", "burn", "detox", "fat", "best", "$", "doctor recommended",
             "lbs in", "kg in", "pounds in", "#1", "permanent", "buy once",
             "weight loss", "completely offline", "not upload"),
    # JellyDay must not compete for Mochi's (cute to-do list) words and must
    # stay within what 1.0 does (no sync, watch or trial claims, no therapy).
    "jellyday": ("cute", "to-do", "todo", "to do list", "checklist",
                 "icloud", "sync", "apple watch", "android", "trial",
                 "lifetime", "forever", "pay once", "buy once", "$", "best",
                 "#1", "guarantee", "adhd", "cure", "treat", "diagnos",
                 "therapy", "dark mode", "theme"),
    # Keymochi 1.0 (12-01 facts): no hinge reading, no iPad, no emoji panel,
    # no custom sounds; stale 11-30 numbers (100 themes, Latin-only typing,
    # 45 layouts) must not come back; "Duo" is never the brand; no pay-once
    # promises and no seasonal or Hong Kong claims.
    "keymochi": ("lifetime", "forever", "pay once", "buy once", "no subscription",
                 "trial", "$", "ipad", "android", "optimized for",
                 "automatically detects", "#1", "guarantee", "emoji keyboard",
                 "predicts", "ai-powered", "sound effects", "100 themes",
                 "100 original", "other 92", "latin-alphabet",
                 "45 layouts", "hong kong", "limited time", "in season"),
}
REQUIRED = {
    "dbhalo": ("not a certified",),
    # Live 1.0.7 (2026-11-10): scanning is unlimited for everyone, no scan count.
    "qrcodehalo": ("unlimited for everyone", "does not look up link reputation"),
    "ledmovingtext": ("one saved board", "cannot go beyond"),
    "countdaysnow": ("three active events", "icloud"),
    "gbago": ("contains no games", "not affiliated with"),
    "studydown": ("five minutes of recorded time", "does not use screen time"),
    "claudeusagemini": ("not affiliated with", "free for one account",
                        "one-time purchase", "no subscription"),
    "easyam": ("alarmkit", "workday", "offline", "no subscription"),
    "duowallpaperstudio": ("iphone duo", "one-time", "no subscription",
                           "add-only", "does not allow apps to change your wallpaper"),
    "foldparty": ("200", "one phone", "offline", "regular iphone",
                  "no in-app purchases", "all 200 games are included"),
    "kumo": ("does not provide medical advice", "does not record doses",
             "your own icloud", "no account", "7-day average",
             "monthly or yearly", "one-time in-app purchase", "ask your doctor",
             "pregnant", "eating disorder", "23 hours"),
    "jellyday": ("timeline", "one-time in-app purchase", "is there a subscription",
                 "not a medical device", "does not give medical advice",
                 "no account", "5 minutes to 2 hours"),
    "keymochi": ("one-time in-app purchase", "cannot read the hinge",
                 "full access", "no networking code", "more than 40 languages",
                 "192 themes", "8 themes", "200", "zhuyin", "cangjie",
                 "hangul", "right to left", "haptics", "iphone only"),
}


def _copy(entries):
    return str(entries).lower()


class PendingPersonaTests(unittest.TestCase):
    def test_launch_candidates_are_staged_until_registered(self):
        registered = answer_personas._registered_auto_keys()
        for key in LAUNCH_CANDIDATES:
            with self.subTest(key=key):
                if key in registered:
                    self.assertIn(key, answer_personas.PERSONAS)
                    self.assertNotIn(key, answer_personas.PENDING_PERSONAS)
                else:
                    self.assertIn(key, answer_personas.PENDING_PERSONAS)
                    self.assertNotIn(key, answer_personas.PERSONAS)

    def test_entries_follow_the_persona_schema(self):
        staged = {**answer_personas.PERSONAS, **answer_personas.PENDING_PERSONAS}
        for key in LAUNCH_CANDIDATES:
            with self.subTest(key=key):
                entry = staged[key][0]
                self.assertEqual(FIELDS, set(entry))
                self.assertGreaterEqual(len(entry["triggers"]), 3)
                self.assertEqual(2, len(entry["paras"]))
                self.assertEqual(5, len(entry["look"]))
                self.assertEqual(5, len(entry["steps"]))
                self.assertGreaterEqual(len(entry["faq"]), 3)
                for item in entry["faq"]:
                    self.assertEqual({"q", "a"}, set(item))

    def test_catalog_audit_accepts_each_launch_candidate(self):
        registry = {}
        for key, (app_id, name) in LAUNCH_CANDIDATES.items():
            keywords = catalog_audit.persona_keywords(key, name)
            self.assertGreaterEqual(len(keywords), 3, key)
            registry[key] = {
                "appstore_id": app_id, "name": name,
                "keyword_source": "reviewed_persona", "keywords": keywords,
            }
        self.assertEqual(
            sorted(LAUNCH_CANDIDATES),
            catalog_audit.validate_registry(
                registry, strict_review_keys=set(LAUNCH_CANDIDATES)
            ),
        )

    def test_catalog_audit_still_blocks_an_app_without_a_persona(self):
        # Control group: the gate that held Zipbox for days must stay closed.
        registry = {"unreviewedapp": {
            "appstore_id": "6800000001", "name": "Unreviewed App",
            "keyword_source": "reviewed_persona",
            "keywords": ["alpha tool", "beta tool", "gamma tool"],
        }}
        with self.assertRaisesRegex(
            catalog_audit.CatalogAuditError, "persona is missing or incomplete"
        ):
            catalog_audit.validate_registry(registry)

    def test_registration_promotes_only_registered_candidates(self):
        # GBAGo went live on 2026-10-22, so its persona is already promoted
        # at import time; stage a copy of it to exercise the promotion step.
        pending = copy.deepcopy(answer_personas.PENDING_PERSONAS)
        pending.setdefault(
            "gbago", copy.deepcopy(answer_personas.PERSONAS["gbago"])
        )
        personas = {"existing": [{"query": "q"}]}
        promoted = answer_personas.promote_registered_personas(
            pending, personas, frozenset({"gbago", "existing", "unrelated"})
        )
        self.assertEqual(["gbago"], promoted)
        self.assertIn("gbago", personas)
        self.assertNotIn("gbago", pending)
        self.assertEqual({"query": "q"}, personas["existing"][0])
        # Only the candidates that are still staged can stay staged: once a
        # candidate is registered in the automatic registry its persona is
        # promoted at import time and is no longer in PENDING_PERSONAS.
        staged = set(LAUNCH_CANDIDATES) & set(answer_personas.PENDING_PERSONAS)
        self.assertEqual(
            set(), staged & answer_personas._registered_auto_keys()
        )
        self.assertNotIn("gbago", staged)
        self.assertIn("gbago", answer_personas.PERSONAS)
        for key in staged - {"gbago"}:
            self.assertIn(key, pending)
        self.assertEqual([], answer_personas.promote_registered_personas(
            pending, personas, frozenset()
        ))

    def test_invalid_automatic_registry_fails_closed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry_auto.json"
            self.assertEqual(frozenset(), answer_personas._registered_auto_keys(path))
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                answer_personas._registered_auto_keys(path)
            path.write_text("{", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                answer_personas._registered_auto_keys(path)

    def test_triggers_do_not_capture_other_personas(self):
        staged = {**answer_personas.PERSONAS, **answer_personas.PENDING_PERSONAS}
        phrases = {}
        for key, entries in staged.items():
            for entry in entries:
                for phrase in [*entry["triggers"], entry["query"]]:
                    phrases.setdefault(phrase.lower(), set()).add(key)
        for key in LAUNCH_CANDIDATES:
            for entry in staged[key]:
                for phrase in [*entry["triggers"], entry["query"]]:
                    phrase = phrase.lower()
                    for other, owners in phrases.items():
                        if owners == {key}:
                            continue
                        with self.subTest(key=key, phrase=phrase, other=other):
                            self.assertFalse(other in phrase or phrase in other)

    def test_copy_stays_within_verified_claims(self):
        staged = {**answer_personas.PERSONAS, **answer_personas.PENDING_PERSONAS}
        for key in LAUNCH_CANDIDATES:
            copy_text = _copy(staged[key])
            for claim in FORBIDDEN[key]:
                with self.subTest(key=key, forbidden=claim):
                    self.assertNotIn(claim, copy_text)
            for claim in REQUIRED[key]:
                with self.subTest(key=key, required=claim):
                    self.assertIn(claim, copy_text)


if __name__ == "__main__":
    unittest.main()
