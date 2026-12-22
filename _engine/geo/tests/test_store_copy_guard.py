#!/usr/bin/env python3
"""The store-copy guard only applies while the data description is unchanged."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import store_copy_guard  # noqa: E402

OLD = "Line one\n\nTools\n• Old feature\n• Kept feature"
NEW = "Line one\n\nTools\n• Kept feature"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class StoreCopyGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "guard.json"
        self.path.write_text(json.dumps({"apps": {"demo": {"en-US": {
            "old_sha256": _sha(OLD),
            "description": NEW,
            "old_keywords": "a,old,b",
            "keywords": "a,b",
            "old_subtitle": "Sub・Old",
            "subtitle": "Sub",
        }}}}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def values(self, description=OLD, keywords="a,old,b", subtitle="Sub・Old"):
        return {
            "en-US": {"description": description, "keywords": keywords,
                      "subtitle": subtitle, "name": "Demo"},
            "ja": {"description": OLD, "keywords": "x", "name": "Demo"},
        }

    def test_matching_hash_uses_filtered_copy(self):
        result = store_copy_guard.guarded_locales("demo", self.values(), self.path)
        self.assertEqual(NEW, result["en-US"]["description"])
        self.assertEqual("a,b", result["en-US"]["keywords"])
        self.assertEqual("Sub", result["en-US"]["subtitle"])
        self.assertEqual("Demo", result["en-US"]["name"])
        self.assertEqual(OLD, result["ja"]["description"])

    def test_changed_field_keeps_its_current_value(self):
        result = store_copy_guard.guarded_locales(
            "demo", self.values(keywords="a,b,c"), self.path)
        self.assertEqual(NEW, result["en-US"]["description"])
        self.assertEqual("a,b,c", result["en-US"]["keywords"])

    def test_new_description_still_filters_old_keywords(self):
        values = self.values(description=NEW + "\n• Updated")
        result = store_copy_guard.guarded_locales("demo", values, self.path)
        self.assertEqual(NEW + "\n• Updated", result["en-US"]["description"])
        self.assertEqual("a,b", result["en-US"]["keywords"])

    def test_new_subtitle_kept_as_is(self):
        values = self.values(subtitle="Fresh subtitle")
        result = store_copy_guard.guarded_locales("demo", values, self.path)
        self.assertEqual("Fresh subtitle", result["en-US"]["subtitle"])
        self.assertEqual(NEW, result["en-US"]["description"])

    def test_all_fields_updated_keeps_original(self):
        values = self.values(description=NEW + "\n• Updated",
                             keywords="a,b,c", subtitle="Fresh")
        result = store_copy_guard.guarded_locales("demo", values, self.path)
        self.assertEqual(values, result)

    def test_missing_guard_file_keeps_original(self):
        values = self.values()
        missing = Path(self.tmp.name) / "absent.json"
        self.assertEqual(values, store_copy_guard.guarded_locales("demo", values, missing))
        self.assertIsNone(store_copy_guard.guard_signature(missing))

    def test_other_app_untouched(self):
        values = self.values()
        self.assertEqual(values, store_copy_guard.guarded_locales("other", values, self.path))

    def test_shipped_guard_has_no_free_trial_heading(self):
        # Rule 4.4 / ruling 2026-11-21_rescue item 112 points 26-27: the Lite
        # "free trial, one-time unlock" heading uses the resubmit pack wording.
        trial = re.compile(
            r"試用|试用|free to try|kostenlos testen|essai gratuit|prueba gratis"
            r"|prova gratis|teste grátis|gratis proberen|wypróbuj|dùng thử"
            r"|無料で試せ|써 보고|ücretsiz deneyin|попробуйте|ลองใช้ฟรี",
            re.I,
        )
        guard = store_copy_guard.load_guard()
        for key, rows in guard.items():
            for locale, row in rows.items():
                self.assertIsNone(
                    trial.search(row.get("description", "")), f"{key} {locale}"
                )

    def test_shipped_guard_matches_current_data(self):
        guard = store_copy_guard.load_guard()
        root = Path(store_copy_guard.HERE).parent / "data"
        for key in ("snapport", "snapportlite"):
            data_path = root / f"{key}_full.json"
            if key not in guard or not data_path.exists():
                continue
            data = json.loads(data_path.read_text(encoding="utf-8"))
            result = store_copy_guard.guarded_locales(key, data)
            matched = 0
            for locale, row in guard[key].items():
                if _sha(data[locale]["description"]) == row["old_sha256"]:
                    matched += 1
                    self.assertEqual(row["description"], result[locale]["description"])
            self.assertGreaterEqual(matched, 1, key)


class DuoClaimPausedPromoTests(unittest.TestCase):
    """promotionalText rows marked while_duo_claim_paused apply only while claim_lines is paused."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.guard = root / "guard.json"
        self.claims = root / "claim_lines.json"
        self.guard.write_text(json.dumps({"apps": {"duo": {"es-MX": {
            "while_duo_claim_paused": True,
            "old_promotionalText": "Optimizada para el iPhone Duo: pantalla completa real. Cerrado, un acercamiento.",
            "promotionalText": "Cerrado, un acercamiento."}}}}), encoding="utf-8")
        self.values = {"es-MX": {"promotionalText":
                                 "Optimizada para el iPhone Duo: pantalla completa real. Cerrado, un acercamiento.",
                                 "subtitle": "Sub"}}

    def tearDown(self):
        self.tmp.cleanup()

    def run_guard(self, status):
        if status is None:
            self.claims.unlink(missing_ok=True)
        else:
            self.claims.write_text(json.dumps({"status": status}, ensure_ascii=False), encoding="utf-8")
        return store_copy_guard.guarded_locales("duo", self.values, self.guard, self.claims)

    def test_paused_strips_the_claim_sentence(self):
        out = self.run_guard("暫停引用（測試）")
        self.assertEqual(out["es-MX"]["promotionalText"], "Cerrado, un acercamiento.")
        self.assertEqual(out["es-MX"]["subtitle"], "Sub")

    def test_not_paused_or_unreadable_keeps_store_text(self):
        for status in ("草稿待複審", None):
            self.assertEqual(self.run_guard(status), self.values)

    def test_retires_once_store_text_changes(self):
        self.values = {"es-MX": {"promotionalText": "Nuevo texto."}}
        self.assertEqual(self.run_guard("暫停引用")["es-MX"]["promotionalText"], "Nuevo texto.")


class RealDuoWallpaperGuardTests(unittest.TestCase):
    def test_real_rows_remove_the_paused_claim_from_every_locale(self):
        rows = store_copy_guard.load_guard().get("duowallpaperstudio", {})
        self.assertGreater(len(rows), 0)
        for locale, row in rows.items():
            self.assertTrue(row.get("while_duo_claim_paused"), locale)
            old, new = row["old_promotionalText"], row["promotionalText"]
            self.assertTrue(new and old.endswith(new) and len(new) < len(old), locale)
            self.assertIn("Duo", old[: len(old) - len(new)], locale)
            self.assertNotIn("Duo", new.split()[0] if new.split() else "", locale)


class AppendBlockedGuardTests(unittest.TestCase):
    """2026-12-22 19:07 ruling, card 1: per-App block, real claim_lines.json."""
    KEY = "duowallpaperstudio"

    def setUp(self):
        self.claims = json.loads(Path(store_copy_guard.CLAIM_LINES_PATH).read_text(encoding="utf-8"))
        self.rows = store_copy_guard.load_guard()[self.KEY]
        self.kept = {loc for loc, row in self.rows.items() if row.get("existing_claim_kept")}

    def drifted(self):
        return {loc: {"promotionalText": f"{line} New store text.", "subtitle": "Sub"}
                for loc, line in self.claims["promo_line"].items()}

    def test_drifted_store_text_never_gains_the_claim(self):
        out = store_copy_guard.guarded_locales(self.KEY, self.drifted())
        self.assertEqual(50, len(out))
        for loc, row in out.items():
            if loc not in self.kept:
                self.assertEqual("New store text.", row["promotionalText"], loc)

    def test_existing_locales_keep_their_published_sentence(self):
        self.assertEqual(22, len(self.kept))
        values = self.drifted()
        out = store_copy_guard.guarded_locales(self.KEY, values)
        for loc in self.kept:
            self.assertEqual(values[loc], out[loc], loc)

    def test_exact_rows_apply_without_the_field_or_the_file(self):
        exact = {loc: {"promotionalText": row["old_promotionalText"], "subtitle": "Sub"}
                 for loc, row in self.rows.items()}
        with tempfile.TemporaryDirectory() as tmp:
            no_field = Path(tmp) / "claims.json"
            no_field.write_text(json.dumps({k: v for k, v in self.claims.items() if k != "append_blocked_apps"},
                                           ensure_ascii=False), encoding="utf-8")
            for path in (None, no_field, Path(tmp) / "absent.json"):
                out = store_copy_guard.guarded_locales(self.KEY, exact, claim_lines_path=path)
                for loc, row in self.rows.items():
                    want = row["old_promotionalText"] if loc in self.kept else row["promotionalText"]
                    self.assertEqual(want, out[loc]["promotionalText"], loc)

    def test_exact_old_text_keeps_the_sentence_in_the_existing_locales(self):
        self.assertEqual(22, len(self.kept))
        exact = {loc: {"promotionalText": row["old_promotionalText"], "subtitle": "Sub"}
                 for loc, row in self.rows.items()}
        out = store_copy_guard.guarded_locales(self.KEY, exact)
        for loc in self.kept:
            self.assertEqual(self.rows[loc]["old_promotionalText"], out[loc]["promotionalText"], loc)
            self.assertEqual(exact[loc], out[loc], loc)
        for loc in set(self.rows) - self.kept:
            self.assertEqual(self.rows[loc]["promotionalText"], out[loc]["promotionalText"], loc)

    def test_missing_judgement_module_blocks_only_this_app(self):
        with unittest.mock.patch.object(store_copy_guard, "DUO_LIST_PATH", "/nonexistent/duo_list.py"):
            self.assertTrue(store_copy_guard.append_blocked(self.KEY))
            self.assertFalse(store_copy_guard.append_blocked("mochi"))

    def test_other_apps_keep_the_claim(self):
        values = self.drifted()
        self.assertEqual(values, store_copy_guard.guarded_locales("mochi", values))
        self.assertEqual(values, store_copy_guard.guarded_locales("mochi", values, claim_lines_path="/nonexistent"))

    def test_claim_only_text_falls_back_to_the_subtitle(self):
        values = {"en-US": {"promotionalText": self.claims["promo_line"]["en-US"], "subtitle": "Sub"}}
        self.assertEqual("Sub", store_copy_guard.guarded_locales(self.KEY, values)["en-US"]["promotionalText"])


if __name__ == "__main__":
    unittest.main()
