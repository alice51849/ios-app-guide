"""買斷／無訂閱字樣只給證實是一次購買的款（不實價格字樣防線）。"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
GEO = HERE.parent
sys.path.insert(0, str(GEO.parent / "social"))
sys.path.insert(0, str(GEO))

import purchase_types  # noqa: E402
from videogen.registry import APPS, APPSTORE  # noqa: E402

ONE_TIME_MODELS = {"paid_upfront", "free_with_lifetime_unlock", "flexible"}
APP_ID_RE = re.compile(r"apps\.apple\.com/[^\"'\s]*?/id(\d+)|apps\.apple\.com/app/id(\d+)")
FEATURE_LIST_RE = re.compile(r'"featureList":\[(.*?)\]')
PILL_RE = re.compile(r'<span class="(?:pill|iag-decision-card__fact)"[^>]*>(.*?)</span>')


def _pages_root() -> Path | None:
    candidates = [os.environ.get("GEO_PAGES"), str(GEO / "pages"), str(GEO.parent.parent)]
    for value in candidates:
        if value and (Path(value) / "answers").is_dir():
            return Path(value)
    return None


class VerifiedPurchaseTypesTest(unittest.TestCase):
    def test_every_app_has_a_known_type(self):
        data = purchase_types.load()
        for key in APPSTORE:
            self.assertIn(key, data, key)
            self.assertIn(data[key]["type"], purchase_types.TYPES, key)
            self.assertTrue(data[key]["evidence"], key)

    def test_registry_one_time_claims_need_evidence(self):
        for key, app in APPS.items():
            if key not in APPSTORE:
                continue
            claims = [str(v) for v in app.get("cta_bullets", [])] + [str(app.get("tag", ""))]
            claims_one_time = app.get("purchase_model") in ONE_TIME_MODELS or any(
                purchase_types.is_purchase_claim(text) for text in claims
            )
            if claims_one_time:
                self.assertTrue(
                    purchase_types.one_time_verified(key),
                    f"{key}: 登錄檔寫一次購買，但 verified_purchase_types.json 沒有證據",
                )

    def test_mochi_is_verified_non_consumable(self):
        entry = purchase_types.load()["mochi"]
        self.assertEqual(purchase_types.ONE_TIME_UNLOCK, entry["type"])
        self.assertIn("NON_CONSUMABLE", entry["evidence"])
        self.assertIn("com.alice51849.MochiTodo.premium", entry["evidence"])

    @staticmethod
    def _otp(pid, state="ACTIVE", kind="buyOption"):
        return {"productId": pid, "purchaseOptions": [{"purchaseOptionId": "buy", "state": state, kind: {}}]}

    def test_play_classify_rules(self):
        pc, otp = purchase_types.play_classify, self._otp
        f = "2026-11-30"
        once = pc({"fetched": f, "oneTimeProducts": [otp("com.x.pro")], "subscriptions": []})
        self.assertEqual(once["play_type"], purchase_types.ONE_TIME_UNLOCK)
        self.assertIn("com.x.pro", once["play_evidence"])
        for pid in ("com.x.premium", "aim990.fullunlock", "com.x.full", "com.x.Pro.Lifetime", "x.unlock"):
            self.assertEqual(pc({"fetched": f, "oneTimeProducts": [otp(pid)], "subscriptions": []})["play_type"],
                             purchase_types.ONE_TIME_UNLOCK, pid)
        # 有訂閱（含停用）＝subscription，即使另有一次性商品
        sub = {"productId": "com.x.monthly", "basePlans": [{"basePlanId": "m", "state": "INACTIVE"}]}
        self.assertEqual(pc({"fetched": f, "oneTimeProducts": [otp("com.x.pro")], "subscriptions": [sub]})["play_type"],
                         purchase_types.SUBSCRIPTION)
        # 0／0（Play 付費下載款也是這樣）、只有草稿／停用／租用、只有像消耗型的代號＝unknown
        for products in ([], [otp("com.x.pro", state="DRAFT")], [otp("com.x.pro", state="INACTIVE")],
                         [otp("com.x.pro", kind="rentOption")], [otp("com.x.tip_small")], [otp("com.x.coins100")],
                         [otp("com.x.product1")]):
            got = pc({"fetched": f, "oneTimeProducts": products, "subscriptions": []})
            self.assertEqual(got["play_type"], purchase_types.UNKNOWN, products)
        self.assertEqual(pc({"fetched": f, "no_play_package": True})["play_type"], purchase_types.UNKNOWN)
        # 結構不對直接報錯、不吞
        for bad in ({}, {"fetched": f}, {"fetched": f, "oneTimeProducts": 1, "subscriptions": []},
                    {"fetched": f, "oneTimeProducts": [{"productId": "p"}], "subscriptions": []},
                    {"oneTimeProducts": [], "subscriptions": []}):
            with self.assertRaises(ValueError):
                pc(bad)

    def _full_readback(self, apps):
        f = "2026-11-30"
        rb = {}
        for key, value in apps.items():
            if value.get("type") == purchase_types.ONE_TIME_UNLOCK:
                rb[key] = {"fetched": f, "oneTimeProducts": [self._otp(f"com.{key}.pro")], "subscriptions": []}
        return {"fetched": f, "apps": rb}

    def test_merge_play_only_adds_play_fields_on_real_json(self):
        text = purchase_types.DATA.read_text(encoding="utf-8")
        original = json.loads(text)
        readback = self._full_readback(original["apps"])
        merged_text = purchase_types.merge_play(text, readback)
        merged = json.loads(merged_text)
        for key, value in merged["apps"].items():
            if key in readback["apps"]:
                self.assertEqual(value["play_type"], purchase_types.ONE_TIME_UNLOCK, key)
        self.assertEqual(merged["sources"]["play_readback_fetched"], "2026-11-30")

        def strip(payload):
            payload = json.loads(json.dumps(payload))
            payload.get("sources", {}).pop("play_readback_fetched", None)
            for value in payload["apps"].values():
                value.pop("play_type", None)
                value.pop("play_evidence", None)
            return payload

        # 除 play 欄外逐字不變：拿掉 play 欄後重寫，必須與原檔（拿掉原有 play 欄後）位元組相同
        self.assertEqual(purchase_types._dump(strip(merged)), purchase_types._dump(strip(original)))
        if not any("play_type" in v for v in original["apps"].values()):
            self.assertEqual(purchase_types._dump(strip(merged)), text)
        # 逐行看：原檔每一行都還在、順序不變（只有新增行）
        it = iter(merged_text.splitlines())
        for line in text.splitlines():
            if '"play_' in line:
                continue
            self.assertTrue(any(line == got for got in it), line)

    def test_merge_play_stops_on_bad_input(self):
        text = purchase_types.DATA.read_text(encoding="utf-8")
        apps = json.loads(text)["apps"]
        readback = self._full_readback(apps)
        wrong = json.loads(json.dumps(readback))
        wrong["apps"]["com.alice51849.MochiTodo"] = wrong["apps"].pop("mochi")
        with self.assertRaisesRegex(ValueError, "對不上名冊"):
            purchase_types.merge_play(text, wrong)
        short = json.loads(json.dumps(readback))
        short["apps"].pop(sorted(short["apps"])[0])
        # The live json already carries play_type for every one_time_unlock app (merged 11-30),
        # so a short readback against it changes nothing.  Build the pre-merge input ourselves
        # (same roster, play fields stripped) so the missing-play_type stop is really exercised.
        before = json.loads(text)
        before.get("sources", {}).pop("play_readback_fetched", None)
        for value in before["apps"].values():
            value.pop("play_type", None)
            value.pop("play_evidence", None)
        before_text = purchase_types._dump(before)
        self.assertNotIn('"play_type"', before_text)
        with self.assertRaisesRegex(ValueError, "沒有 play_type"):
            purchase_types.merge_play(before_text, short)
        with self.assertRaisesRegex(ValueError, "標準格式"):
            purchase_types.merge_play(text.replace('\n "apps"', '\n  "apps"', 1), readback)
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "rb.json"
            broken.write_text('{"fetched": "2026-11-30", "apps": {', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "不是合法 JSON"):
                purchase_types.read_readback(broken)
            with self.assertRaisesRegex(ValueError, "找不到"):
                purchase_types.read_readback(Path(tmp) / "missing.json")

    def test_build_keeps_previous_play_fields(self):
        apps = {"b": {"type": "one_time_unlock"}, "c": {"type": "paid_upfront"}}
        purchase_types._keep_play(apps, {"b": {"play_type": "subscription", "play_evidence": "舊讀回"}})
        self.assertEqual(apps["b"]["play_type"], "subscription")
        self.assertEqual(apps["b"]["play_evidence"], "舊讀回")
        self.assertNotIn("play_type", apps["c"])

    def test_classify_rules(self):
        fetched = "2026-09-06"
        sub = purchase_types.classify("x", {"x": {"subscription": True, "unlock_iap": True, "products": ["p"]}}, {}, fetched)
        self.assertEqual(purchase_types.SUBSCRIPTION, sub["type"])
        once = purchase_types.classify("x", {"x": {"subscription": False, "unlock_iap": True, "products": ["p"]}}, {}, fetched)
        self.assertEqual(purchase_types.ONE_TIME_UNLOCK, once["type"])
        paid = purchase_types.classify(
            "x", {"x": {"subscription": False, "unlock_iap": False, "products": []}},
            {"x": {"en": {"price": 4.99}}}, fetched,
        )
        self.assertEqual(purchase_types.PAID_UPFRONT, paid["type"])
        with mock.patch.object(purchase_types, "_store_description", return_value="Premium, an in-app purchase."):
            self.assertEqual(purchase_types.UNKNOWN, purchase_types.classify("x", {}, {}, fetched)["type"])
        with mock.patch.object(
            purchase_types, "_store_description",
            return_value="Lifetime access or $2.99 per month, auto-renews.",
        ):
            self.assertEqual(purchase_types.UNKNOWN, purchase_types.classify("x", {}, {}, fetched)["type"])
        with mock.patch.object(
            purchase_types, "_store_description",
            return_value="One optional Lifetime purchase unlocks more, with no subscription.",
        ):
            self.assertEqual(purchase_types.ONE_TIME_UNLOCK, purchase_types.classify("x", {}, {}, fetched)["type"])

    def test_claim_patterns_cover_locales(self):
        for text in ("Pay once", "No subscription", "一次買斷", "終生購買", "買い切り", "평생 이용", "Lifetime Pro"):
            self.assertTrue(purchase_types.is_purchase_claim(text), text)
        for text in ("No ads", "Free to start", "Offline", "Simple"):
            self.assertFalse(purchase_types.is_purchase_claim(text), text)


class GeneratorGateTest(unittest.TestCase):
    def _unverified(self, key):
        data = dict(purchase_types.load())
        data[key] = {"type": purchase_types.UNKNOWN, "evidence": "test"}
        return mock.patch.object(purchase_types, "load", return_value=data)

    def test_aeo_attrs_drop_claims_for_unknown_and_subscription(self):
        import aeo_pages

        # 基準款用付費下載款：免費起步款（例 mochi）不寫「Pay once」，
        # 改寫中性的一次性 App 內購買解鎖。
        key = "wordmate"
        self.assertTrue(aeo_pages.app_attrs(key)["Pay once"])
        self.assertTrue(aeo_pages.app_attrs(key)["No subscription"])
        self.assertFalse(aeo_pages.app_attrs("mochi")["Pay once"])
        self.assertIn(aeo_pages.ONE_TIME_IAP_LABEL, aeo_pages.feature_list("mochi"))
        self.assertNotIn("Pay once", aeo_pages.feature_list("mochi"))
        with self._unverified(key):
            attrs = aeo_pages.app_attrs(key)
        self.assertFalse(attrs["Pay once"])
        self.assertFalse(attrs["No subscription"])
        data = dict(purchase_types.load())
        data[key] = {"type": purchase_types.SUBSCRIPTION, "evidence": "test"}
        with mock.patch.object(purchase_types, "load", return_value=data):
            attrs = aeo_pages.app_attrs(key)
        self.assertFalse(attrs["Pay once"])
        self.assertFalse(attrs["No subscription"])

    def test_decision_card_facts_omit_claims_for_unverified(self):
        import gen_app_decision_cards as cards

        source = (
            '<p><span class="pill">Free to start</span><span class="pill">Pay once</span>'
            '<span class="pill">No subscription</span><span class="pill">No ads</span></p>'
        )
        self.assertIn("Pay once", cards._facts(source, True, "mochi"))
        with self._unverified("mochi"):
            facts = cards._facts(source, True, "mochi")
        self.assertEqual(["Free to start", "No ads"], facts)


class PublishedPagesTest(unittest.TestCase):
    def test_answer_pages_claim_one_time_only_for_verified_apps(self):
        root = _pages_root()
        if root is None:
            self.skipTest("指南站頁面不在這個 checkout（GEO_PAGES／geo/pages／指南站根目錄都沒有 answers/）")
        id_to_key = {str(app_id): key for key, app_id in APPSTORE.items()}
        problems = []
        for path in sorted((root / "answers").glob("*.html")):
            text = path.read_text(encoding="utf-8", errors="replace")
            claims = [m.group(1) for m in PILL_RE.finditer(text)]
            for block in FEATURE_LIST_RE.findall(text):
                claims.extend(re.findall(r'"([^"]*)"', block))
            if not any(purchase_types.is_purchase_claim(c) for c in claims):
                continue
            match = APP_ID_RE.search(text)
            app_id = next((g for g in match.groups() if g), "") if match else ""
            key = id_to_key.get(app_id, "")
            if not purchase_types.one_time_verified(key):
                problems.append(f"{path.name}: {key or app_id or '?'}")
        self.assertEqual([], problems[:20])


if __name__ == "__main__":
    unittest.main()
