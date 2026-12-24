#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The shipped hand-written queue (telegram-manual-queue.json) row by row. Run it before every push that
touches the queue:

    POST_QA_OFFLINE=1 python3 -m pytest -q test_telegram_manual_queue.py

It is strict on purpose and is not part of the posting workflows: there a refused row is skipped with
::error:: and the automatic rotation posts (telegram_post.manual_queue), so a bad row never stops the line.
The mechanism itself is tested in test_social_posting.py (TelegramManualQueueTests) and in
telegram_post.py --self-test, which the posting workflows do run.
"""
import collections
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import social_post_common as common
import telegram_post

JELLYDAY = "6835673714"   # iOS still in review: no social post before its public page answers 200
METRO = "6819061896"   # iOS and the Play paid edition are paid again (read back 2026-11-29): hold lifted
SNAPPORT_APPS = {"6780575828", "6792856304"}
CLAIM_NEEDS_PAGE = "is not on the product page"   # read from the live page at send time, not offline


class ShippedManualQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(telegram_post.MANUAL_QUEUE_PATH, encoding="utf-8") as handle:
            cls.data = json.load(handle)
        cls.pool = telegram_post.load_pool()
        cls.items, cls.refused = telegram_post.load_manual_queue(cls.pool)

    def test_every_shipped_row_is_postable(self):
        self.assertEqual({}, self.refused)
        self.assertEqual(len(self.data["posts"]), len(self.items))
        self.assertEqual(len(self.items), len({item["manual_id"] for item in self.items}))
        for item in self.items:
            with self.subTest(row=item["manual_id"]):
                self.assertIn(item["lang"], common.OFFICIAL_SOCIAL_LOCALES)
                self.assertIn(item["app"], telegram_post.CURRENT_ROSTER_APP_IDS)
                self.assertEqual(telegram_post._digest(item["text"]), item["review"]["text_sha256"])
                text = telegram_post.compose_text(item)
                if item.get("bundle"):  # a bundle row: its bundle link with the row token, no App / Play link
                    self.assertRegex(item["manual_id"], r"^bundle_(lumi|lang|travel)_tg_[a-z]{2,4}_d[0-9]{1,2}$")
                    self.assertIn(item["app"], telegram_post._bundle_members(item["bundle"]))
                    self.assertRegex(text, r"/app-bundle/id[0-9]+\?pt=118326163&ct=" + item["manual_id"] + "&mt=8")
                    self.assertNotIn(f"/app/id{item['app']}", text)
                    self.assertNotIn("play.google.com", text)
                else:
                    self.assertRegex(item["manual_id"], r"^tg_[a-z0-9_]{1,27}$")
                    self.assertIn(f"/id{item['app']}?pt=118326163&ct={item['manual_id']}&mt=8", text)
                self.assertEqual([], telegram_post.download_link_problems(item, text))
                self.assertLessEqual(len(text), telegram_post.TG_CAPTION_MAX)

    def test_the_words_pass_post_qa(self):
        with mock.patch.dict(os.environ, {"POST_QA_OFFLINE": "1"}):
            for item in self.items:
                problems = [p for p in telegram_post.manual_qa_problems(item) if CLAIM_NEEDS_PAGE not in p]
                with self.subTest(row=item["manual_id"]):
                    self.assertEqual([], problems)

    def test_jellyday_stays_out_until_its_ios_page_is_public(self):
        # JellyDay is in the verified live roster (61 Apps) but stays held until a coordinator ruling lifts it:
        # the queue carries no JellyDay row and no row names it.
        self.assertIn(JELLYDAY, telegram_post.CURRENT_ROSTER_APP_IDS)
        self.assertIn(JELLYDAY, self.data["hold_apps"])
        self.assertIn(JELLYDAY, telegram_post.held_apps())
        self.assertFalse([item for item in self.items if item["app"] == JELLYDAY])
        self.assertFalse([row for row in self.data["posts"] if str(row.get("app")) == JELLYDAY])
        self.assertFalse([item for item in self.items if "jellyday" in item["text"].lower()])

    def test_metro_is_not_held_and_only_jellyday_fails_closed(self):
        # Metro Time Helper was held 2026-11-24 because iOS had gone free while rotation rows 274-276 said buy
        # once. Read back 2026-11-29: iOS (tw/us/jp/kr) and the Play paid edition are paid again, and rows
        # 274-276 say published / 公表 / 공개 headways (support_push metro_travel_tg_1129); the coordinator
        # lifted the hold (00_GrowthEngine ops/handoff/rulings/2026-11-29_1907_extra.md row 1836). Metro is in
        # the roster and in neither the hold file nor the fail-closed fallback; an unreadable hold file still
        # holds JellyDay and the two Snapport Apps (held 2026-12-23) and nothing else; no Metro row in the pool carries the old "official" wording.
        self.assertIn(METRO, telegram_post.CURRENT_ROSTER_APP_IDS)
        self.assertNotIn(METRO, self.data["hold_apps"])
        self.assertNotIn(METRO, telegram_post.held_apps())
        self.assertIn(JELLYDAY, self.data["hold_apps"])
        self.assertNotIn(METRO, telegram_post.UNREADABLE_HOLD_FALLBACK)
        snapport = {"6780575828", "6792856304"}
        self.assertLessEqual(snapport, set(self.data["hold_apps"]))
        self.assertEqual({JELLYDAY} | snapport, set(telegram_post.UNREADABLE_HOLD_FALLBACK))
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "bad.json")
            with open(bad, "w", encoding="utf-8") as handle:
                handle.write("{")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual({JELLYDAY} | snapport, set(telegram_post.held_apps(bad)))
            self.assertIn("::error::", out.getvalue())
        metro_rows = [item for item in self.pool if str(item.get("app")) == METRO]
        self.assertTrue(metro_rows)
        for item in metro_rows:
            with self.subTest(lang=item.get("lang"), source=item.get("source")):
                self.assertNotRegex(item.get("text") or "", r"official headways|公式の運転間隔|공식 배차")

    def test_held_snapport_apps_are_out_of_the_daily_catalog(self):
        import portfolio_daily
        listed = portfolio_daily.load_public_apps()
        self.assertLessEqual(SNAPPORT_APPS, {app.app_id for app in listed})
        self.assertEqual(SNAPPORT_APPS, set(telegram_post.held_listing_apps()))
        with contextlib.redirect_stdout(io.StringIO()):
            apps = portfolio_daily.without_held(listed)
            messages = portfolio_daily.telegram_messages(apps, today=dt.date(2026, 12, 24))
        # only the two go: every other App, JellyDay (a single-App post hold) included, stays
        self.assertEqual({app.app_id for app in listed} - SNAPPORT_APPS, {app.app_id for app in apps})
        self.assertIn(JELLYDAY, {app.app_id for app in apps})
        portfolio_daily.validate_coverage("telegram", apps, messages)
        text = "\n".join(message.text for message in messages)
        for needle in ("Snapport", *SNAPPORT_APPS):
            self.assertNotIn(needle, text)

    def test_the_daily_catalog_run_itself_leaves_held_apps_out(self):
        import portfolio_daily
        sent = []
        with mock.patch.object(portfolio_daily.CR, "paused_notice", return_value=False), \
                mock.patch.object(portfolio_daily, "already_published_today", return_value=False), \
                mock.patch.object(portfolio_daily, "filter_reachable_apps", side_effect=list), \
                mock.patch.object(telegram_post, "page_unready_apps", return_value=frozenset()), \
                mock.patch.object(portfolio_daily, "publish", side_effect=lambda platform, messages: sent.extend(messages)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, portfolio_daily.main(["--platform", "telegram"]))
        self.assertTrue(sent)
        self.assertFalse(SNAPPORT_APPS & {app_id for message in sent for app_id in message.app_ids})

    def test_lifting_the_hold_line_lifts_the_listing_hold_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "queue.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"hold_apps": {JELLYDAY: "still held"}}, handle)
            self.assertEqual(set(), set(telegram_post.held_listing_apps(path)))
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(SNAPPORT_APPS, set(telegram_post.held_listing_apps(path)))

    def test_snapport_rows_name_no_removed_feature(self):
        for item in self.items:
            if item["app"] in SNAPPORT_APPS:
                with self.subTest(row=item["manual_id"]):
                    self.assertIsNone(telegram_post.MANUAL_BANNED_COPY[item["app"]].search(item["text"]))
        self.assertEqual(SNAPPORT_APPS, set(telegram_post.MANUAL_BANNED_COPY))

    def test_six_weeks_never_exceed_the_daily_cap_and_never_repeat_a_row(self):
        ledger, sends = {"receipts": {}, "intents": {}}, []
        start = dt.date(2026, 11, 22)
        for offset in range(52):  # to 2027-01-12, the last day of tg_duowallpaperstudio_au_r30 (12-30..01-12)
            for hour in telegram_post.SLOT_HOURS:
                slot = dt.datetime.combine(start + dt.timedelta(days=offset), dt.time(hour), tzinfo=dt.timezone.utc)
                now = slot + dt.timedelta(minutes=14)
                item = telegram_post.choose_manual(self.items, self.pool, ledger, now, qa=lambda _item: [])
                if item is None:
                    continue
                self.assertIn(item["lang"], telegram_post.TZ_LANGS[telegram_post._zone(hour)])
                digest = telegram_post._digest(telegram_post.compose_text(item))
                ledger["intents"][slot.isoformat()] = {
                    "slot": slot.isoformat(), "status": "confirmed", "app_store_id": item["app"],
                    "payload_digest": digest, "manual_id": item["manual_id"],
                }
                ledger["receipts"][f"LumiApps2026/{len(sends) + 1}"] = {
                    "app_store_id": item["app"], "payload_digest": digest, "timestamp": now.isoformat(),
                    "manual_id": item["manual_id"],
                }
                sends.append((slot.date(), item["manual_id"], item["app"], hour))
        per_day = collections.Counter(day for day, _row, _app, _hour in sends)
        self.assertLessEqual(max(per_day.values()), telegram_post.MANUAL_DAILY_CAP, "over the hand-written daily cap")
        self.assertLess(telegram_post.MANUAL_DAILY_CAP, len(telegram_post.SLOT_HOURS))  # a rotation slot every day
        slots = [(day, hour) for day, _row, _app, hour in sends]
        self.assertEqual(len(slots), len(set(slots)), "two hand-written rows in one slot")
        app_days = [(day, app) for day, _row, app, _hour in sends]
        self.assertEqual(len(app_days), len(set(app_days)), "one App twice in a UTC day")
        sends = [(day, row) for day, row, _app, _hour in sends]
        bundle_days = [day for day, row in sends if row.startswith("bundle_")]
        self.assertEqual(len(bundle_days), len(set(bundle_days)), "more than one bundle row in a UTC day")
        for item in self.items:
            if item.get("not_before"):
                day = next(day for day, row in sends if row == item["manual_id"])
                self.assertGreaterEqual(day.isoformat(), item["not_before"])
        self.assertEqual(sorted(item["manual_id"] for item in self.items), sorted(row for _day, row in sends))
        # 12-24: the longer run must not hide a late row. A dated row goes out by its own last day; an undated row
        # still goes out by 2027-01-02, the previous end of this run.
        sent_on = {row: day for day, row in sends}
        for item in self.items:
            last = item.get("expires") or "2027-01-02"
            self.assertLessEqual(sent_on[item["manual_id"]].isoformat(), last, item["manual_id"])


MOCHI = "6785004775"
MOCHI_US_PPID = "f3475620-28f9-41bc-8758-e4e7927c187d"   # T5 "US Cute To-Do List" (cpp_ppids/mochi.json)


class ManualPpidTests(unittest.TestCase):
    """A row's optional "ppid" lands its App Store link on a reviewed Custom Product Page (MANUAL_PPIDS) and
    refuses the row for any other page, App, locale or a bundle row."""

    @classmethod
    def setUpClass(cls):
        with open(telegram_post.MANUAL_QUEUE_PATH, encoding="utf-8") as handle:
            cls.rows = {row["id"]: row for row in json.load(handle)["posts"]}
        cls.pool = telegram_post.load_pool()
        cls.items, _refused = telegram_post.load_manual_queue(cls.pool)

    def _load(self, row):
        path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "manual_ppid_queue.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"schema_version": 1, "hold_apps": {}, "posts": [row]}, handle)
        try:
            return telegram_post.load_manual_queue(self.pool, path)
        finally:
            os.remove(path)

    def test_shipped_mochi_us_row_lands_on_the_us_custom_page(self):
        item = next(item for item in self.items if item["manual_id"] == "tg_mochi_us_errands")
        text = telegram_post.compose_text(item)
        self.assertIn(
            f"https://apps.apple.com/app/id{MOCHI}?pt=118326163&ct=tg_mochi_us_errands&mt=8&ppid={MOCHI_US_PPID}",
            text,
        )
        self.assertEqual([], telegram_post.download_link_problems(item, text))
        self.assertNotIn("ppid", telegram_post.compose_text(dict(item, ppid=None)))

    def test_rows_without_ppid_compose_as_before(self):
        for item in self.items:
            if not item.get("ppid"):
                with self.subTest(row=item["manual_id"]):
                    self.assertNotIn("ppid=", telegram_post.compose_text(item))

    def test_an_unreviewed_ppid_locale_or_bundle_refuses_the_row(self):
        base = {key: value for key, value in self.rows["tg_mochi_us_errands"].items() if key != "not_before"}
        cases = {
            "unknown page": dict(base, ppid="00000000-0000-0000-0000-000000000000"),
            "not a uuid": dict(base, ppid="F3475620"),
            "wrong locale": dict(base, lang="en-GB"),
        }
        for label, row in cases.items():
            with self.subTest(case=label):
                items, refused = self._load(row)
                self.assertEqual([], items)
                self.assertTrue([p for ps in refused.values() for p in ps if "ppid" in p], refused)
        items, refused = self._load(base)
        self.assertEqual({}, refused)
        self.assertEqual(MOCHI_US_PPID, items[0]["ppid"])


if __name__ == "__main__":
    unittest.main()
