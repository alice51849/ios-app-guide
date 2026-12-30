#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stamp Apple campaign attribution on every outbound App Store link, in one place.

Only ~15 generators route their URLs through ``campaign_app_store_url``; the rest
emit plain ``https://apps.apple.com/app/id...`` strings, so even with a provider
token configured most of the site would still be unattributed and we could never
tell which page earns a download.  Patching every generator does not scale (the
tree has 250+ of them and they are actively edited).  This is the choke point
instead: it runs after the HTML generators. The final audit also checks feeds,
APIs and downloadable artifacts emitted later in the pipeline.

Rules that keep it safe:
  • A valid provider token is mandatory; missing configuration fails closed.
  • Anchors, share URLs, Smart App Banners and embedded tool/download payloads
    are attributed. Canonical/hreflang, entity IDs and sameAs remain clean.
    Standalone API/feed/download files are validated by audit_store_attribution
    after all generators; their content digests are never patched after the fact.
  • Generator-minted campaigns are re-stamped (see "single authority" below),
    except publisher-managed surfaces: Web Stories own ``iag_story`` and the
    localized visual collection owns ``iag_visual_<locale>``.
  • The original ``&`` / ``&amp;`` escaping of the href is preserved, so the
    rewrite never changes how a page is parsed.
  • Existing-user review links (``?action=write-review``, see
    app_store_storefronts.APP_STORE_REVIEW_URL_RE) are not download CTAs:
    they are storefront-aligned and validated but never carry pt/ct/mt.
  • Registry membership is not live evidence. The shared manifest removes
    non-live promotions before attribution; mixed pages retain their live links.

    python geo/gen_store_attribution.py           # apply
    python geo/gen_store_attribution.py --check   # report only
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import market_availability as market
import multiprocessing
import market_surface_policy
import os
from pathlib import Path
import re
import sys
import urllib.parse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from app_store_storefronts import (  # noqa: E402
    APP_STORE_PATH_RE,
    EXTRA_STOREFRONT_LOCALES,
    EXTRA_STOREFRONTS,
    LOCALE_STOREFRONTS,
    REQUIRED_LOCALE_STOREFRONTS,
    PROVIDER_TOKEN_ENV,
    PROVIDER_TOKEN_RE,
    is_app_store_review_url,
    bundle_member_campaign,
    is_app_bundle_url,
    is_clean_app_store_developer_url,
    validated_app_bundle_url,
    load_storefront_availability,
    normalize_app_store_campaign_url,
    required_campaign_app_store_url,
    resolve_provider_token,
    storefront_locale_for_url,
    validated_app_store_review_url,
)

import gw_campaign  # noqa: E402  款 × 國家 × 詞群 的意圖頁追蹤碼（gw 階梯碼）

PAGES = Path(os.environ.get("GEO_PAGES", HERE / "pages"))
# Web Stories and publisher intent visuals carry their own per-surface
# campaigns. Their generators and gates validate those links as atomic
# collections, so a generic final pass must not mutate them.
EXCLUDED_PARTS = {
    ".git",
    ".github",   # 12-05：.github/growth/ig-hub 等站內工具頁自帶追蹤碼，通用改寫會把根站 IG 總頁連結改成 geo_pick（同步檢查拒收）
    "_engine",
    "node_modules",
}
PROTECTED_PARTS = {"stories", "visuals"}
ANCHOR_HREF_RE = re.compile(
    r"""(?P<prefix><(?:a|area)\b[^>]*?\bhref\s*=\s*(?P<quote>["']?))"""
    r"""(?P<url>(?:https?://|itms-apps://|//)apps\.apple\.com[^\s"'<>]*)"""
    r"(?P<suffix>(?P=quote))",
    flags=re.IGNORECASE,
)
# The share block (gen_app_store_share_ctas.py) hands this URL to the Web Share
# API, so a visitor's shared link carries whatever campaign is in the attribute.
# It is the same measurement surface as an anchor and must carry the same token,
# otherwise 27k links keep reporting under a legacy campaign.
SHARE_URL_RE = re.compile(
    r"""(?P<prefix>\bdata-app-store-url\s*=\s*(?P<quote>["']?))"""
    r"""(?P<url>(?:https?://|itms-apps://|//)apps\.apple\.com[^\s"'<>]*)"""
    r"(?P<suffix>(?P=quote))",
    flags=re.IGNORECASE,
)
FULL_STORE_ANCHOR_RE = re.compile(
    r"""<a\b[^>]*?\bhref\s*=\s*(?P<quote>["']?)"""
    r"""(?P<url>(?:https?://|itms-apps://|//)apps\.apple\.com[^\s"'<>]*)"""
    r"""(?P=quote)[^>]*>(?P<body>.*?)</a\s*>""",
    flags=re.IGNORECASE | re.DOTALL,
)
STORE_URL_PATTERNS = (ANCHOR_HREF_RE, SHARE_URL_RE)
CAMPAIGN_SAFE_RE = re.compile(r"[^A-Za-z0-9_]")
MAX_TOKEN = 30
TOKEN_PREFIX = "geo_"

# --------------------------------------------------------------------------- #
# Campaign taxonomy — deliberately three buckets, on ONE axis
#
# Apple only reports a campaign once it has produced first-time downloads from
# at least five individual users inside the report window, and the row is
# namespaced per app.  The real unit is therefore the (app, campaign) cell, and
# the budget that has to fill those cells is tiny:
#
#   * Web-referrer first-time downloads, whole portfolio, 30 days: 29–30
#     (reports/geo_performance_history.jsonl, 2026-08-17..19 — an earlier
#     version of this comment read that as ~29/DAY, which was wrong by 30x).
#   * The Campaign column only exists in the "App Downloads Detailed" report,
#     and Apple only generates that report for apps that clear their own
#     privacy floor: 12 of 42 apps today (reports/referrer_sources.json).
#     Of those 12, six have any web-referrer download at all, and one (Mochi,
#     14/month) is 58% of the eligible volume.
#
# So the honest budget is ~24 attributable downloads/month spread over the apps
# Apple will report on.  Before this rewrite the site emitted 703 distinct
# campaign tokens (89 minted here plus ~614 generator-minted iag_* ones), i.e.
# ~29,500 (app, campaign) cells for ~24 downloads/month — nothing could ever
# reach five, and the biggest token by far (iag_decision, 108k links) was not
# reversible into a page type, so even if it did report it answered nothing.
#
# What survives in the token: ONE axis, content intent, three values.  It is the
# only axis we can act on editorially (write more of what converts).
#
# What is deliberately NOT in the token, because Apple already gives it back as
# a free dimension on the very same report rows:
#   * app     — Analytics reports are pulled per app (acquisition_feedback.py).
#   * market  — "Territory" is a column on the download rows; encoding a locale
#               group as well multiplied the buckets 7x for data we already had.
#   * page / tool identity — unaffordable at this volume; folded into the three.
#
# Token shape: geo_ask | geo_pick | geo_learn.
# --------------------------------------------------------------------------- #

ASK = "ask"      # question / problem intent — the AEO surface
PICK = "pick"    # browse & choose: hubs, roundups, comparisons, reviews
LEARN = "learn"  # how-to, workflow, tools, media — instructional intent
BUCKETS = (ASK, PICK, LEARN)
HIGH_INTENT_BUCKETS = {
    "problem_aware": ASK,
    "alternative": PICK,
    "workflow": LEARN,
    "privacy_pay_once": PICK,
}
HIGH_INTENT_META_RE = re.compile(
    r'<meta\s+name="growth-attribution-intent"\s+content="'
    r'(?P<intent>[a-z_]+)">',
    flags=re.IGNORECASE,
)

# Directory name -> bucket.  PICK is also the residual: hub and locale-home
# pages, theme roundups (pay-once / gifting / no-account / switching …) and any
# page type nobody has classified yet are all "browse a curated set of apps"
# surfaces, so they belong there rather than in a fourth bucket.  A fourth
# bucket was measured and rejected: it would have held 13% of links, i.e. ~1.8
# downloads/month for even our biggest app — permanently under the threshold.
SECTION_BUCKETS = {
    "answers": ASK, "problems": ASK, "faq": ASK, "faqs": ASK,
    "questions": ASK,

    "vs": PICK, "cross": PICK, "alternatives": PICK, "best-for": PICK,
    "reviews": PICK, "review-hubs": PICK, "seasonal": PICK, "apps": PICK,
    "bundle": PICK, "compare": PICK, "hubs": PICK, "topic-hubs": PICK,
    "data": PICK,

    "guides": LEARN, "tutorials": LEARN, "workflow": LEARN, "scenario": LEARN,
    "tools": LEARN, "stories": LEARN, "videos": LEARN, "visuals": LEARN,
    "persona": LEARN, "publications": LEARN, "lessons": LEARN,
}

# Campaigns this pass must not touch.  Web Stories mint iag_story and
# validate_webstories.py checks it against the Smart App Banner meta tag; the
# stories/ directories are skipped anyway, this is the belt to that braces.
STORY_CAMPAIGN = "iag_story"
PROTECTED_CAMPAIGNS = frozenset({STORY_CAMPAIGN})
# Campaigns a generator mints for exactly one App: kept on that App's links
# only (any other App's link is re-stamped, and the audit rejects it there).
# app_image_gallery.py: the Foldable Wallpaper Studio preview-image pilot
# (reports/strategy_debate/2026-10-31_gemini_extended.md, topic 2).
# web_tools_pilot.py: the two browser-tool pilot pages (yi_review 2026-11-04,
# route 3 trimmed to 2 tools x 3 locales); one campaign per tool and locale.
# The Foldable Wallpaper Studio tool also has a page-top button (<campaign>_top)
# beside the result CTA, so the two placements report separately.
WEB_TOOL_PILOT_CAMPAIGNS = {
    f"{tool}_{locale}{suffix}": app_id
    for tool, app_id, suffixes in (
        ("tool_duo_pair", "6824946559", ("", "_top")),
        ("tool_passport_crop", "6780575828", ("",)),
        # TripBee Cute group trip cost splitter (F-1128-TBC-01, 2026-11-28):
        # hand-written page tools/group-trip-cost-splitter.html, English only;
        # result CTA tool_trip_split_en, page-top button tool_trip_split_en_top.
        ("tool_trip_split", "6826987407", ("", "_top")),
    )
    for locale in ("en", "zh_hant", "ja")
    for suffix in suffixes
}
# web_hook_pages.py: browser-only "web hook" pages (yi30 route 47, yi_review
# 2026-11-08); one campaign per page, locale and placement (<campaign>_<locale>
# _fs beside the full screen button, _bottom at the end of the page).
WEB_HOOK_CAMPAIGNS = {
    f"{hook}_{locale}_{position}": app_id
    for hook, app_id, locales in (
        ("web_flipclock", "6814035888", ("en", "ja", "zh_hant", "zh_hans")),
    )
    for locale in locales
    for position in ("fs", "bottom")
}
# web_hook_pages.py WALLPAPER_GALLERY: the Foldable Wallpaper Studio gallery
# page (reports/outreach_scale/methods_2026-11-18.md item 5), one campaign for
# every link on every locale so the downloads reach Apple's reporting floor.
WEB_GALLERY_CAMPAIGNS = {"os_wpgallery_web": "6824946559"}
# 路線 98 日本「かわいい」系列頁 ja/series/kawaii.html（小組 C，2026-11-20；審核員兩層審＝系列頁降量附帶）：
# 一款一碼，只留在該款連結上，量系列頁帶到各款的點擊。
SERIES_PAGE_CAMPAIGNS = {
    "iag_kawaii_ja_mochi": "6785004775",
    "iag_kawaii_ja_mochidonestamp": "6790800323",
    "iag_kawaii_ja_tripbeecute": "6826987407",
    "iag_kawaii_ja_foldparty": "6829184924",
}
# 既有 App 頁的頁專屬碼（裁定 2026-11-21_rescue 第 111 項第 3 點，小組 F，2026-11-22）：
# 頁面路徑 -> (碼, App ID)。campaign_token() 對該頁回這個碼，所以 build_pages_i18n、
# 決策卡、QR、改寫等各道一起出同一碼；只綁該款，別款連結在 final_store_url 退回 geo_pick。
APP_PAGE_CAMPAIGNS = {
    "en-US/tripplanet.html": ("iag_tripplanet_us_kidsgames", "6787193643"),
}
# 其餘既有頁的頁專屬碼放資料表 data/app_page_campaigns.json（鍵＝頁路徑），每日重產照表出碼、
# 不再蓋成 geo_pick（交辦 G5，2026-11-23：JellyDay 指南站七頁）。表壞就整個停，不靜默退回 geo_pick。
APP_PAGE_CAMPAIGNS_PATH = HERE / "data" / "app_page_campaigns.json"


def load_app_page_campaigns(path: Path = APP_PAGE_CAMPAIGNS_PATH) -> dict[str, tuple[str, str]]:
    """頁路徑 -> (碼, App ID)，從資料表讀入並驗證格式。"""
    pages = json.loads(path.read_text(encoding="utf-8"))["pages"]
    table: dict[str, tuple[str, str]] = {}
    for page, entry in pages.items():
        campaign, app_id = entry["campaign"], entry["app_id"]
        if (
            not page.endswith(".html") or page.startswith("/") or "//" in page
            or not campaign or CAMPAIGN_SAFE_RE.search(campaign) or len(campaign) > MAX_TOKEN
            or not re.fullmatch(r"\d{6,12}", app_id)
        ):
            raise ValueError(f"Invalid app page campaign entry: {page}")
        table[page] = (campaign, app_id)
    return table


for _page, _entry in load_app_page_campaigns().items():
    if _page in APP_PAGE_CAMPAIGNS:
        raise ValueError(f"Duplicate app page campaign page: {_page}")
    APP_PAGE_CAMPAIGNS[_page] = _entry
_codes = [code for code, _ in APP_PAGE_CAMPAIGNS.values()]
if len(_codes) != len(set(_codes)):
    raise ValueError("App page campaign codes must be unique per page")
del _page, _entry, _codes
# build_pages_i18n.AFTER_DOWNLOAD_SECTIONS 與 aeo_pages.ALT_PAGE_AFTER_SECTIONS 段內專屬碼：
# 只保護該段連結，頁面其他連結照舊 geo_pick。
AFTER_DOWNLOAD_SECTION_CAMPAIGNS = {"dh_1223_01": "6779977651", "dh_1225_01": "6785004775"}
APP_BOUND_CAMPAIGNS = {"duo_img": "6824946559", **WEB_TOOL_PILOT_CAMPAIGNS, **WEB_HOOK_CAMPAIGNS,
                       **WEB_GALLERY_CAMPAIGNS, **SERIES_PAGE_CAMPAIGNS,
                       **AFTER_DOWNLOAD_SECTION_CAMPAIGNS,
                       **{code: app_id for code, app_id in APP_PAGE_CAMPAIGNS.values()}}


def app_bound_campaign(campaign: str | None, app_id: str | None) -> bool:
    """True when ``campaign`` is a single-App campaign owned by ``app_id``."""
    return bool(campaign) and app_id is not None and APP_BOUND_CAMPAIGNS.get(campaign) == app_id

# Publisher-owned atomic endpoints.  This stamping pass only rewrites *.html,
# so the JSON/JSON-LD collections below keep the campaign their own generator
# minted.  They are first-party attribution for surfaces that predate the three
# -bucket contract, not new buckets, so the taxonomy enumerates them one
# generator at a time instead of widening the bucket contract or accepting any
# iag_* string.  Each entry names the generator that mints it.
ATOMIC_CAMPAIGNS = frozenset({
    "iag_linkset",                       # gen_linkset.py: one RFC 9264 linkset
})
# Minted once per official locale, as <prefix><locale with - replaced by _>.
ATOMIC_LOCALE_CAMPAIGN_PREFIXES = (
    "iag_visual_",                       # publisher_intent_visuals.py
    "iag_video_",                        # app_video_lessons.py
)
# gen_social_previews.py publishes the English oEmbed document at the tree root,
# where the campaign carries the bare language subtag instead of the storefront
# locale the audit resolves that document to.
ATOMIC_OEMBED_CAMPAIGN_PREFIX = "iag_oembed_"
ATOMIC_OEMBED_ROOT_LOCALE = "en-US"
ATOMIC_OEMBED_ROOT_SLUG = "en"
# result_image_index.py stamps one campaign per App key, truncated the same way.
ATOMIC_APP_CAMPAIGN_PREFIX = "img_"


def atomic_locale_campaigns(locale: str) -> frozenset[str]:
    """Enumerate the atomic campaigns a single locale is allowed to publish."""
    slug = locale.replace("-", "_").lower()
    tokens = {prefix + slug for prefix in ATOMIC_LOCALE_CAMPAIGN_PREFIXES}
    tokens.add(ATOMIC_OEMBED_CAMPAIGN_PREFIX + slug)
    if locale == ATOMIC_OEMBED_ROOT_LOCALE:
        tokens.add(ATOMIC_OEMBED_CAMPAIGN_PREFIX + ATOMIC_OEMBED_ROOT_SLUG)
    return frozenset(token for token in tokens if len(token) <= MAX_TOKEN)


def atomic_app_campaign(app_key: str) -> str:
    """The campaign result_image_index.py stamps for one App key."""
    return f"{ATOMIC_APP_CAMPAIGN_PREFIX}{app_key}"[:MAX_TOKEN]

# Historical tokens -> the bucket they roll up into, so the report keeps one
# continuous series across the 2026-08-20 change instead of starting at zero.
# Legacy geo_<section>_<market> tokens are reversed through SECTION_BUCKETS;
# these prefixes cover the generator-minted iag_* family.  Longest match wins.
LEGACY_IAG_BUCKETS = (
    ("iag_ans", ASK),
    ("iag_blur_guide", LEARN),
    ("iag_alt", PICK),
    ("iag_bestfor", PICK),
    ("iag_bf", PICK),
    ("iag_bundle", PICK),
    ("iag_decision", PICK),
    ("iag_review", PICK),
    ("iag_seasonal", PICK),
    ("iag_vs", PICK),
    ("iag_find", LEARN),
    ("iag_guide", LEARN),
    ("iag_story", LEARN),
    ("iag_video", LEARN),
    ("iag_visual", LEARN),
    ("iag_data", PICK),
    ("iag_lp", PICK),
)


def _bucket_of(part: str) -> str | None:
    return SECTION_BUCKETS.get(part)


def campaign_token_for_intent(intent: str) -> str:
    """Map a reviewed high-intent route onto the shared three-token contract."""
    try:
        bucket = HIGH_INTENT_BUCKETS[intent]
    except KeyError as error:
        raise ValueError(f"Unsupported attribution intent: {intent}") from error
    token = TOKEN_PREFIX + bucket
    if len(token) > MAX_TOKEN:
        raise ValueError(f"Campaign token exceeds {MAX_TOKEN} characters: {token}")
    return token


def campaign_token(rel: str, page_text: str | None = None) -> str:
    """Bucket a page path into one of three campaign tokens.

    ``rel`` is the page path relative to pages/, e.g. ``ja/answers/foo.html``
    or ``answers/foo.html`` (the English tree has no locale prefix).  The
    locale segment is ignored on purpose — market comes back for free as the
    Territory column of the download report. High-intent decision pages carry
    an explicit reviewed intent marker so the final site-wide stamping pass
    deterministically preserves the generator's intent mapping.
    """
    if page_text is not None:
        marker = HIGH_INTENT_META_RE.search(page_text)
        if marker:
            return campaign_token_for_intent(marker.group("intent"))
    parts = [part for part in rel.split("/") if part]
    page_campaign = APP_PAGE_CAMPAIGNS.get("/".join(parts))
    if page_campaign is not None:
        return page_campaign[0]
    directories = parts[:-1]
    bucket = PICK
    for part in directories:
        resolved = _bucket_of(part)
        if resolved is not None:
            bucket = resolved
            break
    token = TOKEN_PREFIX + CAMPAIGN_SAFE_RE.sub("_", bucket)
    return token[:MAX_TOKEN].rstrip("_") or "geo"


def parse_campaign_token(token: str) -> tuple[str, str] | None:
    """Reverse a campaign token into ``(bucket, legacy_market)``.

    Current tokens carry no market, so the second element is "" and callers
    should read the market off the report's Territory column instead.  Tokens
    minted before 2026-08-20 still reverse — ``geo_best_for_ja`` ->
    ``("pick", "ja")``, ``iag_decision`` -> ``("pick", "")`` — so history rolls
    up into the same three buckets rather than breaking the series.
    """
    if not token:
        return None
    if token.startswith("iag_"):
        match = max(
            (prefix for prefix, _ in LEGACY_IAG_BUCKETS
             if token == prefix or token.startswith(prefix + "_")),
            key=len,
            default=None,
        )
        if match is None:
            return PICK, ""
        return dict(LEGACY_IAG_BUCKETS)[match], ""
    if not token.startswith(TOKEN_PREFIX):
        return None
    body = token[len(TOKEN_PREFIX):]
    if body in BUCKETS:
        return body, ""
    section, _, market = body.rpartition("_")
    if not section or not market:
        return None
    # legacy sections were emitted with "_" swapped in for "-"
    bucket = _bucket_of(section.replace("_", "-")) or PICK
    return bucket, market


CAMPAIGN_PARAM_RE = re.compile(r"[?&]ct=([A-Za-z0-9_/]*)")


def existing_campaign(url: str) -> str | None:
    """The ct= token already on a URL, or None."""
    match = CAMPAIGN_PARAM_RE.search(url)
    return match.group(1) if match else None


def has_campaign(url: str) -> bool:
    return existing_campaign(url) is not None


def align_storefront(url: str, locale: str | None, availability=None) -> str:
    """Send a page's readers to their own storefront, never another country's.

    Legacy generators minted some links on a fixed storefront (Lumi apps on
    ``/tw/`` inside English answer pages). validated_app_store_url rejects
    that as a storefront mismatch, so the single stamper authority moves the
    link onto the page locale's storefront when the app is verified there and
    otherwise falls back to the global (country-less) link. Pages outside the
    official locales are left untouched. Countryless input is localized only
    when the snapshot verifies that exact app in the declared storefront.
    """
    if locale not in LOCALE_STOREFRONTS:
        return url
    parsed = urllib.parse.urlsplit(url)
    match = APP_STORE_PATH_RE.fullmatch(parsed.path)
    if match is None:
        return url
    target = LOCALE_STOREFRONTS[locale]
    if (
        match["country"] is None
        and locale not in REQUIRED_LOCALE_STOREFRONTS
        and (availability is None or match["app_id"] not in availability.get(target, frozenset()))
    ):
        return url
    if (
        match["country"] in EXTRA_STOREFRONTS
        and EXTRA_STOREFRONT_LOCALES[match["country"]] == locale
        and availability is not None
        and match["app_id"] in availability.get(match["country"], frozenset())
    ):
        # A page spec may deliberately link its own extra storefront (the
        # Hong Kong / Macau zh-Hant pages); keep it only when Apple's lookup
        # snapshot verifies this exact app there. Otherwise it is re-homed
        # below exactly like any other known foreign storefront.
        return url
    if match["country"] == target or (
        match["country"] is not None
        and match["country"] not in LOCALE_STOREFRONTS.values()
        and match["country"] not in EXTRA_STOREFRONTS
    ):
        # Only a *known* foreign storefront is re-homed; an unknown country code
        # is corrupt input and must keep failing closed downstream.
        return url
    app_id = match["app_id"]
    if (
        locale in REQUIRED_LOCALE_STOREFRONTS
        or availability is None or app_id in availability.get(target, frozenset())
    ):
        path = f"/{target}/app/id{app_id}"
    else:
        path = f"/app/id{app_id}"
    return urllib.parse.urlunsplit(parsed._replace(path=path))


def final_store_url(
    url: str, token: str, provider: str | None, *,
    locale: str | None = None, availability=None, app_id: str | None = None,
) -> str | None:
    """The exact link the stamper will leave on a page: storefront aligned to
    the page locale, then the page campaign (protected campaigns kept).
    Generators that hash a link (QR cards) must mint from this, never from
    the pre-stamp CTA, or the QR desync gate rejects the whole tree."""
    if is_clean_app_store_developer_url(url):
        return None if market.is_unavailable(locale) else url
    if is_app_bundle_url(url):
        # Our App Store bundles: one page, one bundle_ code, never re-stamped
        # to the page token; the storefront is the page spec's own choice.
        if market.is_unavailable(locale):
            return None
        return validated_app_bundle_url(
            url, expected_locale=locale if locale in LOCALE_STOREFRONTS else None,
            provider_token=provider,
        )
    if is_app_store_review_url(url):
        return final_review_url(
            url, locale=locale, availability=availability, app_id=app_id,
        )
    if app_id is None:
        match = re.search(r"/id(\d+)(?:[?#]|$)", url)
        app_id = match[1] if match else None
    if market.is_unavailable(locale, app_id):
        from app_store_storefronts import validated_app_store_url
        validated_app_store_url(url, expected_app_id=app_id)
        storefront_locale_for_url(url, locale)
        return None
    url = align_storefront(url, locale, availability)
    existing = existing_campaign(url)
    if (
        existing in PROTECTED_CAMPAIGNS
        or app_bound_campaign(existing, app_id)
        or bundle_member_campaign(existing, app_id)
    ):
        campaign = existing
    else:
        # Intent pages that declare a keyword group (gw_campaign.META_NAME) get
        # the per-link app x storefront x group code; links that already carry
        # a valid gw code for this very app and storefront keep it (the
        # protected gw family). Everything else gets the page token.
        gw = gw_campaign.stamp_campaign(token, existing, url, app_id)
        campaign = gw if gw is not None else token
        if APP_BOUND_CAMPAIGNS.get(campaign) not in (None, app_id):
            # A page-specific code bound to another App never leaks onto this link.
            campaign = TOKEN_PREFIX + PICK
    return required_campaign_app_store_url(
        url, campaign, provider_token=provider,
        expected_locale=storefront_locale_for_url(url, locale),
        expected_app_id=app_id, availability=availability,
    )


def final_review_url(
    url: str, *, locale: str | None = None, availability=None,
    app_id: str | None = None,
) -> str | None:
    """The exact review link the stamper leaves on a page.

    Same storefront alignment and market blocking as a download CTA, but the
    single ``action=write-review`` parameter is kept and no campaign is added:
    a review link measures nothing and must never be mistaken for a download.
    """
    match = APP_STORE_PATH_RE.fullmatch(urllib.parse.urlsplit(url).path)
    if match is None or not is_app_store_review_url(url):
        raise ValueError(f"Invalid App Store review URL: {url!r}")
    if app_id is not None and match["app_id"] != app_id:
        raise ValueError(f"App Store review URL app mismatch: {url!r}")
    app_id = match["app_id"]
    if market.is_unavailable(locale, app_id):
        validated_app_store_review_url(url, app_id)
        storefront_locale_for_url(url, locale)
        return None
    url = align_storefront(url, locale, availability)
    return validated_app_store_review_url(
        url, app_id,
        expected_locale=storefront_locale_for_url(url, locale),
        availability=availability,
    )


def rewrite(
    text: str, token: str, provider: str | None, *,
    locale: str | None = None, availability=None,
) -> tuple[str, int]:
    """Re-stamp every store anchor in ``text`` with ``token``.

    This is the single authority on campaign tokens for the site tree.  Before
    2026-08-20 it skipped any URL a generator had already tagged, which left
    ~614 generator-minted tokens (108k links on iag_decision alone) outside the
    taxonomy and split the site so finely that no bucket could reach Apple's
    five-download disclosure threshold.  The one
    exception is PROTECTED_CAMPAIGNS, whose tokens are part of a contract that
    is checked elsewhere.
    """
    from audit_store_attribution import (
        SCRIPT_RE, STORE_TEXT_RE, identity_field, is_store_url, js_strings,
        schema_node, schema_value_field,
    )

    if locale is None:
        # Root-level pages have no locale directory; the read-only audit
        # derives their storefront from <html lang>, so the stamper must too.
        from audit_store_attribution import _locale

        declared = re.search(r"""<html\b[^>]*\blang\s*=\s*["']([^"']+)["']""", text, re.I)
        if declared is not None:
            candidate = _locale(declared.group(1), None)
            if candidate in LOCALE_STOREFRONTS:
                locale = candidate
    changes = 0
    updated = market_surface_policy.enforce_html(text, locale)
    if market.is_unavailable(locale) or updated != text:
        return updated, int(updated != text)

    def retarget(url: str, local=locale, app_id=None) -> str | None:
        return final_store_url(
            url, token, provider, locale=local, availability=availability, app_id=app_id,
        )

    def anchor(match: re.Match[str]) -> str:
        nonlocal changes
        url = html.unescape(match.group("url"))
        app = re.search(r"/id(\d+)(?:[?#]|$)", url)
        app_id = app[1] if app else None
        if not market.is_unavailable(locale, app_id):
            return match.group(0)
        if retarget(url, app_id=app_id) is not None:
            raise ValueError("Unavailable App Store anchor was not blocked")
        changes += 1
        return match.group("body")

    def replace(match: re.Match[str]) -> str:
        nonlocal changes
        raw = match.group("url")
        # Half the tree writes the query as &amp;; decode before parsing and
        # re-encode afterwards so the rewrite never changes how a page parses.
        escaped = html.unescape(raw) != raw
        url = html.unescape(raw)
        if match.re is SHARE_URL_RE and is_app_store_review_url(url):
            # The share sheet hands this URL to new people: it must be a
            # download link, never the existing-user review action.
            raise ValueError("App Store share URL cannot be a review link")
        updated = retarget(url)
        if updated is None:
            if match.re is ANCHOR_HREF_RE:
                raise ValueError(
                    "Unavailable App Store anchor escaped complete-link cleanup"
                )
            changes += 1
            return ""
        if escaped:
            updated = updated.replace("&", "&amp;")
        if updated == raw:
            return match.group(0)
        changes += 1
        return match.group("prefix") + updated + match.group("suffix")

    def retarget_text(value, *, local=locale, app_id=None):
        blocked = False

        def replacement(match):
            nonlocal blocked
            updated = retarget(match.group(), local, app_id)
            if updated is None:
                blocked = True
                return ""
            return updated

        updated = STORE_TEXT_RE.sub(replacement, value)
        return None if blocked and not updated.strip() else updated

    def object_app_id(value, inherited=None):
        direct = value.get(
            "app_store_id",
            value.get("appStoreId", value.get("_lumi_app_store_id")),
        )
        if direct is not None and str(direct).isdigit():
            return str(direct)
        identifier = value.get("identifier")
        if (
            isinstance(identifier, dict)
            and identifier.get("propertyID")
            in {"Apple App Store ID", "App Store ID"}
            and str(identifier.get("value", "")).isdigit()
        ):
            return str(identifier["value"])
        identity = str(value.get("@id", ""))
        found = re.search(
            r"(?:urn:apple:app:id|(?:apps|itunes)\.apple\.com/[^\"'\s]*/id)"
            r"(\d+)",
            identity,
        )
        if found:
            return found[1]
        types = value.get("@type", [])
        types = [types] if isinstance(types, str) else types
        if (
            isinstance(types, list)
            and market_surface_policy.APP_TYPES.intersection(types)
        ):
            destinations = json.dumps(
                [
                    value.get(key)
                    for key in (
                        "@id",
                        "url",
                        "sameAs",
                        "installUrl",
                        "downloadUrl",
                    )
                ],
                ensure_ascii=False,
            )
            app_ids = set(re.findall(
                r"(?:apps|itunes)\.apple\.com/[^\"'\s]*/id(\d+)",
                destinations,
            ))
            if len(app_ids) > 1:
                raise ValueError(
                    "SoftwareApplication has conflicting App Store IDs"
                )
            if app_ids:
                return next(iter(app_ids))
        return inherited

    def json_value(value, *, field="", parent=None, local=locale, app_id=None, schema=False):
        nonlocal changes
        # Provenance/identity fields and JSON Schema sample or regex keywords
        # are mirrored by audit_store_attribution: neither is a CTA to stamp.
        if identity_field(field, parent) or schema_value_field(field, parent, schema):
            return value
        if isinstance(value, dict):
            schema = schema_node(value, schema)
            local = value.get("locale", value.get("page_language", local))
            local = "en-US" if local == "en" else local
            app_id = object_app_id(value, app_id)
            if market.is_unavailable(local, app_id):
                updated = market_surface_policy.unavailable_json(
                    value,
                    local,
                    app_id,
                )
                changes += int(updated != value)
                return updated
            return {
                key: json_value(
                    child, field=key, parent=value, local=local, app_id=app_id, schema=schema
                )
                for key, child in value.items()
            }
        if isinstance(value, list):
            return [
                json_value(child, field=field, local=local, app_id=app_id, schema=schema)
                for child in value
            ]
        if isinstance(value, str) and is_store_url(value):
            updated = retarget_text(value, local=local, app_id=app_id)
            changes += int(updated != value)
            return updated
        return value

    def script(match):
        nonlocal changes
        opening = SHARE_URL_RE.sub(replace, match["open"])
        body = match["body"]
        if re.search(r"""type\s*=\s*["']application/(?:ld\+)?json["']""", match["open"], re.I):
            payload = json.loads(body)
            updated = json_value(payload)
            if updated != payload:
                body = json.dumps(updated, ensure_ascii=False, separators=(",", ":")).replace("</", r"<\/")
        else:
            replacements = []
            for literal, value, field in js_strings(body):
                if not is_store_url(value) or identity_field(field):
                    continue
                updated = retarget_text(value)
                if updated != value:
                    changes += 1
                    replacements.append((literal.start(), literal.end(), json.dumps(updated, ensure_ascii=False)))
            for start, end, replacement in reversed(replacements):
                body = body[:start] + replacement + body[end:]
        return opening + body + match["close"]

    def banner(match):
        nonlocal changes
        source = match.group()
        if not re.search(r"""name\s*=\s*["']apple-itunes-app["']""", source, re.I):
            return source
        content = re.search(r"""content\s*=\s*(?P<quote>["'])(?P<value>.*?)(?P=quote)""", source, re.I)
        if content is None:
            raise ValueError("Smart App Banner has no content")
        fields = dict(
            item.strip().split("=", 1)
            for item in html.unescape(content["value"]).split(",") if "=" in item
        )
        app_id = fields.get("app-id", "")
        if market.is_unavailable(locale, app_id):
            changes += 1
            return ""
        url = retarget(
            f"https://apps.apple.com/app/id{app_id}",
            app_id=app_id,
        )
        if url is None:
            changes += 1
            return ""
        fields["affiliate-data"] = urllib.parse.urlsplit(url).query
        updated = html.escape(", ".join(f"{key}={value}" for key, value in fields.items()), quote=True)
        if updated != content["value"]:
            changes += 1
            source = source[:content.start("value")] + updated + source[content.end("value"):]
        return source

    def markup(source):
        source = FULL_STORE_ANCHOR_RE.sub(anchor, source)
        for pattern in STORE_URL_PATTERNS:
            source = pattern.sub(replace, source)
        return re.sub(r"<meta\b[^>]*>", banner, source, flags=re.I)

    pieces = []
    previous = 0
    for match in SCRIPT_RE.finditer(text):
        pieces.extend((markup(text[previous:match.start()]), script(match)))
        previous = match.end()
    pieces.append(markup(text[previous:]))
    return "".join(pieces), changes


# --------------------------------------------------------------------------- #
# Fail-closed guard: gen_app_store_qr_ctas.py mints one SVG per *URL* and puts
# the sha256 of that URL in the file name, so a QR image is only correct for
# the exact link printed beside it.  This pass runs last and rewrites those
# links, which means any generator that mints a campaign token this pass does
# not agree with silently leaves 2,100+ pages whose QR code scans to a
# different campaign than the button next to it.  That is what happened on
# 2026-08-20, when gen_app_decision_cards.py still minted the pre-collapse
# `iag_decision` token: the only symptom was 2,100 opaque assertion failures
# in the growth-infra gate, hours after the fact.  Detect it here, at the
# moment the desynchronisation is created, and name the page.
# --------------------------------------------------------------------------- #
QR_CARD_LINK_RE = re.compile(
    r'app-store-qr-card__link"\s+href="(?P<href>[^"]+)"'
)
QR_CARD_IMAGE_RE = re.compile(
    r'app-store-qr-card__image"\s+src="[^"]*/'
    r'id(?P<app>\d+)-(?P<digest>[0-9a-f]{20})\.svg"'
)


def qr_card_desync(text: str) -> tuple[str, str, str] | None:
    """``(href, image_digest, expected_digest)`` when a QR image is stale.

    ``None`` when the page has no QR card, or when its image still encodes the
    very URL the card links to.
    """
    link = QR_CARD_LINK_RE.search(text)
    image = QR_CARD_IMAGE_RE.search(text)
    if not link and not image:
        return None
    if not link or not image:
        raise QrCardDesyncError("App Store QR card is missing its link or image")
    url = normalize_app_store_campaign_url(
        html.unescape(link.group("href"))
    )
    expected = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
    if expected == image.group("digest"):
        return None
    return link.group("href"), image.group("digest"), expected


class QrCardDesyncError(RuntimeError):
    """Raised when this pass would outdate a page's App Store QR image."""


def iter_html(pages: Path):
    for path in pages.rglob("*.html"):
        if EXCLUDED_PARTS.intersection(path.relative_to(pages).parts):
            continue
        yield path.relative_to(pages).as_posix(), path


def page_token(rel: str, text: str) -> str | None:
    """The single campaign a page may carry: stories use the protected story
    campaign, publisher visuals are left to their own generator (None), intent
    pages that declare a keyword group get a gw marker (resolved per link by
    final_store_url), every other surface gets the taxonomy bucket for its path."""
    parts = set(Path(rel).parts)
    if "stories" in parts:
        return STORY_CAMPAIGN
    if PROTECTED_PARTS.intersection(parts):
        return None
    token = campaign_token(rel, text)
    group = gw_campaign.page_group(text)
    if group is not None:
        # final_store_url resolves this marker per link (gw_campaign.stamp_campaign),
        # so QR cards hashed from final_store_url stay in sync with the anchors.
        return gw_campaign.page_marker(group, token)
    return token


# Whole-tree runs touch ~70k pages several times per Daily GEO; each page is
# independent, so the per-page work fans out over processes. Results are merged
# in the exact iteration order, so statistics, campaign census order and the
# first reported failure are identical to a serial run. Small trees (tests,
# fixtures) and single-CPU hosts stay in-process. Only Linux (the cloud
# runner) fans out by default: it forks, so callers need no __main__ guard.
# Elsewhere the platform start method re-imports __main__, so fan-out there is
# opt-in through GEO_ATTRIBUTION_WORKERS.
ATTRIBUTION_WORKERS_ENV = "GEO_ATTRIBUTION_WORKERS"
PARALLEL_MIN_PAGES = 512
PARALLEL_CHUNK_PAGES = 64
# Hosted runners have 4 vCPUs; more processes only add memory pressure.
DEFAULT_MAX_WORKERS = 4
_WORKER_CONTEXT: tuple | None = None


def attribution_workers() -> int:
    configured = os.environ.get(ATTRIBUTION_WORKERS_ENV, "").strip()
    if configured:
        if not configured.isdigit() or int(configured) < 1:
            raise ValueError(f"{ATTRIBUTION_WORKERS_ENV} must be a positive integer")
        return int(configured)
    if not sys.platform.startswith("linux"):
        return 1
    return max(1, min(DEFAULT_MAX_WORKERS, os.cpu_count() or 1))


def _pool_context():
    if sys.platform.startswith("linux"):
        return multiprocessing.get_context("fork")
    return multiprocessing.get_context()


def _init_worker(context: tuple) -> None:
    global _WORKER_CONTEXT
    _WORKER_CONTEXT = context


def _skip_protected_page(rel: str, token: str | None, locale: str | None) -> bool:
    return bool(
        PROTECTED_PARTS.intersection(Path(rel).parts)
        and token is None
        and not market.is_unavailable(locale)
    )


def _preflight_page(item: tuple[str, Path], context: tuple | None = None):
    """Validate one page; ``None`` when it carries no store surface.

    Returns ``(has_links, anchors, census, changed, changes, digest)`` where
    ``census`` lists the campaign of every attributable reference in order.
    """
    from audit_store_attribution import audit_source, locale_of
    from live_app_guard import sanitize_nonlive_html

    provider, availability, live_ids = context or _WORKER_CONTEXT
    rel, path = item
    text = path.read_text(encoding="utf-8")
    if not market.is_unavailable(locale_of(rel)) and not any(marker in text for marker in (
        "apps.apple.com", "apple-itunes-app", "data-app-store-url",
        "app_store_url", "app-store-qr-card",
    )):
        return None
    anchors = [
        match
        for pattern in STORE_URL_PATTERNS
        for match in pattern.findall(text)
    ]
    protected = bool(PROTECTED_PARTS.intersection(Path(rel).parts))
    token = page_token(rel, text)
    # Every failure names the page: a whole-tree run must point straight at
    # the offending file instead of leaving the operator to bisect 80k pages.
    try:
        sanitized = sanitize_nonlive_html(text, live_ids)
        # Web Stories keep their own iag_story campaign but still carry
        # machine-readable MobileApplication url/installUrl/downloadUrl
        # that gen_mobile_app_identity emits clean; stamp those with the
        # story campaign so the page has exactly one attributable token.
        # Publisher visuals mint per-locale atomic campaigns and stay untouched.
        updated, changes = (sanitized, 0) if _skip_protected_page(rel, token, locale_of(rel)) else rewrite(
            sanitized, token, provider, locale=locale_of(rel), availability=availability
        )
        desync = qr_card_desync(updated)
    except QrCardDesyncError as error:
        raise QrCardDesyncError(f"{rel}: {error}") from error
    except (ValueError, RuntimeError) as error:
        raise ValueError(f"{rel}: {error}") from error
    if desync:
        href, stale, expected = desync
        raise QrCardDesyncError(
            "store attribution would outdate the App Store QR image on "
            f"{rel}: the card now links to {href} (sha {expected}) but its "
            f"QR image still encodes sha {stale}. Whichever generator "
            "minted that link must use gen_store_attribution."
            "campaign_token() so the URL is already final before "
            "gen_app_store_qr_ctas.py hashes it."
        )
    # Census the token for every anchor on the page, not just the ones this
    # run had to touch — otherwise a second (idempotent) run reports zero
    # campaigns and the taxonomy looks empty.
    try:
        refs = audit_source(updated, rel, provider=provider, availability=availability)
    except ValueError as error:
        raise ValueError(f"{rel}: {error}") from error
    census = tuple(existing_campaign(ref.url) for ref in refs if not ref.identity)
    changed = updated != text
    digest = hashlib.sha256(text.encode("utf-8")).digest() if changed else None
    return (
        int(bool(anchors) and not protected), len(anchors), census,
        changed, changes, digest,
    )


def _write_page(item: tuple[str, Path, bytes], context: tuple | None = None) -> None:
    from audit_store_attribution import locale_of
    from live_app_guard import sanitize_nonlive_html

    provider, availability, live_ids = context or _WORKER_CONTEXT
    rel, path, digest = item
    text = path.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode("utf-8")).digest() != digest:
        raise ValueError(f"Page changed during attribution preflight: {rel}")
    try:
        sanitized = sanitize_nonlive_html(text, live_ids)
        token = page_token(rel, text)
        if _skip_protected_page(rel, token, locale_of(rel)):
            updated = sanitized
        else:
            updated, _ = rewrite(
                sanitized, token, provider,
                locale=locale_of(rel), availability=availability,
            )
    except ValueError as error:
        raise ValueError(f"{rel}: {error}") from error
    path.write_text(updated, encoding="utf-8")


def _ordered(function, items, context, pool):
    """Yield ``function(item)`` in input order, in-process or over ``pool``."""
    if pool is None:
        for item in items:
            yield function(item, context)
        return
    yield from pool.map(function, items, chunksize=PARALLEL_CHUNK_PAGES)


def generate(pages: Path, check: bool) -> dict[str, object]:
    from live_app_guard import live_apps

    provider = resolve_provider_token() or None
    if provider is None or PROVIDER_TOKEN_RE.fullmatch(provider) is None:
        raise ValueError(f"{PROVIDER_TOKEN_ENV} must be configured for publication")
    if not pages.is_dir():
        raise ValueError(f"Missing generated pages directory: {pages}")
    live_ids = set(live_apps().values())
    availability = load_storefront_availability(pages) or None
    context = (provider, availability, live_ids)
    workers = attribution_workers()
    items = list(iter_html(pages))
    pool = None
    if workers > 1 and len(items) >= PARALLEL_MIN_PAGES:
        pool = ProcessPoolExecutor(
            max_workers=workers, mp_context=_pool_context(),
            initializer=_init_worker, initargs=(context,),
        )
    try:
        files_with_links = 0
        files_changed = 0
        links_total = 0
        links_stamped = 0
        tokens: Counter = Counter()
        pending = []
        for (rel, path), result in zip(items, _ordered(_preflight_page, items, context, pool)):
            if result is None:
                continue
            has_links, anchors, census, changed, changes, digest = result
            files_with_links += has_links
            links_total += anchors
            for campaign in census:
                tokens[campaign] += 1
            if changed:
                links_stamped += changes
                files_changed += 1
                if not check:
                    pending.append((rel, path, digest))
        # Validate the entire input before changing any page. Do not retain a whole
        # site's HTML in memory, and never overwrite a concurrently changed page.
        write_pool = pool if len(pending) >= PARALLEL_MIN_PAGES else None
        for _ in _ordered(_write_page, pending, context, write_pool):
            pass
    finally:
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
    from gen_market_availability import generate as enforce_markets
    market_report = enforce_markets(pages, check=check)
    if check and market_report["changed"]:
        raise ValueError(f"Unmaterialized unavailable-market surfaces: {market_report['paths'][:5]}")
    return {
        "provider_token_configured": bool(provider),
        "pages_with_store_anchors": files_with_links,
        "store_anchors": links_total,
        "attributed_links": sum(tokens.values()),
        "anchors_stamped": links_stamped,
        "pages_changed": files_changed,
        "distinct_campaigns": len(tokens),
        "links_by_campaign": dict(tokens.most_common()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages-dir", type=Path, default=PAGES)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stats = generate(args.pages_dir, args.check)
    by_campaign = stats.pop("links_by_campaign", {})
    print("store-attribution: " + " ".join(f"{k}={v}" for k, v in stats.items()))
    for campaign, count in by_campaign.items():
        print(f"store-attribution:   {campaign} links={count:,}")
    if args.check and stats["pages_changed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
