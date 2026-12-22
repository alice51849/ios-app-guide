#!/usr/bin/env python3
"""雙螢幕桌布支援站「清完前外宣不連」閘門（統籌裁定 2026-12-01 03:07 七之3②）。

支援站（open.cait518.cc／舊源 alice51849.github.io 的 /duo-wallpaper-studio-support/）有擋句的頁清完前，
任何外宣文案與寄信都不准連那些頁；站首頁與已清完的頁照舊可連。排除清單是小組 B 維護的機器可讀檔
`data/duo_support_link_hold.json`（held＝不准連、cleared＝放行；清一批解一批），本模組只讀它，不另抄頁名（8.4）。
排除檔由小組 B 產生器 `reports/squads/B/tools/duo_exclusions_build.py --write-hold` 產生（12-01 起，0507 一之3 (A) 案），不手改；
要維持可連的頁走產生器的 HOLD_EXEMPT＋2.7。

讀者：
  1. `lib/outbound_links.py`：store_link_problems／require_links／require_each／pin_link_problems
     （00 側外宣出口，以及寄信 batch_send、merge_send、auto_send 的連結閘門）。
     發文庫、指南站的發文出口**未接**（12-01 讀回 0 命中；接法交辦見收件匣 12-01 故障巡檢【知會】，期限 12-03 21:07）。
  2. `outreach/press/auto_send.py` 的 content_problems（信的主旨＋內文，auto_send、merge_send 共用）。

判法：
  - 文字裡（含一次 %-解碼後）找本站網址（兩個網域、任何子網域、有無 https:// 都算）。
  - 頁名正規化：去查詢字串與 #、結尾 index.html、.html、/，不分大小寫；held 有＝擋（附原因），cleared 有或
    兩邊都沒有＝照舊。held 與 cleared 都有的以 cleared 為準（小組 B 解了就放）。
  - 排除檔讀不到或格式不對＝含本站任何網址的文字一律擋（fail closed）；不含本站網址的文字不受影響。

    python3 lib/duo_link_hold.py check (--text TEXT | --file PATH | --file -)   # 0＝可發；1＝命中，不准發
    python3 lib/duo_link_hold.py list                                          # 印 held 頁與更新日
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

GE = Path(__file__).resolve().parent.parent
HOLD_PATH = GE / "data" / "duo_support_link_hold.json"
SCHEMA = "duo-support-link-hold/v1"
SITE_DIR = "duo-wallpaper-studio-support"
HELD_MARK = "雙螢幕桌布支援站清掃中頁面"
UNREADABLE_MARK = "雙螢幕桌布支援站排除清單讀不到"

# 網址本體只吃 RFC 3986 的 ASCII 字元：黏著中日韓字、全形標點的網址也只取到網址為止。
SITE_URL = re.compile(
    r"(?:https?:)?(?://)?(?:[a-z0-9-]+\.)*(?:cait518\.cc|alice51849\.github\.io)/" + re.escape(SITE_DIR)
    + r"(?![A-Za-z0-9_-])([A-Za-z0-9\-._~:/?#@!$&*+,;=%]*)", re.I)
_TRAILING = ".,;:!?*"


@dataclass(frozen=True)
class Hold:
    held: dict      # 正規化頁名 -> 檔內原寫法
    cleared: frozenset
    updated: str


def page_key(path: str) -> str:
    """站內路徑（站目錄之後那段）的正規化頁名。"""
    p = urllib.parse.unquote(path or "")
    p = re.split(r"[?#]", p, maxsplit=1)[0].strip().lower().lstrip("/")
    p = re.sub(r"(?:^|/)index\.html?$", "", p)
    p = re.sub(r"\.html?$", "", p)
    return p.strip("/")


def load(path=None) -> Hold:
    """讀排除檔；格式不對 raise ValueError（呼叫端 fail closed）。"""
    raw = json.loads(Path(path or HOLD_PATH).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise ValueError(f"schema 不是 {SCHEMA}")
    held, cleared = raw.get("held"), raw.get("cleared")
    if not isinstance(held, list) or not isinstance(cleared, list) or not all(
            isinstance(x, str) for x in (*held, *cleared)):
        raise ValueError("held／cleared 要是字串清單")
    if not isinstance(raw.get("updated"), str) or not raw["updated"]:
        raise ValueError("缺 updated")
    ok = frozenset(page_key(x) for x in cleared)
    return Hold({page_key(x): x for x in held if page_key(x) not in ok}, ok, raw["updated"])


def site_links(text: str) -> list:
    """[(網址原文, 正規化頁名)]：文字（與一次 %-解碼後的文字）裡所有本站網址，依出現順序、不重複。"""
    out, seen = [], set()
    src = text or ""
    for body in (src, urllib.parse.unquote(src)):
        for m in SITE_URL.finditer(body):
            url = m.group(0).rstrip(_TRAILING)
            rest = m.group(1).rstrip(_TRAILING)
            key = page_key(rest)
            if (url.lower(), key) not in seen:
                seen.add((url.lower(), key))
                out.append((url, key))
    return out


def problems(text: str, label: str = "text", path=None) -> list:
    """[] ＝可發；否則每個不准連的網址一條原因。"""
    links = site_links(text)
    if not links:
        return []
    try:
        hold = load(path)
    except (OSError, ValueError, TypeError) as e:
        return [f"{label}: {UNREADABLE_MARK}（{type(e).__name__}: {e}），含本站網址的文字一律不發"
                f"（{links[0][0]}；七之3②）"]
    probs, seen = [], set()
    for url, key in links:
        if key in hold.cleared or key not in hold.held or key in seen:
            continue
        seen.add(key)
        probs.append(f"{label}: 連到{HELD_MARK} {hold.held[key] or '/'}（{url}）＝擋句未清完，"
                     f"清完前外宣與寄信不連（統籌 12-01 七之3②；排除檔 data/duo_support_link_hold.json "
                     f"{hold.updated}，改連站首頁或已清完的頁）")
    return probs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--text")
    g.add_argument("--file")
    c.add_argument("--label", default="text")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        hold = load()
        print(f"更新日 {hold.updated}；held {len(hold.held)} 頁、cleared {len(hold.cleared)} 頁")
        for page in sorted(hold.held.values()):
            print(page)
        return 0
    if a.text is not None:
        text = a.text
    elif a.file == "-":
        text = sys.stdin.read()
    else:
        text = Path(a.file).read_text(encoding="utf-8")
    probs = problems(text, a.label)
    for p in probs:
        print(f"::error::{p}")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main())
