#!/usr/bin/env python3
"""Correct the wording of two public-channel posts, 1267 and 1269, and nothing else (ruling 2026-12-24 21:07 card 8).

- 1267 (AI Brief, sent 2026-12-24): an English "best ..." search phrase titled a German post, over an English
  picture with a cut-off sentence. editMessageMedia replaces the picture (telegram-text-fix/1267.jpg, German) and
  the caption; the line is German copy, every link, campaign token and line below it stays as sent.
- 1269 (CountDaysNow, sent 2026-12-24): "1 days to go", in the caption and in the picture. editMessageMedia
  replaces the picture (.github/growth/telegram-text-fix/1269.jpg) and the caption in one call; the two link
  buttons are sent again unchanged (an edit without reply_markup would drop them).

Nothing is deleted and nothing new is posted. Before an edit the live public post must still read exactly as the
text recorded here (or already as the new one, then it is skipped); anything else is refused. The bot token and
chat id come from the environment (Actions secrets) and are never printed.

    python3 telegram_text_fix.py dry-run                     # public preview only, no token
    python3 telegram_text_fix.py apply --confirm <digest>    # the digest the dry run printed
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

CHANNEL = "LumiApps2026"
IMAGES = Path(__file__).resolve().parents[1] / "growth" / "telegram-text-fix"
IMAGE_1267, IMAGE_1269 = IMAGES / "1267.jpg", IMAGES / "1269.jpg"
UA = "Mozilla/5.0 (compatible; lumi-telegram-text-fix/1.0)"

_TAIL_1267 = """AI Brief im App Store laden →

👉 https://apps.apple.com/app/id6791658210?pt=118326163&ct=social&mt=8
🤖 Google Play: https://play.google.com/store/apps/details?id=com.alice51849.AIBriefPack&referrer=utm_source%3Dsocial%26utm_campaign%3Daibriefpack
📝 Du nutzt diese App schon? Bewerte sie oder schreib eine Rezension im App Store
https://apps.apple.com/app/id6791658210?action=write-review

— Lumi Studio · Direkt vom Entwickler veröffentlichter Katalog"""
_APPLE_1269 = "https://apps.apple.com/us/app/id6807079789?pt=118326163&ct=social&mt=8"
_PLAY_1269 = ("https://play.google.com/store/apps/details?id=com.alice51849.CountDaysNow"
              "&referrer=utm_source%3Dsocial%26utm_campaign%3Dcountdaysnow")
_TAIL_1269 = f"""Plan the gifts backwards

Search “CountDaysNow” on App Store or Google Play
Get it on the App Store: {_APPLE_1269}
Google Play: {_PLAY_1269}"""

TARGETS = {
    1267: {
        "method": "editMessageMedia",
        "old": "best private app to organize screenshots and documents into context before using AI\n" + _TAIL_1267,
        "new": ("Führe Screenshots, Dokumente und Notizen zusammen. Behalte die Fakten. Überprüfe private Details.\n"
                + _TAIL_1267),
        "buttons": [],
        "image": IMAGE_1267,
    },
    1269: {
        "method": "editMessageMedia",
        "old": "Christmas 1 days to go\n" + _TAIL_1269,
        "new": "Christmas 1 day to go\n" + _TAIL_1269,
        "buttons": [{"text": "Get it on the App Store", "url": _APPLE_1269},
                    {"text": "Google Play", "url": _PLAY_1269}],
        "image": IMAGE_1269,
    },
}


class Refused(RuntimeError):
    pass


def digest(targets=None):
    rows = []
    for mid, t in sorted((targets or TARGETS).items()):
        image = hashlib.sha256(t["image"].read_bytes()).hexdigest()
        rows.append([mid, t["method"], t["old"], t["new"], t["buttons"], image])
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def _flat(text):
    return " ".join(str(text or "").split())


def preview(mid, opener=urllib.request.urlopen):
    """{"text", "buttons"} of one public post (t.me/s preview, no token)."""
    req = urllib.request.Request(f"https://t.me/s/{CHANNEL}?before={mid + 1}", headers={"User-Agent": UA})
    with opener(req, timeout=30) as response:
        page = response.read().decode("utf-8", "replace")
    for block in re.split(r'(?=<div class="tgme_widget_message_wrap)', page)[1:]:
        if f'data-post="{CHANNEL}/{mid}"' not in block:
            continue
        match = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        body = re.sub(r"<br\s*/?>", "\n", match.group(1)) if match else ""
        buttons = [
            html.unescape(re.search(r'href="([^"]+)"', tag).group(1))
            for tag in re.findall(r"<a\b[^>]*tgme_widget_message_inline_button[^>]*>", block)
            if 'href="' in tag
        ]
        return {"text": _flat(html.unescape(re.sub(r"<[^>]+>", "", body))), "buttons": buttons}
    raise Refused(f"{mid}: not on the public preview")


def state_of(mid, target, live):
    """"edit" or "done"; Refused when the live post is neither the recorded one nor the corrected one."""
    if live["buttons"] != [b["url"] for b in target["buttons"]]:
        raise Refused(f"{mid}: live buttons differ from the recorded ones")
    if live["text"] == _flat(target["new"]):
        return "done"
    if live["text"] == _flat(target["old"]):
        return "edit"
    raise Refused(f"{mid}: live text differs from the recorded one")


def api(token, method, body, content_type, opener=urllib.request.urlopen):
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=body,
                                 headers={"Content-Type": content_type, "User-Agent": UA})
    try:
        with opener(req, timeout=60) as response:
            answer = json.loads(response.read())
    except urllib.error.HTTPError as exc:  # the reason only: the request URL carries the token
        try:
            reason = str(json.loads(exc.read()).get("description", ""))
        except ValueError:
            reason = ""
        raise RuntimeError(f"{method}: HTTP {exc.code} {reason}"[:200]) from None
    except urllib.error.URLError:
        raise RuntimeError(f"{method}: network error") from None
    if not answer.get("ok"):
        raise RuntimeError(f"{method}: not ok")
    return answer["result"]


def request_of(chat, mid, target):
    """(body, content type) of the one edit call for this post."""
    fields = {"chat_id": chat, "message_id": str(mid)}
    if target["buttons"]:
        fields["reply_markup"] = json.dumps({"inline_keyboard": [target["buttons"]]}, ensure_ascii=False)
    fields["media"] = json.dumps({"type": "photo", "media": "attach://card", "caption": target["new"]},
                                 ensure_ascii=False)
    boundary = "lumitextfix"
    body = bytearray()
    for name, value in fields.items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="card"; filename="card.jpg"\r\n'
             "Content-Type: image/jpeg\r\n\r\n").encode() + target["image"].read_bytes() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def read_back(mid, target, result):
    """The Message object the edit returned must hold the new caption, a photo and the same buttons."""
    urls = [b.get("url") for row in (result.get("reply_markup") or {}).get("inline_keyboard", []) for b in row]
    if (result.get("message_id") != mid or (result.get("chat") or {}).get("username") != CHANNEL
            or result.get("caption") != target["new"] or not result.get("photo")
            or urls != [b["url"] for b in target["buttons"]]):
        raise RuntimeError(f"{mid}: read-back differs from what was sent")


def run(mode, *, confirm="", env=None, read=preview, call=api, log=print):
    env = os.environ if env is None else env
    token, chat = env.get("TELEGRAM_BOT_TOKEN", "").strip(), env.get("TELEGRAM_CHAT_ID", "").strip()
    want = digest()
    states = {}
    for mid, target in sorted(TARGETS.items()):  # every post is checked before any post is edited
        live = read(mid)
        states[mid] = state_of(mid, target, live)
        log(f"== {mid} {target['method']} [{states[mid]}]\n--- live\n{live['text']}\n+++ new\n{target['new']}")
    log(f"digest: {want}")
    if mode != "apply":
        return states
    if confirm != want:
        raise Refused("--confirm must be the digest of the dry run")
    if not token or not chat:
        raise Refused("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
    info = call(token, "getChat", json.dumps({"chat_id": chat}).encode(), "application/json")
    if info.get("username") != CHANNEL:
        raise Refused("TELEGRAM_CHAT_ID is not the public channel")
    for mid, target in sorted(TARGETS.items()):
        if states[mid] == "done":
            continue
        body, content_type = request_of(chat, mid, target)
        read_back(mid, target, call(token, target["method"], body, content_type))
        states[mid] = "edited"
        log(f"edited {mid}: read back ok")
    return states


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["dry-run", "apply"])
    parser.add_argument("--confirm", default="")
    args = parser.parse_args(argv)
    try:
        states = run(args.mode, confirm=args.confirm)
    except (Refused, RuntimeError, OSError) as exc:
        print(f"::error::telegram_text_fix: {exc}")
        return 1
    print(f"telegram_text_fix {args.mode}: {states}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
