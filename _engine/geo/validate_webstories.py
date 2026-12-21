#!/usr/bin/env python3
"""Fail publication unless every live app has a complete 50-locale Web Story."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import urllib.parse
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "social"))

from videogen.registry import APPS, APPSTORE, appstore_url  # noqa: E402

from app_store_storefronts import (  # noqa: E402
    load_storefront_availability,
    resolve_provider_token,
)
from appstore_live import live_app_keys  # noqa: E402
import new_url_freeze  # noqa: E402
from build_pages_i18n import RTL, base_lang, get_ui  # noqa: E402
from gen_store_attribution import STORY_CAMPAIGN, final_store_url  # noqa: E402
from gen_webstories import play_story_url  # noqa: E402
from gen_webstories_i18n import alternate_map, validated_localizations  # noqa: E402
import market_availability as market  # noqa: E402
from official_locales import OFFICIAL_LOCALES  # noqa: E402
from site_config import PUBLIC_SITE  # noqa: E402

PAGES = Path(os.environ.get("GEO_PAGES", HERE / "pages"))
SITE = os.environ.get(
    "GEO_SITE", PUBLIC_SITE
).rstrip("/")
HREFLANG_RE = re.compile(
    r'<link\s+rel="alternate"\s+hreflang="([^"]+)"\s+href="([^"]+)">',
    re.IGNORECASE,
)
CANONICAL_RE = re.compile(
    r'<link\s+rel="canonical"\s+href="([^"]+)">',
    re.IGNORECASE,
)
JSON_LD_RE = re.compile(
    r'<script\s+type="application/ld\+json">(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
APP_META_RE = re.compile(
    r'<meta\s+name="apple-itunes-app"\s+content="'
    r'app-id=(\d+),\s*app-argument=([^",]+)'
    r'(?:,\s*affiliate-data=([^"]*))?">',
    re.IGNORECASE,
)
CTA_LAYER_RE = re.compile(
    r"<amp-story-cta-layer\b[^>]*>(.*?)</amp-story-cta-layer>",
    re.IGNORECASE | re.DOTALL,
)
CTA_HREF_RE = re.compile(
    r'<a\b[^>]*\bhref=(["\'])(.*?)\1',
    re.IGNORECASE | re.DOTALL,
)
# Any link to Google Play (web or market:// scheme, either quote style) counts, so a malformed or
# misplaced Play link cannot slip past the exact-match check below.
PLAY_HOST_RE = re.compile(r"^(?:https?://play\.google\.com/|market://)", re.IGNORECASE)
CTA_PAGE_RE = re.compile(
    r'<amp-story-page\s+id="cta">(.*?)</amp-story-page>',
    re.IGNORECASE | re.DOTALL,
)
PAGE_ID_RE = re.compile(r'<amp-story-page\s+id="([^"]+)">', re.IGNORECASE)


def story_url(key, locale=None):
    prefix = f"/{locale}" if locale else ""
    return f"{SITE}{prefix}/stories/{key}.html"


def index_url(locale=None):
    prefix = f"/{locale}" if locale else ""
    return f"{SITE}{prefix}/stories/"


def _listed(relative):
    return new_url_freeze.is_listable(relative, PAGES)


def story_listed(key, locale=None):
    return _listed(f"stories/{key}.html" if locale is None else f"{locale}/stories/{key}.html")


def index_listed(locale=None):
    return _listed("stories/index.html" if locale is None else f"{locale}/stories/index.html")


def expected_alternates(relative_path, listed=None):
    """與 gen_webstories_i18n.alternate_map 同一函式（逐頁 K1：只列可列頁）。
    ``listed`` 預設依 relative_path 判斷（story 頁或 index）。"""
    if listed is None:
        if relative_path == "/stories/":
            listed = index_listed
        else:
            key = relative_path.rsplit("/", 1)[-1].removesuffix(".html")
            listed = lambda locale, key=key: story_listed(key, locale)  # noqa: E731
    return alternate_map(relative_path, listed)


def require_alternates(document, expected, label):
    pairs = HREFLANG_RE.findall(document)
    actual = dict(pairs)
    if len(pairs) != len(actual):
        raise ValueError(f"{label}: duplicate hreflang entries")
    if actual != expected:
        missing = sorted(set(expected) - set(actual))
        unexpected = sorted(set(actual) - set(expected))
        raise ValueError(
            f"{label}: invalid hreflang set; "
            f"missing={missing}, unexpected={unexpected}"
        )


def require_mobile_identity(document, key, canonical, label, locale, action_url):
    objects = []
    for source in JSON_LD_RE.findall(document):
        payload = json.loads(source)
        objects.extend(payload if isinstance(payload, list) else [payload])
    apps = [
        item
        for item in objects
        if isinstance(item, dict) and item.get("@type") == "MobileApplication"
    ]
    if len(apps) != 1:
        raise ValueError(f"{label}: expected one MobileApplication, found {len(apps)}")
    app = apps[0]
    app_id = APPSTORE[key]
    if market.is_unavailable(locale, app_id):
        expected = {
            "@id": f"urn:apple:app:id{app_id}",
            "url": None,
            **market.record_fields(locale, app_id),
        }
        for field, value in expected.items():
            if app.get(field) != value:
                raise ValueError(f"{label}: invalid MobileApplication.{field}")
        for field in (
            "installUrl",
            "downloadUrl",
            "offers",
            "aggregateRating",
            "potentialAction",
        ):
            if field in app:
                raise ValueError(
                    f"{label}: blocked MobileApplication retains {field}"
                )
    else:
        expected = {
            "@id": f"https://apps.apple.com/app/id{app_id}",
            "url": action_url,
            "installUrl": action_url,
            "downloadUrl": action_url,
        }
        for field, value in expected.items():
            if app.get(field) != value:
                raise ValueError(f"{label}: invalid MobileApplication.{field}")
    identifier = app.get("identifier", {})
    if identifier.get("value") != app_id:
        raise ValueError(f"{label}: invalid App Store identifier")
    if app.get("mainEntityOfPage") != {"@id": f"{canonical}#webpage"}:
        raise ValueError(f"{label}: invalid mainEntityOfPage")


def play_links(document):
    """Every Google Play href in `document`, HTML-decoded, in document order."""
    return [
        html.unescape(match[1])
        for match in CTA_HREF_RE.findall(document)
        if PLAY_HOST_RE.match(html.unescape(match[1]).strip())
    ]


def validate_story(
    path,
    key,
    locale=None,
    localization=None,
    *,
    availability=None,
    provider=None,
):
    label = f"{locale or 'root'}/{key}"
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError(f"{label}: missing or empty Story")
    document = path.read_text(encoding="utf-8")
    canonical = story_url(key, locale)
    canonical_matches = CANONICAL_RE.findall(document)
    if canonical_matches != [canonical]:
        raise ValueError(f"{label}: invalid canonical URL")
    require_alternates(
        document,
        expected_alternates(f"/stories/{key}.html"),
        label,
    )
    # The attribute is HTML-escaped in the document, so a campaign URL with
    # "&pt=...&ct=...&mt=8" arrives here as "&amp;". Compare the decoded value.
    # gen_store_attribution appends affiliate-data (the campaign query) to
    # every Smart App Banner so the read-only audit can attribute it; when
    # present it must be exactly this Story's iag_story query.
    campaign_url = appstore_url(key, STORY_CAMPAIGN)
    action_url = (
        final_store_url(
            campaign_url,
            STORY_CAMPAIGN,
            provider,
            locale=locale or "en-US",
            availability=availability,
            app_id=APPSTORE[key],
        )
        if provider
        else campaign_url
    )
    blocked = market.is_unavailable(locale, APPSTORE[key])
    campaign_query = urllib.parse.urlsplit(action_url or campaign_url).query
    meta_matches = [
        (app_id, html.unescape(argument), html.unescape(affiliate) if affiliate else None)
        for app_id, argument, affiliate in APP_META_RE.findall(document)
    ]
    expected_meta = [] if blocked else [(APPSTORE[key], campaign_url)]
    if [(app_id, argument) for app_id, argument, _ in meta_matches] != expected_meta:
        raise ValueError(f"{label}: invalid Smart App Banner campaign URL")
    if meta_matches and meta_matches[0][2] not in (None, campaign_query):
        raise ValueError(f"{label}: Smart App Banner affiliate-data does not match the Story campaign")
    cta_urls = [
        html.unescape(match[1])
        for layer in CTA_LAYER_RE.findall(document)
        for match in CTA_HREF_RE.findall(layer)
    ]
    expected_ctas = [] if blocked else [action_url]
    if cta_urls != expected_ctas:
        raise ValueError(
            f"{label}: direct App Store CTA differs: "
            f"expected={expected_ctas!r} actual={cta_urls!r}"
        )
    # Google Play direct link (rule 6.2): lives in the CTA page's grid layer, never in the CTA layer above.
    # The apps that must carry it are gen_webstories.story_play_apps() -- the same set the generators use:
    # such an app's Story carries exactly its tracked link (utm_source = the Story's iag_story code), once;
    # any other app's Story carries none.  A missing link is an error, and so is an unreadable Android-live
    # snapshot (play_story_url raises): Android status unknown means the gate refuses, it never passes quietly.
    play_urls = play_links(document)
    expected_play = play_story_url(key)
    expected_play_urls = [expected_play] if expected_play else []
    if play_urls != expected_play_urls:
        raise ValueError(
            f"{label}: Google Play link differs: "
            f"expected={expected_play_urls!r} actual={play_urls!r}"
        )
    cta_page = CTA_PAGE_RE.findall(document)
    if play_urls and (len(cta_page) != 1 or play_links(cta_page[0]) != play_urls):
        raise ValueError(f"{label}: Google Play link must sit on the CTA page")
    require_mobile_identity(
        document,
        key,
        canonical,
        label,
        locale,
        action_url,
    )

    if "<html amp " not in document:
        raise ValueError(f"{label}: missing AMP html attribute")
    expected_language = locale or "en"
    if f'lang="{expected_language}"' not in document:
        raise ValueError(f"{label}: invalid html language")
    expected_direction = "rtl" if locale and base_lang(locale) in RTL else "ltr"
    if locale and f'dir="{expected_direction}"' not in document:
        raise ValueError(f"{label}: invalid text direction")
    required_fragments = (
        '<script async src="https://cdn.ampproject.org/v0.js"></script>',
        'custom-element="amp-story"',
        "<style amp-boilerplate>",
        "<noscript><style amp-boilerplate>",
        "<style amp-custom>",
        "<amp-story standalone ",
        "<amp-story-cta-layer>",
    )
    for fragment in required_fragments:
        if fragment not in document:
            raise ValueError(f"{label}: missing AMP fragment {fragment}")
    page_ids = PAGE_ID_RE.findall(document)
    if len(page_ids) != 4 or len(set(page_ids)) != 4 or "cta" not in page_ids:
        raise ValueError(f"{label}: invalid AMP Story page IDs")

    if locale:
        name = localization["name"].strip()
        expected_cta = html.escape(get_ui(locale)["get"].format(name=name))
        if expected_cta not in document:
            raise ValueError(f"{label}: missing native-language CTA")


def validate_index(path, keys, locale=None):
    label = f"{locale or 'root'}/stories/index"
    document = path.read_text(encoding="utf-8")
    if CANONICAL_RE.findall(document) != [index_url(locale)]:
        raise ValueError(f"{label}: invalid canonical URL")
    require_alternates(document, expected_alternates("/stories/"), label)
    for key in keys:
        if story_url(key, locale) not in document:
            raise ValueError(f"{label}: missing {key}")


def validate_sitemap(keys):
    expected = {
        story_url(key, locale)
        for key in keys
        for locale in (None, *OFFICIAL_LOCALES)
        if story_listed(key, locale)
    }
    expected.update(
        index_url(locale) for locale in (None, *OFFICIAL_LOCALES) if index_listed(locale)
    )
    namespace = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.parse(PAGES / "sitemap_stories.xml")
    entries = root.findall("s:url", namespace)
    actual = [
        entry.findtext("s:loc", namespaces=namespace)
        for entry in entries
    ]
    if len(actual) != len(set(actual)):
        raise ValueError("sitemap_stories.xml contains duplicate URLs")
    if set(actual) != expected:
        raise ValueError(
            "sitemap_stories.xml does not match the complete Story matrix"
        )
    return len(actual)


def validate_site():
    availability = load_storefront_availability(PAGES) or None
    provider = resolve_provider_token() or None
    live_keys = live_app_keys(APPSTORE, str(PAGES), refresh=False)
    keys = [key for key in APPS if key in live_keys and appstore_url(key)]
    # 停新增網址（K1）逐頁：與 gen_webstories／gen_webstories_i18n 同 story_listed 判斷，
    # 不可列的（款、語系）頁不列入期望；整款沒有任何可列頁才從 keys 拿掉。
    keys = [
        key for key in keys
        if story_listed(key) or any(story_listed(key, locale) for locale in OFFICIAL_LOCALES)
    ]
    expected_keys = {key for key in keys if story_listed(key)}
    root_keys = {
        path.stem
        for path in (PAGES / "stories").glob("*.html")
        if path.name != "index.html"
    }
    if root_keys != expected_keys:
        raise ValueError("Root Web Stories do not match the live app portfolio")
    locale_dirs = {
        path.parent.name
        for path in PAGES.glob("*/stories")
        if path.is_dir()
    }
    expected_dirs = {
        locale for locale in OFFICIAL_LOCALES
        if index_listed(locale) or any(story_listed(key, locale) for key in keys)
    }
    if locale_dirs != expected_dirs:
        raise ValueError("Localized Web Story directories must match 50 locales")

    localizations_by_key = {
        key: validated_localizations(key)
        for key in keys
    }
    if index_listed():
        validate_index(
            PAGES / "stories" / "index.html", [key for key in keys if story_listed(key)]
        )
    for key in sorted(expected_keys):
        validate_story(
            PAGES / "stories" / f"{key}.html",
            key,
            availability=availability,
            provider=provider,
        )
    for locale in OFFICIAL_LOCALES:
        stories = PAGES / locale / "stories"
        locale_keys = {
            path.stem
            for path in stories.glob("*.html")
            if path.name != "index.html"
        }
        expected_locale_keys = {key for key in keys if story_listed(key, locale)}
        if locale_keys != expected_locale_keys:
            raise ValueError(f"{locale}: Stories do not match live apps")
        if index_listed(locale):
            validate_index(stories / "index.html", sorted(expected_locale_keys), locale)
        for key in sorted(expected_locale_keys):
            validate_story(
                stories / f"{key}.html",
                key,
                locale,
                localizations_by_key[key][locale],
                availability=availability,
                provider=provider,
            )
    if not (PAGES / "stories" / "img" / "publisher-logo.jpg").is_file():
        raise FileNotFoundError("Missing Web Story publisher logo")
    for key in keys:
        poster = PAGES / "stories" / "img" / f"{key}-poster.jpg"
        if not poster.is_file() or poster.stat().st_size == 0:
            raise FileNotFoundError(f"Missing Web Story poster for {key}")
    sitemap_urls = validate_sitemap(keys)
    return {
        "apps": len(keys),
        "locales": len(OFFICIAL_LOCALES),
        "localized_stories": sum(
            1 for key in keys for locale in OFFICIAL_LOCALES if story_listed(key, locale)
        ),
        "sitemap_urls": sitemap_urls,
    }


def main():
    result = validate_site()
    print(
        "✓ Web Stories gate: "
        f"apps={result['apps']} locales={result['locales']} "
        f"localized_stories={result['localized_stories']} "
        f"sitemap_urls={result['sitemap_urls']}"
    )


if __name__ == "__main__":
    main()
