#!/usr/bin/env python3
"""Replace the wording / clip of our own duowallpaperstudio posts that tie the composition to folding.

Targets are .github/growth/duo-clip-fix/targets.json (live text recorded on 12-26). Telegram: editMessageMedia
(a re-cut clip, or a still image for the cuts with no approved re-cut). WhiteWind: putRecord on the same rkey.
Nothing is deleted and nothing new is posted. A post is edited only while it reads exactly as recorded (already
corrected = skipped); one that does not is reported and the run goes red, the others still go ahead.

    python3 duo_clip_fix.py dry-run                     # public reads only, no secrets
    python3 duo_clip_fix.py apply --confirm <digest>    # the digest the dry run printed
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

import telegram_text_fix as T

HERE = Path(__file__).resolve().parents[1] / "growth" / "duo-clip-fix"
CHANNEL = T.CHANNEL
BSKY = "https://bsky.social"
ENTRY = "com.whtwnd.blog.entry"
GAP = 3


def load():
    return json.loads((HERE / "targets.json").read_text(encoding="utf-8"))


def digest(data):
    h = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode())
    for name in sorted({t["image"] for t in data["telegram"] if t["kind"] == "photo"}):
        h.update((HERE / name).read_bytes())
    return h.hexdigest()


def flat(text):
    return " ".join(str(text or "").split())


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": T.UA})
    with urllib.request.urlopen(req, timeout=120) as response:
        return response.read()


def jcall(url, body=None, token=None):
    headers = {"User-Agent": T.UA, "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=60) as response:
        return json.loads(response.read())


def tg_state(t, live):
    if live["buttons"] != [b["url"] for b in t["buttons"]]:
        raise T.Refused(f"{t['id']}: live buttons differ from the recorded ones")
    # A video correction keeps the text for most posts (old == new), so "done" cannot be read off the text:
    # the edit is simply sent again (Telegram answers "not modified" for an identical one).
    if live["text"] == flat(t["new"]) and t["old"] != t["new"]:
        return "done"
    if live["text"] == flat(t["old"]):
        return "edit"
    raise T.Refused(f"{t['id']}: live text differs from the recorded one")


def tg_request(chat, t, media):
    fields = {"chat_id": chat, "message_id": str(t["id"])}
    if t["buttons"]:
        fields["reply_markup"] = json.dumps({"inline_keyboard": [t["buttons"]]}, ensure_ascii=False)
    item = {"type": t["kind"], "media": "attach://file", "caption": t["new"]}
    if t["kind"] == "video":
        item.update(width=1080, height=1920, supports_streaming=True)
    fields["media"] = json.dumps(item, ensure_ascii=False)
    boundary = "lumiduofix"
    body = bytearray()
    for name, value in fields.items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    filename, mime = ("clip.mp4", "video/mp4") if t["kind"] == "video" else ("card.jpg", "image/jpeg")
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
             f"Content-Type: {mime}\r\n\r\n").encode() + media + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def media_of(t):
    if t["kind"] == "photo":
        return (HERE / t["image"]).read_bytes()
    data = fetch(t["video"])
    if hashlib.sha256(data).hexdigest()[:16] != t["sha"]:
        raise T.Refused(f"{t['id']}: the clip at the url is not the recorded render")
    return data


def tg_apply(t, env, call):
    token, chat = env.get("TELEGRAM_BOT_TOKEN", "").strip(), env.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        raise T.Refused("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
    info = call(token, "getChat", json.dumps({"chat_id": chat}).encode(), "application/json")
    if info.get("username") != CHANNEL:
        raise T.Refused("TELEGRAM_CHAT_ID is not the public channel")
    body, content_type = tg_request(chat, t, media_of(t))
    result = call(token, "editMessageMedia", body, content_type)
    if (result.get("message_id") != t["id"] or (result.get("chat") or {}).get("username") != CHANNEL
            or flat(result.get("caption")) != flat(t["new"]) or not result.get(t["kind"])):
        raise T.Refused(f"{t['id']}: read-back differs from what was sent")


def ww_record(t):
    return jcall(f"{BSKY}/xrpc/com.atproto.repo.getRecord?repo={t['did']}&collection={ENTRY}&rkey={t['rkey']}")


def ww_state(t, record):
    value = record["value"]
    if value.get("content") == t["new"] and value.get("title", "") == t["title"]:
        return "done"
    if value.get("content") == t["old"] and value.get("title", "") == t["old_title"]:
        return "edit"
    raise T.Refused(f"{t['link']}: live entry differs from the recorded one")


def ww_apply(t, record, env):
    handle, password = env.get("BSKY_HANDLE", "").strip(), env.get("BSKY_APP_PASSWORD", "").strip()
    if not handle or not password:
        raise T.Refused("BSKY_HANDLE / BSKY_APP_PASSWORD not set")
    session = jcall(f"{BSKY}/xrpc/com.atproto.server.createSession", {"identifier": handle, "password": password})
    if session.get("did") != t["did"]:
        raise T.Refused("the account is not the entry's owner")
    pds = next((s["serviceEndpoint"].rstrip("/") for s in (session.get("didDoc") or {}).get("service", [])
                if s.get("id", "").endswith("#atproto_pds")), BSKY)
    value = dict(record["value"], content=t["new"], title=t["title"])
    jcall(f"{pds}/xrpc/com.atproto.repo.putRecord",
          {"repo": t["did"], "collection": ENTRY, "rkey": t["rkey"], "record": value, "swapRecord": record["cid"]},
          session["accessJwt"])
    if ww_state(t, ww_record(t)) != "done":
        raise T.Refused(f"{t['link']}: read-back differs from what was sent")


def run(mode, *, confirm="", env=None, log=print, sleeper=time.sleep):
    env = os.environ if env is None else env
    data = load()
    want = digest(data)
    if mode == "apply" and confirm != want:
        raise T.Refused("--confirm must be the digest of the dry run")
    failed = []
    jobs = [("telegram", t) for t in data["telegram"]] + [("whitewind", t) for t in data["whitewind"]]
    for channel, t in jobs:
        try:
            if channel == "telegram":
                state = tg_state(t, T.preview(t["id"]))
            else:
                record = ww_record(t)
                state = ww_state(t, record)
            log(f"== {channel} {t['link']} [{state}]\n{t['new']}")
            if mode == "apply" and state == "edit":
                if channel == "telegram":
                    try:
                        tg_apply(t, env, T.api)
                    except RuntimeError as exc:
                        if "message is not modified" not in str(exc):
                            raise
                else:
                    ww_apply(t, record, env)
                log(f"edited {t['link']}: read back ok")
                sleeper(GAP)
        except (T.Refused, RuntimeError, OSError, KeyError, ValueError) as exc:
            failed.append(t["link"])
            log(f"::error::{t['link']}: {exc}")
    log(f"digest: {want}")
    return failed


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["dry-run", "apply"])
    parser.add_argument("--confirm", default="")
    args = parser.parse_args(argv)
    try:
        return 1 if run(args.mode, confirm=args.confirm) else 0
    except (T.Refused, OSError) as exc:
        print(f"::error::{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
