#!/usr/bin/env python3
"""The store-copy guard only applies while the data description is unchanged."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
import sys
import tempfile
import unicodedata
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import snapport_doc_gate  # noqa: E402
import store_copy_guard  # noqa: E402

OLD = "Line one\n\nTools\n• Old feature\n• Kept feature"
NEW = "Line one\n\nTools\n• Kept feature"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Passport / visa / ID words that snapport_doc_gate misses in some store locales.
EXTRA_DOCUMENT_WORDS = (
    "passi- ja", "passikuv", "viisumi", "પાસપોર્ટ", "વિઝા", "ಪಾಸ್ಪೋರ್ಟ್", "ವೀಸಾ",
    "പാസ്പോർട്ട്", "വിസ അപേക്ഷ", "ପାସପୋର୍ଟ", "ଭିସା", "ਪਾਸਪੋਰਟ", "ਵੀਜ਼ਾ",
    "கடவுச்சீட்டு", "பாஸ்போர்ட்", "விசா", "పాస్పోర్ట్", "వీసా", "پاسپورٹ", "ویزا", "شناختی",
    "na doklady", "cestovní pas", "o pas a", "vízum", "víza", "potni list", "vizum", "za osebno",
    "za osobnu", "igazolványkép", "fototesser", "visumans", "visumant", "visumsøk", "wizow",
    "do dowodu", "de buletin", "viză", "vesikalık", "vize başvuru", "на документи", "візу",
    "ảnh thẻ", "thị thực", "व्हिसा", "tipo passe", "passaport", "visat",
)
# Not document words in store copy: "oči/oci" is "eyes" in cs/hr/sk/sl, and bare
# sizes (3x4, 35x45) are what the app is allowed to name.
NOT_DOCUMENT_WORDS = re.compile(r"oci|\d+x\d+")


def document_words(text):
    plain = snapport_doc_gate._normal(text)
    composed = unicodedata.normalize("NFC", plain)
    joined = unicodedata.normalize("NFC", text.replace("\u200c", "").replace("\u200d", "")).lower()
    found = [m for m in snapport_doc_gate._INTENT_RE.findall(plain)
             if not NOT_DOCUMENT_WORDS.fullmatch(m)]
    found += [w for w in snapport_doc_gate.INTENT_SCRIPT if w in composed]
    found += [w for w in EXTRA_DOCUMENT_WORDS if unicodedata.normalize("NFC", w) in joined]
    return found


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

    def check_shipped_rows(self, key, rows, data):
        """Every field is active (filtered value) or retired (data value); retired copy must stay clean."""
        result = store_copy_guard.guarded_locales(key, data)
        matched = 0
        for locale, row in rows.items():
            current = data[locale]
            retired = False
            active = _sha(current["description"]) == row["old_sha256"]
            matched += active
            retired |= not active
            self.assertEqual(
                row["description"] if active else current["description"],
                result[locale]["description"], f"{key} {locale}")
            for field in ("keywords", "subtitle"):
                if field not in row:
                    continue
                active = current.get(field) == row[f"old_{field}"]
                matched += active
                retired |= field == "subtitle" and not active
                self.assertEqual(
                    row[field] if active else current.get(field),
                    result[locale].get(field), f"{key} {locale} {field}")
            if retired:
                # The guard no longer filters this locale's store text, so the
                # new text itself must not bring the ID-document wording back.
                for field in ("description", "subtitle", "promotionalText"):
                    self.assertEqual(
                        [], document_words(current.get(field) or ""),
                        f"{key} {locale} {field}: ID-document wording in retired copy")
        self.assertGreaterEqual(matched, 1, key)

    def shipped(self, key):
        path = Path(store_copy_guard.HERE).parent / "data" / f"{key}_full.json"
        rows = store_copy_guard.load_guard().get(key)
        if rows is None or not path.exists():
            return None, None
        return rows, json.loads(path.read_text(encoding="utf-8"))

    def test_shipped_guard_matches_current_data(self):
        for key in ("snapport", "snapportlite"):
            rows, data = self.shipped(key)
            if rows is not None:
                self.check_shipped_rows(key, rows, data)

    def test_retired_copy_drifting_back_to_document_wording_fails(self):
        rows, data = self.shipped("snapportlite")
        if rows is None:
            self.skipTest("snapportlite guard or data is not present")
        for locale, row in rows.items():
            # The resubmit text still names passport/visa photos in every locale.
            self.assertTrue(document_words(row["description"]), locale)
            for field in ("description", "subtitle", "promotionalText"):
                drifted = {**data, locale: {**data[locale], field: row["description"]}}
                with self.subTest(locale=locale, field=field):
                    with self.assertRaisesRegex(AssertionError, "ID-document wording"):
                        self.check_shipped_rows("snapportlite", rows, drifted)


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


class AlwaysFieldsTests(unittest.TestCase):
    """A paused-claim row's always_fields apply whether or not the claim is paused (12-01 ruling 二之4②)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.guard = root / "guard.json"
        self.claims = root / "claim_lines.json"
        self.guard.write_text(json.dumps({"apps": {"duo": {"ja": {
            "while_duo_claim_paused": True,
            "old_promotionalText": "Duo claim. Promo.",
            "promotionalText": "Promo.",
            "old_subtitle": "Blocked line",
            "subtitle": "Neutral line",
            "always_fields": ["subtitle"]}}}}), encoding="utf-8")
        self.values = {"ja": {"promotionalText": "Duo claim. Promo.", "subtitle": "Blocked line"}}

    def tearDown(self):
        self.tmp.cleanup()

    def run_guard(self, status):
        if status is None:
            self.claims.unlink(missing_ok=True)
        else:
            self.claims.write_text(json.dumps({"status": status}, ensure_ascii=False), encoding="utf-8")
        return store_copy_guard.guarded_locales("duo", self.values, self.guard, self.claims)

    def test_paused_applies_every_field(self):
        out = self.run_guard("暫停引用（測試）")["ja"]
        self.assertEqual(("Promo.", "Neutral line"), (out["promotionalText"], out["subtitle"]))

    def test_not_paused_or_unreadable_applies_only_always_fields(self):
        for status in ("草稿待複審", None):
            out = self.run_guard(status)["ja"]
            self.assertEqual(("Duo claim. Promo.", "Neutral line"), (out["promotionalText"], out["subtitle"]), status)

    def test_always_field_retires_once_store_text_changes(self):
        self.values = {"ja": {"promotionalText": "Duo claim. Promo.", "subtitle": "New store line"}}
        for status in ("草稿待複審", "暫停引用"):
            self.assertEqual("New store line", self.run_guard(status)["ja"]["subtitle"], status)

    def test_bad_always_fields_value_applies_nothing_when_not_paused(self):
        document = json.loads(self.guard.read_text(encoding="utf-8"))
        document["apps"]["duo"]["ja"]["always_fields"] = "subtitle"
        self.guard.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(self.values, self.run_guard("草稿待複審"))


class RealDuoWallpaperGuardTests(unittest.TestCase):
    def test_real_ja_subtitle_uses_the_reviewed_neutral_line_while_store_line_is_old(self):
        # duo_claim_rules.md section 8 C4 blocks the ja store subtitle on the guide site; the page
        # line is Squad B's reviewed sentence S (reports/squads/B/duo_ja_neutral_c4_2026-12-01.md).
        row = store_copy_guard.load_guard()["duowallpaperstudio"]["ja"]
        self.assertEqual(["subtitle"], row["always_fields"])
        self.assertEqual("同じ作品から作る、外画面用と内画面用のペア壁紙", row["subtitle"])
        closed_open = re.compile(r"閉じ|開け|畳|広げ|クローズアップ|アップ|全景|Duo")
        self.assertIsNone(closed_open.search(row["subtitle"]))
        for status in ("草稿待複審", "暫停引用"):
            with tempfile.TemporaryDirectory() as tmp:
                claims = Path(tmp) / "claim_lines.json"
                claims.write_text(json.dumps({"status": status}, ensure_ascii=False), encoding="utf-8")
                out = store_copy_guard.guarded_locales(
                    "duowallpaperstudio", {"ja": {"subtitle": row["old_subtitle"]}}, claim_lines_path=claims)
            self.assertEqual(row["subtitle"], out["ja"]["subtitle"], status)
        data_path = Path(store_copy_guard.HERE).parent / "data" / "duowallpaperstudio_full.json"
        if data_path.exists():
            data = json.loads(data_path.read_text(encoding="utf-8"))
            out = store_copy_guard.guarded_locales("duowallpaperstudio", data)
            if data["ja"]["subtitle"] == row["old_subtitle"]:
                self.assertEqual(row["subtitle"], out["ja"]["subtitle"])
            else:
                self.assertEqual(data["ja"]["subtitle"], out["ja"]["subtitle"])


    def test_real_ja_promo_row_matches_current_data_and_drops_the_paused_claim(self):
        # 12-01 2.7 review of duo_screens_claim_1201, must-fix 1: the ja row's old value had
        # gone stale, so the paused-claim sentences (item 53) passed through to every page.
        data_path = Path(store_copy_guard.HERE).parent / "data" / "duowallpaperstudio_full.json"
        self.assertTrue(data_path.exists(), data_path)
        data = json.loads(data_path.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            claims = Path(tmp) / "claim_lines.json"
            claims.write_text(json.dumps({"status": "暫停引用"}, ensure_ascii=False), encoding="utf-8")
            out = store_copy_guard.guarded_locales("duowallpaperstudio", data, claim_lines_path=claims)
        promo = out["ja"]["promotionalText"]
        for claim in ("真の全画面", "iPhone Duoに最適化"):
            self.assertNotIn(claim, promo)
        self.assertTrue(promo and data["ja"]["promotionalText"].endswith(promo))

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
