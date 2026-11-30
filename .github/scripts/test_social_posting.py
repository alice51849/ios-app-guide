#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for the social posting automations."""

import os as _os_reserved
_os_reserved.environ["THREADS_RESERVED_WINDOWS"] = "off"  # threads_cap.RESERVED_UTC depends on the hour; these cases do not
import base64
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import devto_post
import download_links as DL
import portfolio_daily
import social_post_common as common
import telegram_post
import threads_post
import threads_cap
import trial_offer_gate


# pytest does not run unittest's module cleanups, so the module-wide patches below are undone in
# tearDownModule (unittest and pytest both call it); otherwise they leak into the test files run after this one
# in the same process (e.g. clip_source.fetch_clip stays the stand-in for test_clip_source.py).
_MODULE_PATCHES = []


def tearDownModule():
    while _MODULE_PATCHES:
        _MODULE_PATCHES.pop().__exit__(None, None, None)


def setUpModule():
    # threads_cap.py reads the account's 24-hour post count right before each top-level Threads post. These tests
    # are about other things, so the account has room here; test_threads_cap.py covers the cap itself. Entered
    # directly rather than with start(), so a test's mock.patch.stopall cannot undo it for the tests after it.
    room = mock.patch.object(threads_cap, "quota_usage", return_value=0)
    room.__enter__()
    _MODULE_PATCHES.append(room)
    # threads_post.main() gives the dates of the Mochi trial file to that trial (test_threads_mochi_trial.py); the
    # main() tests here run on the real clock, so they see no trial day and keep testing the usual paths.
    no_trial = mock.patch.object(threads_post, "load_trial", return_value={})
    no_trial.__enter__()
    _MODULE_PATCHES.append(no_trial)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


def http_error(status, body=b""):
    return urllib.error.HTTPError(
        "https://example.com/item",
        status,
        "error",
        {},
        io.BytesIO(body),
    )


def linkset_payload(*apps):
    root = {
        "anchor": f"{portfolio_daily.SITE_URL}/index.html",
        "item": [],
    }
    entries = [root]
    for slug, name, app_id in apps:
        guide_url = f"{portfolio_daily.SITE_URL}/guides/{slug}.html"
        root["item"].append(
            {
                "href": guide_url,
                "title*": [{"value": name, "language": "en"}],
            }
        )
        entries.append(
            {
                "anchor": guide_url,
                "related": [
                    {
                        "href": (
                            f"https://apps.apple.com/app/id{app_id}"
                            "?ct=iag_linkset"
                        )
                    }
                ],
            }
        )
    return {"linkset": entries}


class RotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(
            os.path.join(HERE, "telegram_posts.json"), encoding="utf-8"
        ) as pool_file:
            json.load(pool_file)
        cls.pool = telegram_post.load_pool()

    def _at(self, day, hour):
        return dt.datetime(2026, 1, 1, hour, tzinfo=dt.timezone.utc) + dt.timedelta(
            days=day
        )

    def test_every_route_completes_its_full_daily_cycle(self):
        routes = (
            (telegram_post.pick, 1, telegram_post.TZ_LANGS["asia"]),
            (telegram_post.pick, 9, telegram_post.TZ_LANGS["eu_me"]),
            (telegram_post.pick, 15, telegram_post.TZ_LANGS["americas"]),
            (threads_post.pick, 3, threads_post.TZ_LANGS["asia"]),
            (threads_post.pick, 7, threads_post.TZ_LANGS["eu_me2"]),
            (threads_post.pick, 14, threads_post.TZ_LANGS["west"]),
            (threads_post.pick, 19, threads_post.TZ_LANGS["americas"]),
        )
        expected_ids = {common.app_key(item) for item in self.pool}
        for picker, hour, languages in routes:
            with self.subTest(hour=hour, expected_size=len(expected_ids)):
                picks = [
                    picker(self.pool, self._at(day, hour))
                    for day in range(len(expected_ids))
                ]
                self.assertEqual(
                    expected_ids, {common.app_key(item) for item in picks}
                )
                for item in picks:
                    has_localized_copy = any(
                        common.app_key(candidate) == common.app_key(item)
                        and candidate.get("lang") in languages
                        for candidate in self.pool
                    )
                    if has_localized_copy:
                        self.assertIn(item["lang"], languages)

    def test_all_channels_choose_different_apps_on_the_same_day(self):
        for day in range(1000):
            picks = (
                telegram_post.pick(self.pool, self._at(day, 1)),
                threads_post.pick(self.pool, self._at(day, 3)),
                threads_post.pick(self.pool, self._at(day, 7)),
                telegram_post.pick(self.pool, self._at(day, 9)),
                threads_post.pick(self.pool, self._at(day, 14)),
                telegram_post.pick(self.pool, self._at(day, 15)),
                threads_post.pick(self.pool, self._at(day, 19)),
            )
            self.assertEqual(7, len({common.app_key(item) for item in picks}))

    def test_combined_channels_cover_every_app_in_minimum_days(self):
        expected = {common.app_key(item) for item in self.pool}
        routes = (
            (telegram_post.pick, 1),
            (threads_post.pick, 3),
            (threads_post.pick, 7),
            (telegram_post.pick, 9),
            (threads_post.pick, 14),
            (telegram_post.pick, 15),
            (threads_post.pick, 19),
        )
        days = (len(expected) + len(routes) - 1) // len(routes)
        observed = set()
        for day in range(days):
            observed.update(
                common.app_key(picker(self.pool, self._at(day, hour)))
                for picker, hour in routes
            )
        self.assertEqual(expected, observed)

    def test_all_market_eligible_locales_are_published_within_13_days(self):
        routes = (
            (telegram_post.pick, 1),
            (threads_post.pick, 3),
            (threads_post.pick, 7),
            (telegram_post.pick, 9),
            (threads_post.pick, 14),
            (telegram_post.pick, 15),
            (threads_post.pick, 19),
        )
        launch = dt.datetime.combine(
            common.FULL_LOCALE_SOCIAL_LAUNCH_DATE,
            dt.time(),
            tzinfo=dt.timezone.utc,
        )
        selected = []
        for day in range(common.FULL_LOCALE_SOCIAL_LAUNCH_DAYS):
            selected.extend(
                picker(
                    self.pool,
                    (launch + dt.timedelta(days=day)).replace(hour=hour),
                )
                for picker, hour in routes
            )
        app_ids = {str(item["app"]) for item in self.pool}
        eligible_locales = {
            locale
            for locale in common.OFFICIAL_SOCIAL_LOCALES
            if any(
                not telegram_post.market.is_unavailable(locale, app_id)
                for app_id in app_ids
            )
        }
        self.assertEqual(
            eligible_locales,
            {item["lang"] for item in selected},
        )
        self.assertTrue(
            all(
                item.get("source") == "publisher_intent_catalog"
                for item in selected
            )
        )

    def test_every_app_reaches_every_live_region_within_366_days(self):
        """每支 App 每年都要在每個區域被推到。

        原本的合約是「每個 App×語言組合 366 天內輪到」,那在目前規模已經
        數學上不可能:41 支 App × 25 個歐洲語言 = 1,025 組,而該區一天只有
        一個時段(366 次/年)。硬撐這個承諾的代價是把子彈平均灑在 ASC 顯示
        零曝光的語言上,主力市場反而每 2.8 年才輪到一次。

        現在的合約:每支 App 每年在每個區域都會出現(不餓死任何 App),而
        語言由 ASC 實證的主力市場加權(見 PREFERRED_LOCALE_WEIGHT),長尾
        語言仍在輪替中、只是頻率低。
        """
        routes = (
            (telegram_post.pick, 1),
            (threads_post.pick, 3),
            (threads_post.pick, 7),
            (telegram_post.pick, 9),
            (threads_post.pick, 14),
            (telegram_post.pick, 15),
            (threads_post.pick, 19),
        )
        launch = dt.datetime.combine(
            common.FULL_LOCALE_SOCIAL_LAUNCH_DATE,
            dt.time(),
            tzinfo=dt.timezone.utc,
        )
        locale_region = {
            locale: region
            for region, locales in common.REGION_LOCALES.items()
            for locale in locales
        }
        observed = set()
        for day in range(366):
            for picker, hour in routes:
                item = picker(
                    self.pool,
                    (launch + dt.timedelta(days=day)).replace(hour=hour),
                )
                if item.get("source") == "publisher_intent_catalog":
                    observed.add(
                        (str(item["app"]), locale_region[item["lang"]])
                    )
        expected = {
            (common.app_key(item), locale_region[item["lang"]])
            for item in self.pool
            if item.get("source") == "publisher_intent_catalog"
        }
        self.assertEqual(expected, observed)

    def test_long_tail_locales_stay_in_the_rotation(self):
        """加權不得把任何語言永久排除在輪替之外。"""
        for region, locales in common.REGION_LOCALES.items():
            items = [
                {"app_key": "lumibopomofo", "lang": locale}
                for locale in locales
            ]
            cycle = common._prioritized_locales(items, locales)
            with self.subTest(region=region):
                self.assertEqual(set(locales), set(cycle))

    def test_private_asc_signal_reorders_only_post_launch_locale_cycle(self):
        app_id = "7000000000"
        pool = [
            {
                "lang": locale,
                "app": app_id,
                "app_key": "alpha",
                "text": locale,
                "url": f"https://apps.apple.com/app/id{app_id}",
            }
            for locale in common.ASIA_LOCALES
        ]
        launch_day = (
            common.FULL_LOCALE_SOCIAL_LAUNCH_DATE - common.BASE_DATE
        ).days
        with mock.patch.object(
            common,
            "ASC_MARKET_LOCALES",
            {"alpha": ("ko", "ja")},
        ):
            launch_signal = common._copy_candidates(
                pool,
                "telegram:asia",
                launch_day,
                app_index=0,
                app_count=28,
            )[0]["lang"]
            post_launch_signal = [
                (
                    day,
                    common._copy_candidates(
                        pool,
                        "telegram:asia",
                        day,
                        app_index=0,
                        app_count=28,
                    )[0]["lang"],
                )
                for day in range(launch_day + 13, launch_day + 200)
            ]
        with mock.patch.object(common, "ASC_MARKET_LOCALES", {}):
            launch_default = common._copy_candidates(
                pool,
                "telegram:asia",
                launch_day,
                app_index=0,
                app_count=28,
            )[0]["lang"]
            changed = next(
                (
                    day,
                    locale,
                    common._copy_candidates(
                        pool,
                        "telegram:asia",
                        day,
                        app_index=0,
                        app_count=28,
                    )[0]["lang"],
                )
                for day, locale in post_launch_signal
                if locale == "ko"
                and common._copy_candidates(
                    pool,
                    "telegram:asia",
                    day,
                    app_index=0,
                    app_count=28,
                )[0]["lang"]
                != locale
            )
        self.assertEqual(launch_default, launch_signal)
        self.assertEqual("ko", changed[1])
        self.assertNotEqual(changed[1], changed[2])

    def test_uneven_copy_counts_cannot_bias_app_rotation(self):
        pool = []
        for app_index in range(7):
            app_id = str(7_000_000_000 + app_index)
            for copy_index in range(30 if app_index == 0 else 1):
                pool.append(
                    {
                        "lang": "en",
                        "app": app_id,
                        "text": f"app {app_index} copy {copy_index}",
                        "url": f"https://apps.apple.com/app/id{app_id}",
                    }
                )
        expected = {str(7_000_000_000 + index) for index in range(7)}
        for channel in common.CHANNEL_ORDER:
            picks = {
                common.app_key(
                    common.channel_candidates(
                        pool, channel, self._at(day, 15)
                    )[0]
                )
                for day in range(7)
            }
            self.assertEqual(expected, picks)


class FooterAndSelectionTests(unittest.TestCase):
    def test_private_asc_signal_is_validated_without_exposing_metrics(self):
        raw = json.dumps(
            {
                "version": 1,
                "generated_at": "2026-07-19T11:26:27+00:00",
                "valid_until": "2026-07-22",
                "app_count": 2,
                "apps": {
                    "alpha": {
                        "action": "SCALE",
                        "locales": ["zh-Hant", "en-US"],
                    },
                    "beta": {
                        "action": "DOWNLOAD_CONVERT",
                        "locales": [],
                    },
                },
            }
        )
        locales, actions = common._load_asc_growth_signals(
            raw,
            today=dt.date(2026, 7, 20),
        )
        self.assertEqual(
            {"alpha": ("zh-Hant", "en-US"), "beta": ()},
            locales,
        )
        self.assertEqual(
            {"alpha": "SCALE", "beta": "DOWNLOAD_CONVERT"},
            actions,
        )
        with mock.patch.dict(
            os.environ,
            {
                "ASC_GROWTH_SIGNALS_B64": base64.b64encode(
                    raw.encode("utf-8")
                ).decode("ascii")
            },
            clear=False,
        ):
            self.assertEqual(
                (locales, actions),
                common._load_asc_growth_signals(
                    today=dt.date(2026, 7, 20)
                ),
            )

    def test_expired_private_asc_signal_keeps_deterministic_rotation(self):
        warning = io.StringIO()
        raw = json.dumps(
            {
                "version": 1,
                "generated_at": "2026-07-15T00:00:00+00:00",
                "valid_until": "2026-07-18",
                "app_count": 0,
                "apps": {},
            }
        )
        with mock.patch.object(common.sys, "stderr", warning):
            locales, actions = common._load_asc_growth_signals(
                raw,
                today=dt.date(2026, 7, 20),
            )
        self.assertEqual(({}, {}), (locales, actions))
        self.assertIn("signals expired", warning.getvalue())

    def test_every_supported_language_has_its_own_footer(self):
        expected_languages = {
            "en",
            "zh-Hant",
            "zh-Hans",
            "ja",
            "ko",
            "ms",
            "de",
            "fr",
            "es",
            "pt-BR",
            "ru",
            "ar",
            "pl",
        }
        self.assertEqual(expected_languages, set(common.FOOTERS))
        self.assertEqual(len(common.FOOTERS), len(set(common.FOOTERS.values())))
        for lang in expected_languages:
            with self.subTest(lang=lang):
                item = {
                    "lang": lang,
                    "text": "Quality copy",
                    "app": "7000000000",
                    "url": "https://apps.apple.com/app/id7000000000",
                }
                footer = common.footer_for(lang)
                self.assertTrue(telegram_post.compose_text(item).endswith(footer))
                self.assertTrue(threads_post.compose_text(item).endswith(footer))
                if not lang.startswith("zh-"):
                    self.assertNotIn("獨立開發者", footer)
                    self.assertNotIn("買斷", footer)
                    self.assertNotIn("訂閱", footer)

    def test_social_ctas_keep_direct_low_cardinality_attribution(self):
        item = {
            "lang": "en",
            "text": "Quality copy",
            "app": "7000000000",
            "url": "https://apps.apple.com/app/id7000000000",
        }
        # one channel-level campaign per app and channel (download_links.coarse_campaign)
        for token, composer in (
            ("telegram", telegram_post.compose_text),
            ("threads", threads_post.compose_text),
        ):
            with self.subTest(token=token):
                text = composer(item)
                url = next(
                    part for part in text.split() if part.startswith("https://")
                )
                parsed = urllib.parse.urlsplit(url)
                query = urllib.parse.parse_qs(parsed.query)
                self.assertEqual("apps.apple.com", parsed.netloc)
                self.assertEqual("/app/id7000000000", parsed.path)
                self.assertEqual(["118326163"], query["pt"])
                self.assertEqual([DL.app_campaign(token, "7000000000")], query["ct"])
                self.assertEqual(["8"], query["mt"])

    def test_official_locale_partition_is_complete_and_disjoint(self):
        locales = (
            *common.ASIA_LOCALES,
            *common.EUROPE_MIDDLE_EAST_LOCALES,
            *common.AMERICAS_LOCALES,
        )
        self.assertEqual(50, len(locales))
        self.assertEqual(50, len(set(locales)))
        self.assertEqual(
            set(common.OFFICIAL_SOCIAL_LOCALES),
            set(locales),
        )

    def test_single_post_selection_does_not_probe_every_app_store_url(self):
        now = dt.datetime(2026, 1, 1, 1, tzinfo=dt.timezone.utc)
        pool = [
            {
                "lang": "zh-Hant",
                "app": str(7_000_000_000 + index),
                "text": f"post {index}",
                "url": f"https://apps.apple.com/app/id{7_000_000_000 + index}",
            }
            for index in range(8)
        ]
        expected = telegram_post.candidates(pool, now)[0]
        with mock.patch.object(
            urllib.request,
            "urlopen",
            side_effect=AssertionError("selection must not make HTTP requests"),
        ) as opener:
            selected = telegram_post.pick_postable(pool, now)
        self.assertEqual(
            common.item_key(expected),
            common.item_key(selected),
        )
        opener.assert_not_called()

    def test_dead_apps_preserve_unique_cross_channel_assignments(self):
        pool = [
            {
                "lang": "en",
                "app": str(7_000_000_000 + index),
                "text": f"post {index}",
                "url": f"https://apps.apple.com/app/id{7_000_000_000 + index}",
            }
            for index in range(9)
        ]
        live_pool = common.filter_reachable_pool(
            pool,
            validator=lambda url: not (
                url.endswith("7000000000") or url.endswith("7000000001")
            ),
        )
        picks = [
            common.channel_candidates(
                live_pool, channel, dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
            )[0]
            for channel in common.CHANNEL_ORDER
        ]
        self.assertEqual(7, len({common.app_key(item) for item in picks}))

    def test_url_validator_classifies_404_without_retry(self):
        opener = mock.Mock(side_effect=http_error(404))
        sleeper = mock.Mock()
        self.assertFalse(
            common.validate_url(
                "https://example.com/missing",
                opener=opener,
                sleeper=sleeper,
            )
        )
        self.assertEqual(1, opener.call_count)
        sleeper.assert_not_called()

    def test_threads_skips_overlong_copy_without_truncating(self):
        long_item = {
            "lang": "en",
            "app": "7000000000",
            "text": "x" * 500,
            "url": "https://apps.apple.com/app/id7000000000",
        }
        short_item = {
            "lang": "en",
            "app": "7000000001",
            "text": "Complete, polished copy.",
            "url": "https://apps.apple.com/app/id7000000001",
        }
        with (
            mock.patch.object(
                threads_post, "candidates", return_value=[long_item, short_item]
            ),
            mock.patch.object(
                urllib.request,
                "urlopen",
                side_effect=AssertionError(
                    "selection must not make HTTP requests"
                ),
            ) as opener,
        ):
            selected, text = threads_post.pick_postable([long_item, short_item])
        self.assertIs(selected, short_item)
        self.assertIn(short_item["text"], text)
        self.assertLessEqual(len(text), threads_post.MAX_POST_CHARS)
        opener.assert_not_called()


class RetryTests(unittest.TestCase):
    def test_transient_api_error_retries_at_most_three_times(self):
        opener = mock.Mock(
            side_effect=(
                urllib.error.URLError("temporary"),
                http_error(599, b"busy"),
                FakeResponse(b'{"ok": true}'),
            )
        )
        sleeper = mock.Mock()
        result = common.request_json(
            urllib.request.Request("https://example.com/api"),
            label="test API",
            timeout=1,
            opener=opener,
            sleeper=sleeper,
        )
        self.assertEqual({"ok": True}, result)
        self.assertEqual(3, opener.call_count)
        self.assertEqual([mock.call(1), mock.call(2)], sleeper.call_args_list)

    def test_transient_url_failure_is_not_treated_as_a_dead_link(self):
        opener = mock.Mock(side_effect=urllib.error.URLError("offline"))
        with self.assertRaisesRegex(common.RequestError, "after 3 attempts"):
            common.validate_url(
                "https://example.com/app",
                opener=opener,
                sleeper=mock.Mock(),
            )
        self.assertEqual(3, opener.call_count)

    def test_threads_platform_transient_marker_is_recognized(self):
        self.assertTrue(
            threads_post._threads_transient(
                400, '{"error":{"is_transient":true}}'
            )
        )

    def test_threads_image_post_uses_public_jpeg(self):
        image_url = (
            "https://open.cait518.cc/ios-app-guide/"
            "social/img/aim990-share.jpg"
        )
        with mock.patch.object(
            threads_post,
            "_post",
            side_effect=({"id": "container"}, {"id": "post"}),
        ) as post:
            result = threads_post.publish_post(
                "token",
                "user",
                "Buyer-intent copy",
                image_url=image_url,
                sleeper=mock.Mock(),
            )
        self.assertEqual("post", result)
        payload = post.call_args_list[0].args[1]
        self.assertEqual("IMAGE", payload["media_type"])
        self.assertEqual(image_url, payload["image_url"])
        self.assertEqual("Buyer-intent copy", payload["text"])

    def test_telegram_photo_uses_public_jpeg_and_caption(self):
        image_url = (
            "https://open.cait518.cc/ios-app-guide/"
            "social/img/aim990-share.jpg"
        )
        with mock.patch.object(
            telegram_post,
            "request_json",
            return_value={"ok": True, "result": {"message_id": 1}},
        ) as request:
            telegram_post._send_photo(
                "token",
                "chat",
                "Buyer-intent copy",
                image_url,
            )
        sent = urllib.parse.parse_qs(
            request.call_args.args[0].data.decode("utf-8")
        )
        self.assertIn("/sendPhoto", request.call_args.args[0].full_url)
        self.assertEqual([image_url], sent["photo"])
        self.assertEqual(["Buyer-intent copy"], sent["caption"])

    def test_telegram_local_photo_upload_uses_multipart_jpeg(self):
        with tempfile.TemporaryDirectory() as temporary:
            image_path = Path(temporary) / "aim990-share.jpg"
            image_path.write_bytes(b"verified-jpeg")
            with (
                mock.patch.object(
                    telegram_post.secrets,
                    "token_hex",
                    return_value="fixed",
                ),
                mock.patch.object(
                    telegram_post,
                    "request_json",
                    return_value={"ok": True, "result": {"message_id": 2}},
                ) as request,
            ):
                telegram_post._send_photo_file(
                    "token",
                    "chat",
                    "Buyer-intent copy",
                    image_path,
                )
        sent = request.call_args.args[0]
        self.assertIn("/sendPhoto", sent.full_url)
        self.assertEqual(
            "multipart/form-data; boundary=LumiTelegramfixed",
            sent.headers["Content-type"],
        )
        self.assertIn(b'name="chat_id"\r\n\r\nchat', sent.data)
        self.assertIn(b'name="caption"\r\n\r\nBuyer-intent copy', sent.data)
        self.assertIn(
            b'name="photo"; filename="aim990-share.jpg"',
            sent.data,
        )
        self.assertIn(b"Content-Type: image/jpeg", sent.data)
        self.assertIn(b"verified-jpeg", sent.data)

    def test_telegram_confirmed_remote_failure_uses_local_photo(self):
        item = {
            "image_url": (
                "https://open.cait518.cc/ios-app-guide/"
                "social/img/aim990-share.jpg"
            )
        }
        local_path = Path("/tmp/aim990-share.jpg")
        with (
            mock.patch.object(
                telegram_post,
                "_send_photo",
                side_effect=common.HTTPStatusError(
                    "Telegram sendPhoto",
                    400,
                ),
            ),
            mock.patch.object(
                telegram_post,
                "_local_image_path",
                return_value=local_path,
            ),
            mock.patch.object(
                telegram_post,
                "_send_photo_file",
                return_value={"ok": True, "result": {"message_id": 3}},
            ) as local_send,
            mock.patch.object(telegram_post, "_send_message") as text_send,
            mock.patch("sys.stderr", new_callable=io.StringIO),
        ):
            result = telegram_post._publish_item(
                "token",
                "chat",
                "Buyer-intent copy",
                item,
            )
        self.assertEqual(3, result["result"]["message_id"])
        local_send.assert_called_once_with(
            "token",
            "chat",
            "Buyer-intent copy",
            local_path,
        )
        text_send.assert_not_called()

    def test_telegram_confirmed_local_failure_falls_back_to_text(self):
        item = {
            "image_url": (
                "https://open.cait518.cc/ios-app-guide/"
                "social/img/aim990-share.jpg"
            )
        }
        with (
            mock.patch.object(
                telegram_post,
                "_send_photo",
                side_effect=common.HTTPStatusError(
                    "Telegram sendPhoto",
                    400,
                ),
            ),
            mock.patch.object(
                telegram_post,
                "_local_image_path",
                return_value=Path("/tmp/aim990-share.jpg"),
            ),
            mock.patch.object(
                telegram_post,
                "_send_photo_file",
                side_effect=common.HTTPStatusError(
                    "Telegram local sendPhoto",
                    400,
                ),
            ),
            mock.patch.object(
                telegram_post,
                "_send_message",
                return_value={"ok": True, "result": {"message_id": 4}},
            ) as text_send,
            mock.patch("sys.stderr", new_callable=io.StringIO),
        ):
            result = telegram_post._publish_item(
                "token",
                "chat",
                "Buyer-intent copy",
                item,
            )
        self.assertEqual(4, result["result"]["message_id"])
        text_send.assert_called_once_with(
            "token",
            "chat",
            "Buyer-intent copy",
        )

    def test_telegram_uncertain_local_failure_does_not_double_post(self):
        item = {
            "image_url": (
                "https://open.cait518.cc/ios-app-guide/"
                "social/img/aim990-share.jpg"
            )
        }
        with (
            mock.patch.object(
                telegram_post,
                "_send_photo",
                side_effect=common.HTTPStatusError(
                    "Telegram sendPhoto",
                    400,
                ),
            ),
            mock.patch.object(
                telegram_post,
                "_local_image_path",
                return_value=Path("/tmp/aim990-share.jpg"),
            ),
            mock.patch.object(
                telegram_post,
                "_send_photo_file",
                side_effect=common.RequestError("connection reset"),
            ),
            mock.patch.object(telegram_post, "_send_message") as text_send,
            mock.patch("sys.stderr", new_callable=io.StringIO),
        ):
            with self.assertRaisesRegex(
                common.RequestError,
                "connection reset",
            ):
                telegram_post._publish_item(
                    "token",
                    "chat",
                    "Buyer-intent copy",
                    item,
                )
        text_send.assert_not_called()


def lookup_payload(screenshots_by_app):
    """iTunes lookup shape; None means the listing has no screenshotUrls field."""
    results = []
    for app_id, count in screenshots_by_app.items():
        result = {
            "trackId": int(app_id),
            "ipadScreenshotUrls": [f"https://example.com/ipad{n}.png" for n in range(5)],
        }
        if count is not None:
            result["screenshotUrls"] = [
                f"https://example.com/{app_id}-{n}.png" for n in range(count)
            ]
        results.append(result)
    return json.dumps(
        {"resultCount": len(results), "results": results}
    ).encode("utf-8")


class TelegramPageReadyGateTests(unittest.TestCase):
    """hourstaglite-03: < 3 iPhone screenshots skips the App; Apple down fails open."""

    APPS = tuple(str(7_000_000_000 + index) for index in range(10))
    NOW = dt.datetime(2026, 10, 14, 1, 5, tzinfo=dt.timezone.utc)

    def setUp(self):
        super().setUp()
        # main() runs on the real calendar: keep the channel rotation holdout week from skipping the post.
        holdout = mock.patch.object(telegram_post.CR, "paused_notice", return_value=False)
        holdout.start()
        self.addCleanup(holdout.stop)

    def pool(self):
        return [
            {
                "app": app_id,
                "lang": locale,
                "text": f"Fixture {app_id} {locale}",
                "url": f"https://apps.apple.com/app/id{app_id}",
                "source": "publisher_intent_catalog",
            }
            for app_id in self.APPS
            for locale in common.OFFICIAL_SOCIAL_LOCALES
        ]

    def empty_ledger(self):
        return {"receipts": {}, "intents": {}}

    def test_only_listings_under_three_iphone_screenshots_are_skipped(self):
        apps = {
            "7000000001": 1,     # HoursTag Lite today: 1 iPhone + 1 iPad shot
            "7000000002": 0,
            "7000000003": 3,     # exactly the threshold is ready
            "7000000004": 6,
            "7000000005": None,  # field missing: unknown, never blocked
        }
        opener = mock.Mock(return_value=FakeResponse(lookup_payload(apps)))
        sleeper = mock.Mock()
        unready = telegram_post.page_unready_apps(
            [*apps, "7000000006", "not-an-id"], opener=opener, sleeper=sleeper,
        )
        self.assertEqual(frozenset({"7000000001", "7000000002"}), unready)
        self.assertEqual(1, opener.call_count)
        sleeper.assert_not_called()
        request = opener.call_args.args[0]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)
        self.assertEqual("GET", request.get_method())
        self.assertTrue(request.full_url.startswith(telegram_post.APPLE_LOOKUP_URL))
        self.assertEqual(
            [",".join(sorted([*apps, "7000000006"]))], query["id"]
        )
        self.assertEqual([telegram_post.PAGE_READY_STOREFRONT], query["country"])
        self.assertIn("Macintosh", request.get_header("User-agent"))

    def test_unreachable_or_refusing_lookup_fails_open_after_one_request(self):
        for failure in (
            urllib.error.URLError("offline"),
            TimeoutError("timed out"),
            http_error(403),
            http_error(429),
            http_error(503),
            FakeResponse(b"<html>not json</html>"),
            FakeResponse(b"[]"),
            FakeResponse(b'{"resultCount": 0}'),
        ):
            with self.subTest(failure=repr(failure)):
                opener = mock.Mock(side_effect=[failure])
                with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
                    unready = telegram_post.page_unready_apps(
                        self.APPS, opener=opener, sleeper=mock.Mock(),
                    )
                self.assertEqual(frozenset(), unready)
                self.assertEqual(1, opener.call_count)
                self.assertIn("fail open", stderr.getvalue())

    def test_batches_pause_two_seconds_and_stop_on_rate_limit(self):
        opener = mock.Mock(side_effect=[
            FakeResponse(lookup_payload({"7000000000": 1, "7000000001": 5})),
            http_error(429),
            AssertionError("must stop asking Apple after HTTP 429"),
        ])
        sleeper = mock.Mock()
        with (
            mock.patch.object(telegram_post, "PAGE_READY_BATCH", 2),
            mock.patch("sys.stderr", new_callable=io.StringIO),
        ):
            unready = telegram_post.page_unready_apps(
                self.APPS[:6], opener=opener, sleeper=sleeper,
            )
        # Known evidence from the first batch is kept; the unknown rest passes.
        self.assertEqual(frozenset({"7000000000"}), unready)
        self.assertEqual(2, opener.call_count)
        sleeper.assert_called_once_with(2)
        self.assertGreaterEqual(telegram_post.PAGE_READY_PAUSE_SECONDS, 2)

    def test_ready_apps_keep_exactly_the_same_slot_choice(self):
        pool = self.pool()
        for hour in telegram_post.SLOT_HOURS:
            now = self.NOW.replace(hour=hour)
            with self.subTest(hour=hour):
                baseline = telegram_post.choose_unpublished(
                    pool, self.empty_ledger(), now
                )
                gated = telegram_post.choose_unpublished(
                    pool, self.empty_ledger(), now, skip_apps=frozenset()
                )
                self.assertEqual(baseline, gated)

    def test_unready_app_is_never_chosen_and_next_ready_app_is(self):
        pool = self.pool()
        for hour in telegram_post.SLOT_HOURS:
            now = self.NOW.replace(hour=hour)
            zone = telegram_post._zone(hour)
            with self.subTest(hour=hour):
                baseline = telegram_post.choose_unpublished(
                    pool, self.empty_ledger(), now
                )
                skipped = frozenset({str(baseline["app"])})
                item = telegram_post.choose_unpublished(
                    pool, self.empty_ledger(), now, skip_apps=skipped
                )
                self.assertIsNotNone(item)
                self.assertNotIn(str(item["app"]), skipped)
                self.assertIn(item["lang"], telegram_post.TZ_LANGS[zone])
                self.assertIsNone(
                    telegram_post.choose_unpublished(
                        pool, self.empty_ledger(), now,
                        skip_apps=frozenset(self.APPS),
                    )
                )

    def test_taiwan_bopomofo_traffic_never_routes_to_pro(self):
        # lumibopomofopro-07: zh-Hant goes to the free-to-start Lite; Pro stays
        # eligible in every other locale (overseas / no in-app purchase).
        pro, lite = "6775773117", "6773017109"
        self.assertTrue(telegram_post.routed_away({"lang": "zh-Hant", "app": pro}))
        self.assertFalse(telegram_post.routed_away({"lang": "zh-Hant", "app": lite}))
        self.assertFalse(telegram_post.routed_away({"lang": "en-US", "app": pro}))
        pool = [
            {
                "app": app_id,
                "lang": locale,
                "text": f"Fixture {app_id} {locale}",
                "url": f"https://apps.apple.com/app/id{app_id}",
                "source": "publisher_intent_catalog",
            }
            for app_id in (*self.APPS, pro, lite)
            for locale in common.OFFICIAL_SOCIAL_LOCALES
        ]
        asia = self.NOW.replace(hour=1)
        only_pro = frozenset((*self.APPS, lite))
        chosen = []
        while True:
            item = telegram_post.choose_unpublished(
                pool, self.empty_ledger(), asia, skip_apps=only_pro
            )
            if item is None:
                break
            chosen.append((item["lang"], str(item["app"])))
            pool = [entry for entry in pool if entry is not item]
        self.assertTrue(chosen)  # Pro still posts in the other Asia locales.
        self.assertNotIn(("zh-Hant", pro), chosen)

    def test_publish_once_forwards_the_gate_to_candidate_selection(self):
        context = {
            "slot": "2026-10-14T01:00:00+00:00",
            "now": self.NOW,
        }
        with (
            mock.patch.object(
                telegram_post, "choose_unpublished", return_value=None
            ) as choose,
            mock.patch.object(telegram_post, "_publish_item") as send,
            mock.patch("sys.stdout", new_callable=io.StringIO),
        ):
            telegram_post.publish_once(
                [], self.empty_ledger(), mock.Mock(), context, "token",
                {"id": -1}, unready_apps=frozenset({"7000000001"}),
            )
        self.assertEqual(
            frozenset({"7000000001"}), choose.call_args.kwargs["skip_apps"]
        )
        send.assert_not_called()

    def test_daily_run_still_posts_when_apple_lookup_is_unreachable(self):
        pool = self.pool()
        cases = (
            (urllib.error.URLError("offline"), frozenset()),
            (http_error(429), frozenset()),
            (
                FakeResponse(lookup_payload({"7000000001": 1, "7000000002": 4})),
                frozenset({"7000000001"}),
            ),
        )
        for lookup, expected in cases:
            store = mock.Mock(spec=telegram_post.GitHubLedger)
            store.load.return_value = self.empty_ledger()
            with self.subTest(lookup=repr(lookup)):
                with (
                    mock.patch.dict(os.environ, {
                        "TELEGRAM_BOT_TOKEN": "fixture-token",
                        "TELEGRAM_CHAT_ID": "@fixture",
                        "GITHUB_TOKEN": "fixture-github",
                    }),
                    mock.patch.object(
                        telegram_post, "production_context",
                        return_value={"source_sha": "1" * 40},
                    ),
                    mock.patch.object(telegram_post, "load_pool", return_value=pool),
                    mock.patch.object(
                        telegram_post, "GitHubLedger", return_value=store
                    ),
                    mock.patch.object(
                        telegram_post, "read_native_chat", return_value={"id": -1}
                    ),
                    mock.patch.object(telegram_post, "reconcile_pending"),
                    mock.patch.object(telegram_post, "publish_once") as publish,
                    mock.patch.object(
                        urllib.request, "urlopen", side_effect=[lookup]
                    ) as opener,
                    mock.patch("sys.stdout", new_callable=io.StringIO),
                    mock.patch("sys.stderr", new_callable=io.StringIO),
                ):
                    self.assertEqual(0, telegram_post.main([]))
                self.assertEqual(1, opener.call_count)
                publish.assert_called_once()
                # page-ready skips plus the committed hold_apps (JellyDay until the coordinator lifts it)
                self.assertEqual(
                    set(expected) | set(telegram_post.held_apps()),
                    set(publish.call_args.kwargs["unready_apps"]),
                )
                self.assertIn("6835673714", publish.call_args.kwargs["unready_apps"])


class DailyPortfolioCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.apps = portfolio_daily.load_public_apps()

    def test_telegram_spotlight_rotates_reviewed_posts_without_duplicate_digest_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self.apps[0]
            other = self.apps[1]
            Path(tmp, "app-posts.json").write_text(json.dumps({"posts": [
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "spot_a", "text": "故事 A"},
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "spot_b", "text": "故事 B"},
                {"app_id": other.app_id, "lang": "ja", "ct": "spot_c", "text": "日本語"},
                {"app_id": "1", "lang": "zh-Hant", "ct": "spot_d", "text": "下架 App"},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "x", "text": "含連結 https://example.com"},
            ]}), encoding="utf-8")
            posts = portfolio_daily.load_spotlight_posts(self.apps, tmp)
            self.assertEqual(["故事 A", "故事 B"], [post["text"] for post in posts])
            day = dt.date(2026, 10, 14)
            block = portfolio_daily.spotlight_block(self.apps, day, tmp)
            expected = posts[day.toordinal() % 2]
            self.assertIn(expected["text"], block)
            self.assertNotIn("https://", block)
            with mock.patch.object(portfolio_daily, "GROWTH_DIR", Path(tmp)):
                messages = portfolio_daily.telegram_messages(self.apps, today=day)
            portfolio_daily.validate_coverage("telegram", self.apps, messages)
            self.assertIn("🔦 今日焦點", messages[0].text)
            self.assertTrue(all("今日焦點" not in m.text for m in messages[1:]))
            self.assertTrue(all(len(m.text) <= portfolio_daily.TELEGRAM_LIMIT for m in messages))

    def test_telegram_spotlight_prefers_focus_app_until_its_window_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self.apps[0]
            other = self.apps[1]
            Path(tmp, "app-posts.json").write_text(json.dumps({"posts": [
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "spot_a", "text": "故事 A"},
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "spot_b", "text": "衝榜 B1"},
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "spot_c", "text": "衝榜 B2"},
            ]}), encoding="utf-8")
            Path(tmp, "focus.json").write_text(json.dumps({"apps": [
                {"app_id": other.app_id, "spotlight_until": "2026-10-27"},
            ]}), encoding="utf-8")
            for offset in range(4):
                day = dt.date(2026, 10, 14) + dt.timedelta(days=offset)
                self.assertIn("衝榜 B", portfolio_daily.spotlight_block(self.apps, day, tmp))
            skipped = portfolio_daily.spotlight_block(
                self.apps, dt.date(2026, 10, 14), tmp, skip_apps=frozenset({other.app_id}))
            self.assertIn("故事 A", skipped)
            self.assertEqual("", portfolio_daily.spotlight_block(
                self.apps, dt.date(2026, 10, 14), tmp,
                skip_apps=frozenset({app.app_id, other.app_id})))
            after = portfolio_daily.spotlight_block(self.apps, dt.date(2026, 10, 28), tmp)
            self.assertTrue("故事 A" in after or "衝榜 B" in after)
            self.assertEqual(set(), portfolio_daily.spotlight_focus_ids(dt.date(2026, 10, 28), tmp))

    def _write_spotlight_posts(self, tmp, posts):
        Path(tmp, "app-posts.json").write_text(
            json.dumps({"posts": posts}, ensure_ascii=False), encoding="utf-8")

    def test_spotlight_skips_trial_phrase_and_hold_posts_with_receipts(self):
        # Rule 4.4 (yi_review 11-29 題二 2): phrase catalogue + structured hold, skip and go on.
        app, other = self.apps[0], self.apps[1]
        with tempfile.TemporaryDirectory() as tmp:
            self._write_spotlight_posts(tmp, [
                # 免費版 / 體驗 on their own are not trial phrases.
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "ok_a", "text": "故事 A：免費版就能記帳，體驗很順。"},
                {"app_id": other.app_id, "app": "x", "lang": "zh-Hant", "ct": "trial_b", "text": "想先免費試，可以從 Lite 開始。"},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "hold_c", "text": "故事 C", "hold": True},
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "hold_d", "text": "故事 D", "hold": "等改稿"},
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "ok_e", "text": "故事 E", "hold": False},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "base_f", "text": "故事 F。可以先用免費版試試，喜歡再一次買斷。"},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "trial_g", "text": "免費下載，App 內完整試用 24 小時。"},
            ])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                posts = portfolio_daily.load_spotlight_posts(self.apps, tmp)
            self.assertEqual(["故事 A：免費版就能記帳，體驗很順。", "故事 E"], [post["text"] for post in posts])
            receipts = [line for line in out.getvalue().splitlines() if line.startswith("spotlight-skip: ")]
            self.assertEqual(5, len(receipts))
            self.assertIn('posts[1] app=x', receipts[0])
            self.assertIn('ct=trial_b', receipts[0])
            self.assertIn('reason=trial_phrase match="免費試"', receipts[0])
            self.assertIn('reason=hold hold="true"', receipts[1])
            self.assertIn('reason=hold hold="等改稿"', receipts[2])
            self.assertIn('ct=base_f', receipts[3])
            self.assertIn("reason=trial_phrase", receipts[3])
            self.assertIn('reason=trial_phrase match="試用"', receipts[4])
            self.assertIn("text_sha256=" + trial_offer_gate.text_sha256("想先免費試，可以從 Lite 開始。"), receipts[0])
            blocked = ("免費試", "故事 C", "故事 D", "故事 F", "試用")
            with contextlib.redirect_stdout(io.StringIO()):
                for offset in range(6):
                    block = portfolio_daily.spotlight_block(
                        self.apps, dt.date(2026, 11, 29) + dt.timedelta(days=offset), tmp)
                    self.assertIn("🔦 今日焦點", block)
                    self.assertFalse(any(word in block for word in blocked), block)

    def test_spotlight_allow_list_lets_a_reviewed_text_through_but_never_a_hold(self):
        app = self.apps[0]
        reviewed = "想先試再買，同名免費版可以先玩。"
        with tempfile.TemporaryDirectory() as tmp:
            self._write_spotlight_posts(tmp, [
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "a", "text": reviewed},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "b", "text": reviewed + "（改過）"},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "c", "text": "故事 C", "hold": "暫緩"},
            ])
            Path(tmp, portfolio_daily.TRIAL_ALLOW_FILE).write_text(json.dumps({"allow": [
                {"text_sha256": trial_offer_gate.text_sha256(reviewed), "ct": "a", "match": "先試",
                 "review": "test", "added": "2026-11-29"},
                {"text_sha256": trial_offer_gate.text_sha256("故事 C"), "ct": "c",
                 "review": "test", "added": "2026-11-29"},
            ]}), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                posts = portfolio_daily.load_spotlight_posts(self.apps, tmp)
            self.assertEqual([reviewed], [post["text"] for post in posts])
            self.assertIn("spotlight-allow: ", out.getvalue())
            self.assertIn('ct=b', out.getvalue())
            self.assertIn('reason=hold hold="暫緩"', out.getvalue())
            # A broken allow-list never stops the digest; the phrase check stays on.
            Path(tmp, portfolio_daily.TRIAL_ALLOW_FILE).write_text("{not json", encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual([], portfolio_daily.load_spotlight_posts(self.apps, tmp))
            self.assertIn("::warning::trial-offer allow-list unreadable", out.getvalue())

    def test_spotlight_allow_list_ignores_rows_without_a_hash_review_and_date(self):
        app = self.apps[0]
        text = "想先試再買，同名免費版可以先玩。"
        digest = trial_offer_gate.text_sha256(text)
        bad_rows = (
            {"text_sha256": digest},
            {"text_sha256": digest, "review": "test"},
            {"text_sha256": digest, "added": "2026-11-29"},
            {"text_sha256": digest, "review": " ", "added": "2026-11-29"},
            {"text_sha256": digest.upper(), "review": "test", "added": "2026-11-29"},
            {"text_sha256": digest[:63], "review": "test", "added": "2026-11-29"},
            "not a row",
        )
        with tempfile.TemporaryDirectory() as tmp:
            self._write_spotlight_posts(tmp, [
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "a", "text": text},
            ])
            for row in bad_rows:
                Path(tmp, portfolio_daily.TRIAL_ALLOW_FILE).write_text(
                    json.dumps({"allow": [row]}), encoding="utf-8")
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual([], portfolio_daily.load_spotlight_posts(self.apps, tmp), row)
                self.assertIn("::warning::trial-offer allow-list row 0 ignored", out.getvalue())
                self.assertIn("reason=trial_phrase", out.getvalue())
                self.assertNotIn("spotlight-allow: ", out.getvalue())

    def test_spotlight_checks_the_fifty_languages_source_and_copies_across_sources(self):
        app, other = self.apps[0], self.apps[1]
        held = "故事 H：兩個來源同一句。"
        with tempfile.TemporaryDirectory() as tmp:
            # fifty-languages-campaign.json is read first: its trial post and its held copy stay out,
            # and the unheld copy of the same text in app-posts.json does not slip through.
            Path(tmp, "fifty-languages-campaign.json").write_text(json.dumps({"posts": [
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "fifty_trial", "text": "Try it free，喜歡再買。"},
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "fifty_hold", "text": held, "hold": "等改稿"},
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "fifty_ok", "text": "故事 F"},
            ]}, ensure_ascii=False), encoding="utf-8")
            self._write_spotlight_posts(tmp, [
                {"app_id": other.app_id, "lang": "zh-Hant", "ct": "copy", "text": held},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "ok_a", "text": "故事 A"},
            ])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                posts = portfolio_daily.load_spotlight_posts(self.apps, tmp)
            self.assertEqual(["故事 F", "故事 A"], [post["text"] for post in posts])
            receipts = [line for line in out.getvalue().splitlines() if line.startswith("spotlight-skip: ")]
            self.assertEqual(2, len(receipts))
            self.assertIn("source=fifty-languages-campaign.json posts[0]", receipts[0])
            self.assertIn('reason=trial_phrase match="try it free"', receipts[0])
            self.assertIn("source=fifty-languages-campaign.json posts[1]", receipts[1])
            self.assertIn('reason=hold hold="等改稿"', receipts[1])

    def test_spotlight_unreadable_catalogue_skips_only_the_spotlight(self):
        app = self.apps[0]
        with tempfile.TemporaryDirectory() as tmp:
            self._write_spotlight_posts(tmp, [
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "a", "text": "故事 A"},
            ])
            broken = Path(tmp, "broken_phrases.json")
            broken.write_text("{not json", encoding="utf-8")
            for path in (Path(tmp, "missing_phrases.json"), broken):
                out = io.StringIO()
                with (
                    contextlib.redirect_stdout(out),
                    mock.patch.object(trial_offer_gate, "CATALOGUE_PATH", path),
                    mock.patch.object(portfolio_daily, "GROWTH_DIR", Path(tmp)),
                ):
                    self.assertEqual([], portfolio_daily.load_spotlight_posts(self.apps, tmp))
                    messages = portfolio_daily.telegram_messages(self.apps, today=dt.date(2026, 11, 29))
                self.assertIn("::warning::trial-offer catalogue unreadable", out.getvalue())
                self.assertIn("::warning::spotlight-none", out.getvalue())
                portfolio_daily.validate_coverage("telegram", self.apps, messages)
                self.assertTrue(all("今日焦點" not in m.text for m in messages))
            # The committed copy still loads (the cache never keeps a failure).
            self.assertIsNone(trial_offer_gate.trial_offer_match("zh-Hant", "故事 A"))

    def test_spotlight_all_blocked_is_reported_and_the_digest_still_covers_every_app(self):
        app = self.apps[0]
        with tempfile.TemporaryDirectory() as tmp:
            self._write_spotlight_posts(tmp, [
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "a", "text": "Free trial 24 小時。"},
                {"app_id": app.app_id, "lang": "zh-Hant", "ct": "b", "text": "故事 B", "hold": True},
            ])
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(portfolio_daily, "GROWTH_DIR", Path(tmp)):
                self.assertEqual("", portfolio_daily.spotlight_block(self.apps, dt.date(2026, 11, 29), tmp))
                messages = portfolio_daily.telegram_messages(self.apps, today=dt.date(2026, 11, 29))
            self.assertIn("::warning::spotlight-none: no 今日焦點 post left (2 skipped", out.getvalue())
            portfolio_daily.validate_coverage("telegram", self.apps, messages)
            self.assertTrue(all("今日焦點" not in m.text for m in messages))

    def test_trial_offer_catalogue_copy_matches_its_recorded_source(self):
        document = trial_offer_gate.load_document()
        source = document["_source"]
        self.assertEqual("alice51849/threads-autopilot", source["repo"])
        self.assertRegex(source["commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(source["sha256"], r"^[0-9a-f]{64}$")
        # Hand edits or a partial re-sync show here; trial_offer_gate.py --check-source compares with the source.
        self.assertEqual(source["fields_sha256"], trial_offer_gate.fields_sha256(document))
        self.assertIn("zh-Hant", document["locales"])

    def test_trial_offer_match_is_phrase_based_like_natural_cta(self):
        match = trial_offer_gate.trial_offer_match
        for locale, text in (
            ("zh-Hant", "免費版最多 3 個項目，累計 5 分鐘。"),
            ("zh-Hant", "老實說，免費只有累計 5 分鐘體驗。"),
            ("zh-Hant", "免費下載，解鎖是一次買斷。"),
            ("en-US", "No country free of paperwork."),
            ("en-US", "Crop it to size and print…"),
            ("ja", "Lumi算数プラネット：体験版は最初の星が無料。"),
            ("en-US", "Try the free version first."),
        ):
            self.assertIsNone(match(locale, text), text)
        for locale, text, expected in (
            ("zh-Hant", "想先免費試，可以從 Lite 開始。", "免費試"),
            ("zh-Hant", "比較像試用；喜歡再買斷。", "試用"),
            ("en-US", "Try free today.", "try free"),
            ("en-US", "Try it free; Pro is one purchase.", "try it free"),
            ("ja", "無料で試せて、Proは買い切り。", "無料で試"),
        ):
            self.assertEqual(expected, match(locale, text), text)
        base = trial_offer_gate.load_document()["locales"]["zh-Hant"]["bases"][-1]
        self.assertIsNotNone(match("zh-Hant", "故事。" + base + "。"))
        self.assertIsNotNone(match("zh-Hant", "故事。" + base[:-1] + "…"))
        self.assertIsNone(match("zh-Hant", "故事。" + base[:2] + "…"))

    def test_trial_gap_listed_innocent_words_are_not_trial_claims(self):
        """coordinator 11-29 1507 1771, redone 11-30: only the listed innocent whole words
        (latest, country, entry), with no "trial" and no digit near them in the sentence, stop
        counting in "try … free" (threads-autopilot mirror)."""
        match = trial_offer_gate.trial_offer_match
        for text in (
            "💡 Résumé rules flip by country: the US & UK expect NO photo and no birth date,"
            " while Germany, France & Japan usually expect a photo. Free by-country guide:",
            "Free entry with one optional, non-recurring Pro purchase.",
            "Free entry with a lifetime unlock.",
            "Reference: free passport-size table by country → https://open.cait518.cc/ios-app-guide/data/",
            "Free entries for every country you add.",
            "Free in all countries.",
            "Free entry. Trial ends.",
            "Free entry. 7 days.",
            "Free entry. A week later.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(match("en-US", text))

    def test_trial_gap_separable_glued_and_plain_trial_clauses_still_count(self):
        """11-30 re-review: separable / glued trial forms must stay held (rule 4.4)."""
        match = trial_offer_gate.trial_offer_match
        for locale, text in (
            # Every sentence the 11-30 re-reviews named.
            ("de-DE", "Jetzt kostenlos austesten!"),
            ("de-DE", "Kostenlos antesten."),
            ("de-DE", "Gratis durchtesten."),
            ("de-DE", "Kostenlos weitertesten."),
            ("de-DE", "Gratis anprobieren."),
            ("de-DE", "Jetzt kostenlos auszuprobieren."),
            ("de-DE", "Die App kostenlos anzutesten lohnt sich."),
            ("nl-NL", "Nu gratis uittesten."),
            ("id", "Gratis untuk dicoba."),
            ("ms", "Percuma untuk dicuba."),
            # 11-30 2.7 review must-fix 1: "trial" near a listed word, same sentence.
            ("en-US", "Free entry trial."),
            ("en-US", "Free latest trial."),
            ("en-US", "Free country trial."),
            ("en-US", "Free entry-level trial."),
            ("en-US", "Free entry trial for 7 days."),
            ("en-US", "Free entry — trial ends in 7 days."),
            ("en-US", "Free entry; trial period 7 days."),
            ("en-US", "Gratis entry trial."),
            ("de-DE", "Kostenlos: Entry-Trial 7 Tage."),
            ("en-US", "Trial: free entry for everyone."),
            # 11-30 coordinator: any digit (ASCII or full-width) near a listed word, same sentence.
            ("en-US", "Free entry for 7 days."),
            ("en-US", "Free entry for 7 days, then one purchase."),
            ("en-US", "Free entry for ７ days."),
            ("de-DE", "Kostenlos: Latest 14 Tage gratis."),
            ("id", "Gratis entry 30 hari."),
            # 11-30 2.7 review of 1130c: a period written in words lifts the exception too.
            ("en-US", "Free entry for seven days."),
            ("en-US", "Free entry for a week."),
            ("en-US", "Free entry for the first month."),
            ("en-US", "Free entry, first week only."),
            ("de-DE", "Kostenlos: Latest-Version eine Woche lang."),
            ("zh-Hant", "Free entry 一週。"),
            # telegram [227] is held again by its "5"; the reviewed allow-list row (0003) still
            # lets that exact post through.
            ("en-US", "Rediscover resurfaces a few unread ones daily. Free keeps your latest 5. Pro"
             " unlocks unlimited, one-time."),
            # Plain clauses, every language of the package.
            ("en-US", "Try your first scan free; one purchase unlocks unlimited scanning."),
            ("en-US", "Free entry: try it today."),
            ("en-US", "Our latest app: try it free."),
            ("de-DE", "Jetzt kostenlos testen."),
            ("fr-FR", "Essayez gratuitement."),
            ("ru", "Попробуй бесплатно."),
            ("el", "Δοκίμασε δωρεάν."),
            ("he", "נסו בחינם."),
            ("ar-SA", "جرب مجانا."),
            ("th", "ลองใช้ฟรี"),
            ("th", "ลองฟรี"),
            ("th", "ลองเล่นฟรี"),
            ("ar-SA", "جرب التطبيق بالمجان"),
            ("he", "נסו ובחינם."),
            ("vi", "Dùng thử miễn phí."),
            ("hi", "मुफ़्त में आज़माएं।"),
            ("id", "Coba gratis sekarang."),
            ("ms", "Cuba secara percuma."),
            ("nl-NL", "Probeer het gratis."),
        ):
            with self.subTest(locale=locale, text=text):
                self.assertIsNotNone(match(locale, text))

    def test_trial_term_and_period_sentences_are_held(self):
        """11-30 ruling 1215 (threads-autopilot natural_cta._trial_term_sources mirror): a free
        word next to a trial noun or a limited period says a free trial; 2.7 review probes too."""
        match = trial_offer_gate.trial_offer_match
        catalogue = trial_offer_gate.catalogue()
        for locale, text in (
            ('en-US', 'Free 7-day trial.'),
            ('en-US', 'Free trials in 40 countries.'),
            ('en-US', 'Start your free trial today.'),
            ('de-DE', 'Kostenlos Probeabo'),
            ('de-DE', 'Jetzt gratis Probemonat sichern.'),
            ('fr-FR', 'Essai gratuit, puis un seul achat.'),
            ('fr-FR', "Profitez d'une période d'essai gratuite."),
            ('pt-BR', 'Avaliação gratuita de 7 dias.'),
            ('nl-NL', 'Gratis proefperiode.'),
            ('sv', 'Gratis provperiod.'),
            ('da', 'Gratis prøveperiode.'),
            ('fi', 'Ilmainen kokeilujakso.'),
            ('pl', 'Darmowy okres próbny.'),
            ('pl', 'Bezpłatny okres próbny.'),
            ('cs', 'Bezplatná zkušební verze.'),
            ('sk', 'Bezplatná skúšobná verzia.'),
            ('hu', 'Ingyenes próbaidőszak.'),
            ('ro', 'Perioadă de probă gratuită.'),
            ('ru', 'Бесплатный пробный период.'),
            ('uk', 'Безкоштовний пробний період.'),
            ('he', 'תקופת ניסיון בחינם.'),
            ('ar-SA', 'تجربة مجانية.'),
            ('ar-SA', 'ابدأ التجربة المجانية.'),
            ('ar-SA', 'فترة تجريبية مجانية.'),
            ('th', 'ทดลองฟรี'),
            ('hi', 'मुफ़्त ट्रायल।'),
            ('hi', 'निःशुल्क परीक्षण।'),
            ('id', 'Masa percobaan gratis.'),
            ('ms', 'Percubaan percuma 7 hari.'),
            ('ko', '무료 평가판'),
            ('en-US', 'Free for 7 days then $2.99.'),
            ('en-US', 'Every feature is free for 24 hours.'),
            ('en-US', 'Free for the first month.'),
            ('en-US', 'First week free.'),
            ('en-US', 'Get your first month free!'),
            ('en-US', 'One week free, then $2.99/month.'),
            ('en-US', 'Free for a week, then a one-time unlock.'),
            ('en-US', 'A free week of Pro.'),
            ('en-US', 'Free for seven days.'),
            ('en-US', 'Seven days free.'),
            ('en-US', 'Start with 30 free days.'),
            ('en-US', 'Free (7 days).'),
            ('en-US', 'Free – first 7 days.'),
            ('en-US', 'Unlock Pro free for 7 days with no card.'),
            ('de-DE', '7 Tage kostenlos.'),
            ('de-DE', 'Erster Monat gratis.'),
            ('de-DE', 'Alle Funktionen sind 24 Stunden lang kostenlos.'),
            ('fr-FR', 'Tout est gratuit pendant 24 heures.'),
            ('fr-FR', 'Premier mois offert.'),
            ('es-ES', 'Gratis durante 7 días.'),
            ('es-ES', 'El primer mes es gratis.'),
            ('it', 'Tutto è gratuito per 24 ore.'),
            ('pt-BR', 'Todos os recursos são grátis por 24 horas.'),
            ('nl-NL', 'Alles is 24 uur gratis.'),
            ('sv', 'Alla funktioner är gratis i 24 timmar.'),
            ('fi', 'Kaikki ominaisuudet ovat ilmaisia 24 tuntia.'),
            ('pl', 'Wszystkie funkcje są bezpłatne przez 24 godziny.'),
            ('cs', 'Všechny funkce jsou 24 hodin zdarma.'),
            ('tr', '7 gün ücretsiz.'),
            ('ru', 'Все функции бесплатны 24 часа.'),
            ('uk', 'Усі функції безкоштовні 24 години.'),
            ('el', 'Δωρεάν για 7 ημέρες.'),
            ('he', '7 ימים בחינם.'),
            ('ar-SA', 'كل الميزات مجانية لمدة 24 ساعة.'),
            ('fa', '۷ روز رایگان'),
            ('hi', '7 दिन मुफ़्त।'),
            ('th', 'ทุกฟีเจอร์ใช้ฟรี 24 ชั่วโมง'),
            ('vi', 'Mọi tính năng miễn phí trong 24 giờ.'),
            ('id', 'Semua fitur gratis 24 jam.'),
            ('ms', 'Semua ciri percuma 24 jam.'),
            ('ja', 'すべての機能を24時間無料でお使いいただけます。'),
            ('ja', '初月無料'),
            ('ja', '１週間無料でお使いいただけます'),
            ('ko', '모든 기능을 24시간 동안 무료로 쓸 수 있어요.'),
            ('ko', '첫 달 무료'),
            ('zh-Hant', '所有功能前 24 小時免費使用'),
            ('zh-Hans', '所有功能前 24 小时免费使用'),
            ('zh-Hant', '前 7 天免費'),
            ('zh-Hant', '首月免費'),
            ('zh-Hant', '第一週免費'),
            ('zh-Hant', '免費七天'),
            ('zh-Hant', '免費使用一週'),
        ):
            with self.subTest(locale=locale, text=text):
                self.assertTrue(any(p.search(catalogue.fold(text)) for p in catalogue.term))
                self.assertIsNotNone(match(locale, text))
        for locale, text in (
            ('en', 'Free 7-day trial.'),
            ('en', 'Try free for a week.'),
            ('de', 'Kostenlos 14 Tage testen.'),
            ('es', 'Prueba gratis de 7 días.'),
            ('fr', 'Essai gratuit 30 jours.'),
            ('ja', '無料体験7日間'),
            ('ko', '7일 무료 체험'),
            ('zh-Hant', '免費試用 7 天'),
            ('th', 'ทดลองใช้ฟรี 7 วัน'),
            ('ar', 'تجربة مجانية لمدة 7 أيام'),
            ('en', 'Free for the first month.'),
            ('en', 'First week free.'),
            ('en', '1 month free.'),
            ('en', 'Get your first month free!'),
            ('en', 'One week free, then $2.99/month.'),
            ('en', 'Free for a week, then a one-time unlock.'),
            ('en', 'Enjoy 7 days free.'),
            ('en', 'Free for 14 days.'),
            ('en', 'Start with 30 free days.'),
            ('en', 'Free trial included.'),
            ('en', 'Free trials in 40 countries.'),
            ('en', 'Free for 7 days then $2.99.'),
            ('en', 'Use it free for 3 days.'),
            ('en', 'Free 3-day trial.'),
            ('en', 'Free for seven days.'),
            ('en', 'Seven days free.'),
            ('en', 'A free week of Pro.'),
            ('en', 'Pro is free for 24 hours.'),
            ('de', 'Kostenlos Probeabo'),
            ('de', '7 Tage kostenlos.'),
            ('de', 'Erster Monat gratis.'),
            ('de', 'Eine Woche kostenlos testen.'),
            ('fr', 'Gratuit pendant 7 jours.'),
            ('fr', 'Premier mois offert.'),
            ('fr', "Période d'essai gratuite de 7 jours."),
            ('es', 'Gratis durante 7 días.'),
            ('es', 'El primer mes es gratis.'),
            ('es', 'Prueba gratuita de 14 días.'),
            ('it', 'Prova gratuita di 7 giorni.'),
            ('it', 'Gratis per 7 giorni.'),
            ('pt-BR', 'Teste grátis por 7 dias.'),
            ('pt-BR', '7 dias grátis.'),
            ('pt-BR', 'Avaliação gratuita de 7 dias.'),
            ('nl', 'Gratis proefperiode van 14 dagen.'),
            ('nl', '7 dagen gratis.'),
            ('sv', 'Gratis i 7 dagar.'),
            ('sv', 'Gratis provperiod.'),
            ('da', 'Gratis i 7 dage.'),
            ('nb', 'Gratis prøveperiode i 14 dager.'),
            ('fi', 'Ilmainen kokeilujakso 7 päivää.'),
            ('pl', 'Darmowy okres próbny 7 dni.'),
            ('pl', 'Bezpłatny okres próbny.'),
            ('cs', 'Bezplatná zkušební verze.'),
            ('cs', 'Zkušební verze zdarma na 7 dní.'),
            ('sk', 'Bezplatná skúšobná verzia.'),
            ('hu', 'Ingyenes próbaidőszak 7 napig.'),
            ('ro', 'Perioadă de probă gratuită de 7 zile.'),
            ('tr', '7 gün ücretsiz deneme.'),
            ('tr', '7 gün ücretsiz.'),
            ('ru', 'Бесплатный пробный период 7 дней.'),
            ('ru', '7 дней бесплатно.'),
            ('uk', 'Безкоштовний пробний період.'),
            ('el', 'Δωρεάν δοκιμή 7 ημερών.'),
            ('el', 'Δωρεάν για 7 ημέρες.'),
            ('he', 'תקופת ניסיון בחינם.'),
            ('he', '7 ימים בחינם.'),
            ('ar', 'فترة تجريبية مجانية.'),
            ('ar', 'مجانًا لمدة 7 أيام.'),
            ('ar', 'ابدأ التجربة المجانية.'),
            ('fa', '۷ روز رایگان'),
            ('hi', 'मुफ़्त ट्रायल।'),
            ('hi', '7 दिन मुफ़्त।'),
            ('hi', 'निःशुल्क परीक्षण।'),
            ('th', 'ฟรี 7 วัน'),
            ('th', 'ทดลองฟรี'),
            ('vi', 'Dùng thử miễn phí 7 ngày.'),
            ('vi', 'Miễn phí 7 ngày.'),
            ('id', 'Uji coba gratis 7 hari.'),
            ('id', 'Gratis 7 hari.'),
            ('id', 'Masa percobaan gratis.'),
            ('ms', 'Percubaan percuma 7 hari.'),
            ('ms', 'Percuma 7 hari.'),
            ('ja', '7日間無料'),
            ('ja', '初月無料'),
            ('ja', '無料トライアル'),
            ('ja', '１週間無料でお使いいただけます'),
            ('ja', '24時間無料'),
            ('ko', '첫 달 무료'),
            ('ko', '7일간 무료로 이용'),
            ('ko', '무료 평가판'),
            ('zh-Hant', '前 7 天免費'),
            ('zh-Hant', '首月免費'),
            ('zh-Hant', '免費 7 天'),
            ('zh-Hans', '免费体验 7 天'),
            ('zh-Hans', '7天免费'),
            ('zh-Hant', '免費七天'),
            ('zh-Hant', '第一週免費'),
            ('zh-Hant', '免費使用一週'),
            ('en', 'Free (7 days).'),
            ('en', 'Free: 7 days.'),
            ('en', 'Free – first 7 days.'),
            ('en', 'Unlock Pro free for 7 days with no card.'),
        ):
            with self.subTest(locale=locale, text=text):
                self.assertIsNotNone(match(locale, text))

    def test_trial_term_and_period_leave_everyday_free_wording(self):
        """Everyday free wording, forecasts, clock widgets and history lengths stay allowed."""
        match = trial_offer_gate.trial_offer_match
        catalogue = trial_offer_gate.catalogue()
        for locale, text in (
            ('en-US', 'Free to crop.'),
            ('en-US', '💡 Free by-country guide:'),
            ('en-US', 'Full Pro edition, offline, ad-free and private.'),
            ('en-US', 'Free to start, One-time unlock, No subscription.'),
            ('en-US', 'The latest 50 screenshots include the complete core workflow for free.'),
            ('en-US', 'Each tool includes one free complete use.'),
            ('en-US', 'Free version: 2 lists; Premium is an in-app purchase.'),
            ('en-US', 'Clean photos, free up space'),
            ('en-US', 'A free, print-ready 5-day Zhuyin lesson plan for heritage Chinese schools'),
            ('en-US', '🌻 Free bilingual 14-day Grade 1 Zhuyin summer warm-up'),
            ('en-US', 'Basic forecast is free; a one-time unlock adds hourly and 7-day forecasts.'),
            ('en-US', 'Free industrial design tips.'),
            ('en-US', 'Free 7 day forecast; Pro adds radar.'),
            ('en-US', 'Free: hourly and 7 day forecast.'),
            ('en-US', 'Free 24 hour clock widget.'),
            ('en-US', 'Free version keeps 7 days of history.'),
            ('en-US', 'Free tier: 1 week of history.'),
            ('en-US', 'Track 30 days of sleep for free.'),
            ('en-US', 'The free version works for 24 hours offline.'),
            ('en-US', 'Free clinical trial finder.'),
            ('de-DE', 'Kostenlos: 7 Tage Wettervorhersage.'),
            ('es-ES', 'Pronóstico de 7 días gratis.'),
            ('es-ES', 'Las 50 capturas más recientes incluyen gratis todo el flujo principal.'),
            ('fr-FR', 'Modèles et retouches gratuits, premier export inclus.'),
            ('fr-FR', "Essai : comment j'ai organisé 7 jours de voyage gratuitement."),
            ('el', 'Η δωρεάν έκδοση δουλεύει αμέσως και η πλήρης ξεκλειδώνεται με μία μόνο αγορά.'),
            ('ko', '모든 템플릿과 편집은 무료, 첫 내보내기도 무료예요.'),
            ('ko', '무료로 7일 날씨 예보'),
            ('ja', '無料で7日間の天気予報'),
            ('ja', '無料は1日3件・各3分、Proは買い切り。'),
            ('zh-Hant', '免費開始、一次解鎖、不訂閱。'),
            ('zh-Hant', '免費查看 7 天天氣預報'),
            ('zh-Hant', '免費下載，24 小時制時鐘'),
            ('zh-Hant', '🌻 免費小一入學前 14 天注音暖身日曆'),
            ('zh-Hant', '習慣型 App 第 3 天就撞牆，免費層也留不住人。'),
            ('th', 'ฟรี พยากรณ์อากาศ 7 วัน'),
            ('ar-SA', 'توقعات 7 أيام مجانًا'),
            ('ar-SA', 'القوالب والتعديل مجانًا، وأول تصدير مشمول.'),
            ('ar-SA', 'أحدث 50 لقطة شاشة تشمل كامل التجربة الأساسية مجانًا.'),
            ('ur', 'حالیہ 50 اسکرین شاٹس کے لیے مکمل بنیادی تجربہ مفت ہے۔'),
            ('ru', 'Бесплатно: прогноз на 7 дней.'),
            ('id', 'Gratis: prakiraan cuaca 7 hari.'),
            ('vi', 'Miễn phí dự báo 7 ngày.'),
            ('he', 'ניסיון של 10 שנים, אפליקציה בחינם.'),
            ('hi', 'मुफ़्त टाइपिंग परीक्षण।'),
            ('en', 'Free version.'),
            ('en', 'Free forever.'),
            ('en', 'Free to download.'),
            ('en', '7-day forecast.'),
            ('en', '3 free scans.'),
            ('en', 'Free updates for life.'),
            ('en', 'One-time purchase.'),
            ('en', 'Free to crop.'),
            ('en', 'Free version keeps 7 days of history.'),
            ('en', 'Free 24 hour clock widget.'),
            ('en', 'Free: hourly and 7 day forecast.'),
            ('en', 'Free 7 day forecast; Pro adds radar.'),
            ('en', 'Saves you 2 hours a week, free.'),
            ('en', 'Completely free, works offline, 30 days streak.'),
            ('en', 'Free plan: 3 scans a day.'),
            ('en', 'Free, no ads. Pro unlocks 12 month charts.'),
            ('en', 'Track 30 days of sleep for free.'),
            ('en', 'Free download, 5 stars from 2 months of users.'),
            ('en', 'Free clinical trial finder.'),
            ('en', 'Free network probe tool.'),
            ('en', 'Free essay helper.'),
            ('en', 'A free 14-day calendar.'),
            ('en', 'Free industrial design tips.'),
            ('en', 'Free version: 2 lists; Premium is an in-app purchase.'),
            ('en', 'The free version works for 24 hours offline.'),
            ('en', 'Free and private: data stays 30 days on your device.'),
            ('en', 'Free tier: 1 week of history.'),
            ('en', 'Ad-free for 3 years of updates.'),
            ('en', 'Free updates for 2 years.'),
            ('de', 'Kostenlose Version.'),
            ('de', 'Kostenlos herunterladen.'),
            ('de', '7-Tage-Vorhersage kostenlos.'),
            ('de', 'Kostenlos: 7 Tage Wettervorhersage.'),
            ('fr', 'Version gratuite, export en 24 heures.'),
            ('fr', "Essai : comment j'ai organisé 7 jours de voyage gratuitement."),
            ('es', 'Versión gratuita.'),
            ('es', 'Pronóstico de 7 días gratis.'),
            ('ja', '無料版あり。'),
            ('ja', '無料で7日間の天気予報'),
            ('ja', '無料は1日3件・各3分、Proは買い切り。'),
            ('ko', '무료 버전.'),
            ('ko', '무료로 7일 날씨 예보'),
            ('zh-Hant', '免費版。'),
            ('zh-Hant', '免費查看 7 天天氣預報'),
            ('zh-Hant', '免費下載，24 小時制時鐘'),
            ('zh-Hant', '免費開始、一次解鎖、不訂閱。'),
            ('he', 'ניסיון של 10 שנים, אפליקציה בחינם.'),
            ('hi', 'मुफ़्त टाइपिंग परीक्षण।'),
            ('th', 'ฟรี พยากรณ์อากาศ 7 วัน'),
            ('ar', 'توقعات 7 أيام مجانًا'),
            ('ru', 'Бесплатно: прогноз на 7 дней.'),
            ('id', 'Gratis: prakiraan cuaca 7 hari.'),
            ('vi', 'Miễn phí dự báo 7 ngày.'),
        ):
            with self.subTest(locale=locale, text=text):
                self.assertFalse(any(p.search(catalogue.fold(text)) for p in catalogue.term))
                self.assertIsNone(match(locale, text))

    def test_current_live_registry_is_covered_without_a_static_post_pool(self):
        selected_ids = {app.app_id for app in self.apps}
        self.assertEqual(
            selected_ids,
            {app.app_id for app in portfolio_daily.load_public_apps()},
        )
        pool = telegram_post.load_pool()
        self.assertEqual(
            selected_ids,
            {str(item["app"]) for item in pool},
        )
        for item in pool:
            expected = f"https://apps.apple.com/app/id{item['app']}"
            self.assertEqual(expected, item["url"])
        for app_id in selected_ids:
            languages = {
                item["lang"]
                for item in pool
                if str(item["app"]) == app_id
            }
            for channel, spec in common.CHANNEL_SPECS.items():
                with self.subTest(app_id=app_id, channel=channel):
                    self.assertTrue(languages.intersection(spec["langs"]))

    def test_intent_pool_covers_every_market_eligible_live_app(self):
        pool = [
            item
            for item in telegram_post.load_pool()
            if item.get("source") == "publisher_intent_catalog"
        ]
        selected_ids = {app.app_id for app in self.apps}
        expected = {
            (app_id, locale)
            for app_id in selected_ids
            for locale in common.OFFICIAL_SOCIAL_LOCALES
            if not telegram_post.market.is_unavailable(locale, app_id)
        }
        self.assertEqual(len(expected), len(pool))
        self.assertEqual(
            expected,
            {(str(item["app"]), item["lang"]) for item in pool},
        )
        self.assertNotIn("bn-BD", {item["lang"] for item in pool})
        for item in pool:
            self.assertLessEqual(
                len(threads_post.compose_text(item)),
                threads_post.MAX_POST_CHARS,
            )
            self.assertEqual(
                item["image_url"],
                common.item_image_url(item),
            )
            self.assertTrue(item["footer"].startswith("— Lumi Studio · "))

    def test_linkset_discovers_unknown_new_live_apps(self):
        selected = portfolio_daily.parse_public_apps(
            linkset_payload(
                ("known", "Current App", "7000000001"),
                ("brand-new", "Brand New App", "7000000002"),
            ),
            apps={
                "known": {
                    "name": "Registry Name",
                    "category": "productivity",
                }
            },
            appstore={"known": "7000000001"},
        )
        by_id = {app.app_id: app for app in selected}
        self.assertEqual({"7000000001", "7000000002"}, set(by_id))
        self.assertEqual("Current App", by_id["7000000001"].name)
        self.assertEqual("productivity", by_id["7000000001"].category)
        self.assertEqual("Brand New App", by_id["7000000002"].name)
        self.assertEqual("other", by_id["7000000002"].category)
        self.assertEqual("brand-new", by_id["7000000002"].key)

    def test_live_app_without_a_unique_context_fails_loudly(self):
        payload = linkset_payload(("known", "Known", "7000000001"))
        payload["linkset"] = payload["linkset"][:1]
        with self.assertRaisesRegex(
            portfolio_daily.CoverageError, "exactly one linkset context"
        ):
            portfolio_daily.parse_public_apps(
                payload,
                apps={},
                appstore={},
            )

    def test_confirmed_dead_daily_link_is_excluded(self):
        validator = mock.Mock(side_effect=(True, False))
        reachable = portfolio_daily.filter_reachable_apps(
            self.apps[:2], validator=validator, max_workers=1
        )
        self.assertEqual([self.apps[0]], reachable)
        self.assertEqual(2, validator.call_count)

    def test_transient_daily_link_failure_blocks_publication(self):
        validator = mock.Mock(side_effect=common.RequestError("offline"))
        with self.assertRaisesRegex(common.RequestError, "offline"):
            portfolio_daily.filter_reachable_apps(
                self.apps[:1], validator=validator, max_workers=1
            )

    def test_each_platform_covers_every_live_app_exactly_once(self):
        for platform, builder, limit in (
            (
                "telegram",
                portfolio_daily.telegram_messages,
                portfolio_daily.TELEGRAM_LIMIT,
            ),
            (
                "threads",
                portfolio_daily.threads_messages,
                portfolio_daily.THREADS_LIMIT,
            ),
        ):
            with self.subTest(platform=platform):
                messages = builder(self.apps)
                portfolio_daily.validate_coverage(platform, self.apps, messages)
                combined = "\n".join(message.text for message in messages)
                focus = messages[0].focus_app_id
                for app in self.apps:
                    campaign = portfolio_daily.app_campaign_for(platform, app.app_id, focus)
                    self.assertIn(app.name, combined)
                    self.assertEqual(
                        1, combined.count(app.appstore_url(campaign))
                    )
                self.assertIn("?pt=118326163&ct=", combined)
                self.assertIn("&mt=8", combined)
                self.assertTrue(all(len(message.text) <= limit for message in messages))
                if platform == "threads":
                    self.assertTrue(
                        all(
                            len(message.app_ids)
                            <= portfolio_daily.THREADS_LINK_LIMIT
                            for message in messages
                        )
                    )
                    self.assertTrue(
                        all(
                            message.text.count("https://") <= 5
                            for message in messages
                        )
                    )
                    self.assertNotIn(
                        portfolio_daily.DEVELOPER_URL, combined
                    )

    def test_large_portfolio_splits_without_losing_coverage(self):
        apps = [
            portfolio_daily.PublicApp(
                key=f"app-{index}",
                app_id=str(index),
                name=f"Portfolio Utility {index:03d}",
                category="productivity",
            )
            for index in range(120)
        ]
        for platform, builder in (
            ("telegram", portfolio_daily.telegram_messages),
            ("threads", portfolio_daily.threads_messages),
        ):
            messages = builder(apps)
            self.assertGreater(len(messages), 1)
            portfolio_daily.validate_coverage(platform, apps, messages)

    def test_same_day_platform_success_prevents_duplicate_digest(self):
        now = dt.datetime(
            2026, 7, 13, 13, 0, tzinfo=dt.timezone.utc
        )
        calls = []

        def fetcher(url, token):
            calls.append((url, token))
            if "/workflows/" in url:
                return {
                    "workflow_runs": [
                        {
                            "id": 100,
                            "created_at": "2026-07-13T04:30:00Z",
                        },
                        {
                            "id": 200,
                            "created_at": "2026-07-13T12:00:00Z",
                        },
                    ]
                }
            if "/runs/100/jobs" in url:
                return {
                    "jobs": [
                        {
                            "name": "telegram",
                            "conclusion": "success",
                            "completed_at": "2026-07-13T07:46:14Z",
                        },
                        {
                            "name": "threads",
                            "conclusion": "failure",
                            "completed_at": "2026-07-13T07:46:48Z",
                        },
                    ]
                }
            raise AssertionError(f"unexpected URL: {url}")

        self.assertTrue(
            portfolio_daily.already_published_today(
                "telegram",
                now=now,
                repository="alice51849/ios-app-guide",
                current_run_id="200",
                token="test-token",
                fetcher=fetcher,
            )
        )
        calls.clear()
        self.assertFalse(
            portfolio_daily.already_published_today(
                "threads",
                now=now,
                repository="alice51849/ios-app-guide",
                current_run_id="200",
                token="test-token",
                fetcher=fetcher,
            )
        )
        self.assertTrue(
            all(token == "test-token" for _, token in calls)
        )
        self.assertTrue(
            any("jobs?filter=all&per_page=100" in url for url, _ in calls)
        )

    def test_previous_day_success_does_not_skip_today(self):
        def fetcher(url, _token):
            if "/workflows/" in url:
                return {
                    "workflow_runs": [
                        {
                            "id": 100,
                            "created_at": "2026-07-12T04:30:00Z",
                        }
                    ]
                }
            return {
                "jobs": [
                    {
                        "name": "threads",
                        "conclusion": "success",
                        "completed_at": "2026-07-12T04:31:00Z",
                    }
                ]
            }

        self.assertFalse(
            portfolio_daily.already_published_today(
                "threads",
                now=dt.datetime(
                    2026, 7, 13, 0, 1, tzinfo=dt.timezone.utc
                ),
                repository="alice51849/ios-app-guide",
                current_run_id="200",
                fetcher=fetcher,
            )
        )

    def test_ambiguous_success_timestamp_blocks_duplicate(self):
        def fetcher(url, _token):
            if "/workflows/" in url:
                return {
                    "workflow_runs": [
                        {
                            "id": 100,
                            "created_at": "2026-07-13T04:30:00Z",
                        }
                    ]
                }
            return {
                "jobs": [
                    {
                        "name": "threads",
                        "conclusion": "success",
                        "completed_at": None,
                    }
                ]
            }

        with self.assertRaisesRegex(
            portfolio_daily.CoverageError, "valid completed_at"
        ):
            portfolio_daily.already_published_today(
                "threads",
                now=dt.datetime(
                    2026, 7, 13, 13, 0, tzinfo=dt.timezone.utc
                ),
                repository="alice51849/ios-app-guide",
                current_run_id="200",
                fetcher=fetcher,
            )

    def test_daily_workflow_runs_both_platforms(self):
        workflow = os.path.join(
            portfolio_daily.REPO_ROOT,
            ".github",
            "workflows",
            "portfolio-daily.yml",
        )
        with open(workflow, encoding="utf-8") as workflow_file:
            text = workflow_file.read()
        self.assertIn('cron: "30 4 * * *"', text)
        self.assertIn('workflows: ["Daily GEO content"]', text)
        self.assertIn(
            "github.event.workflow_run.conclusion == 'success'", text
        )
        self.assertIn("actions: read", text)
        self.assertEqual(2, text.count("GITHUB_TOKEN:"))
        self.assertIn("--platform telegram", text)
        self.assertIn("--platform threads", text)

    def test_geo_workflow_generates_new_app_surfaces_before_linkset(self):
        workflow = os.path.join(
            portfolio_daily.REPO_ROOT,
            ".github",
            "workflows",
            "geo-daily.yml",
        )
        with open(workflow, encoding="utf-8") as workflow_file:
            text = workflow_file.read()
        commands = (
            "python3 ensure_live_guides.py",
            "python3 gen_webstories.py",
            "python3 gen_linkset.py",
            "python3 gen_social_previews.py",
            "python3 gen_image_sitemap.py",
        )
        positions = [text.index(command) for command in commands]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(
            positions[-1],
            text.index("python3 -m unittest discover"),
        )

    def test_geo_workflow_checks_out_latest_main_after_queue_wait(self):
        workflow = os.path.join(
            portfolio_daily.REPO_ROOT,
            ".github",
            "workflows",
            "geo-daily.yml",
        )
        with open(workflow, encoding="utf-8") as workflow_file:
            text = workflow_file.read()
        checkout = text.split(
            "- uses: actions/checkout@v5", 1
        )[1].split("- uses:", 1)[0]
        self.assertIn("ref: main", checkout)
        self.assertIn("fetch-depth: 0", checkout)


class TelegramDailyCatalogTests(unittest.TestCase):
    """The all-App catalog goes out every day, once, from either workflow."""

    PAGE_GATED_KEYS = ("unblurry", "hourstaglite", "savetag")

    @classmethod
    def setUpClass(cls):
        cls.apps = portfolio_daily.load_public_apps()

    @staticmethod
    def _workflow(name):
        path = os.path.join(
            portfolio_daily.REPO_ROOT, ".github", "workflows", name
        )
        with open(path, encoding="utf-8") as workflow_file:
            return workflow_file.read()

    @staticmethod
    def _fetcher(portfolio_jobs, telegram_jobs):
        def fetcher(url, _token):
            if "/workflows/portfolio-daily.yml/" in url:
                return {"workflow_runs": [
                    {"id": 100, "created_at": "2026-10-16T04:30:00Z"},
                ]}
            if "/workflows/telegram-daily.yml/" in url:
                return {"workflow_runs": [
                    {"id": 300, "created_at": "2026-10-16T01:00:00Z"},
                    {"id": 400, "created_at": "2026-10-16T09:00:00Z"},
                ]}
            if "/runs/100/jobs" in url:
                return {"jobs": portfolio_jobs}
            if "/runs/300/jobs" in url:
                return {"jobs": telegram_jobs}
            raise AssertionError(f"unexpected URL: {url}")

        return fetcher

    def _published(self, portfolio_jobs, telegram_jobs, platform="telegram"):
        return portfolio_daily.already_published_today(
            platform,
            now=dt.datetime(2026, 10, 16, 9, 5, tzinfo=dt.timezone.utc),
            repository="alice51849/ios-app-guide",
            current_run_id="400",
            token="test-token",
            fetcher=self._fetcher(portfolio_jobs, telegram_jobs),
        )

    def test_catalog_slot_success_today_prevents_a_second_catalog(self):
        done = {
            "name": "catalog", "conclusion": "success",
            "completed_at": "2026-10-16T01:04:00Z",
        }
        post_only = {
            "name": "post", "conclusion": "success",
            "completed_at": "2026-10-16T01:03:00Z",
        }
        self.assertTrue(self._published([], [post_only, done]))
        # The single-App post job of the slot does not count as the catalog.
        self.assertFalse(self._published([], [post_only]))
        # A failed catalog leaves the day open for the next slot.
        self.assertFalse(self._published([], [
            post_only, {**done, "conclusion": "failure"},
        ]))
        # Yesterday's catalog does not cover today.
        self.assertFalse(self._published([], [
            {**done, "completed_at": "2026-10-15T15:04:00Z"},
        ]))
        # portfolio-daily's own job still counts (no double post on the day of
        # the switch-over), and Threads never looks at the Telegram catalog.
        self.assertTrue(self._published([{
            "name": "telegram", "conclusion": "success",
            "completed_at": "2026-10-16T04:33:00Z",
        }], []))
        self.assertFalse(self._published([], [done], platform="threads"))

    def test_catalog_has_its_own_tracking_token_on_every_link(self):
        campaign = portfolio_daily.PLATFORM_CAMPAIGNS["telegram"]
        self.assertEqual("tgdigest", campaign)
        self.assertNotEqual("soc_tg_guide", campaign)
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 10, 16)
        )
        portfolio_daily.validate_coverage("telegram", self.apps, messages)
        combined = "\n".join(message.text for message in messages)
        links = [
            line.strip() for line in combined.splitlines()
            if line.strip().startswith("https://apps.apple.com/app/id")
        ]
        self.assertEqual(len(self.apps), len(links))
        # 2026-11-21 第 92 項：the digest list leaves as tgdigest, the 今日焦點 App as tgfocus (own rows, unmerged)
        focus = messages[0].focus_app_id
        self.assertTrue(focus)
        for link in links:
            app_id = DL.app_store_id(link)
            token = "tgfocus" if app_id == focus else "tgdigest"
            self.assertIn("ct=" + token + "&", link)
        self.assertNotIn("ct=soc_tg_", combined)
        self.assertNotIn("ct=social&", combined)
        self.assertNotIn("ct=telegram&", combined)

    def test_catalog_lists_the_tracked_play_link_of_every_android_app(self):
        campaign = portfolio_daily.PLATFORM_CAMPAIGNS["telegram"]
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 10, 16)
        )
        portfolio_daily.validate_coverage("telegram", self.apps, messages)
        android = common.android_apps()
        on_play = [app for app in self.apps if app.app_id in android]
        self.assertTrue(on_play)
        # Every public App may be on Google Play (2026-11 onward); the iOS-only branch is then
        # exercised by the dedicated test below with one App taken off the snapshot.
        combined = "\n".join(message.text for message in messages)
        play_lines = [
            line.strip() for line in combined.splitlines()
            if line.strip().startswith("Google Play: ")
        ]
        self.assertEqual(len(on_play), len(play_lines))
        for app in on_play:
            key = android[app.app_id]["key"]
            with self.subTest(app=key):
                app_label = portfolio_daily.app_campaign_for(
                    "telegram", app.app_id, messages[0].focus_app_id
                )
                expected = (
                    f"Google Play: {android[app.app_id]['play_url']}&referrer="
                    f"utm_source%3D{DL.app_campaign(app_label, app.app_id)}%26utm_campaign%3D{key}"
                )
                self.assertIn(expected, play_lines)
                # The Play line sits right under the App's own App Store line.
                store = app.appstore_url(app_label)
                self.assertIn(f"  {store}\n  {expected}", combined)
        self.assertNotIn("lumi_social", combined)

    def test_catalog_focus_app_has_its_own_token_on_both_stores(self):
        # 第 92 項第 4 點②：焦點款的 App Store ct 與 Play utm_source 都是 tgfocus，其餘款 tgdigest，出口不改碼
        day = dt.date(2026, 11, 21)
        messages = portfolio_daily.telegram_messages(self.apps, today=day)
        portfolio_daily.validate_coverage("telegram", self.apps, messages)
        focus = messages[0].focus_app_id
        self.assertTrue(focus)
        self.assertEqual({focus}, {message.focus_app_id for message in messages})
        post = portfolio_daily.spotlight_post(self.apps, day)
        self.assertEqual(post["app_id"], focus)
        self.assertIn(f"今日焦點｜{post['name']}\n", messages[0].text)
        combined = "\n".join(message.text for message in messages)
        self.assertEqual(1, combined.count("ct=tgfocus&"))
        others = [app for app in self.apps if app.app_id != focus]
        self.assertEqual(len(others), combined.count("ct=tgdigest&"))
        for token in ("tgdigest", "tgfocus"):
            self.assertEqual(token, DL.coarse_campaign(token))
            for app in self.apps:
                self.assertEqual(token, DL.app_campaign(token, app.app_id))
        android = common.android_apps()
        if focus in android:
            self.assertIn(f"utm_source%3Dtgfocus%26utm_campaign%3D{android[focus]['key']}", combined)
        self.assertEqual(
            sum(1 for app in others if app.app_id in android),
            combined.count("utm_source%3Dtgdigest%26"),
        )

    def test_catalog_refuses_a_focus_link_sent_with_the_digest_token(self):
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 11, 21)
        )
        focus = messages[0].focus_app_id
        self.assertTrue(focus)
        swapped = [
            portfolio_daily.DigestMessage(
                message.text.replace("ct=tgfocus&", "ct=tgdigest&"),
                message.app_ids,
                message.focus_app_id,
            )
            for message in messages
        ]
        with self.assertRaises(portfolio_daily.CoverageError):
            portfolio_daily.validate_coverage("telegram", self.apps, swapped)
        # a focus App that is not in the digest is refused too
        stray = [
            portfolio_daily.DigestMessage(message.text, message.app_ids, "1")
            for message in messages
        ]
        with self.assertRaises(portfolio_daily.CoverageError):
            portfolio_daily.validate_coverage("telegram", self.apps, stray)

    def test_catalog_language_pitch_claims_no_count_some_app_lacks(self):
        # 第 92 項第 4 點③：商店列出的語言數每款 43～53、描述寫 40～50，「每款都 50 種」不實
        pitch = portfolio_daily.TELEGRAM_LANGUAGE_PITCH
        self.assertNotIn("50 種語言", pitch)
        self.assertEqual("🌏 每款 App Store 版都支援 40 種以上語言。\n\n", pitch)
        self.assertNotIn("App 內一鍵切換", pitch)
        self.assertNotIn("各用各的", pitch)
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 11, 21)
        )
        self.assertTrue(all(pitch in message.text for message in messages))

    def test_catalog_leaves_the_play_line_out_for_an_ios_only_app(self):
        android = dict(common.android_apps())
        dropped = next(app for app in self.apps if app.app_id in android)
        dropped_play = android.pop(dropped.app_id)["play_url"]
        with mock.patch.object(common, "_ANDROID", android):
            messages = portfolio_daily.telegram_messages(
                self.apps, today=dt.date(2026, 10, 16)
            )
            combined = "\n".join(message.text for message in messages)
            play_lines = [
                line for line in combined.splitlines()
                if line.strip().startswith("Google Play: ")
            ]
            on_play = [app for app in self.apps if app.app_id in android]
            self.assertEqual(len(on_play), len(play_lines))
            self.assertIn(dropped.appstore_url(portfolio_daily.PLATFORM_CAMPAIGNS["telegram"]), combined)
            self.assertNotIn(dropped_play + "&", combined)

    def test_catalog_refuses_a_missing_play_link(self):
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 10, 16)
        )
        broken = [
            portfolio_daily.DigestMessage(
                "\n".join(
                    line for line in message.text.splitlines()
                    if not line.strip().startswith("Google Play: ")
                ),
                message.app_ids,
            )
            for message in messages
        ]
        with self.assertRaises(portfolio_daily.CoverageError):
            portfolio_daily.validate_coverage("telegram", self.apps, broken)

    def test_catalog_covers_every_live_app_once_split_under_telegram_limit(self):
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 10, 16)
        )
        self.assertGreaterEqual(len(messages), 1)
        self.assertTrue(all(
            len(message.text) <= portfolio_daily.TELEGRAM_LIMIT < 4096
            for message in messages
        ))
        listed = [app_id for message in messages for app_id in message.app_ids]
        self.assertEqual(sorted(app.app_id for app in self.apps), sorted(listed))
        self.assertNotIn("lensafe", {app.key for app in self.apps})

    def test_page_gated_apps_stay_in_the_catalog_but_never_lead_it(self):
        by_key = {app.key: app for app in self.apps}
        gated = frozenset(
            by_key[key].app_id for key in self.PAGE_GATED_KEYS if key in by_key
        )
        self.assertTrue(gated)
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 10, 16), skip_spotlight_apps=gated,
        )
        portfolio_daily.validate_coverage("telegram", self.apps, messages)
        listed = {app_id for message in messages for app_id in message.app_ids}
        self.assertLessEqual(gated, listed)
        spotlight = messages[0].text.split("🌏", 1)[0]
        for key in self.PAGE_GATED_KEYS:
            if key in by_key:
                self.assertNotIn(f"今日焦點｜{by_key[key].name}\n", spotlight)

    def test_catalog_list_lines_have_no_price_free_or_superlative(self):
        messages = portfolio_daily.telegram_messages(
            self.apps, today=dt.date(2026, 10, 16)
        )
        entries = [
            line for message in messages for line in message.text.splitlines()
            if line.startswith("• ")
        ]
        self.assertEqual(len(self.apps), len(entries))
        for line in entries:
            with self.subTest(line=line):
                for banned in ("$", "NT", "元", "免費", "Free", "free", "最", "best", "#1", "No.1"):
                    self.assertNotIn(banned, line)

    def test_telegram_daily_runs_the_catalog_after_every_slot(self):
        text = self._workflow("telegram-daily.yml")
        self.assertIn(
            "should_post: ${{ steps.slot.outputs.should_post }}", text
        )
        catalog = text.split("\n  catalog:\n", 1)[1]
        self.assertIn("needs: post", catalog)
        self.assertIn("always()", catalog)
        self.assertIn("needs.post.outputs.should_post == 'true'", catalog)
        self.assertIn("github.event_name == 'schedule'", catalog)
        self.assertIn("group: telegram-portfolio-digest", catalog)
        self.assertIn("cancel-in-progress: false", catalog)
        self.assertIn("actions: read", catalog)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", catalog)
        self.assertLess(
            catalog.index("test_social_posting.py -q -b"),
            catalog.index("portfolio_daily.py --platform telegram"),
        )
        self.assertNotIn("--dry-run", catalog)
        self.assertNotIn("continue-on-error", catalog)
        portfolio = self._workflow("portfolio-daily.yml")
        telegram_job = portfolio.split("\n  telegram:\n", 1)[1].split("\n  threads:\n", 1)[0]
        self.assertIn("group: telegram-portfolio-digest", telegram_job)


class PlayReferrerTests(unittest.TestCase):
    """Google Play links carry the sibling App Store ct as utm_source and the
    snapshot key as utm_campaign (00_GrowthEngine agent/ct_codes.py play_referrer_url)."""

    MOCHI = "6785004775"  # Android-live in _engine/geo/data/android_live_snapshot.json
    IOS_ONLY = "1000000001"
    MOCHI_PLAY = "https://play.google.com/store/apps/details?id=com.alice51849.MochiTodo"

    def test_canonical_referrer_shape(self):
        self.assertEqual(
            self.MOCHI_PLAY
            + "&referrer=utm_source%3Dthreads%26utm_campaign%3Dmochi",
            common.play_store_url(self.MOCHI, "h7_mochi_th"),
        )
        self.assertEqual(  # a link sent before, rebuilt for replay protection only
            self.MOCHI_PLAY
            + "&referrer=utm_source%3Dh7_mochi_th%26utm_campaign%3Dmochi",
            common.play_store_url(self.MOCHI, "h7_mochi_th", channel_level=False),
        )
        apps = {"77": {"ios_app_id": "77", "key": "usagenow",
                       "play_url": "https://play.google.com/store/apps/details?id=com.a.B"}}
        with mock.patch.object(common, "android_apps", return_value=apps):
            self.assertEqual(
                "https://play.google.com/store/apps/details?id=com.a.B"
                "&referrer=utm_source%3D" + DL.app_campaign("threads", "77") + "%26utm_campaign%3Dusagenow",
                common.play_store_url("77", "h7_usagenow_th"),
            )

    def test_referrer_decodes_to_ct_and_app_key(self):
        sent = {"soc_tg_guide": "telegram", "soc_tg_digest": "telegram", "cd_tg": "telegram",
                "ut_aim990_tg": "telegram", "rp_th": "threads", "bm_mochi_us_th": "threads"}
        for ct, campaign in sent.items():
            with self.subTest(ct=ct):
                url = common.play_store_url(self.MOCHI, ct)
                referrer = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["referrer"][0]
                self.assertEqual(
                    {"utm_source": [campaign], "utm_campaign": ["mochi"]},
                    urllib.parse.parse_qs(referrer),
                )
                self.assertNotIn("lumi_social", url)
                # The referrer value is fully percent-encoded: one & and one = outside it.
                self.assertEqual(1, url.count("&"))

    def test_invalid_campaign_tokens_are_refused(self):
        for ct in ("", "has space", "a&b", "x=y", "a" * 41, "ünicode", None):
            with self.subTest(ct=ct), self.assertRaises(ValueError):
                common.play_store_url(self.MOCHI, ct)
        self.assertTrue(common.play_store_url(self.MOCHI, "a-b_C9" + "x" * 34))

    def test_apps_off_android_get_no_play_link(self):
        self.assertIsNone(common.play_store_url(self.IOS_ONLY, "soc_tg_guide"))
        self.assertIsNone(common.play_store_url("", "soc_tg_guide"))

    def test_an_unreadable_snapshot_refuses_instead_of_dropping_the_play_link(self):
        for empty in ({}, None):
            with self.subTest(snapshot=empty), mock.patch.object(common, "android_apps", return_value=empty or {}):
                with self.assertRaises(common.SnapshotMissing):
                    common.play_store_url(self.MOCHI, "soc_tg_guide")
                with self.assertRaises(ValueError):   # callers that already turn ValueError into "no post" cover it
                    common.play_store_url(self.IOS_ONLY, "soc_tg_guide")

    def test_snapshot_drives_the_links(self):
        apps = {"88": {"ios_app_id": "88", "key": "newapp",
                       "play_url": "https://play.google.com/store/apps/details?id=com.a.New"}}
        with mock.patch.object(common, "android_apps", return_value=apps):
            self.assertIn("utm_campaign%3Dnewapp", common.play_store_url("88", "cd_tg"))
            self.assertIsNone(common.play_store_url(self.MOCHI, "cd_tg"))

    def _item(self, app):
        return {"app": app, "url": f"https://apps.apple.com/app/id{app}", "text": "Pain line",
                "lang": "en"}

    def test_telegram_single_and_threads_reply_carry_the_tracked_play_link(self):
        text = telegram_post.compose_text(self._item(self.MOCHI))
        self.assertIn("ct=telegram&", text)
        self.assertIn(
            "🤖 Google Play: " + self.MOCHI_PLAY
            + "&referrer=utm_source%3Dtelegram%26utm_campaign%3Dmochi",
            text,
        )
        self.assertNotIn("play.google.com", telegram_post.compose_text(self._item(self.IOS_ONLY)))
        body = threads_post.compose_body(self._item(self.MOCHI))
        self.assertNotIn("http", body)
        links = threads_post.compose_links(self._item(self.MOCHI)).splitlines()
        self.assertTrue(links[0].startswith("App Store: ") and "ct=threads&" in links[0])
        self.assertEqual(
            "Google Play: " + self.MOCHI_PLAY
            + "&referrer=utm_source%3Dthreads%26utm_campaign%3Dmochi",
            links[1],
        )
        ios_only = threads_post.compose_links(self._item(self.IOS_ONLY))
        self.assertNotIn("play.google.com", ios_only)
        # One download line; the neutral existing-user review line (threads_topics.review_tail) may follow it.
        self.assertTrue(ios_only.splitlines()[0].startswith("App Store: "))
        self.assertEqual(1, sum("ct=" in line for line in ios_only.splitlines()))

    def test_threads_queued_reply_uses_the_series_token_for_play_too(self):
        # a series post goes out on Threads: its BM label stays in the queue, the links carry the Threads campaign
        links = threads_post.queued_links({"app_id": self.MOCHI, "ct": "bm_mochi_us_th"})
        self.assertIn("ct=threads&", links)
        self.assertIn("utm_source%3Dthreads%26utm_campaign%3Dmochi", links)

    def test_posts_with_the_older_play_shape_still_count_as_sent(self):
        item = self._item(self.MOCHI)
        legacy = telegram_post.compose_text(item, legacy_play=True, channel_level=False)
        self.assertIn("utm_source%3Dlumi_social%26utm_campaign%3Dsoc_tg_guide", legacy)
        self.assertIn("ct=soc_tg_guide&", legacy)  # exactly as it was sent then
        self.assertNotEqual(legacy, telegram_post.compose_text(item))
        self.assertIn(telegram_post._digest(legacy), telegram_post._sent_digests(item))
        self.assertIn(telegram_post._digest(telegram_post.compose_text(item, ct="soc_tg_guide", legacy_play=True,
                                                                       channel_level=False)),
                      telegram_post._sent_digests(item))

    def test_a_c_tier_post_sent_at_channel_level_on_10_17_still_counts_as_sent(self):
        # 10-17 to 10-18 the link went out as ct=telegram for every app; a C-tier app is now ct=social
        item = self._item(self.IOS_ONLY)
        sent = telegram_post.compose_text(item, channel_level="channel")
        self.assertIn("ct=telegram&", sent)
        now = telegram_post.compose_text(item)
        self.assertIn("ct=" + DL.app_campaign("telegram", self.IOS_ONLY) + "&", now)
        self.assertEqual("social", DL.app_campaign("telegram", self.IOS_ONLY))
        self.assertNotEqual(sent, now)
        self.assertIn(telegram_post._digest(sent), telegram_post._sent_digests(item))


class DevToGateTests(unittest.TestCase):
    POOL = (
        {"title": "First", "body": "one"},
        {"title": "Second", "body": "two"},
    )

    # A fixed Android snapshot, so the fixture does not age with the live one (UsageNow went to Google Play on
    # 2026-10-30) and an empty/broken scan cannot pick a Play app: IOS_ONLY is on the App Store only, ON_PLAY on both.
    IOS_ONLY, ON_PLAY = "6818607603", "6785004775"
    ANDROID = {ON_PLAY: {"ios_app_id": ON_PLAY, "key": "mochi",
                         "play_url": "https://play.google.com/store/apps/details?id=com.example.mochi"}}

    def fixed_android(self):
        return mock.patch.object(common, "android_apps", return_value=dict(self.ANDROID))

    def test_social_workflows_buffer_test_output(self):
        for name in (
            "portfolio-daily.yml",
            "telegram-daily.yml",
            "threads-post.yml",
        ):
            with self.subTest(workflow=name):
                workflow = os.path.join(
                    portfolio_daily.REPO_ROOT,
                    ".github",
                    "workflows",
                    name,
                )
                with open(workflow, encoding="utf-8") as workflow_file:
                    text = workflow_file.read()
                self.assertNotIn("test_social_posting.py -q\n", text)
                self.assertIn("test_social_posting.py -q -b", text)

    def test_published_history_uses_private_authenticated_endpoint(self):
        with mock.patch.object(
            devto_post,
            "request_json",
            return_value=[{"title": "Published"}],
        ) as request_json:
            articles = devto_post.published_articles("secret-key")

        self.assertEqual([{"title": "Published"}], articles)
        request = request_json.call_args.args[0]
        self.assertEqual(
            "https://dev.to/api/articles/me/published?per_page=100&page=1",
            request.full_url,
        )
        self.assertEqual("secret-key", request.get_header("Api-key"))

    def test_72_hour_gate_across_a_month_boundary(self):
        published = (
            {
                "title": "First",
                "published_at": "2026-01-30T10:00:00Z",
            },
        )
        before = dt.datetime(2026, 2, 2, 9, 59, 59, tzinfo=dt.timezone.utc)
        boundary = dt.datetime(2026, 2, 2, 10, 0, tzinfo=dt.timezone.utc)
        self.assertFalse(devto_post.publication_due(self.POOL, published, before))
        self.assertTrue(devto_post.publication_due(self.POOL, published, boundary))
        self.assertEqual(
            "Second",
            devto_post.next_unpublished(self.POOL, published)["title"],
        )

    def test_unrelated_recent_article_does_not_delay_pool(self):
        published = (
            {
                "title": "First",
                "published_at": "2026-02-01T00:00:00Z",
            },
            {
                "title": "Unrelated",
                "published_at": "2026-02-04T07:00:00Z",
            },
        )
        now = dt.datetime(2026, 2, 4, 8, 0, tzinfo=dt.timezone.utc)
        self.assertTrue(devto_post.publication_due(self.POOL, published, now))

    def test_dead_article_url_is_skipped_until_it_becomes_live(self):
        store = f"App Store: https://apps.apple.com/app/id{self.IOS_ONLY}?ct=dv"   # an iOS-only app: no Google Play link due
        pool = (
            {
                "title": "Unavailable",
                "body": f"Download https://example.com/missing\n{store}",
            },
            {
                "title": "Ready",
                "body": f"Read https://example.com/live\n{store}",
            },
        )
        with mock.patch.object(
            devto_post, "validate_url", side_effect=lambda url: "missing" not in url
        ), self.fixed_android():
            selected = devto_post.next_publishable(pool, ())
        self.assertEqual("Ready", selected["title"])

    def test_an_article_goes_out_only_with_the_download_links_of_the_apps_it_names(self):
        with self.fixed_android():
            self._check_article_links()

    def _check_article_links(self):
        ios_only = f"https://apps.apple.com/app/id{self.IOS_ONLY}?ct=dv"
        mochi = f"https://apps.apple.com/app/id{self.ON_PLAY}?ct=dv"      # live on Google Play (fixed snapshot)
        play = common.play_store_url(self.ON_PLAY, "dv")
        self.assertTrue(play)
        problems = devto_post.article_link_problems
        self.assertEqual(["no App Store download link in the article"], problems({"body": "Read https://example.com"}))
        self.assertEqual([], problems({"body": f"x {ios_only}"}))
        self.assertIn("no Google Play link", problems({"body": f"x {mochi}"})[0])
        self.assertEqual([], problems({"body": f"x {mochi}\nGoogle Play: {play}"}))
        self.assertIn("no Google Play link", problems({"body": f"{ios_only} {mochi}"})[0])   # one linked app is missing its Play link
        with mock.patch.object(common, "android_apps", return_value={}), \
                mock.patch.object(devto_post, "play_store_url", common.play_store_url):
            self.assertIn("cannot be decided", problems({"body": f"x {ios_only}"})[0])
        # next_publishable leaves such an article for later and _publish refuses it before any request
        article = {"title": "Bare", "body": "No link at all"}
        self.assertIsNone(devto_post.next_publishable((article,), ()))
        with mock.patch.object(devto_post, "request_json") as request, mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            with self.assertRaises(ValueError):
                devto_post._publish("secret-key", article)
        request.assert_not_called()
        self.assertIn("::error::", out.getvalue())

    def test_authenticated_history_read_403_is_an_explicit_failure(self):
        error = common.HTTPStatusError(
            "Dev.to authenticated articles read (page 1)",
            403,
        )
        with (
            mock.patch.dict(os.environ, {"DEVTO_API_KEY": "test-key"}),
            mock.patch.object(
                devto_post,
                "published_articles",
                side_effect=error,
            ),
        ):
            self.assertEqual(1, devto_post.main())

    def test_missing_api_key_preserves_queue_and_fails_closed(self):
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            self.assertEqual(1, devto_post.main())
        self.assertIn("queue preserved", stderr.getvalue())

    def test_rejected_api_key_preserves_queue_and_fails_closed(self):
        error = common.HTTPStatusError(
            "Dev.to authenticated articles read (page 1)",
            401,
        )
        with (
            mock.patch.dict(os.environ, {"DEVTO_API_KEY": "expired-key"}),
            mock.patch.object(
                devto_post,
                "published_articles",
                side_effect=error,
            ),
            mock.patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            self.assertEqual(1, devto_post.main())
        self.assertIn("HTTP 401", stderr.getvalue())
        self.assertIn("queue preserved", stderr.getvalue())

    def test_publish_401_preserves_queue_and_fails_closed(self):
        error = common.HTTPStatusError("Dev.to publish", 401)
        with (
            mock.patch.dict(os.environ, {"DEVTO_API_KEY": "expired-key"}),
            mock.patch.object(devto_post, "published_articles", return_value=[]),
            mock.patch.object(
                devto_post, "next_unpublished", return_value={"title": "Ready"}
            ),
            mock.patch.object(
                devto_post, "latest_pool_publication", return_value=None
            ),
            mock.patch.object(
                devto_post,
                "next_publishable",
                return_value={"title": "Ready", "body": "body"},
            ),
            mock.patch.object(devto_post, "_publish", side_effect=error),
            mock.patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            self.assertEqual(1, devto_post.main())
        self.assertIn("HTTP 401", stderr.getvalue())
        self.assertIn("queue preserved", stderr.getvalue())

    def test_publish_403_preserves_queue_and_fails_closed(self):
        error = common.HTTPStatusError("Dev.to publish", 403)
        with (
            mock.patch.dict(os.environ, {"DEVTO_API_KEY": "test-key"}),
            mock.patch.object(devto_post, "published_articles", return_value=[]),
            mock.patch.object(
                devto_post, "next_unpublished", return_value={"title": "Ready"}
            ),
            mock.patch.object(
                devto_post, "latest_pool_publication", return_value=None
            ),
            mock.patch.object(
                devto_post,
                "next_publishable",
                return_value={"title": "Ready", "body": "body"},
            ),
            mock.patch.object(devto_post, "_publish", side_effect=error),
            mock.patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            self.assertEqual(1, devto_post.main())
        self.assertIn("HTTP 403", stderr.getvalue())
        self.assertIn("did not publish", stderr.getvalue())

    def test_main_calculates_latest_pool_publication_once(self):
        latest = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
        with (
            mock.patch.dict(os.environ, {"DEVTO_API_KEY": "test-key"}),
            mock.patch.object(devto_post, "published_articles", return_value=[]),
            mock.patch.object(
                devto_post, "next_unpublished", return_value={"title": "Ready"}
            ),
            mock.patch.object(
                devto_post,
                "latest_pool_publication",
                return_value=latest,
            ) as latest_publication,
        ):
            self.assertEqual(0, devto_post.main())
        latest_publication.assert_called_once()


class TelegramReviewLinkTests(unittest.TestCase):
    """review_links.json: the daily Telegram post carries the existing-user review link only for the
    App x locale pairs whose category leader has <= 20 ratings; posts sent before it stay used."""

    USAGENOW, MOCHI = "6818607603", "6785004775"
    NOW = dt.datetime(2026, 10, 16, 1, 5, tzinfo=dt.timezone.utc)

    def item(self, app, lang):
        return {"app": app, "lang": lang, "text": "Quality copy", "url": f"https://apps.apple.com/app/id{app}",
                "source": "publisher_intent_catalog"}

    def test_only_listed_pairs_get_the_review_line(self):
        review = f"https://apps.apple.com/app/id{self.USAGENOW}?action=write-review"
        text = telegram_post.compose_text(self.item(self.USAGENOW, "ko"))
        self.assertIn(review, text)
        self.assertIn("📝 이미 이 앱을 사용 중이신가요? App Store에서 평가하거나 리뷰를 작성할 수 있습니다\n" + review, text)
        self.assertTrue(text.endswith(common.footer_for("ko")))
        first = next(part for part in text.split() if part.startswith("https://"))
        self.assertIn("ct=" + DL.app_campaign("telegram", self.USAGENOW) + "&", first)  # the download CTA stays first and attributed
        self.assertNotIn("ct=", review)
        self.assertIn("write-review", telegram_post.compose_text(self.item(self.USAGENOW, "en-US")))
        # Every other App x locale carries the same neutral line (gen_app_store_review_ctas REVIEW_LABELS),
        # once, after the download links (12 top-3 formula, 2026-10-20).
        for app, lang in ((self.USAGENOW, "de-DE"), (self.USAGENOW, "en-GB"), (self.MOCHI, "ko"),
                          ("6798814385", "zh-Hans")):
            with self.subTest(app=app, lang=lang):
                other = telegram_post.compose_text(self.item(app, lang))
                url = f"https://apps.apple.com/app/id{app}?action=write-review"
                self.assertEqual(1, other.count("action=write-review"))
                self.assertIn("📝 " + telegram_post.review_links.any_app_label(lang) + "\n" + url, other)
                self.assertLess(other.index("👉 https://apps.apple.com"), other.index(url))
                self.assertEqual([], telegram_post.download_link_problems(self.item(app, lang), other))
        self.assertNotIn("write-review", telegram_post.compose_text(self.item(self.MOCHI, "xx")))  # no reviewed label
        self.assertNotIn("write-review", telegram_post.compose_text(self.item(self.USAGENOW, "ko"), review=False))
        # The public-history reader still sees one App per post (both links name the same App ID).
        urls = [part for part in text.split() if part.startswith("https://apps.apple.com")]
        self.assertEqual({self.USAGENOW}, telegram_post._app_ids(urls))

    def test_posts_sent_before_the_review_line_count_as_used(self):
        target = self.item(self.USAGENOW, "ko")
        pool = [target]

        def candidates(pool_arg, channel, now):
            return pool_arg if channel == "telegram:asia" else [{"app": "7000000009"}]

        def ledger(digest):
            receipts = {} if digest is None else {"LumiApps2026/1": {
                "app_store_id": self.USAGENOW, "payload_digest": digest,
                "timestamp": "2026-10-10T01:00:00+00:00"}}
            return {"receipts": receipts, "intents": {}}

        with mock.patch.object(telegram_post, "channel_candidates", side_effect=candidates):
            self.assertIs(target, telegram_post.choose_unpublished(pool, ledger(None), self.NOW))
            for old in (telegram_post.compose_text(target, review=False),
                        telegram_post.compose_text(target, android=False, review=False),
                        telegram_post.compose_text(target)):
                with self.subTest(old=old[-80:]):
                    self.assertIsNone(
                        telegram_post.choose_unpublished(pool, ledger(telegram_post._digest(old)), self.NOW)
                    )


class TelegramCampaignAndPaidLocaleTest(unittest.TestCase):
    """Telegram text posts: per-app campaign token, posts sent with soc_tg_guide stay used, and the
    locale rotation leans on the paying markets without dropping the others."""

    NOW = dt.datetime(2026, 10, 16, 1, 5, tzinfo=dt.timezone.utc)

    def item(self, app, lang, key="mochi"):
        return {"app": app, "app_key": key, "lang": lang, "text": f"Quality copy {lang}",
                "url": f"https://apps.apple.com/app/id{app}", "source": "publisher_intent_catalog"}

    def test_token_names_the_app_and_can_name_the_locale(self):
        self.assertEqual("soc_tg_mochi", telegram_post.telegram_campaign(self.item("1", "zh-Hant")))
        self.assertEqual("soc_tg_mochi_zhhant", telegram_post.telegram_campaign(self.item("1", "zh-Hant"), True))
        self.assertEqual("soc_tg_guide", telegram_post.telegram_campaign({"app": "1", "lang": "en"}))
        longest = telegram_post.telegram_campaign(self.item("1", "zh-Hans", "claudeusagemini"), True)
        self.assertEqual("soc_tg_claudeusagemini_zhhans", longest)
        for key in ("claudeusagemini", "lumibopomofopro", "a" * 40):
            for with_locale in (False, True):
                token = telegram_post.telegram_campaign(self.item("1", "pt-BR", key), with_locale)
                self.assertRegex(token, r"^[a-z0-9_]{1,30}$")
                self.assertTrue(common.APP_STORE_CAMPAIGN_RE.fullmatch(token))
        text = telegram_post.compose_text(self.item("6785004775", "en-US"))
        first = next(part for part in text.split() if part.startswith("https://"))
        # the label names the app; the link carries the Telegram channel's campaign (download_links.coarse_campaign)
        self.assertEqual(["telegram"], urllib.parse.parse_qs(urllib.parse.urlsplit(first).query)["ct"])
        sent_before = telegram_post.compose_text(self.item("6785004775", "en-US"), channel_level=False)
        self.assertIn("ct=soc_tg_mochi&", sent_before)

    def test_posts_sent_with_the_shared_token_count_as_used(self):
        target = self.item("6785004775", "ko")

        def candidates(pool_arg, channel, now):
            return pool_arg if channel == "telegram:asia" else [{"app": "7000000009"}]

        def ledger(digest):
            return {"receipts": {"LumiApps2026/1": {
                "app_store_id": "6785004775", "payload_digest": digest,
                "timestamp": "2026-10-10T01:00:00+00:00"}}, "intents": {}}

        with mock.patch.object(telegram_post, "channel_candidates", side_effect=candidates):
            self.assertIs(target, telegram_post.choose_unpublished([target], ledger("x"), self.NOW))
            for ct in ("soc_tg_guide", "soc_tg_mochi", "soc_tg_mochi_ko"):
                for android in (True, False):
                    # texts sent before the channel-level campaign carried the label itself as ct
                    old = telegram_post.compose_text(target, android=android, ct=ct, channel_level=False)
                    self.assertIn(f"ct={ct}&", old)
                    with self.subTest(ct=ct, android=android):
                        self.assertIsNone(telegram_post.choose_unpublished(
                            [target], ledger(telegram_post._digest(old)), self.NOW))

    def test_paid_locales_lead_three_days_of_four_and_every_locale_stays(self):
        days = [dt.date(2026, 10, 18) + dt.timedelta(days=i) for i in range(24)]
        for zone, locales in telegram_post.TZ_LANGS.items():
            picks = [telegram_post.paid_locale_of_day(zone, d) for d in days]
            self.assertEqual(6, picks.count(None), zone)  # one long-tail day in four
            self.assertTrue(set(filter(None, picks)) <= set(locales), zone)
        asia = [telegram_post.paid_locale_of_day("asia", d) for d in days]
        self.assertGreater(asia.count("zh-Hant"), asia.count("ja"))
        self.assertGreater(asia.count("ja"), asia.count("ko"))
        self.assertGreater(asia.count("ko"), 0)
        americas = [telegram_post.paid_locale_of_day("americas", d) for d in days]
        self.assertGreater(americas.count("en-US"), americas.count("pt-BR"))
        eligible = [self.item("1", lang) for lang in ("ms", "ko", "mr-IN", "zh-Hant", "ja")] + \
                   [self.item("2", lang, "cyca") for lang in ("vi", "ja")]
        paid_day = next(d for d in days if telegram_post.paid_locale_of_day("asia", d) == "ja")
        ordered = telegram_post.paid_market_first(eligible, "asia", paid_day)
        self.assertEqual(sorted(map(id, eligible)), sorted(map(id, ordered)))  # nothing dropped
        self.assertEqual(["ja", "zh-Hant", "ko", "ms", "mr-IN"], [i["lang"] for i in ordered[:5]])
        self.assertEqual(["1"] * 5 + ["2"] * 2, [i["app"] for i in ordered])  # app rotation kept
        long_tail = next(d for d in days if telegram_post.paid_locale_of_day("asia", d) is None)
        self.assertEqual(eligible, telegram_post.paid_market_first(eligible, "asia", long_tail))

    def test_choose_unpublished_posts_the_paid_locale_of_the_day(self):
        pool = [self.item("6785004775", lang) for lang in ("mr-IN", "ms", "ko", "zh-Hant")]

        def candidates(pool_arg, channel, now):
            return pool_arg if channel == "telegram:asia" else [{"app": "7000000009"}]

        empty = {"receipts": {}, "intents": {}}
        for offset in range(8):
            now = self.NOW + dt.timedelta(days=offset)
            want = telegram_post.paid_locale_of_day("asia", now.date())
            with mock.patch.object(telegram_post, "channel_candidates", side_effect=candidates):
                picked = telegram_post.choose_unpublished(pool, empty, now)
            with self.subTest(day=now.date()):
                if want is None:
                    self.assertEqual("mr-IN", picked["lang"])  # long-tail day: the plain rotation
                elif want == "ja":
                    self.assertEqual("zh-Hant", picked["lang"])  # no ja copy: next paid locale
                else:
                    self.assertEqual(want, picked["lang"])


_POOL = []


def _ios_only_public_apps():
    """Public Apps with no live Google Play page in the snapshot (none once the whole catalog is on Play)."""
    android = common.android_apps()
    return [app for app in portfolio_daily.load_public_apps() if app.app_id not in android]


def _shared_pool():
    """telegram_post.load_pool() once for the link-coverage classes (it reads the whole intent catalog)."""
    if not _POOL:
        _POOL.append(telegram_post.load_pool())
    return _POOL[0]


class _LinkGuardCase(unittest.TestCase):
    """Shared setup: LINK_GUARD_LOG points at a temp file so refusals can be read back."""

    MOCHI, IOS_ONLY = "6785004775", "1000000001"  # Android-live / iOS-only App Store ids

    def setUp(self):
        handle, self.log_path = tempfile.mkstemp(suffix=".jsonl")
        os.close(handle)
        self.addCleanup(os.unlink, self.log_path)
        env = mock.patch.dict(os.environ, {"LINK_GUARD_LOG": self.log_path})
        env.start()
        self.addCleanup(env.stop)

    def refusals(self):
        with open(self.log_path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def queued(self, app, ct="bm_mochi_us_th"):
        post = {"app_id": app, "ct": ct, "app": "x", "date": "2026-10-20", "text": "Pain line, no URL"}
        store, play = threads_post.queued_link_urls(post)
        return post, threads_post.queued_links(post), store, play


_REAL_FIND_OWN_LINK_REPLY = threads_post.find_own_link_reply  # the tests below patch the module attribute


class ThreadsLinkReplyTests(_LinkGuardCase):
    """Owner rule 2026-10-17: every Threads post gets its app's direct download link in the first reply;
    the reply is checked, retried, and a final failure is loud (::error:: and a log line), never silent."""

    def setUp(self):
        super().setUp()
        self.sleeper = mock.Mock()
        out = mock.patch("sys.stdout", new_callable=io.StringIO)
        err = mock.patch("sys.stderr", new_callable=io.StringIO)
        self.out, self.err = out.start(), err.start()
        self.addCleanup(out.stop)
        self.addCleanup(err.stop)
        look = mock.patch.object(threads_post, "find_own_link_reply", return_value=None)  # never the network
        self.look = look.start()
        self.addCleanup(look.stop)

    def reply(self, links, store, play, **kw):
        return threads_post.publish_link_reply("tok", "uid", "m1", links, store, play, sleeper=self.sleeper, **kw)

    def test_a_retry_does_not_double_a_reply_that_was_published_after_all(self):
        _, links, store, play = self.queued(self.IOS_ONLY, "soc_th_guide")
        self.look.return_value = "r-early"
        with mock.patch.object(threads_post, "publish_post", side_effect=[common.RequestError("timeout"), "r2"]) as publish:
            self.assertEqual("r-early", self.reply(links, store, play))
        self.assertEqual(1, publish.call_count, "once our own reply with the link is found nothing is posted again")
        self.assertEqual([], self.refusals())

    def test_find_own_link_reply_reads_only_our_replies_with_the_link(self):
        _, links, store, play = self.queued(self.MOCHI)

        class Resp:
            def __init__(self, rows):
                self.rows = rows

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"data": self.rows}).encode()

        def opener(rows):
            return lambda url, timeout=30: Resp(rows)

        def boom(url, timeout=30):
            raise OSError("down")

        find = _REAL_FIND_OWN_LINK_REPLY
        self.assertEqual("r7", find("tok", "m1", store, play, opener=opener([{"id": "r7", "text": links, "is_reply_owned_by_me": True}])))
        self.assertIsNone(find("tok", "m1", store, play, opener=opener([{"id": "r8", "text": links, "is_reply_owned_by_me": False}])))
        partial = [{"id": "r9", "text": links.splitlines()[0], "is_reply_owned_by_me": True}]  # lacks the Play link
        self.assertIsNone(find("tok", "m1", store, play, opener=opener(partial)))
        with self.assertRaises(threads_post.LookupFailed):   # a failed look is not "no reply yet"
            find("tok", "m1", store, play, opener=boom)

    def test_a_retry_that_cannot_look_does_not_post_a_second_reply(self):
        _, links, store, play = self.queued(self.IOS_ONLY, "soc_th_guide")
        self.look.side_effect = threads_post.LookupFailed("down")
        with mock.patch.object(threads_post, "publish_post", side_effect=common.RequestError("timeout")) as publish:
            self.assertIsNone(self.reply(links, store, play))
        self.assertEqual(1, publish.call_count, "the first try failed, the look failed: nothing more is posted")
        self.assertTrue(self.refusals(), "and it is loud")

    def test_the_reply_with_the_link_is_posted_once_under_the_post(self):
        _, links, store, play = self.queued(self.IOS_ONLY, "soc_th_guide")
        with mock.patch.object(threads_post, "publish_post", return_value="r1") as publish:
            self.assertEqual("r1", self.reply(links, store, play))
        publish.assert_called_once()
        self.assertEqual("m1", publish.call_args.kwargs["reply_to"])
        self.assertEqual(links, publish.call_args.args[2])
        self.assertIn("apps.apple.com/app/id" + self.IOS_ONLY, links)
        self.assertNotIn("play.google.com", links)
        self.assertEqual("", self.out.getvalue())

    def test_an_android_app_reply_carries_google_play_too(self):
        _, links, store, play = self.queued(self.MOCHI)
        self.assertIn("apps.apple.com/app/id" + self.MOCHI, links)
        self.assertIn("play.google.com/store/apps/details?id=", links)
        with mock.patch.object(threads_post, "publish_post", return_value="r1") as publish:
            self.assertEqual("r1", self.reply(links, store, play))
            # The App Store line alone does not satisfy an Android app: nothing is sent.
            publish.reset_mock()
            self.assertIsNone(self.reply(links.splitlines()[0], store, play))
        publish.assert_not_called()
        self.assertIn("Google Play", self.refusals()[-1]["problems"][0])

    def test_a_reply_without_this_apps_link_is_refused_and_nothing_is_called(self):
        _, links, store, play = self.queued(self.MOCHI)
        other = threads_post.queued_links({"app_id": self.IOS_ONLY, "ct": "bm_mochi_us_th"})
        for text in ("Link in the comments", "", other, "https://example.com/get-it", "App Store: not-a-link"):
            with self.subTest(text=text):
                with mock.patch.object(threads_post, "publish_post") as publish:
                    self.assertIsNone(self.reply(text, store, play))
                publish.assert_not_called()
        self.assertEqual(5, len(self.refusals()))
        self.assertIn("::error::", self.out.getvalue())
        self.sleeper.assert_not_called()

    def test_a_failed_reply_is_retried_with_backoff_and_then_goes_out(self):
        _, links, store, play = self.queued(self.IOS_ONLY, "soc_th_guide")
        errors = [common.RequestError("down"), common.HTTPStatusError("Threads publish", 500), "r9"]
        with mock.patch.object(threads_post, "publish_post", side_effect=errors) as publish:
            self.assertEqual("r9", self.reply(links, store, play))
        self.assertEqual(3, publish.call_count)
        self.assertEqual([mock.call(15), mock.call(45)], self.sleeper.call_args_list)
        self.assertEqual([], self.refusals())  # it did go out: nothing to report
        self.assertIn("attempt 2/3 failed (HTTPStatusError 500)", self.err.getvalue())
        self.assertNotIn("down", self.err.getvalue())  # failure notes name the class, never the message

    def test_a_reply_that_never_posts_is_reported_not_swallowed(self):
        _, links, store, play = self.queued(self.MOCHI)
        with mock.patch.object(threads_post, "publish_post", side_effect=common.RequestError("down")) as publish:
            self.assertIsNone(self.reply(links, store, play))
        self.assertEqual(threads_post.LINK_REPLY_TRIES, publish.call_count)
        self.assertEqual(1, len(self.refusals()))
        self.assertIn("download link reply was not posted", self.refusals()[0]["problems"][0])
        self.assertIn("::error::", self.out.getvalue())

    def test_an_unpostable_reply_is_not_retried_but_still_reported(self):
        _, links, store, play = self.queued(self.IOS_ONLY, "soc_th_guide")
        with mock.patch.object(threads_post, "publish_post", side_effect=ValueError("too long")) as publish:
            self.assertIsNone(self.reply(links, store, play))
        publish.assert_called_once()
        self.assertEqual(1, len(self.refusals()))


class ThreadsLinkedPostTests(_LinkGuardCase):
    """publish_linked and the threads_post.main paths: the post and its link reply as one unit."""

    def setUp(self):
        super().setUp()
        self.sleeper = mock.Mock()
        for target in ("sys.stdout", "sys.stderr"):
            patcher = mock.patch(target, new_callable=io.StringIO)
            setattr(self, "out" if target == "sys.stdout" else "err", patcher.start())
            self.addCleanup(patcher.stop)
        look = mock.patch.object(threads_post, "find_own_link_reply", return_value=None)  # the look worked, no reply yet
        look.start()
        self.addCleanup(look.stop)

    def linked(self, app=None, ct="bm_mochi_us_th", **kw):
        post, links, store, play = self.queued(app or self.MOCHI, ct)
        return threads_post.publish_linked("tok", "uid", post["text"], links, store, play, sleeper=self.sleeper,
                                           find=kw.pop("find", lambda *_: None), **kw)

    def test_post_then_reply_and_the_main_text_stays_link_free(self):
        with mock.patch.object(threads_post, "publish_post", side_effect=["m1", "r1"]) as publish:
            result = self.linked()
        self.assertEqual(("m1", True), tuple(result))
        main_call, reply_call = publish.call_args_list
        self.assertNotIn("http", main_call.args[2])
        self.assertNotIn("reply_to", main_call.kwargs)
        self.assertEqual("m1", reply_call.kwargs["reply_to"])
        self.assertIn("apps.apple.com/app/id" + self.MOCHI, reply_call.args[2])
        self.assertIn("play.google.com", reply_call.args[2])

    def test_the_post_does_not_go_out_when_its_link_cannot_be_built(self):
        post, links, store, play = self.queued(self.MOCHI)
        find = mock.Mock()
        with mock.patch.object(threads_post, "publish_post") as publish:
            for bad in ("Link in the comments", links.splitlines()[0]):  # none / App Store only for an Android app
                result = threads_post.publish_linked("tok", "uid", post["text"], bad, store, play,
                                                     sleeper=self.sleeper, find=find)
                self.assertEqual((None, False), tuple(result))
        publish.assert_not_called()
        find.assert_not_called()
        self.assertEqual(2, len(self.refusals()))

    def test_a_failed_reply_leaves_the_post_recorded_and_is_reported(self):
        failures = [common.RequestError("down")] * threads_post.LINK_REPLY_TRIES
        with mock.patch.object(threads_post, "publish_post", side_effect=["m1", *failures]) as publish:
            result = self.linked()
        self.assertEqual(("m1", False), tuple(result))
        self.assertEqual(1 + threads_post.LINK_REPLY_TRIES, publish.call_count)
        self.assertEqual(1, sum(1 for c in publish.call_args_list if "reply_to" not in c.kwargs))  # posted once
        self.assertEqual(1, len(self.refusals()))

    def test_a_rerun_only_adds_the_missing_reply_under_the_post_that_is_up(self):
        with mock.patch.object(threads_post, "publish_post", return_value="r1") as publish:
            result = self.linked(find=lambda *_: "m-existing")
        self.assertEqual(("m-existing", True), tuple(result))
        publish.assert_called_once()
        self.assertEqual("m-existing", publish.call_args.kwargs["reply_to"])

    TODAY = "2026-10-20T03:00:00+0000"   # Taiwan 2026-10-20 11:00

    def test_find_own_post_matches_the_text_and_never_guesses_when_the_look_fails(self):
        rows = [{"id": "1", "text": "other", "timestamp": self.TODAY},
                {"id": "2", "text": "  Pain line,   no URL \n", "timestamp": self.TODAY}]
        opener = mock.Mock(return_value=FakeResponse(json.dumps({"data": rows}).encode()))
        self.assertEqual("2", threads_post.find_own_post("tok", "Pain line, no URL", dt.date(2026, 10, 20), opener))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(opener.call_args.args[0]).query)
        self.assertEqual("1792425600", query["since"][0])  # Taiwan midnight of 2026-10-20 (UTC 10-19 16:00)
        self.assertIsNone(threads_post.find_own_post("tok", "never posted", dt.date(2026, 10, 20), opener))
        down = mock.Mock(side_effect=urllib.error.URLError("offline"))
        with self.assertRaises(threads_post.LookupFailed):   # a failed look is not "not posted yet"
            threads_post.find_own_post("tok", "Pain line, no URL", dt.date(2026, 10, 20), down)
        self.assertNotIn("tok", self.err.getvalue())

    def test_find_own_post_matches_a_long_text_the_platform_returns_cut_off(self):
        long_text = "A long hook line that goes on and on about one small problem. " * 6
        rows = [{"id": "9", "text": long_text[:150], "timestamp": self.TODAY}]
        opener = mock.Mock(return_value=FakeResponse(json.dumps({"data": rows}).encode()))
        self.assertEqual("9", threads_post.find_own_post("tok", long_text, dt.date(2026, 10, 20), opener))
        short = [{"id": "8", "text": "Short", "timestamp": self.TODAY}]
        opener = mock.Mock(return_value=FakeResponse(json.dumps({"data": short}).encode()))
        self.assertIsNone(threads_post.find_own_post("tok", "Short but different", dt.date(2026, 10, 20), opener))

    def find_in(self, rows, text="Pain line, no URL", day=dt.date(2026, 10, 20)):
        opener = mock.Mock(return_value=FakeResponse(json.dumps({"data": rows}).encode()))
        return threads_post.find_own_post("tok", text, day, opener)

    def test_find_own_post_never_takes_an_older_copy_of_the_same_text_for_todays_post(self):
        # the series repeats a text after a day or more and the API's `since` is not trusted to cut it off:
        # yesterday's copy standing in for today's would end the step green with nothing posted
        text = "Pain line, no URL"
        yesterday = {"id": "old", "text": text, "timestamp": "2026-10-19T03:00:00+0000"}     # Taiwan 10-19 11:00
        just_before = {"id": "edge", "text": text, "timestamp": "2026-10-19T15:59:59+0000"}   # Taiwan 10-19 23:59:59
        self.assertIsNone(self.find_in([yesterday, just_before]))
        midnight = {"id": "new", "text": text, "timestamp": "2026-10-19T16:00:00+0000"}      # Taiwan 10-20 00:00:00
        self.assertEqual("new", self.find_in([yesterday, just_before, midnight]))
        self.assertEqual("new", self.find_in([yesterday, {**midnight, "timestamp": "2026-10-19T16:00:00+00:00"}]))
        after = {"id": "later", "text": text, "timestamp": "2026-10-20T16:00:00+0000"}       # Taiwan 10-21 00:00:00
        self.assertIsNone(self.find_in([after]))   # a later day's copy is no more this day's than an earlier one
        self.assertEqual("new", self.find_in([after, midnight, yesterday]))

    def test_find_own_post_cannot_tell_when_a_copy_has_no_readable_timestamp(self):
        for stamp in (None, "", "yesterday", "2026-10-20"):
            row = {"id": "x", "text": "Pain line, no URL"}
            if stamp is not None:
                row["timestamp"] = stamp
            with self.subTest(stamp=stamp):
                with self.assertRaises(threads_post.LookupFailed):
                    self.find_in([row])
        # a row of other text without a timestamp is of no interest, and an unreadable copy is not hidden by a
        # readable older one (the order the API returns rows in is not relied on)
        self.assertIsNone(self.find_in([{"id": "o", "text": "other"}]))
        with self.assertRaises(threads_post.LookupFailed):
            self.find_in([{"id": "old", "text": "Pain line, no URL", "timestamp": "2026-10-19T03:00:00+0000"},
                          {"id": "x", "text": "Pain line, no URL"}])

    def test_a_series_text_that_was_posted_yesterday_is_posted_again_today(self):
        post, links, store, play = self.queued(self.MOCHI)
        rows = [{"id": "yesterday", "text": post["text"], "timestamp": "2026-10-19T03:00:00+0000"}]
        opener = mock.Mock(return_value=FakeResponse(json.dumps({"data": rows}).encode()))

        def find(token, text, day):
            return threads_post.find_own_post(token, text, dt.date(2026, 10, 20), opener)

        with mock.patch.object(threads_post, "publish_post", side_effect=["today", "r1"]) as publish:
            result = threads_post.publish_linked("tok", "uid", post["text"], links, store, play,
                                                 sleeper=self.sleeper, find=find)
        self.assertEqual(("today", True), tuple(result))   # a new post, not the old id reported as today's
        self.assertEqual(2, publish.call_count)

    def test_a_rerun_does_not_add_a_second_reply_when_one_is_already_up(self):
        post, links, store, play = self.queued(self.MOCHI, "bm_mochi_us_th")
        look = mock.Mock(return_value="r-existing")
        with mock.patch.object(threads_post, "publish_post") as publish:
            result = threads_post.publish_linked("tok", "uid", post["text"], links, store, play, sleeper=self.sleeper,
                                                 find=lambda *_: "m-existing", find_reply=look)
        self.assertEqual(("m-existing", True), tuple(result))
        publish.assert_not_called()
        look.assert_called_once()
        self.assertEqual([], self.refusals())

    def test_a_rerun_posts_no_reply_when_it_cannot_tell_whether_one_is_up(self):
        post, links, store, play = self.queued(self.MOCHI, "bm_mochi_us_th")
        look = mock.Mock(side_effect=threads_post.LookupFailed("down"))
        with mock.patch.object(threads_post, "publish_post") as publish:
            result = threads_post.publish_linked("tok", "uid", post["text"], links, store, play, sleeper=self.sleeper,
                                                 find=lambda *_: "m-existing", find_reply=look)
        self.assertEqual(("m-existing", False), tuple(result))
        publish.assert_not_called()
        self.assertEqual(1, len(self.refusals()))

    def test_nothing_is_posted_when_it_cannot_tell_whether_the_post_is_already_up(self):
        post, links, store, play = self.queued(self.MOCHI, "bm_mochi_us_th")

        def down(*_):
            raise threads_post.LookupFailed("down")
        with mock.patch.object(threads_post, "publish_post") as publish:
            result = threads_post.publish_linked("tok", "uid", post["text"], links, store, play, sleeper=self.sleeper,
                                                 find=down)
        self.assertEqual((None, False), tuple(result))
        publish.assert_not_called()   # a second copy of the post is worse than a late one
        self.assertEqual(1, len(self.refusals()))

    # ---- threads_post.main()

    def run_main(self, *, queued=None, item=None, publish=None, find=None):
        env = {"THREADS_TOKEN": "tok", "THREADS_USER_ID": "uid", "THREADS_SLOT": ""}
        pick = (item, "text") if item else None
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(urllib.request, "urlopen", side_effect=OSError("offline")),
            mock.patch.object(threads_post, "queued_today", return_value=queued),
            mock.patch("countdown_cards.due", return_value=False),
            mock.patch.object(telegram_post, "load_pool", return_value=[item] if item else []),
            mock.patch.object(threads_post, "pick_postable", return_value=pick),
            mock.patch.object(threads_post, "find_own_post", return_value=find),
            mock.patch.object(threads_post, "publish_post", side_effect=publish) as posted,
            mock.patch("time.sleep") as slept,
        ):
            return threads_post.main(), posted, slept

    def queued_post(self, app):
        return {"date": "2026-10-20", "app": "x", "app_id": app, "ct": "bm_mochi_us_th", "task": "t",
                "text": "Pain line, no URL. Link in the comments."}

    def test_main_queued_post_goes_out_with_its_link_reply(self):
        rc, posted, _ = self.run_main(queued=self.queued_post(self.MOCHI), publish=["m1", "r1"])
        self.assertEqual(0, rc)
        self.assertEqual(2, posted.call_count)
        self.assertIn("id" + self.MOCHI, posted.call_args_list[1].args[2])
        self.assertIn("play.google.com", posted.call_args_list[1].args[2])  # Android app
        rc, posted, _ = self.run_main(queued=self.queued_post(self.IOS_ONLY), publish=["m2", "r2"])
        self.assertEqual(0, rc)
        self.assertNotIn("play.google.com", posted.call_args_list[1].args[2])

    def test_main_queued_post_whose_reply_keeps_failing_ends_red_without_reposting(self):
        publish = ["m1"] + [common.RequestError("down")] * threads_post.LINK_REPLY_TRIES
        rc, posted, slept = self.run_main(queued=self.queued_post(self.MOCHI), publish=publish)
        self.assertEqual(1, rc)
        self.assertEqual(1, sum(1 for c in posted.call_args_list if "reply_to" not in c.kwargs))
        self.assertEqual([mock.call(15), mock.call(45)], slept.call_args_list)
        self.assertIn("::error::", self.out.getvalue())
        self.assertEqual(1, len(self.refusals()))

    def test_main_queued_post_with_no_known_app_posts_nothing(self):
        for broken in ("not-a-number", None):
            with self.subTest(app_id=broken):
                rc, posted, _ = self.run_main(queued=self.queued_post(broken), publish=["m1", "r1"])
                self.assertEqual(1, rc)
                posted.assert_not_called()

    def test_main_rerun_of_a_red_slot_does_not_repost_the_queued_post(self):
        rc, posted, _ = self.run_main(queued=self.queued_post(self.MOCHI), publish=["r1"], find="m-existing")
        self.assertEqual(0, rc)
        posted.assert_called_once()
        self.assertEqual("m-existing", posted.call_args.kwargs["reply_to"])

    def test_main_rerun_whose_lookup_fails_posts_nothing_and_ends_red(self):
        env = {"THREADS_TOKEN": "tok", "THREADS_USER_ID": "uid", "THREADS_SLOT": ""}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(urllib.request, "urlopen", side_effect=OSError("offline")),
            mock.patch.object(threads_post, "queued_today", return_value=self.queued_post(self.MOCHI)),
            mock.patch.object(threads_post, "find_own_post", side_effect=threads_post.LookupFailed("down")),
            mock.patch.object(threads_post, "publish_post") as posted,
            mock.patch("time.sleep"),
        ):
            rc = threads_post.main()
        self.assertEqual(1, rc)
        posted.assert_not_called()
        self.assertIn("::error::", self.out.getvalue())

    def test_main_picture_post_gets_the_link_reply_and_fails_red_without_it(self):
        item = {"app": self.MOCHI, "url": f"https://apps.apple.com/app/id{self.MOCHI}", "text": "Pain line",
                "lang": "en", "image_url": None}
        rc, posted, _ = self.run_main(item=item, publish=["m1", "r1"])
        self.assertEqual(0, rc)
        reply = posted.call_args_list[1]
        self.assertEqual("m1", reply.kwargs["reply_to"])
        self.assertIn("id" + self.MOCHI, reply.args[2])
        self.assertIn("play.google.com", reply.args[2])
        publish = ["m1"] + [common.HTTPStatusError("Threads publish", 500)] * threads_post.LINK_REPLY_TRIES
        rc, posted, _ = self.run_main(item=item, publish=publish)
        self.assertEqual(1, rc)
        self.assertEqual(1, sum(1 for c in posted.call_args_list if "reply_to" not in c.kwargs))

    def test_main_picture_post_with_a_broken_app_id_posts_nothing(self):
        item = {"app": "abc", "url": "https://apps.apple.com/app/id1", "text": "Pain line", "lang": "en"}
        rc, posted, _ = self.run_main(item=item, publish=["m1", "r1"])
        self.assertEqual(1, rc)
        posted.assert_not_called()


class ThreadsPoolLinkCoverageTests(unittest.TestCase):
    """Every post the Threads paths can send has a link reply that passes the download-link check."""

    @classmethod
    def setUpClass(cls):
        cls.pool = _shared_pool()

    def test_every_pool_item_has_a_checked_link_reply(self):
        bad, android = [], 0
        for item in self.pool:
            store, play = threads_post.item_link_urls(item)
            android += bool(play)
            problems = DL.threads_reply_problems(threads_post.compose_links(item), store, play)
            if problems:
                bad.append((item.get("app"), item.get("lang"), problems))
        self.assertEqual([], bad[:10])
        self.assertTrue(0 < android <= len(self.pool), "the pool must hold Android apps")
        if _ios_only_public_apps():
            self.assertLess(android, len(self.pool), "iOS-only apps must reach the pool too")

    def test_publisher_intent_bodies_stay_link_free_and_fit(self):
        bad = [(item["app"], item["lang"]) for item in self.pool
               if item.get("source") == "publisher_intent_catalog"
               and ("http" in threads_post.compose_body(item)
                    or len(threads_post.compose_body(item)) > threads_post.MAX_POST_CHARS)]
        self.assertEqual([], bad[:10])

    def test_every_queued_post_has_a_checked_link_reply(self):
        import threads_series
        queues = {"threads-queue": [], "evening": threads_series.load_evening_queue(threads_series.EVENING_QUEUE)}
        with open(threads_post.QUEUE, encoding="utf-8") as handle:
            queues["threads-queue"] = json.load(handle)["posts"]
        series = threads_series.load()["series"]
        queues["series"] = [{"app_id": s["app_id"], "ct": s["ct"]} for s in series.values()]
        bad = []
        for name, posts in queues.items():
            self.assertTrue(posts, name)
            for post in posts:
                store, play = threads_post.queued_link_urls(post)
                problems = DL.threads_reply_problems(threads_post.queued_links(post), store, play)
                if problems:
                    bad.append((name, post.get("date"), post.get("app"), problems))
        self.assertEqual([], bad)


class TelegramDownloadLinkTests(_LinkGuardCase):
    """telegram_post.make_intent: a text without the app's direct download link is never reserved or sent."""

    CONTEXT = {"slot": "2026-10-17T01:00:00+00:00", "source_sha": "1" * 40, "generation_digest": "2" * 64,
               "catalog_digest": "3" * 64, "roster_digest": "4" * 64, "run_id": "1", "run_attempt": "1",
               "now": dt.datetime(2026, 10, 17, 1, 5, tzinfo=dt.timezone.utc)}

    def item(self, app, lang=None, text="Quality copy"):
        return {"app": app, "lang": lang or telegram_post.TZ_LANGS["asia"][0], "text": text,
                "url": f"https://apps.apple.com/app/id{app}", "source": "publisher_intent_catalog"}

    def setUp(self):
        super().setUp()
        # main() runs on the real calendar: keep the channel rotation holdout week from skipping the post.
        holdout = mock.patch.object(telegram_post.CR, "paused_notice", return_value=False)
        holdout.start()
        self.addCleanup(holdout.stop)
        for target in ("sys.stdout", "sys.stderr"):
            patcher = mock.patch(target, new_callable=io.StringIO)
            setattr(self, "out" if target == "sys.stdout" else "err", patcher.start())
            self.addCleanup(patcher.stop)

    def test_texts_with_the_link_pass_and_carry_play_for_android_apps(self):
        ios = telegram_post.make_intent(self.item(self.IOS_ONLY), self.CONTEXT)
        self.assertIn("apps.apple.com/app/id" + self.IOS_ONLY, ios["text"])
        self.assertNotIn("play.google.com", ios["text"])
        # A post with the existing-user review link still carries the download link first.
        reviewed = telegram_post.make_intent(self.item("6818607603", "ko"), self.CONTEXT)
        self.assertIn("write-review", reviewed["text"])
        self.assertIn("ct=" + DL.app_campaign("telegram", "6818607603") + "&", reviewed["text"].split("👉 ")[1].split()[0])
        android = telegram_post.make_intent(self.item(self.MOCHI), self.CONTEXT)
        self.assertIn("apps.apple.com/app/id" + self.MOCHI, android["text"])
        self.assertIn("play.google.com/store/apps/details?id=", android["text"])
        self.assertEqual("", self.out.getvalue())

    def test_a_text_without_the_link_is_refused_loudly(self):
        review = f"https://apps.apple.com/app/id{self.MOCHI}?action=write-review"
        cases = {
            "no link at all": ("Quality copy\n\n— Lumi Studio", self.IOS_ONLY),
            "another app's link": (f"Quality copy\n\n👉 https://apps.apple.com/app/id{self.IOS_ONLY}?pt=1&ct=x&mt=8",
                                   self.MOCHI),
            "Android app without Google Play": (f"Q\n\n👉 https://apps.apple.com/app/id{self.MOCHI}?pt=1&ct=x&mt=8",
                                                self.MOCHI),
        }
        for name, (text, app) in cases.items():
            with self.subTest(name), mock.patch.object(telegram_post, "compose_text", return_value=text):
                with self.assertRaises(DL.MissingDownloadLink):
                    telegram_post.make_intent(self.item(app), self.CONTEXT)
        self.assertEqual(3, len(self.refusals()))
        self.assertIn("::error::", self.out.getvalue())
        # The write-a-review link points at the store page too, but it is not the download link.
        label = "Rate us on the App Store"
        with mock.patch.object(telegram_post.review_links, "for_official", return_value={"label": label, "url": review}):
            self.assertTrue(telegram_post.download_link_problems(self.item(self.MOCHI), f"Q\n\n{label}\n{review}"))

    def test_publish_once_sends_and_reserves_nothing_without_the_link(self):
        ledger, store = {"intents": {}, "receipts": {}}, mock.Mock(spec=telegram_post.GitHubLedger)
        with (
            mock.patch.object(telegram_post, "choose_unpublished", return_value=self.item(self.MOCHI)),
            mock.patch.object(telegram_post, "compose_text", return_value="Quality copy, no link"),
            mock.patch.object(telegram_post, "_publish_item") as send,
        ):
            with self.assertRaises(ValueError):
                telegram_post.publish_once([], ledger, store, self.CONTEXT, "token", {"id": -1})
        send.assert_not_called()
        self.assertEqual({}, ledger["intents"])
        store.save.assert_not_called()

    def test_main_ends_red_when_the_link_check_refuses(self):
        store = mock.Mock(spec=telegram_post.GitHubLedger)
        store.load.return_value = {"intents": {}, "receipts": {}}
        with (
            mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "@c", "GITHUB_TOKEN": "g"}),
            mock.patch.object(telegram_post, "production_context", return_value={"source_sha": "1" * 40}),
            mock.patch.object(telegram_post, "load_pool", return_value=[]),
            mock.patch.object(telegram_post, "GitHubLedger", return_value=store),
            mock.patch.object(telegram_post, "read_native_chat", return_value={"id": -1}),
            mock.patch.object(telegram_post, "reconcile_pending"),
            mock.patch.object(telegram_post, "page_unready_apps", return_value=frozenset()),
            mock.patch.object(telegram_post, "publish_once", side_effect=DL.MissingDownloadLink("no link")),
        ):
            self.assertEqual(1, telegram_post.main([]))
        self.assertIn("blocked/failed", self.err.getvalue())


class TelegramPoolLinkCoverageTests(unittest.TestCase):
    """The whole Telegram pool (publisher intent catalog and telegram_posts.json): every text composes
    with the app's direct download link, or the pool is wrong and must be fixed."""

    @classmethod
    def setUpClass(cls):
        cls.pool = _shared_pool()

    def test_every_pool_item_composes_a_text_with_its_download_link(self):
        bad, android, sources = [], 0, set()
        for item in self.pool:
            text = telegram_post.compose_text(item)
            problems = telegram_post.download_link_problems(item, text)
            android += "play.google.com" in text
            sources.add(item.get("source"))
            if problems:
                bad.append((item.get("app"), item.get("lang"), item.get("source"), problems))
        self.assertEqual([], bad[:10], f"{len(bad)} of {len(self.pool)} pool texts miss the download link")
        self.assertIn("publisher_intent_catalog", sources)
        self.assertGreater(len(sources), 1, "telegram_posts.json items are part of the pool too")
        self.assertTrue(0 < android <= len(self.pool), "the pool must hold Android apps")
        if _ios_only_public_apps():
            self.assertLess(android, len(self.pool), "iOS-only apps must reach the pool too")

    def test_every_item_of_telegram_posts_json_that_can_post_has_its_link(self):
        with open(os.path.join(HERE, "telegram_posts.json"), encoding="utf-8") as handle:
            static = json.load(handle)
        live = {item["app"] for item in self.pool}
        for item in static:
            if str(item.get("app")) not in live:
                continue  # load_pool() leaves apps outside the live roster out: they are never posted
            item = dict(item, url=common.canonical_app_store_url(f"https://apps.apple.com/app/id{item['app']}"))
            with self.subTest(app=item["app"], lang=item.get("lang")):
                self.assertEqual([], telegram_post.download_link_problems(item, telegram_post.compose_text(item)))


class TelegramManualQueueTests(unittest.TestCase):
    """telegram-manual-queue.json (hand-written reviewed posts): the way a reviewed row reaches the channel,
    and every gate it still passes. The rotation itself (choose_unpublished) is not changed."""

    SNAPPORT, SNAPPORT_LITE, KUMO = "6780575828", "6792856304", "6830824515"
    JELLYDAY, OFF_ROSTER = "6835673714", "9999999999"
    DAY = dt.date(2026, 11, 22)
    EMPTY = {"receipts": {}, "intents": {}}

    @classmethod
    def setUpClass(cls):
        cls.pool = _shared_pool()
        cls.pairs = {(str(i["app"]), i["lang"]): i for i in cls.pool if i.get("source") == "publisher_intent_catalog"}
        cls.names = telegram_post._catalog_names()
        # Two ordinary Apps of today's roster that the catalog can post in every language the fixtures use, so
        # a roster or market change never turns these tests (run before every post) red by itself.
        special = set(telegram_post.MANUAL_BANNED_COPY) | set(DL.RESTRICTED_COPY_APPS)
        cls.APP_A, cls.APP_B = sorted(
            app for app in {app for app, _lang in cls.pairs}
            if app not in special and all(
                (app, lang) in cls.pairs and (lang, app) not in telegram_post.MARKET_ROUTING_EXCLUSIONS
                for lang in ("en-US", "ja", "en-GB", "de-DE")
            )
        )[:2]

    # ---- fixtures
    def row(self, row_id="tg_onepageppt_us_fixture", lang="en-US", app=None, text=None, **extra):
        text = "Fixture words for one slide, written by hand." if text is None else text
        row = {"id": row_id, "lang": lang, "app": app or self.APP_A, "text": text,
               "review": {"receipt": "reports/fixture_receipt.md", "reviewed_on": "2026-11-22",
                          "text_sha256": telegram_post._digest(text)}}
        row.update(extra)
        return row

    def load(self, rows, hold=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "queue.json"
            path.write_text(json.dumps({"schema_version": 1, "hold_apps": hold or {}, "posts": rows},
                                       ensure_ascii=False), encoding="utf-8")
            return telegram_post.load_manual_queue(self.pool, path, self.names)

    def item(self, **kwargs):
        items, refused = self.load([self.row(**kwargs)])
        self.assertEqual({}, refused)
        return items[0]

    def at(self, hour, day=None):
        return dt.datetime.combine(day or self.DAY, dt.time(hour, 5), tzinfo=dt.timezone.utc)

    def choose(self, queue, hour, ledger=None, day=None, blocked=(), qa=None, skip=frozenset()):
        """choose_manual at one slot, with the day's other-channel picks replaced by `blocked`."""
        def candidates(pool, channel, now):
            return [{"app": app} for app in blocked] or [{"app": "7000000009"}]
        with mock.patch.object(telegram_post, "channel_candidates", side_effect=candidates):
            return telegram_post.choose_manual(queue, self.pool, ledger or self.EMPTY, self.at(hour, day),
                                               skip_apps=skip, qa=qa or (lambda item: []))

    def sent(self, item, hour=1, day=None, status="confirmed", manual=True):
        """A ledger in which `item` took the slot at `hour` of `day`."""
        slot = dt.datetime.combine(day or self.DAY, dt.time(hour), tzinfo=dt.timezone.utc).isoformat()
        text = telegram_post.compose_text(item)
        intent = {"slot": slot, "status": status, "app_store_id": item["app"],
                  "payload_digest": telegram_post._digest(text)}
        if manual:
            intent["manual_id"] = item["manual_id"]
        return {"receipts": {}, "intents": {slot: intent}}

    # ---- the rotation is unchanged: rows without the catalog source never post
    def test_static_pool_rows_still_never_post(self):
        static = {"lang": "ja", "app": self.APP_A, "text": "Static row", "url": f"https://apps.apple.com/app/id{self.APP_A}"}
        manual = self.item(row_id="tg_onepageppt_jp_fixture", lang="ja", text="手書きのフィクスチャです。")

        def candidates(pool, channel, now):
            return pool if channel == "telegram:asia" else [{"app": "7000000009"}]

        with mock.patch.object(telegram_post, "channel_candidates", side_effect=candidates):
            self.assertIsNone(telegram_post.choose_unpublished([static, manual], self.EMPTY, self.at(1)))
        self.assertNotIn(telegram_post.MANUAL_SOURCE, {item.get("source") for item in self.pool})

    # ---- loading: a row only rides an App x locale pair the catalog can already post
    def test_a_reviewed_row_rides_the_catalog_pair_and_keeps_its_own_token(self):
        item = self.item()
        base = self.pairs[(self.APP_A, "en-US")]
        self.assertEqual((base["url"], base["image_url"], base["app_key"]), (item["url"], item["image_url"], item["app_key"]))
        self.assertEqual((telegram_post.MANUAL_SOURCE, "tg_onepageppt_us_fixture"), (item["source"], item["ct"]))
        text = telegram_post.compose_text(item)
        self.assertTrue(text.startswith(item["text"]))
        self.assertIn(f"👉 https://apps.apple.com/app/id{self.APP_A}?pt=118326163&ct=tg_onepageppt_us_fixture&mt=8", text)
        if self.APP_A in common.android_apps():  # the Google Play link carries the row too
            self.assertIn("utm_source%3Dtg_onepageppt_us_fixture%26", text)
        self.assertEqual([], telegram_post.download_link_problems(item, text))
        self.assertLessEqual(len(text), telegram_post.TG_CAPTION_MAX)
        # the automatic post of the same pair keeps the channel-level campaign
        self.assertIn("ct=" + DL.app_campaign("telegram", self.APP_A) + "&", telegram_post.compose_text(base))
        self.assertEqual(common.footer_for("de"), self.item(row_id="tg_onepageppt_de_fixture", lang="de-DE",
                                                            text="Handgeschriebener Testtext.")["footer"])

    def test_language_keys_outside_the_50_official_locales_are_refused(self):
        for lang in ("en", "de", "fr", "zh", "zh-TW", "xx", None):
            with self.subTest(lang=lang):
                items, refused = self.load([self.row(lang=lang)])
                self.assertEqual([], items)
                self.assertIn("50 official locales", " ".join(refused["tg_onepageppt_us_fixture"]))
        self.assertEqual(50, len(common.OFFICIAL_SOCIAL_LOCALES))

    def test_an_app_outside_the_verified_live_roster_is_refused(self):
        outside = [self.OFF_ROSTER]
        if self.JELLYDAY not in telegram_post.CURRENT_ROSTER_APP_IDS:
            outside.append(self.JELLYDAY)  # iOS in review (ruling 2026-11-21 items 81 / 105): not postable
        for app in outside:
            for lang in ("en-US", "ja", "ko"):
                with self.subTest(app=app, lang=lang):
                    items, refused = self.load([self.row(app=app, lang=lang)])
                    self.assertEqual([], items)
                    self.assertIn("not in the verified live roster", " ".join(refused["tg_onepageppt_us_fixture"]))

    def test_hold_apps_refuses_an_app_even_when_its_pair_is_postable(self):
        self.assertIn((self.APP_A, "en-US"), self.pairs)
        items, refused = self.load([self.row(), self.row(row_id="tg_wifiaidlite_us_fixture", app=self.APP_B,
                                                         text="Other fixture words.")],
                                   hold={self.APP_A: "fixture hold"})
        self.assertEqual(["tg_wifiaidlite_us_fixture"], [item["manual_id"] for item in items])
        self.assertIn("on hold: fixture hold", " ".join(refused["tg_onepageppt_us_fixture"]))

    def test_held_apps_feed_the_rotation_skip_set(self):
        # The committed queue's JellyDay hold reaches the rotation: JellyDay is in the roster and the pool, but
        # held_apps() names it, and main() adds held_apps() to the skip set choose_unpublished already honours.
        self.assertIn(self.JELLYDAY, telegram_post.CURRENT_ROSTER_APP_IDS)
        self.assertIn(self.JELLYDAY, {str(item.get("app")) for item in self.pool})
        self.assertIn(self.JELLYDAY, telegram_post.held_apps())
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual({}, telegram_post.held_apps(Path(tmp) / "missing.json"))
            bad = Path(tmp) / "bad.json"
            bad.write_text("{", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertIn(self.JELLYDAY, telegram_post.held_apps(bad))
            self.assertIn("::error::", out.getvalue())
            not_object = Path(tmp) / "not_object.json"
            not_object.write_text('{"hold_apps": []}', encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertIn(self.JELLYDAY, telegram_post.held_apps(not_object))

    def test_the_review_seal_binds_the_words(self):
        good = self.row()
        cases = {
            "no review": {k: v for k, v in good.items() if k != "review"},
            "no receipt": dict(good, review=dict(good["review"], receipt=" ")),
            "no date": dict(good, review=dict(good["review"], reviewed_on="22 Nov")),
            "words changed after the review": dict(good, text=good["text"] + " And one more claim."),
            "no seal": dict(good, review={k: v for k, v in good["review"].items() if k != "text_sha256"}),
        }
        for name, row in cases.items():
            with self.subTest(name):
                items, refused = self.load([row])
                self.assertEqual([], items)
                self.assertIn("review", " ".join(refused["tg_onepageppt_us_fixture"]))

    def test_ids_urls_dates_and_repeats_are_refused(self):
        cases = {
            "id is not a tg_ token": self.row(row_id="soc_tg_onepageppt"),
            "id too long for an App Store campaign": self.row(row_id="tg_onepageppt_us_" + "a" * 20),
            "hand-written URL": self.row(text="Read more at https://example.com/x"),
            "bad date": self.row(not_before="tomorrow"),
        }
        for name, row in cases.items():
            with self.subTest(name):
                self.assertEqual([], self.load([row])[0])
        items, refused = self.load([self.row(), self.row(), self.row(row_id="tg_onepageppt_us_again")])
        self.assertEqual(1, len(items))  # the repeated id and the repeated text are both refused
        self.assertEqual({"tg_onepageppt_us_fixture", "tg_onepageppt_us_again"}, set(refused))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "queue.json"
            self.assertEqual(([], {}), telegram_post.load_manual_queue(self.pool, path, self.names))  # no file
            path.write_text('{"schema_version": 2, "posts": []}', encoding="utf-8")
            with self.assertRaises(ValueError):
                telegram_post.load_manual_queue(self.pool, path, self.names)
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                self.assertEqual([], telegram_post.manual_queue(self.pool, path))  # never raises into main()
            self.assertIn("::error::Telegram manual queue unreadable", out.getvalue())

    def test_snapport_rows_may_not_name_the_removed_features(self):
        banned = ("一鍵換背景，證件照馬上好", "自動去背", "可調亮度與對比", "色溫與銳利度都能調", "膚質柔化",
                  "Change the background in one tap", "Adjust brightness and contrast", "Sharpen and smooth skin",
                  "背景を変更できます", "明るさとコントラストを調整", "배경 변경", "Hintergrund ändern")
        for app in (self.SNAPPORT, self.SNAPPORT_LITE):
            for text in banned:
                with self.subTest(app=app, text=text):
                    lang = "ja" if "背景を" in text or "明るさ" in text else "en-US"
                    items, refused = self.load([self.row(row_id="tg_snapport_fixture", app=app, lang=lang, text=text)])
                    self.assertEqual([], items)
                    self.assertIn("no longer has", " ".join(refused["tg_snapport_fixture"]))
            clean = self.row(row_id="tg_snapport_fixture", app=app, text="Pick the size template, line up your face, crop and print.")
            if (app, "en-US") in self.pairs:
                self.assertEqual(1, len(self.load([clean])[0]))
        # another App may use the same words
        self.assertEqual(1, len(self.load([self.row(text="Adjust brightness and contrast of the slide.")])[0]))

    def test_the_download_link_guard_and_the_health_copy_rules_still_apply(self):
        items, refused = self.load([self.row(row_id="tg_kumo_us_fixture", app=self.KUMO, text="Log every Ozempic shot.")])
        self.assertEqual([], items)
        self.assertTrue(refused["tg_kumo_us_fixture"])
        long_text = "Long fixture words. " * 60
        items, refused = self.load([self.row(text=long_text.strip())])
        self.assertEqual([], items)
        self.assertIn("Telegram caption takes 1024", " ".join(refused["tg_onepageppt_us_fixture"]))
        item = self.item()
        context = {"slot": self.at(15).replace(minute=0).isoformat(), "now": self.at(15), "source_sha": "1" * 40,
                   "generation_digest": "2" * 64, "catalog_digest": "3" * 64, "roster_digest": "4" * 64,
                   "run_id": "1", "run_attempt": "1"}
        with mock.patch.object(telegram_post, "compose_text", return_value="Hand-written words, no link"), \
                mock.patch("sys.stdout", io.StringIO()):
            with self.assertRaises(DL.MissingDownloadLink):
                telegram_post.make_intent(item, context)
        intent = telegram_post.make_intent(item, context)
        self.assertEqual(("tg_onepageppt_us_fixture", item["review"]), (intent["manual_id"], intent["manual_review"]))
        with self.assertRaises(ValueError):  # an en-US row cannot borrow the asia slot
            telegram_post.make_intent(item, dict(context, slot=self.at(1).replace(minute=0).isoformat()))

    # ---- choosing: one existing slot a day, first in first out, the same blocks as the rotation
    def test_a_row_only_takes_the_slot_of_its_own_language_zone(self):
        us, ja = self.item(), self.item(row_id="tg_wifiaidlite_jp_fixture", lang="ja", app=self.APP_B,
                                        text="手書きのフィクスチャです。")
        gb = self.item(row_id="tg_onepageppt_gb_fixture", lang="en-GB", text="Hand-written fixture for the UK.")
        self.assertIs(ja, self.choose([ja], 1))
        self.assertIsNone(self.choose([ja], 9))
        self.assertIsNone(self.choose([ja], 15))
        self.assertIs(gb, self.choose([gb], 9))
        self.assertIs(us, self.choose([us], 15))
        self.assertIsNone(self.choose([], 15))
        with self.assertRaises(ValueError):
            telegram_post.choose_manual([us], self.pool, self.EMPTY, self.at(15), slot="2026-01-01T01:00:00+00:00")

    def test_the_queue_is_first_in_first_out_and_the_first_row_owns_the_day(self):
        us = self.item()
        ja = self.item(row_id="tg_wifiaidlite_jp_fixture", lang="ja", app=self.APP_B, text="手書きのフィクスチャです。")
        # the first row goes out later today and owns that slot; the day still has manual room, so asia takes the next
        self.assertIs(ja, self.choose([us, ja], 1))
        with mock.patch.object(telegram_post, "MANUAL_DAILY_CAP", 1):
            self.assertIsNone(self.choose([us, ja], 1))  # one row a day: asia leaves the day to the first row
        self.assertIs(us, self.choose([us, ja], 15))
        self.assertIs(ja, self.choose([ja, us], 1))
        self.assertIs(us, self.choose([ja, us], 15))    # the first row's slot passed unused: the next row goes
        # a first row that cannot go today does not hold the day back
        self.assertIs(ja, self.choose([us, ja], 1, blocked=(self.APP_A,)))
        self.assertIs(ja, self.choose([dict(us, not_before="2026-11-23"), ja], 1))
        self.assertIs(ja, self.choose([dict(us, expires="2026-11-21"), ja], 1))
        self.assertIs(ja, self.choose([dict(us, not_before="2026-11-23"), ja], 1, day=dt.date(2026, 11, 23)))
        with mock.patch.object(telegram_post, "MANUAL_DAILY_CAP", 1):
            self.assertIsNone(self.choose([dict(us, not_before="2026-11-23"), ja], 1, day=dt.date(2026, 11, 23)))

    def test_a_slot_owned_later_today_is_never_given_twice(self):
        us = self.item()
        us_b = self.item(row_id="tg_wifiaidlite_us_fixture", app=self.APP_B, text="Another hand-written fixture.")
        gb = self.item(row_id="tg_onepageppt_gb_fixture", lang="en-GB", text="Hand-written fixture for the UK.")
        # us owns the americas slot: a second americas row waits a day instead of taking the asia slot
        self.assertIsNone(self.choose([us, us_b], 1))
        self.assertIs(us, self.choose([us, us_b], 15))
        # us owns the App's one post of the day: a row of the same App does not take an earlier slot
        self.assertIsNone(self.choose([us, gb], 1))
        self.assertIsNone(self.choose([us, gb], 9))
        self.assertIs(us, self.choose([us, gb], 15))

    def test_at_most_two_hand_written_rows_a_utc_day(self):
        self.assertEqual(2, telegram_post.MANUAL_DAILY_CAP)
        self.assertEqual(3, len(telegram_post.SLOT_HOURS))  # the rotation keeps at least one slot a day
        ja = self.item(row_id="tg_wifiaidlite_jp_fixture", lang="ja", app=self.APP_B, text="手書きのフィクスチャです。")
        gb = self.item(row_id="tg_wifiaidlite_gb_fixture", lang="en-GB", app=self.APP_B, text="A UK fixture by hand.")
        us = self.item()

        def both(status):
            first, second = self.sent(ja, hour=1, status=status), self.sent(gb, hour=9, status=status)
            return {"receipts": {}, "intents": {**first["intents"], **second["intents"]}}

        for status in ("reserved", "unknown", "confirmed", "rejected"):
            with self.subTest(status=status):
                self.assertIs(us, self.choose([ja, us], 15, ledger=self.sent(ja, status=status)))  # one went out
                self.assertIsNone(self.choose([ja, gb, us], 15, ledger=both(status)))  # two went out: the cap
        self.assertIs(us, self.choose([ja, gb, us], 15, ledger=both("not_sent")))  # nothing went out
        self.assertIs(us, self.choose([ja, gb, us], 15, ledger=both("confirmed"), day=dt.date(2026, 11, 23)))  # next day
        # one row went out and another owns a later slot today: the day is full
        self.assertIsNone(self.choose([ja, us, gb], 9, ledger=self.sent(ja, status="confirmed")))
        self.assertIs(us, self.choose([ja, us], 15, ledger=self.sent(ja, manual=False, status="not_sent")))

    def test_a_row_is_never_sent_twice(self):
        ja = self.item(row_id="tg_wifiaidlite_jp_fixture", lang="ja", app=self.APP_B, text="手書きのフィクスチャです。")
        tomorrow = dt.date(2026, 11, 23)
        self.assertIs(ja, self.choose([ja], 1, day=tomorrow))
        for status in ("reserved", "unknown", "confirmed"):
            with self.subTest(status=status):
                self.assertIsNone(self.choose([ja], 1, ledger=self.sent(ja, status=status), day=tomorrow))
        # the same id with new words stays sent; the same words under any earlier link shape stay sent
        reworded = dict(ja, text="書き直したフィクスチャです。")
        self.assertIsNone(self.choose([reworded], 1, ledger=self.sent(ja), day=tomorrow))
        for old in (telegram_post.compose_text(ja), telegram_post.compose_text(ja, ct=ja["ct"], channel_level=True),
                    telegram_post.compose_text(ja, review=False), telegram_post.compose_text(ja, android=False)):
            ledger = {"intents": {}, "receipts": {"LumiApps2026/1": {
                "app_store_id": "7000000001", "payload_digest": telegram_post._digest(old),
                "timestamp": "2026-11-01T01:00:00+00:00"}}}
            with self.subTest(old=old[-60:]):
                self.assertIsNone(self.choose([dict(ja, manual_id="tg_other_id")], 1, ledger=ledger, day=tomorrow))
        named = {"intents": {}, "receipts": {"LumiApps2026/2": {
            "app_store_id": "7000000001", "payload_digest": "0" * 64, "manual_id": ja["manual_id"],
            "timestamp": "2026-11-01T01:00:00+00:00"}}}
        self.assertIsNone(self.choose([ja], 1, ledger=named, day=tomorrow))
        # Telegram definitely refused it twice: not tried a third time
        once, twice = self.sent(ja, status="rejected", day=dt.date(2026, 11, 20)), self.sent(ja, status="rejected")
        self.assertIs(ja, self.choose([ja], 1, ledger=once, day=tomorrow))
        twice["intents"].update(once["intents"])
        self.assertIsNone(self.choose([ja], 1, ledger=twice, day=tomorrow))

    def test_the_daily_app_cap_and_the_page_ready_gate_hold_for_a_row(self):
        ja = self.item(row_id="tg_wifiaidlite_jp_fixture", lang="ja", app=self.APP_B, text="手書きのフィクスチャです。")
        posted_today = {"intents": {}, "receipts": {"LumiApps2026/1": {
            "app_store_id": self.APP_B, "payload_digest": "0" * 64, "timestamp": "2026-11-22T00:30:00+00:00"}}}
        self.assertIsNone(self.choose([ja], 1, ledger=posted_today))                  # same App already posted today
        self.assertIsNone(self.choose([ja], 1, blocked=(self.APP_B,)))             # another channel's App today
        self.assertIsNone(self.choose([ja], 1, skip=frozenset({self.APP_B})))      # product page not ready
        unresolved = {"receipts": {}, "intents": {"2026-11-21T15:00:00+00:00": {
            "slot": "2026-11-21T15:00:00+00:00", "status": "unknown", "app_store_id": self.APP_B,
            "payload_digest": "0" * 64}}}
        self.assertIsNone(self.choose([ja], 1, ledger=unresolved))                    # an uncertain send holds the App
        self.assertIs(ja, self.choose([ja], 1))

    def test_post_qa_reads_the_words_before_the_slot_is_taken(self):
        ja = self.item(row_id="tg_wifiaidlite_jp_fixture", lang="ja", app=self.APP_B, text="手書きのフィクスチャです。")
        us = self.item()
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertIs(us, self.choose([ja, us], 15, qa=lambda item: ["fixture refusal"] if item is ja else []))
            self.assertIsNone(self.choose([ja, us], 1, qa=lambda item: ["fixture refusal"] if item is ja else []))
        self.assertIn("::error::Telegram manual tg_wifiaidlite_jp_fixture: QA refused: fixture refusal", out.getvalue())
        with mock.patch.dict(os.environ, {"POST_QA_OFFLINE": "1"}):
            self.assertEqual([], telegram_post.manual_qa_problems(us))
            cases = {
                "superlative": self.item(row_id="tg_a_us_b", text="The best slide maker there is."),
                "competitor": self.item(row_id="tg_a_us_c", text="Like Canva, but on your phone."),
                "wrong language": self.item(row_id="tg_a_jp_d", lang="ja", text="English words under a Japanese key."),
                "template leftover": self.item(row_id="tg_a_us_e", text="Make {name} slides in a tap."),
                "claim the product page must back": self.item(row_id="tg_a_us_f", text="No ads, pay once, yours."),
            }
            for name, item in cases.items():
                with self.subTest(name):
                    self.assertTrue(telegram_post.manual_qa_problems(item))
                    with mock.patch("sys.stdout", io.StringIO()):
                        self.assertIsNone(self.choose([item], 1 if item["lang"] == "ja" else 15,
                                                      qa=telegram_post.manual_qa_problems))

    def test_main_reads_the_queue_and_a_broken_queue_never_blocks_the_post(self):
        store = mock.Mock(spec=telegram_post.GitHubLedger)
        store.load.return_value = {"intents": {}, "receipts": {}}
        for queue in (["row"], RuntimeError("fixture")):
            patch_queue = (mock.patch.object(telegram_post, "manual_queue", return_value=queue) if isinstance(queue, list)
                           else mock.patch.object(telegram_post, "load_manual_queue", side_effect=queue))
            with (
                mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "@c", "GITHUB_TOKEN": "g"}),
                mock.patch.object(telegram_post, "production_context", return_value={"source_sha": "1" * 40}),
                mock.patch.object(telegram_post, "load_pool", return_value=[]),
                mock.patch.object(telegram_post, "GitHubLedger", return_value=store),
                mock.patch.object(telegram_post, "read_native_chat", return_value={"id": -1}),
                mock.patch.object(telegram_post, "reconcile_pending"),
                mock.patch.object(telegram_post, "page_unready_apps", return_value=frozenset()),
                mock.patch.object(telegram_post, "publish_once") as publish,
                mock.patch("sys.stdout", io.StringIO()),
                patch_queue,
            ):
                self.assertEqual(0, telegram_post.main([]))
            self.assertEqual(queue if isinstance(queue, list) else [], publish.call_args.kwargs["manual"])

    # ---- app bundle rows (組合包補齊單 ⑤): the bundle link with the row token, every other gate as before
    def bundle_row(self, pack="lumi", lang="en-US", row_id=None, app=None, text=None, **extra):
        members = sorted(telegram_post._bundle_members(pack))
        app = app or next((m for m in members if (m, lang) in self.pairs), None)
        if app is None:
            self.skipTest(f"no {pack} member postable in {lang} today")
        row_id = row_id or f"bundle_{pack}_tg_{'ja' if lang == 'ja' else 'en'}_d25"
        text = text or ("バンドルのフィクスチャです。" if lang == "ja" else f"Fixture words for the {pack} bundle.")
        return self.row(row_id=row_id, lang=lang, app=app, text=text, bundle=pack, **extra)

    def test_a_bundle_row_carries_its_bundle_link_not_the_member_app_link(self):
        row = self.bundle_row()
        items, refused = self.load([row])
        self.assertEqual({}, refused)
        item = items[0]
        text = telegram_post.compose_text(item)
        storefronts = sys.modules["app_store_storefronts"]
        self.assertIn(item["bundle_url"], text)
        self.assertRegex(item["bundle_url"],
                         r"^https://apps\.apple\.com/us/app-bundle/id[0-9]+\?pt=118326163&ct=bundle_lumi_tg_en_d25&mt=8$")
        bundle_id = re.search(r"/id([0-9]+)\?", item["bundle_url"]).group(1)
        self.assertIn(bundle_id, storefronts.APP_BUNDLE_IDS)
        self.assertNotIn(f"/app/id{item['app']}", text)                       # never the member App's link
        self.assertNotIn("play.google.com", text)                               # a bundle is iOS only
        self.assertIn(telegram_post.MANUAL_BUNDLE_DEVICES, text)
        self.assertEqual("bundle_lumi_tg_en_d25", telegram_post.telegram_campaign(item))
        self.assertEqual([], telegram_post.download_link_problems(item, text))
        # the token leaves as written: the channel-level merge never folds it into telegram / social
        for token in ("bundle_lumi_tg_en_d25", "bundle_lang_tg_ja_d29", "bundle_travel_tg_en_d27"):
            self.assertEqual(token, DL.coarse_campaign(token))
            self.assertEqual(token, DL.app_campaign(token, item["app"]))
        self.assertEqual(text, DL.coarsen_campaign_links(text))
        # the member App's link, a Play link or a wrong token in the post fails the link check
        member = telegram_post.compose_text({k: v for k, v in item.items() if k not in ("bundle", "bundle_url")})
        self.assertTrue(telegram_post.download_link_problems(item, member))
        self.assertTrue(telegram_post.download_link_problems(item, text + "\nhttps://play.google.com/store/apps/x"))
        self.assertTrue(telegram_post.download_link_problems(item, text.replace("ct=bundle_lumi_tg_en_d25", "ct=telegram")))
        # ja reads the jp storefront from the guide's ja bundle page
        ja = self.load([self.bundle_row(lang="ja")])[0][0]
        self.assertIn("https://apps.apple.com/jp/app-bundle/", ja["bundle_url"])

    def test_bundle_rows_are_refused_when_their_shape_is_wrong(self):
        lumi = sorted(telegram_post._bundle_members("lumi"))[0]
        travel = sorted(telegram_post._bundle_members("travel"))[0]
        cases = {
            "unknown bundle": dict(self.bundle_row(), bundle="music"),
            "tg_ id on a bundle row": self.bundle_row(row_id="tg_lumi_us_bundle"),
            "id of another bundle": self.bundle_row(row_id="bundle_lang_tg_en_d25"),
            "hyphen the App Store token cannot carry": self.bundle_row(row_id="bundle_lumi_tg_zh-tw_d25"),
            "id over 30 characters": self.bundle_row(row_id="bundle_lumi_tg_en_d25" + "0" * 10),
            "App outside the bundle": self.bundle_row(app=travel),
            "URL in the words": self.bundle_row(text="See https://apps.apple.com/us/app-bundle/id1"),
            "no bundle page in that locale": self.bundle_row(lang="de-DE", app=lumi),
            "removed Snapport feature named by a travel row": self.bundle_row(
                pack="travel", row_id="bundle_travel_tg_en_d27", text="Snapport swaps the background."),
        }
        for name, row in cases.items():
            with self.subTest(name):
                items, refused = self.load([row])
                self.assertEqual([], items)
                self.assertTrue(refused)
        # a bundle token on a row without "bundle" is refused as before (tg_ only)
        plain = self.row(row_id="bundle_lumi_tg_en_d25")
        self.assertEqual([], self.load([plain])[0])

    def test_rows_without_bundle_are_read_exactly_as_before(self):
        item = self.item()
        self.assertNotIn("bundle", item)
        self.assertNotIn("bundle_url", item)
        self.assertIn(f"/app/id{self.APP_A}?pt=118326163&ct=tg_onepageppt_us_fixture&mt=8",
                      telegram_post.compose_text(item))

    def test_at_most_one_bundle_row_a_utc_day_and_not_before_holds(self):
        self.assertEqual(1, telegram_post.MANUAL_BUNDLE_DAILY_CAP)
        en, ja = self.load([self.bundle_row(), self.bundle_row(pack="lang", lang="ja", row_id="bundle_lang_tg_ja_d29")])[0]
        # a bundle row went out today: no second bundle row, even with the manual cap lifted
        for status in ("reserved", "unknown", "confirmed", "rejected"):
            with self.subTest(status=status), mock.patch.object(telegram_post, "MANUAL_DAILY_CAP", 3):
                self.assertIsNone(self.choose([en, ja], 1, ledger=self.sent(en, hour=1, status=status), day=self.DAY))
        with mock.patch.object(telegram_post, "MANUAL_DAILY_CAP", 3):
            plain = self.item(row_id="tg_wifiaidlite_jp_fixture", lang="ja", app=self.APP_B, text="手書きのフィクスチャです。")
            self.assertIs(plain, self.choose([en, ja, plain], 1, ledger=self.sent(en, hour=1)))
        self.assertIs(ja, self.choose([ja], 1, ledger=self.sent(en, hour=15), day=dt.date(2026, 11, 23)))
        # a bundle row owning a later slot today leaves no room for a second bundle row in an earlier one
        self.assertIsNone(self.choose([en, ja], 1))
        self.assertIs(en, self.choose([en, ja], 15))
        later = self.load([self.bundle_row(not_before="2026-11-25")])[0][0]
        self.assertIsNone(self.choose([later], 15, day=dt.date(2026, 11, 24)))
        self.assertIs(later, self.choose([later], 15, day=dt.date(2026, 11, 25)))


if __name__ == "__main__":
    unittest.main()
