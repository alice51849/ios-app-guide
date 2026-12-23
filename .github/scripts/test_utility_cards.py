#!/usr/bin/env python3
"""Tests for utility_cards.py (no network)."""
import os as _os_reserved
_os_reserved.environ["THREADS_RESERVED_WINDOWS"] = "off"  # threads_cap.RESERVED_UTC depends on the hour; these cases do not
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("POST_QA_OFFLINE", "1")  # the pre-post QA gate makes no network calls in tests

import clip_progress as P  # noqa: E402
import utility_cards as U  # noqa: E402
import download_links as DL  # noqa: E402
import threads_cap  # noqa: E402


def setUpModule():
    # threads_cap.py reads the account's 24-hour post count right before each top-level Threads post. These tests
    # are about other things, so the account has room here; test_threads_cap.py covers the cap itself. Entered
    # directly rather than with start(), so a test's mock.patch.stopall cannot undo it for the tests after it.
    global _ROOM
    _ROOM = mock.patch.object(threads_cap, "quota_usage", return_value=0)
    _ROOM.__enter__()


def tearDownModule():
    # tearDownModule (unittest and pytest both call it); addModuleCleanup is not run by pytest, which leaked the
    # fake quota_usage into the test files run after this one.
    _ROOM.__exit__(None, None, None)


DAY0 = U.EPOCH


class HeldAppTest(unittest.TestCase):
    PHOTO_DAY = dt.date(2026, 12, 28)  # the next photo-size day when Snapport Lite was held

    def post(self, day):
        card = U.pick(day)
        calls = []
        with mock.patch.object(sys, "argv", ["u", "post", "--card", "x.jpg"]), \
                mock.patch.object(U.Path, "read_text", return_value='{"key": "k", "caption": "c"}'), \
                mock.patch.object(U, "card_from_meta", return_value=card), \
                mock.patch.object(U, "qa_problems", return_value=[]), \
                mock.patch.object(U.CR, "paused_notice", return_value=False), \
                mock.patch.object(U, "post_telegram", side_effect=lambda *a: calls.append("telegram")), \
                mock.patch.object(U, "post_instagram", side_effect=lambda *a: calls.append("instagram")), \
                mock.patch.object(U, "post_threads", side_effect=lambda *a: calls.append("threads")), \
                mock.patch("clip_progress.record_post"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, U.main())
        return calls

    def test_the_held_photo_card_is_not_posted_and_the_next_day_is(self):
        self.assertEqual(("photo", "snapportlite"), (U.pick(self.PHOTO_DAY)["type"], U.pick(self.PHOTO_DAY)["app"]))
        self.assertEqual([], self.post(self.PHOTO_DAY))
        self.assertEqual(["telegram", "instagram", "threads"], self.post(self.PHOTO_DAY + dt.timedelta(days=1)))

    def test_the_extra_platforms_drop_the_held_card_too(self):
        import social_extra as SE
        channel = next(c for c in SE.PLAN if not SE.PLAN[c].get("locales"))
        for day, expected in ((self.PHOTO_DAY, False), (self.PHOTO_DAY + dt.timedelta(days=1), True)):
            with contextlib.redirect_stdout(io.StringIO()):
                keys = [str(c.get("key")) for c in SE.todays_cards(day, channel)]
            self.assertEqual(expected, any(k.startswith("utility/") for k in keys), (day, keys))


class PickTest(unittest.TestCase):
    def test_types_rotate_daily_and_start_at_the_top_of_each_list(self):
        n = len(U.TYPES)
        cards = [U.pick(DAY0 + dt.timedelta(days=i)) for i in range(2 * n)]
        self.assertEqual([c["type"] for c in cards], list(U.TYPES) * 2)
        self.assertEqual(U.TYPES[:3], ("word", "zhuyin", "photo"))
        self.assertEqual(cards[1]["item"]["symbol"], "ㄅ")
        self.assertEqual(cards[n + 1]["item"]["symbol"], "ㄆ")
        self.assertEqual(cards[0]["item"]["word"], "invoice")

    def test_every_item_and_locale_comes_round_and_apps_match_types(self):
        data = U.load()
        seen = {t: set() for t in U.TYPES}
        for i in range(len(U.TYPES) * 37 * 4):
            c = U.pick(DAY0 + dt.timedelta(days=i), data)
            seen[c["type"]].add((c["item"]["id"], c["locale"]))
            self.assertIn(c["locale"], U.LOCALES[c["type"]])
            self.assertEqual(c["app"], U.TYPE_APP.get(c["type"], c["app"]))
            self.assertIn(c["app"], U.APPS)
        self.assertEqual(len({i for i, _ in seen["zhuyin"]}), 37)
        self.assertEqual({loc for _, loc in seen["photo"]}, {"en", "zh-Hant", "ja", "ko"})
        for kind in ("letter", "count", "bedtime", "ledger", "chore", "checklist"):  # every item, in every locale
            self.assertEqual({i for i, _ in seen[kind]}, {x["id"] for x in data[U.LISTS[kind]]}, kind)
            self.assertEqual({loc for _, loc in seen[kind]}, set(U.LOCALES[kind]), kind)
        self.assertEqual({c["app"] for c in (U.pick(DAY0 + dt.timedelta(days=len(U.TYPES) * k)) for k in range(2))},
                         {"aim990", "wordmatelite"})

    def test_curated_data_is_complete_for_every_locale(self):
        data = U.load()
        for w in data["words"]:
            self.assertEqual(set(w["meaning"]), {"en", "zh-Hant", "ja", "ko"})
        for z in data["zhuyin"]:
            self.assertEqual(len(z["word"]), len(z["zhuyin"]))
            self.assertIn(z["kind"], U.KIND_TIP)
        for p in data["photos"]:
            self.assertEqual(set(p["doc"]), {"en", "zh-Hant", "ja", "ko"})
            self.assertIn(p["bg"], U.BACKGROUND)
        shown = {"aim990": U.LOCALES["word"], "wordmatelite": U.LOCALES["word"]}
        shown.update({U.TYPE_APP[t]: U.LOCALES[t] for t in U.TYPE_APP})
        for app, locales in shown.items():  # every locale an app appears in has its pitch and screenshot
            for loc in locales:
                self.assertIn(loc, U.APPS[app]["pitch"])
                self.assertTrue((U.ASSETS / f"{app}_{loc}.png").exists(), f"{app}_{loc}.png")


class CopyTest(unittest.TestCase):
    def test_caption_has_content_app_and_store_line(self):
        c = U.pick(DAY0 + dt.timedelta(days=2))  # first photo size, English
        text = U.caption(c, DAY0)
        self.assertIn("U.S. passport", text)
        self.assertIn("2 × 2 in", text)
        self.assertIn("check the official site", text)
        self.assertIn("Snapport Lite", text)
        word = U.caption(U.pick(DAY0), DAY0)
        self.assertIn("invoice", word)
        self.assertIn("發票", word)
        self.assertIn("Aim990", word)

    def test_store_links_carry_a_short_campaign_per_channel(self):
        c = U.pick(DAY0 + dt.timedelta(days=1))
        url = U.store_url(c, "tg")
        self.assertTrue(url.startswith("https://apps.apple.com/tw/app/id6773017109?"))
        self.assertIn("ct=" + DL.app_campaign("telegram", DL.app_store_id(url)) + "&", url)
        self.assertLessEqual(len(U.campaign(c, "th")), 40)


class ThreadsCapTest(unittest.TestCase):
    def schedule(self, n):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"schedule": [{"date": "2026-10-20", "slot": 1 + 14 * i, "channel": "threads", "clip": "a/en"}
                                for i in range(n)] + [{"date": "2026-10-20", "slot": 1, "channel": "instagram",
                                                       "clip": "a/en"}]}, f)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return Path(f.name)

    def test_threads_only_when_the_day_stays_at_three_posts(self):
        day = dt.date(2026, 10, 20)
        self.assertEqual(U.threads_planned(day, self.schedule(2)), 3)
        self.assertFalse(U.threads_has_room(day, self.schedule(2)))
        # The 21:00 evening slot (threads_series.py or the slot-15 clip) always takes one post.
        self.assertFalse(U.threads_has_room(day, self.schedule(1)))
        # Since 2026-11-12 the 01:40 slot posts nothing on Threads and threads-autopilot's 23:00 slot takes
        # its place: 11:00 + 23:00 + 21:00 fill the day even with no hook clip planned, so the card never takes
        # a fourth (it would push the 21:00 slot over the 3-in-24-hours cap).
        self.assertEqual(U.threads_planned(day, self.schedule(0)), 3)
        self.assertFalse(U.threads_has_room(day, self.schedule(0)))
        self.assertFalse(U.threads_has_room(day, Path("/nonexistent.json")))
        # A hook clip planned for another Threads slot would still count on top.
        self.assertEqual(U.threads_planned(day, self.schedule(3)), 4)

    def test_full_threads_day_posts_nothing_there(self):
        with mock.patch.object(U, "threads_has_room", return_value=False), \
                mock.patch.object(U.cd, "threads_image") as image:
            self.assertIsNone(U.post_threads("https://x/card.jpg", {"caption": "c"}, U.pick(DAY0), DAY0))
        image.assert_not_called()

    def test_card_image_checks_the_live_account_cap_before_posting(self):
        import threads_series as S
        env = {"THREADS_TOKEN": "t", "THREADS_USER_ID": "u"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(S, "posts_today", return_value=3), \
                mock.patch.object(U.cd, "_post") as post:
            self.assertIsNone(U.cd.threads_image("https://x/card.jpg", "c", ["App Store: x"], label="utility"))
        post.assert_not_called()
        # A count that fails holds the post too.
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(S, "posts_today", side_effect=OSError("down")), \
                mock.patch.object(U.cd, "_post") as post:
            self.assertIsNone(U.cd.threads_image("https://x/card.jpg", "c", ["App Store: x"]))
        post.assert_not_called()
        # Under the cap the image goes out and the links go in the first reply.
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(S, "posts_today", return_value=2), \
                mock.patch.object(U.cd, "_get", return_value={"id": "u"}), \
                mock.patch.object(U.cd.time, "sleep"), \
                mock.patch.object(U.cd, "_post", side_effect=[{"id": "c1"}, {"id": "m1"}, {"id": "r1"}, {"id": "r2"}]) as post:
            self.assertEqual(U.cd.threads_image("https://x/card.jpg", "c", ["App Store: x"]), "m1")
        self.assertEqual(post.call_count, 4)


class PostTest(unittest.TestCase):
    def test_telegram_buttons_and_message_link(self):
        c = U.pick(DAY0)
        result = {"ok": True, "result": {"message_id": 9, "chat": {"username": "lumiapps"}}}
        with mock.patch.object(U.cd, "send_photo", return_value=result) as send:
            link = U.post_telegram("card.jpg", {"caption": "c"}, c)
        self.assertEqual(link, "https://t.me/lumiapps/9")
        row = send.call_args[0][2]
        self.assertIn("ct=" + DL.app_campaign("telegram", DL.app_store_id(row[0]["url"])) + "&", row[0]["url"])
        self.assertEqual(row[-1]["text"], "Google Play")  # Aim990 is on Android

    def test_posts_are_recorded_on_the_promotion_page(self):
        meta = {"type": "word", "item": "invoice", "locale": "zh-Hant", "app": "aim990",
                "key": "utility/word/aim990/invoice/zh-Hant", "caption": "c"}
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "card.jpg"
            card.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
            with mock.patch.object(sys, "argv", ["u", "post", "--card", str(card), "--date", "2026-10-15"]), \
                    mock.patch.object(U, "post_telegram", return_value="https://t.me/x/1"), \
                    mock.patch.object(U, "post_instagram", return_value=None), \
                    mock.patch.object(U, "post_threads", side_effect=RuntimeError("down")), \
                    mock.patch.object(U, "qa_problems", return_value=[]), \
                    mock.patch.object(U.CR, "paused_notice", return_value=False), \
                    mock.patch.object(P, "record_post") as record:
                # The real channel-rotation plan pauses one channel a week (telegram 2026-10-26..11-02 broke this
                # test and with it the daily post step); this test is about recording, not the holdout.
                self.assertEqual(U.main(), 0)
        record.assert_called_once_with("telegram", "utility/word/aim990/invoice/zh-Hant", "https://t.me/x/1")

    def test_section_counts_utility_posts_apart_from_clips(self):
        posts = [{"channel": "telegram", "clip": "a/en", "link": "https://t.me/x/5", "posted_at": "2026-10-15T01:00:03Z"},
                 {"channel": "telegram", "clip": "utility/photo/snapportlite/us_passport/en", "link": "https://t.me/x/6",
                  "posted_at": "2026-10-15T05:10:40Z"},
                 {"channel": "instagram", "clip": "utility/photo/snapportlite/us_passport/en", "link": "https://ig/p/1",
                  "posted_at": "2026-10-15T05:11:10Z"}]
        md = P.build_section({"clips": {}, "schedule": []}, posts, {}, dt.datetime(2026, 10, 15, 6, tzinfo=dt.timezone.utc))
        self.assertIn("| 已發出 | 1 則 |", md)
        import own_posts
        hit = own_posts.Catalog({}, posts, {}).resolve("instagram", {"permalink": "https://ig/p/1"})
        self.assertEqual((hit["app"], hit["locale"], hit["kind"]), ("snapportlite", "en", "utility"))
        self.assertIn("| 每日實用卡 | 已發 2 則 · 最新 10/15 證件照尺寸 [TG](https://t.me/x/6) [IG](https://ig/p/1) |", md)


class NewTypesTest(unittest.TestCase):
    """Letter / count / bedtime / ledger / chore cards (Lumi Letters, Lumi Math, Lumi Mission, MoneyTag, DoneStamp)."""
    NEW = ("letter", "count", "bedtime", "ledger", "chore", "checklist")

    def test_each_list_covers_two_weeks_with_complete_copy(self):
        data = U.load()
        for kind in self.NEW:
            items = data[U.LISTS[kind]]
            self.assertGreaterEqual(len(items), 14, kind)  # two weeks of this type without a repeat
            self.assertEqual(len({x["id"] for x in items}), len(items), kind)
        locs = set(U.ALL4)
        for x in data["letters"]:
            self.assertEqual(len(x["letter"]), 1)
            self.assertEqual(set(x["meaning"]), locs)
        self.assertEqual("".join(x["letter"] for x in data["letters"]), "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        for x in data["counting"]:
            self.assertTrue(1 <= x["n"] <= 20)
            say = data["count_things"][x["thing"]]
            self.assertEqual(set(say), locs)
            for loc in ("zh-Hant", "ja", "ko"):
                self.assertIn("{n}", say[loc])
        for x in data["bedtime"]:
            self.assertEqual(set(x["theme"]), locs)
            self.assertEqual(len(x["steps"]), 5)
            self.assertEqual(len(set(x["steps"])), 5)
            for st in x["steps"]:
                self.assertEqual(set(data["bedtime_steps"][st]), locs)
        for x in data["ledger"]:
            self.assertEqual(set(x["project"]), locs)
            for e in x["income"] + x["expenses"]:
                self.assertEqual(set(e["label"]), locs)
                self.assertIsInstance(e["amount"], int)
                self.assertGreater(e["amount"], 0)
            self.assertGreaterEqual(U.ledger_net(x), 0)
        for x in data["checklists"]:  # Mochi: a title, exactly four tasks and a tip in every locale
            for field in ("title", "items", "tip"):
                self.assertEqual(set(x[field]), locs, (x["id"], field))
            for loc in locs:
                self.assertEqual(len(x["items"][loc]), 4, (x["id"], loc))
        hedge = {"zh-Hant": "建議", "en": "Suggested", "ja": "目安", "ko": "권장"}
        for x in data["chores"]:
            self.assertEqual(set(x["task"]), locs)
            for loc, word in hedge.items():  # intervals are always worded as a suggestion
                self.assertIn(word, x["every"][loc], (x["id"], loc))

    def test_ledger_rows_add_up(self):
        data = U.load()
        for x in data["ledger"]:
            card = {"type": "ledger", "item": x, "locale": "en", "app": "moneytag", "key": "k"}
            _, _, body = U.lines(card)
            self.assertEqual(len(body), len(x["income"]) + len(x["expenses"]) + 1)
            self.assertTrue(body[-1].endswith(U.money(U.ledger_net(x))))
        trip = next(x for x in data["ledger"] if x["id"] == "trip")
        self.assertEqual(U.ledger_net(trip), 20000 - 9600 - 4200 - 5100)

    def test_count_lines_follow_the_number(self):
        self.assertEqual(U.count_lines(3, "en"), (None, "Hold up 3 on one hand"))
        self.assertEqual(U.count_lines(7, "en")[0], "5 + 2 = 7")
        self.assertEqual(U.count_lines(10, "zh-Hant")[0], "5 + 5 = 10")
        self.assertEqual(U.count_lines(13, "ko")[0], "10 + 3 = 13")
        self.assertEqual(U.count_lines(20, "ja")[0], "10 + 10 = 20")
        c = {"type": "count", "item": U._resolve("count", {"id": "x", "n": 1, "thing": "star"}, U.load()),
             "locale": "en", "app": "lumimath", "key": "k"}
        self.assertEqual(U.lines(c)[2][0], "1 star")

    def test_captions_name_the_localized_app_and_carry_no_price_words(self):
        import re
        banned = re.compile(r"\bfree\b|\bpro\b|免費|無料|무료|\$|NT\$|￥|¥|₩|price|價格|価格|가격", re.I)
        data = U.load()
        for i in range(len(U.TYPES) * 26):
            day = DAY0 + dt.timedelta(days=i)
            c = U.pick(day, data)
            if c["type"] not in self.NEW:
                continue
            text = U.caption(c, day)
            self.assertIn(U.app_name(c), text)
            self.assertIsNone(banned.search(text), text)
            self.assertEqual(U.qa_problems({"caption": text}, c, "threads", online=False), [], text)
        _u = U.store_url(U.pick(DAY0 + dt.timedelta(days=7)), "th")
        self.assertIn("ct=" + DL.app_campaign("threads", DL.app_store_id(_u)) + "&", _u)
        self.assertTrue(U.store_url(U.pick(DAY0 + dt.timedelta(days=6)), "tg").startswith(
            "https://apps.apple.com/tw/app/id6801956402?"))
        for app in U.APPS:
            for ch in ("tg", "th", "ig", "qa"):
                self.assertLessEqual(len(f"ut_{app}_{ch}"), 40)

    @unittest.skipUnless(Path(U.cd.FONT).exists(), "CJK font not installed")
    def test_pitch_lines_fit_one_line_under_the_store_pill(self):
        from PIL import Image, ImageDraw, ImageFont
        draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        for app, a in U.APPS.items():
            for loc, text in a["pitch"].items():
                font = ImageFont.truetype(U.cd.FONT, U.cd.MIN_TEXT, index=U.cd.FONT_INDEX.get(loc, 0))
                self.assertLessEqual(draw.textlength(text, font=font), 1080 - 120, (app, loc))

    @unittest.skipUnless(Path(U.cd.FONT).exists(), "CJK font not installed")
    def test_every_new_card_in_every_locale_passes_the_qa_gate(self):
        data = U.load()
        todo = {(t, loc) for t in self.NEW for loc in U.LOCALES[t]}
        done = 0
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(len(U.TYPES) * 14 * 4):  # two weeks of each type, each locale at least once
                day = DAY0 + dt.timedelta(days=i)
                c = U.pick(day, data)
                if c["type"] not in self.NEW:
                    continue
                out = Path(tmp) / f"n{i}.jpg"
                meta = U.make(out, day, data)
                card = U.card_from_meta(meta, data)
                for ch in ("telegram", "instagram", "threads"):
                    self.assertEqual(U.qa_problems(meta, card, ch, image=out, online=False), [], f"{meta['key']} {ch}")
                todo.discard((c["type"], c["locale"]))
                done += 1
        self.assertEqual(todo, set())
        self.assertGreaterEqual(done, 5 * 14)


class DownloadLinkTest(unittest.TestCase):
    """Every utility card post carries the app's direct download link (owner rule 2026-10-17)."""

    def meta(self, card):
        return {"type": card["type"], "item": card["item"]["id"], "locale": card["locale"], "app": card["app"],
                "key": card["key"], "caption": "Head\nBody"}

    def test_instagram_and_telegram_texts_hold_the_full_urls(self):
        card = U.pick(DAY0)   # Aim990: on Android
        text = U.telegram_text(self.meta(card), card)
        store, play = U.download_urls(card, "telegram")
        self.assertIn(store, text)
        self.assertIn("ct=" + DL.app_campaign("telegram", DL.app_store_id(store)) + "&", store)
        self.assertTrue(play and play in text)
        # Instagram (owner 2026-10-17): no URL; the profile-link line and the brand hashtag instead.
        ig = U.instagram_text(self.meta(card), card)
        self.assertNotIn("https://", ig)
        self.assertIn(U.cd.DL.instagram_cta_line(card["locale"]), ig)
        self.assertEqual(ig.splitlines()[-1].split()[0], "#Aim990")
        self.assertEqual([], U.cd.DL.instagram_problems(ig, U.app_name(card), locale=card["locale"]))

    def test_qa_refuses_a_text_without_the_link_and_passes_the_real_one(self):
        import post_qa
        card = U.pick(DAY0)
        for channel, missing in (("instagram", "profile-link line"), ("telegram", "download link")):
            bare = post_qa.card_problems("Head\nBody\nLink in bio", card["locale"], channel, store_url=U.store_url(card, "qa"),
                                         name=U.app_name(card), online=False)
            self.assertTrue(any(missing in p for p in bare), channel)
            real = U.qa_problems(self.meta(card), card, channel, online=False)
            self.assertFalse([p for p in real if "download link" in p or "profile-link" in p or "brand hashtag" in p
                              or "URL" in p], (channel, real))

    def test_send_calls_never_send_a_text_without_the_link(self):
        card = U.pick(DAY0)
        sent = {}
        with mock.patch.dict(os.environ, {"IG_ACCESS_TOKEN": "t"}), mock.patch.object(U.cd, "_get", return_value={"user_id": "u"}), \
                mock.patch.object(U.cd.time, "sleep"), \
                mock.patch.object(U.cd, "_post", side_effect=lambda url, f, timeout=60: sent.update(f) or {"id": "m"}), \
                mock.patch.object(U, "_permalink", return_value=""):
            app = (U.app_name(card), card["locale"], U.APPS[card["app"]]["id"])
            U.cd.instagram_image("https://x/card.jpg", "bare text", app=app)
            # Instagram (owner 2026-10-17): the send call adds the profile-link line and the brand hashtag, no URL.
            self.assertEqual([], U.cd.DL.instagram_problems(sent["caption"], app[0], locale=app[1]))
            self.assertNotIn("https://", sent["caption"])
            sent.clear()
            for bad in ({"app": app, "text": "bare text https://apps.apple.com/app/id1"},   # a URL never goes out
                        {"app": None, "text": "bare text"}):                              # nor an unchecked text
                with self.assertRaises(U.cd.DL.MissingDownloadLink):
                    U.cd.instagram_image("https://x/card.jpg", bad["text"], app=bad["app"])
            self.assertEqual(sent, {}, "nothing is sent when the text cannot be made right")

    def test_threads_link_reply_is_retried_and_a_missing_one_is_flagged(self):
        card = U.pick(DAY0)
        calls = []

        def post(url, fields, timeout=60):
            calls.append(fields)
            if fields.get("reply_to_id") and len([c for c in calls if c.get("reply_to_id")]) < 3:
                raise RuntimeError("HTTP 500")
            return {"id": f"id{len(calls)}"}

        links = U.link_lines(card, "threads")
        with mock.patch.dict(os.environ, {"THREADS_TOKEN": "t", "THREADS_USER_ID": "u"}), mock.patch.object(U.cd, "_get", return_value={"id": "u"}), \
                mock.patch.object(U.cd, "_post", side_effect=post), mock.patch.object(U.cd.time, "sleep"), \
                mock.patch("threads_series.has_room", return_value=True):
            U.cd.LINK_FAILURES.clear()
            U.cd.threads_image("https://x/card.jpg", "Head", links, label="utility")
            self.assertEqual(U.cd.LINK_FAILURES, [])
            self.assertEqual(len([c for c in calls if c.get("reply_to_id")]), 3)
            _t = [c for c in calls if c.get("reply_to_id")][-1]["text"]
            self.assertIn("ct=" + DL.app_campaign("threads", DL.app_store_id(_t)) + "&", _t)
            calls.clear()
            out = io.StringIO()   # the refusal prints a ::error:: line; the daily workflow runs this test too (-q, no -b)
            with mock.patch.object(U.cd, "_post", side_effect=lambda url, f, timeout=60: (_ for _ in ()).throw(RuntimeError("x")) if f.get("reply_to_id") else {"id": "i"}), \
                    contextlib.redirect_stdout(out):
                U.cd.threads_image("https://x/card.jpg", "Head", links, label="utility")
            self.assertIn("::error::", out.getvalue())
        self.assertEqual(U.cd.LINK_FAILURES, ["i"])
        U.cd.LINK_FAILURES.clear()


@unittest.skipUnless(Path(U.cd.FONT).exists(), "CJK font not installed")
class SearchTest(unittest.TestCase):
    def test_instagram_card_gets_alt_text_and_keyword_tags(self):
        import search_caption as SC
        sent = []
        card = U.pick(DAY0)
        seo = {"seo": {card["app"]: {card["locale"]: {"tags": ["#kw1", "#kw2"], "keyline": "search phrase"}}}}
        with mock.patch.dict(os.environ, {"IG_ACCESS_TOKEN": "t"}), mock.patch.object(SC, "_feed", return_value=seo), \
                mock.patch.object(U.cd, "_get", return_value={"user_id": "u"}), mock.patch.object(U.cd.time, "sleep"), \
                mock.patch.object(U.cd, "_post", side_effect=lambda url, f, timeout=60: sent.append(f) or {"id": "m"}), \
                mock.patch.object(U, "_permalink", return_value="https://instagram.com/p/x"):
            U.post_instagram("https://x/card.jpg", {"caption": "Head\nBody"}, card)
        self.assertIn("search phrase", sent[0]["alt_text"])
        self.assertTrue(sent[0]["caption"].endswith("#kw1 #kw2"))


class MakeTest(unittest.TestCase):
    def test_every_type_draws_a_card_with_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(len(U.TYPES)):
                out = Path(tmp) / f"c{i}.jpg"
                meta = U.make(out, DAY0 + dt.timedelta(days=i))
                self.assertTrue(out.exists())
                self.assertEqual(json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["key"], meta["key"])
                self.assertEqual(U.card_from_meta(meta)["item"]["id"], meta["item"])


class LegibilityTest(unittest.TestCase):
    """Card text keeps WCAG AA contrast and a phone-readable size (utility and countdown cards)."""

    def palettes(self):
        cd = U.cd
        return [a["colors"] for a in U.APPS.values()] + [e["colors"] for e in cd.EVENTS]

    def test_white_text_reaches_aa_on_every_gradient_row_and_the_footer(self):
        cd = U.cd
        for top, bottom, accent in ((U._rgb(c) for c in p) for p in self.palettes()):
            for k in (0, 0.25, 0.5, 0.75, 1):
                row = cd.legible(tuple(top[i] + (bottom[i] - top[i]) * k for i in range(3)))
                self.assertGreaterEqual(cd.contrast(cd.WHITE, row), cd.AA, (top, bottom, k))
                if k <= 0.35:  # accent text (headline, count, meaning) only sits in the top third
                    self.assertGreaterEqual(cd.contrast(accent, row), 3.0, (accent, row))  # large text
            self.assertGreaterEqual(cd.contrast(cd.WHITE, cd.legible(bottom, cd.WHITE, 7.0)), 7.0)
            pill_ink = top if cd.contrast(top, cd.WHITE) >= cd.AA else cd.legible(top)
            self.assertGreaterEqual(cd.contrast(pill_ink, cd.WHITE), cd.AA)  # store line on the white pill

    def test_the_old_pink_gradient_failed_and_is_now_darkened(self):
        cd = U.cd
        pink = U._rgb("#e58fb6")  # Lumi注音星球 bottom colour: white on it was ~2.4:1
        self.assertLess(cd.contrast(cd.WHITE, pink), cd.AA)
        self.assertGreaterEqual(cd.contrast(cd.WHITE, cd.legible(pink)), cd.AA)

    def test_long_lines_wrap_at_punctuation_instead_of_shrinking(self):
        from PIL import Image, ImageDraw, ImageFont
        cd = U.cd
        draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        font = lambda s: ImageFont.truetype(cd.FONT, s, index=cd.FONT_INDEX["ja"])  # noqa: E731
        lines, size = cd.wrap(draw, U.TEXT["ja"]["check"], font, 36, 960)
        self.assertEqual(len(lines), 2)
        self.assertGreaterEqual(size, cd.MIN_TEXT)
        self.assertTrue(lines[0].endswith("。"))
        self.assertGreaterEqual(cd.MIN_TEXT, 34)

    def test_every_card_of_a_full_rotation_passes_the_qa_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(2 * len(U.TYPES)):
                day = DAY0 + dt.timedelta(days=i)
                out = Path(tmp) / f"c{i}.jpg"
                meta = U.make(out, day)
                card = U.card_from_meta(meta)
                for ch in ("telegram", "instagram", "threads"):
                    self.assertEqual(U.qa_problems(meta, card, ch, image=out, online=False), [], f"{meta['key']} {ch}")
            for d in ("2026-10-15", "2026-11-19", "2026-12-20", "2027-01-20", "2027-02-01"):
                out = Path(tmp) / f"cd{d}.jpg"
                meta = U.cd.make(out, dt.date.fromisoformat(d))
                e = next(x for x in U.cd.EVENTS if x["id"] == meta["event"])
                for ch in ("telegram", "instagram", "threads"):
                    self.assertEqual(U.cd.qa_problems(meta, e, ch, image=out, online=False), [], f"{d} {ch}")

    def test_a_missing_card_image_is_refused(self):
        meta = {"type": "word", "item": "invoice", "locale": "en", "app": "aim990", "key": "k",
                "caption": "Business English word of the day: invoice"}
        card = U.card_from_meta(meta)
        self.assertTrue(any("image" in p for p in U.qa_problems(meta, card, "telegram", image="/no/card.jpg", online=False)))


if __name__ == "__main__":
    unittest.main()
