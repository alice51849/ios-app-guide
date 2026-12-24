#!/usr/bin/env python3
"""Tests for telegram_text_fix.py (no network, no token)."""
import json
import re
import unittest
from unittest import mock

import telegram_text_fix as F

ENV = {"TELEGRAM_BOT_TOKEN": "fixture-token", "TELEGRAM_CHAT_ID": "-100"}


def live(which):
    return lambda mid: {"text": F._flat(F.TARGETS[mid][which]),
                        "buttons": [b["url"] for b in F.TARGETS[mid]["buttons"]]}


class Api:
    def __init__(self, username=F.CHANNEL):
        self.calls, self.username = [], username

    def __call__(self, token, method, body, content_type):
        self.calls.append((method, body))
        if method == "getChat":
            return {"username": self.username}
        mid = int(re.search(rb'name="message_id"\r\n\r\n(\d+)', body).group(1))
        t = F.TARGETS[mid]
        return {"message_id": mid, "chat": {"username": F.CHANNEL}, "caption": t["new"], "photo": [{}],
                "reply_markup": {"inline_keyboard": [t["buttons"]]} if t["buttons"] else None}


def run(mode, api, read=live("old"), confirm=None):
    return F.run(mode, confirm=F.digest() if confirm is None else confirm, env=ENV, read=read, call=api,
                 log=lambda *_: None)


class TextFixTests(unittest.TestCase):
    def test_only_the_two_posts(self):
        self.assertEqual([1267, 1269], sorted(F.TARGETS))

    def test_links_and_campaign_tokens_are_unchanged_and_the_wording_is_fixed(self):
        for t in F.TARGETS.values():
            self.assertEqual(re.findall(r"https://\S+", t["old"]), re.findall(r"https://\S+", t["new"]))
            self.assertEqual(t["old"].split("\n")[1:], t["new"].split("\n")[1:])
            self.assertNotRegex(t["new"], r"(?i)^best\b|\b1 days\b")
            self.assertLessEqual(len(t["new"]), 1024)
        self.assertTrue(F.IMAGE_1269.read_bytes().startswith(b"\xff\xd8"))

    def test_dry_run_calls_nothing(self):
        api = Api()
        self.assertEqual({1267: "edit", 1269: "edit"}, run("dry-run", api, confirm=""))
        self.assertEqual([], api.calls)

    def test_apply_edits_each_by_its_type_and_keeps_the_buttons(self):
        api = Api()
        self.assertEqual({1267: "edited", 1269: "edited"}, run("apply", api))
        self.assertEqual(["getChat", "editMessageCaption", "editMessageMedia"], [m for m, _ in api.calls])
        self.assertNotIn(b"reply_markup", api.calls[1][1])
        self.assertIn(b"reply_markup", api.calls[2][1])
        self.assertIn(b"attach://card", api.calls[2][1])

    def test_refuses_wrong_digest_wrong_chat_and_changed_posts_before_any_edit(self):
        for api, kwargs in (
            (Api(), {"confirm": "0" * 64}),
            (Api(username="someoneelse"), {}),
            (Api(), {"read": lambda mid: {**live("old")(mid), "text": "something else"} if mid == 1269
                     else live("old")(mid)}),
        ):
            with self.assertRaises(F.Refused):
                run("apply", api, **kwargs)
            self.assertFalse([m for m, _ in api.calls if m.startswith("edit")])

    def test_second_run_edits_nothing(self):
        api = Api()
        self.assertEqual({1267: "done", 1269: "done"}, run("apply", api, read=live("new")))
        self.assertEqual(["getChat"], [m for m, _ in api.calls])


if __name__ == "__main__":
    unittest.main()
