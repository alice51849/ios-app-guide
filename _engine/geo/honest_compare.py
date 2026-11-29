#!/usr/bin/env python3
"""誠實比較段：把手寫、已審的比較段落放進既有指南站 App 頁（不開新網址）。

資料表 data/honest_compare_v1.json（鍵＝相對 pages/ 的既有頁路徑）。build_pages_i18n.build_one
每天重產 App 頁時呼叫 section_html()／head_override()，所以段落不會被重產洗掉。
規則（00_GrowthEngine CLAUDE.md 4.2、4.4、6.2；降量令第三節）：每款至多一頁；網址不放對手品牌；
不寫價格數字、不寫免費試用；段內必須有本款 App Store 直連（帶頁專屬碼）＋Play 直連。
表或段落不合規就整個停（raise），不靜默略過。
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE_PATH = os.path.join(HERE, "data", "honest_compare_v1.json")
START = "<!-- honest-compare:start -->"
END = "<!-- honest-compare:end -->"

# 價格數字（4.2）與免費試用字樣（4.4）；各語言常見寫法。
PRICE_RE = re.compile(
    r"(?:\d[\d\s.,]*\s?(?:€|\$|£|¥|₩|₹|円|元|zł|kr\b|CHF|TL\b|EUR|USD|GBP)"
    r"|(?:€|\$|£|¥|₩|₹|NT\$|US\$|R\$|CHF)\s?\d)", re.I
)
TRIAL_RE = re.compile(
    r"free trial|essai gratuit|essai offert|période d'essai|kostenlos testen|Probeabo|gratis proberen"
    r"|prueba gratuita|免費試用|免费试用|無料トライアル|무료 체험",
    re.I,
)


def _load(path: str = TABLE_PATH) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["pages"]


def validate_fragment(entry: dict, fragment: str) -> None:
    """段落合規檢查；不合規就 raise。"""
    app_id, campaign = entry["app_id"], entry["campaign"]
    if PRICE_RE.search(fragment):
        raise ValueError(f"honest compare fragment has a price figure: {entry['fragment']}")
    if TRIAL_RE.search(fragment):
        raise ValueError(f"honest compare fragment mentions a free trial: {entry['fragment']}")
    if f"apps.apple.com/" not in fragment or f"/id{app_id}?" not in fragment or f"ct={campaign}" not in fragment:
        raise ValueError(f"honest compare fragment lacks its own App Store link with ct: {entry['fragment']}")
    if "play.google.com/store/apps/details?id=" not in fragment:
        raise ValueError(f"honest compare fragment lacks a Google Play link: {entry['fragment']}")
    # 對手連結只走 itunes.apple.com（不被站內追蹤碼改寫）；apps.apple.com 只准本款。
    for other in re.findall(r"apps\.apple\.com/[^\"'\s<>]*?/id(\d+)", fragment):
        if other != app_id:
            raise ValueError(f"honest compare fragment links another app via apps.apple.com: id{other}")
    if START in fragment or END in fragment:
        raise ValueError("honest compare fragment must not carry its own markers")


@lru_cache(maxsize=None)
def table() -> dict:
    pages = _load()
    seen_keys: set[str] = set()
    for page, entry in pages.items():
        key, locale = entry["key"], entry["locale"]
        if page != f"{locale}/{key}.html":
            raise ValueError(f"honest compare page must be the existing app page: {page}")
        if key in seen_keys:
            raise ValueError(f"honest compare: at most one page per app ({key})")
        # 段落是沒有 <head> 的片段；sync_standard_site.py 會掃整個指南站的 *.html 並要求合法 head，
        # 所以片段檔不可用 .html 結尾（2026-11-29 geo-daily 因此紅），一律用 .html.part。
        if not entry["fragment"].endswith(".html.part"):
            raise ValueError(f"honest compare fragment must end with .html.part: {entry['fragment']}")
        seen_keys.add(key)
    return pages


def _entry(key: str, locale: str) -> dict | None:
    return table().get(f"{locale}/{key}.html")


def section_html(key: str, locale: str) -> str:
    entry = _entry(key, locale)
    if entry is None:
        return ""
    with open(os.path.join(HERE, "data", entry["fragment"]), encoding="utf-8") as fh:
        fragment = fh.read().strip()
    validate_fragment(entry, fragment)
    return f"\n  {START}\n{fragment}\n  {END}\n"


def head_override(key: str, locale: str) -> dict:
    entry = _entry(key, locale)
    if entry is None:
        return {}
    return {field: entry[field] for field in ("title", "description") if entry.get(field)}
