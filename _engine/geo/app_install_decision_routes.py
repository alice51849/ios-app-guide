#!/usr/bin/env python3
"""Build compact install-decision routes for every verified live app and locale."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import html
import public_email
import json
import market_availability as market
import market_surface_policy
import new_url_freeze
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit

import app_install_decision_feeds
import app_store_storefronts
from family_travel_dataset import write_text_if_changed
from gen_feed import feed_discovery_links
import gen_mobile_app_identity
import gen_social_previews
import gw_campaign
from official_locales import OFFICIAL_LOCALES
import portfolio_app_finder
import publisher_intent_catalog
from site_config import PUBLIC_SITE  # noqa: E402


HERE = Path(__file__).resolve().parent
PAGES = Path(os.environ.get("GEO_PAGES", HERE / "pages"))
SITE = os.environ.get(
    "GEO_SITE",
    PUBLIC_SITE,
).rstrip("/")
SLUG = "app-install-decision-routes"
SITEMAP_NAME = "sitemap_app_install_decisions.xml"
DATA_RELATIVE = Path("data") / f"{SLUG}.json"
SCHEMA_RELATIVE = Path("data") / f"{SLUG}.schema.json"
LOCALE_DATA_DIR = Path("data") / SLUG / "locales"
OEMBED_DIR = Path("oembed") / "decision"
PRIORITY_APPS = ("maskmyfile", "wifiaid", "mochidonestamp")
PRIORITY_RANK = {key: index + 1 for index, key in enumerate(PRIORITY_APPS)}
INTENT_CONTEXT_ONLY_KEYS = {"hourstag"}
TODAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# 宣告詞群的款（gw_campaign 文件頭）：這些款的決策頁 <head> 放 growth-attribution-group 標記，
# App Store 連結直接帶 gw 階梯碼（款 × 連結商店國家 × 詞群），每日改寫照標記逐連結重算同一個碼，
# Play 連結由 android_play 照 App Store 的 ct 帶 referrer。決策頁的查詢是該款商店名稱的品類主詞，
# 所以詞群是 sr。其他款不在這裡，輸出照舊（geo_* 由每日改寫蓋）。
# 2026-11-17 統籌裁定：Kumo 決策頁 App Store／Play 仍是 geo_pick，改成詞群標記並納入發布前閘門。
GW_DECISION_GROUPS = {"kumo": "sr"}
GEO_CT_RE = re.compile(r"[?&](?:amp;)?ct=(geo_[^&\"\s)]*)")
APPLE_CT_RE = re.compile(
    r"(?:apps\.apple\.com/[^\"\s)]*?)[?&](?:amp;)?ct=([^&\"\s)]*)"
)
PLAY_HREF_RE = re.compile(r'href="(https://play\.google\.com/store/apps/details\?[^"]*)"')


def data_url() -> str:
    return f"{SITE}/{DATA_RELATIVE.as_posix()}"


def schema_url() -> str:
    return f"{SITE}/{SCHEMA_RELATIVE.as_posix()}"


def sitemap_url() -> str:
    return f"{SITE}/{SITEMAP_NAME}"


def locale_index_relative(locale: str) -> Path:
    if locale not in OFFICIAL_LOCALES:
        raise ValueError(f"Unsupported install-decision locale: {locale}")
    return LOCALE_DATA_DIR / f"{locale}.json"


def locale_index_url(locale: str) -> str:
    return f"{SITE}/{locale_index_relative(locale).as_posix()}"


def decision_page_relative(app_key: str, locale: str) -> Path:
    if locale not in OFFICIAL_LOCALES:
        raise ValueError(f"Unsupported install-decision locale: {locale}")
    return Path("apps") / app_key / "decision" / "l" / locale / "index.html"


def decision_page_url(app_key: str, locale: str) -> str:
    return f"{SITE}/{decision_page_relative(app_key, locale).as_posix()}"


def decision_markdown_relative(app_key: str, locale: str) -> Path:
    return decision_page_relative(app_key, locale).with_suffix(".md")


def decision_markdown_url(app_key: str, locale: str) -> str:
    return f"{SITE}/{decision_markdown_relative(app_key, locale).as_posix()}"


def decision_oembed_relative(app_key: str, locale: str) -> Path:
    if locale not in OFFICIAL_LOCALES or re.fullmatch(
        r"[a-z0-9]+", app_key
    ) is None:
        raise ValueError(
            f"Invalid install-decision oEmbed path: {locale}/{app_key}"
        )
    return OEMBED_DIR / locale / f"{app_key}.json"


def decision_oembed_endpoint_url(app_key: str, locale: str) -> str:
    return f"{SITE}/{decision_oembed_relative(app_key, locale).as_posix()}"


def decision_oembed_url(app_key: str, locale: str) -> str:
    return gen_social_previews.oembed_discovery_url(
        decision_oembed_relative(app_key, locale).as_posix(),
        decision_page_url(app_key, locale),
        SITE,
    )


def _priority_key(
    app: dict[str, Any],
    localized_name: str | None = None,
) -> tuple[int, str, str]:
    key = str(app["key"])
    name = str(localized_name or app["name"]).casefold()
    return (PRIORITY_RANK.get(key, len(PRIORITY_APPS) + 1), name, key)


def _privacy_facts(app: dict[str, Any]) -> list[str]:
    capabilities = app.get("capabilities")
    if not isinstance(capabilities, dict):
        raise ValueError(f"Missing capabilities for {app.get('key')}")
    return [
        key
        for key in (
            "offline",
            "no_account",
            "no_ads",
            "no_tracking",
            "private_or_on_device",
        )
        if capabilities.get(key) is True
    ]


def _device_surfaces(app: dict[str, Any]) -> list[str]:
    capabilities = app.get("capabilities")
    if not isinstance(capabilities, dict):
        raise ValueError(f"Missing capabilities for {app.get('key')}")
    return [
        key
        for key in ("widget", "apple_watch")
        if capabilities.get(key) is True
    ]


def _badge_labels(app: dict[str, Any], locale: str) -> list[str]:
    ui = portfolio_app_finder.UI[locale]
    category = str(app["category"])
    purchase_model = str(app["purchase_model"])
    badges = [
        str(
            ui["category_labels"].get(
                category,
                ui["category_labels"]["other"],
            )
        ),
        str(ui["purchase_labels"][purchase_model]),
    ]
    badges.extend(
        str(ui["capability_labels"][fact]) for fact in _privacy_facts(app)
    )
    badges.extend(
        str(ui["capability_labels"][surface])
        for surface in _device_surfaces(app)
    )
    return list(dict.fromkeys(badges))


def _source_surface(guide_url: str) -> str:
    return "answer_page" if "/answers/" in guide_url else "app_guide_page"


def _guide_page_path(pages: Path, guide_url: str) -> Path:
    parts = urlsplit(guide_url)
    site_parts = urlsplit(SITE)
    if (
        parts.scheme != site_parts.scheme
        or parts.netloc != site_parts.netloc
        or not parts.path.startswith(site_parts.path)
    ):
        raise ValueError(f"Unexpected guide URL: {guide_url}")
    relative = parts.path[len(site_parts.path) :].lstrip("/")
    return pages / relative


def _long_guide_description(path: Path, app_id: str, fallback: str) -> str:
    source = path.read_text(encoding="utf-8")
    for raw in re.findall(
        r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        source,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        pending: list[Any] = [payload]
        while pending:
            node = pending.pop()
            if isinstance(node, list):
                pending.extend(node)
                continue
            if not isinstance(node, dict):
                continue
            pending.extend(node.values())
            node_type = node.get("@type")
            types = (
                {node_type}
                if isinstance(node_type, str)
                else {
                    value for value in node_type if isinstance(value, str)
                }
                if isinstance(node_type, list)
                else set()
            )
            if not types & {"MobileApplication", "SoftwareApplication"}:
                continue
            identity = " ".join(
                str(node.get(field, ""))
                for field in ("@id", "url", "installUrl", "downloadUrl")
            )
            description = node.get("description")
            if (
                f"id{app_id}" in identity
                and isinstance(description, str)
                and len(" ".join(description.split())) >= 20
            ):
                return " ".join(description.split())
    return fallback


def _gw_app_store_url(key: str, app_store_id: str, url: Any) -> Any:
    """宣告詞群的款：App Store 連結改帶本款 gw 碼；其他款原樣回傳（位元組不變）。"""
    group = GW_DECISION_GROUPS.get(key)
    if group is None or not url:
        return url
    url = str(url)
    storefront = gw_campaign.storefront_of(url)
    code = gw_campaign.campaign(key, group, storefront)
    problems = gw_campaign.link_problems(
        code,
        app_key=gw_campaign.app_key_for_id(app_store_id),
        storefront=storefront,
    )
    if problems:
        raise ValueError(f"Install decision gw campaign for {key}: {problems}")
    return app_store_storefronts.required_campaign_app_store_url(
        url,
        code,
        expected_app_id=app_store_id,
    )


def gw_decision_errors(key: str, text: str, *, html_page: bool) -> list[str]:
    """發布前閘門：宣告詞群的款，決策頁每條 App Store 連結（含 Play referrer）都要是本款合格 gw 碼、
    不得是 geo_*，HTML 頁要有詞群標記；其他款不檢查（回空清單）。"""
    group = GW_DECISION_GROUPS.get(key)
    if group is None:
        return []
    errors = []
    if html_page and gw_campaign.page_group(text) != group:
        errors.append(f"{key}: 決策頁缺詞群標記 {gw_campaign.meta_tag(group)}")
    for code in GEO_CT_RE.findall(text):
        errors.append(f"{key}: 決策頁仍有 ct={code}")
    apple = APPLE_CT_RE.findall(text)
    if not apple and "apps.apple.com/" in text and "ct=" in text:
        errors.append(f"{key}: 決策頁 App Store 連結讀不到 ct")
    for code in apple:
        parsed = gw_campaign.parse(code)
        if parsed is None or parsed["app"] != key:
            errors.append(f"{key}: 決策頁 App Store ct={code} 不是本款 gw 碼")
    for href in PLAY_HREF_RE.findall(text):
        query = urlsplit(html.unescape(href)).query
        if "referrer=" not in query:
            continue
        from urllib.parse import parse_qs

        referrer = parse_qs(query).get("referrer", [""])[0]
        source = parse_qs(referrer).get("utm_source", [""])[0]
        parsed = gw_campaign.parse(source)
        if parsed is None or parsed["app"] != key:
            errors.append(f"{key}: 決策頁 Play referrer utm_source={source!r} 不是本款 gw 碼")
    return errors


def _record(
    pages: Path,
    intent: dict[str, Any],
    app: dict[str, Any],
    storefront_details: dict[str, dict[str, dict[str, object]]],
) -> dict[str, Any]:
    locale = str(intent["locale"])
    key = str(intent["app_key"])
    badge_labels = _badge_labels(app, locale)
    app_store_id = str(intent["app_store_id"])
    country = app_store_storefronts.LOCALE_STOREFRONTS[locale]
    raw_storefront_facts = storefront_details.get(country, {}).get(
        app_store_id
    )
    storefront_facts = (
        app_store_storefronts.localized_storefront_detail(
            raw_storefront_facts,
            locale,
        )
        if raw_storefront_facts is not None and not market.is_unavailable(locale, app_store_id)
        else None
    )
    if storefront_facts is not None:
        badge_labels.append(
            f"App Store \u00b7 {storefront_facts['formatted_price']}"
        )
        if (
            "rating_value" in storefront_facts
            and "rating_count" in storefront_facts
        ):
            badge_labels.append(
                "\u2605 "
                f"{float(storefront_facts['rating_value']):.1f}/5 "
                "\u00b7 "
                f"{int(storefront_facts['rating_count'])}"
            )
    guide_url = str(intent["canonical_guide_url"])
    source_surface = _source_surface(guide_url)
    decision_context = str(intent["decision_context"])
    if (
        source_surface == "app_guide_page"
        and key not in INTENT_CONTEXT_ONLY_KEYS
    ):
        decision_context = _long_guide_description(
            _guide_page_path(pages, guide_url),
            str(intent["app_store_id"]),
            decision_context,
        )
    record = {
        "record_id": f"{locale}:{key}",
        "locale": locale,
        "app_key": key,
        "app_name": str(intent["app_name"]),
        "priority_rank": PRIORITY_RANK.get(key),
        "priority_group": (
            "launch_boost" if key in PRIORITY_RANK else "baseline_coverage"
        ),
        "publisher_query": str(intent["publisher_query"]),
        "decision_context": decision_context,
        "category": str(app["category"]),
        "category_label": str(
            portfolio_app_finder.UI[locale]["category_labels"].get(
                str(app["category"]),
                portfolio_app_finder.UI[locale]["category_labels"]["other"],
            )
        ),
        "purchase_model": str(app["purchase_model"]),
        "purchase_label": str(
            portfolio_app_finder.UI[locale]["purchase_labels"][
                str(app["purchase_model"])
            ]
        ),
        "one_time_option": bool(app["one_time_option"]),
        "privacy_facts": _privacy_facts(app),
        "privacy_labels": [
            str(portfolio_app_finder.UI[locale]["capability_labels"][fact])
            for fact in _privacy_facts(app)
        ],
        "device_surfaces": _device_surfaces(app),
        "device_labels": [
            str(portfolio_app_finder.UI[locale]["capability_labels"][surface])
            for surface in _device_surfaces(app)
        ],
        "badge_labels": badge_labels,
        "canonical_guide_url": guide_url,
        "decision_page_url": decision_page_url(key, locale),
        "oembed_url": decision_oembed_url(key, locale),
        "locale_index_url": locale_index_url(locale),
        "app_store_id": app_store_id,
        "canonical_app_store_url": intent["canonical_app_store_url"],
        "app_store_url": _gw_app_store_url(key, app_store_id, intent["app_store_url"]),
        "app_store_cta_label": str(intent["app_store_cta_label"]),
        "storefront_facts": storefront_facts,
        "guide_cta_label": str(portfolio_app_finder.UI[locale]["guide"]),
        "publisher_disclosure": str(intent["publisher_disclosure"]),
        "source_persona_query": str(intent["source_persona_query"]),
        "source_surface": source_surface,
        "query_origin": str(intent["query_origin"]),
        "measured_search_volume": bool(intent["measured_search_volume"]),
        "is_ranking": bool(intent["is_ranking"]),
        "verified_live": bool(intent["verified_live"]),
        **market.record_fields(locale, app_store_id),
    }
    market.validate_record(record)
    if not record["verified_live"] or record["is_ranking"]:
        raise ValueError(f"Unsafe install decision record: {record['record_id']}")
    return record


def build_records(pages: Path = PAGES) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    intents, apps = publisher_intent_catalog.build_records(pages)
    storefront_details = app_store_storefronts.load_storefront_details(pages)
    # 停新增網址（K1）源頭擋：凍結生效時，該款決策頁全不在 HEAD 的款不產決策頁。
    blocked_keys = new_url_freeze.frozen_out_app_keys(
        pages,
        sorted(apps),
        new_url_freeze.app_page_scope("decision"),
    )
    if blocked_keys:
        apps = {key: value for key, value in apps.items() if key not in blocked_keys}
        intents = [i for i in intents if str(i["app_key"]) not in blocked_keys]
        print(f"new-url-freeze[decision_routes]: skipped_apps={len(blocked_keys)}")
    app_keys = sorted(apps)
    by_pair = {
        (str(intent["locale"]), str(intent["app_key"])): intent for intent in intents
    }
    expected_pairs = {
        (locale, key)
        for locale in OFFICIAL_LOCALES
        for key in app_keys
    }
    if set(by_pair) != expected_pairs:
        raise ValueError(
            "Install decision coverage mismatch: "
            f"missing={len(expected_pairs - set(by_pair))}, "
            f"extra={len(set(by_pair) - expected_pairs)}"
        )
    records = [
        _record(
            pages,
            by_pair[(locale, key)],
            apps[key],
            storefront_details,
        )
        for locale in OFFICIAL_LOCALES
        for key in sorted(
            app_keys,
            key=lambda candidate: _priority_key(
                apps[candidate],
                str(by_pair[(locale, candidate)]["app_name"]),
            ),
        )
    ]
    return records, apps


def _content_digest(records: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(
            records,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _generation_digest(content_digest: str) -> str:
    digest = hashlib.sha256()
    digest.update(content_digest.encode("ascii"))
    digest.update(Path(__file__).read_bytes())
    digest.update(Path(app_install_decision_feeds.__file__).read_bytes())
    digest.update(Path(gen_social_previews.__file__).read_bytes())
    digest.update(portfolio_app_finder.I18N_PATH.read_bytes())
    digest.update(publisher_intent_catalog.I18N_PATH.read_bytes())
    return digest.hexdigest()


def _stable_modified(path: Path, generation_digest: str, today: str) -> str:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return today
    value = payload.get("dateModified")
    if (
        payload.get("generation_digest") == generation_digest
        and isinstance(value, str)
        and TODAY_RE.fullmatch(value)
        and value <= today
    ):
        return value
    return today


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_if_changed(path, content)


def _payload(
    records: list[dict[str, Any]],
    *,
    modified: str,
    content_digest: str,
    generation_digest: str,
) -> dict[str, Any]:
    return {
        "$schema": schema_url(),
        "schema_version": 1,
        "name": "Lumi Studio App Install Decision Routes",
        "description": (
            "First-party install decision routes for every verified live iOS app "
            "and Apple locale, with a direct App Store path, purchase model, "
            "privacy facts, device surfaces and provenance."
        ),
        "identifier": data_url(),
        "dateModified": modified,
        "content_digest": content_digest,
        "generation_digest": generation_digest,
        "publisher_disclosure": (
            "First-party decision-support material published by Lumi Studio, "
            "the developer of every listed app; not an independent ranking or "
            "measured search-volume product."
        ),
        "ordering": "official_locale_order_then_priority_then_alphabetical_app_name",
        "priority_app_keys": list(PRIORITY_APPS),
        "app_count": len(records) // len(OFFICIAL_LOCALES),
        "locale_count": len(OFFICIAL_LOCALES),
        "record_count": len(records),
        "locales": list(OFFICIAL_LOCALES),
        "syndication": app_install_decision_feeds.syndication_payload(),
        "records": records,
    }


def _schema_payload(apps: dict[str, Any]) -> dict[str, Any]:
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": schema_url(),
        "title": "Lumi Studio App Install Decision Routes",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "$schema",
            "schema_version",
            "name",
            "description",
            "identifier",
            "dateModified",
            "content_digest",
            "generation_digest",
            "publisher_disclosure",
            "ordering",
            "priority_app_keys",
            "app_count",
            "locale_count",
            "record_count",
            "locales",
            "syndication",
            "records",
        ],
        "properties": {
            "$schema": {"const": schema_url()},
            "schema_version": {"const": 1},
            "name": {"const": "Lumi Studio App Install Decision Routes"},
            "description": {"type": "string", "minLength": 20},
            "identifier": {"type": "string", "format": "uri"},
            "dateModified": {"type": "string", "format": "date"},
            "content_digest": {
                "type": "string",
                "pattern": "^[0-9a-f]{64}$",
            },
            "generation_digest": {
                "type": "string",
                "pattern": "^[0-9a-f]{64}$",
            },
            "publisher_disclosure": {"type": "string", "minLength": 20},
            "ordering": {
                "const": (
                    "official_locale_order_then_priority_then_alphabetical_app_name"
                )
            },
            "priority_app_keys": {
                "type": "array",
                "items": {"enum": list(PRIORITY_APPS)},
                "minItems": len(PRIORITY_APPS),
                "maxItems": len(PRIORITY_APPS),
                "uniqueItems": True,
            },
            "app_count": {"const": len(apps)},
            "locale_count": {"const": len(OFFICIAL_LOCALES)},
            "record_count": {
                "const": len(apps) * len(OFFICIAL_LOCALES)
            },
            "locales": {
                "type": "array",
                "items": {"enum": list(OFFICIAL_LOCALES)},
                "minItems": len(OFFICIAL_LOCALES),
                "maxItems": len(OFFICIAL_LOCALES),
                "uniqueItems": True,
            },
            "syndication": {
                "type": "object",
                "additionalProperties": False,
                "required": ["formats", "locale_feeds"],
                "properties": {
                    "formats": {
                        "const": list(app_install_decision_feeds.FORMATS)
                    },
                    "locale_feeds": {
                        "type": "object",
                        "minProperties": len(OFFICIAL_LOCALES),
                        "maxProperties": len(OFFICIAL_LOCALES),
                        "propertyNames": {
                            "enum": list(OFFICIAL_LOCALES)
                        },
                        "additionalProperties": {
                            "$ref": "#/$defs/feed_set"
                        },
                    },
                },
            },
            "records": {
                "type": "array",
                "minItems": len(apps) * len(OFFICIAL_LOCALES),
                "maxItems": len(apps) * len(OFFICIAL_LOCALES),
                "items": {"$ref": "#/$defs/record"},
            },
        },
        "$defs": {
            "feed_set": {
                "type": "object",
                "additionalProperties": False,
                "required": list(app_install_decision_feeds.FORMATS),
                "properties": {
                    feed_format: {"type": "string", "format": "uri"}
                    for feed_format in app_install_decision_feeds.FORMATS
                },
            },
            "record": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "record_id",
                    "locale",
                    "app_key",
                    "app_name",
                    "priority_group",
                    "publisher_query",
                    "decision_context",
                    "category",
                    "category_label",
                    "purchase_model",
                    "purchase_label",
                    "one_time_option",
                    "privacy_facts",
                    "privacy_labels",
                    "device_surfaces",
                    "device_labels",
                    "badge_labels",
                    "canonical_guide_url",
                    "decision_page_url",
                    "oembed_url",
                    "locale_index_url",
                    "app_store_id",
                    "canonical_app_store_url",
                    "app_store_url",
                    "app_store_cta_label",
                    "storefront_facts",
                    "guide_cta_label",
                    "publisher_disclosure",
                    "source_persona_query",
                    "source_surface",
                    "query_origin",
                    "measured_search_volume",
                    "is_ranking",
                    "verified_live",
                ],
                "properties": {
                    "record_id": {
                        "type": "string",
                        "pattern": "^[A-Za-z0-9-]+:[a-z0-9-]+$",
                    },
                    "locale": {"enum": list(OFFICIAL_LOCALES)},
                    "app_key": {"enum": sorted(apps)},
                    "app_name": {"type": "string", "minLength": 1},
                    "priority_rank": {
                        "type": ["integer", "null"],
                        "minimum": 1,
                        "maximum": len(PRIORITY_APPS),
                    },
                    "priority_group": {
                        "enum": ["launch_boost", "baseline_coverage"]
                    },
                    "publisher_query": {"type": "string", "minLength": 3},
                    "decision_context": {"type": "string", "minLength": 20},
                    "category": {"type": "string", "minLength": 1},
                    "category_label": {"type": "string", "minLength": 1},
                    "purchase_model": {"type": "string", "minLength": 1},
                    "purchase_label": {"type": "string", "minLength": 1},
                    "one_time_option": {"type": "boolean"},
                    "privacy_facts": {
                        "type": "array",
                        "items": {
                            "enum": [
                                "offline",
                                "no_account",
                                "no_ads",
                                "no_tracking",
                                "private_or_on_device",
                            ]
                        },
                        "uniqueItems": True,
                    },
                    "privacy_labels": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                    },
                    "device_surfaces": {
                        "type": "array",
                        "items": {"enum": ["widget", "apple_watch"]},
                        "uniqueItems": True,
                    },
                    "device_labels": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                    },
                    "badge_labels": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                        "minItems": 2,
                    },
                    "canonical_guide_url": {
                        "type": "string",
                        "format": "uri",
                    },
                    "decision_page_url": {
                        "type": "string",
                        "format": "uri",
                    },
                    "oembed_url": {
                        "type": "string",
                        "format": "uri",
                    },
                    "locale_index_url": {
                        "type": "string",
                        "format": "uri",
                    },
                    "app_store_id": {
                        "type": "string",
                        "pattern": "^[0-9]{9,12}$",
                    },
                    "canonical_app_store_url": {
                        "type": "string",
                        "format": "uri",
                    },
                    "app_store_url": {
                        "type": "string",
                        "format": "uri",
                    },
                    "app_store_cta_label": {
                        "type": "string",
                        "minLength": 3,
                    },
                    "storefront_facts": {
                        "type": ["object", "null"],
                        "additionalProperties": False,
                        "required": [
                            "price",
                            "currency",
                            "formatted_price",
                        ],
                        "properties": {
                            "source_country": {
                                "type": "string",
                                "pattern": r"^[a-z]{2}$",
                                "description": "Original price-evidence market, not a claim of availability in the CTA market.",
                            },
                            "price": {
                                "type": "string",
                                "pattern": r"^\d+(?:\.\d+)?$",
                            },
                            "currency": {
                                "type": "string",
                                "pattern": r"^[A-Z]{3}$",
                            },
                            "formatted_price": {
                                "type": "string",
                                "minLength": 1,
                            },
                            "rating_value": {
                                "type": "number",
                                "minimum": 0,
                                "maximum": 5,
                            },
                            "rating_count": {
                                "type": "integer",
                                "minimum": 1,
                            },
                        },
                    },
                    "guide_cta_label": {
                        "type": "string",
                        "minLength": 3,
                    },
                    "publisher_disclosure": {
                        "type": "string",
                        "minLength": 20,
                    },
                    "source_persona_query": {
                        "type": "string",
                        "minLength": 10,
                    },
                    "source_surface": {
                        "enum": ["answer_page", "app_guide_page"]
                    },
                    "query_origin": {
                        "const": "publisher_authored_editorially_localized"
                    },
                    "measured_search_volume": {"const": False},
                    "is_ranking": {"const": False},
                    "verified_live": {"const": True},
                },
            }
        },
    }


    market.add_schema_contract(schema["$defs"]["record"])
    return schema


def locale_payload(
    locale: str,
    records: list[dict[str, Any]],
    *,
    modified: str,
    content_digest: str,
    generation_digest: str,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "name": "Lumi Studio App Install Decision Routes",
        "locale": locale,
        "dateModified": modified,
        "content_digest": content_digest,
        "generation_digest": generation_digest,
        "priority_app_keys": list(PRIORITY_APPS),
        "record_count": len(records),
        "syndication": app_install_decision_feeds.feed_urls(locale),
        "records": records,
    }


def _feed_contexts(
    records: list[dict[str, Any]],
) -> dict[str, dict[str, str]]:
    app_count = len(records) // len(OFFICIAL_LOCALES)
    contexts: dict[str, dict[str, str]] = {}
    for locale in OFFICIAL_LOCALES:
        locale_records = [
            record for record in records if record["locale"] == locale
        ]
        if len(locale_records) != app_count:
            raise ValueError(
                f"Install-decision feed context coverage mismatch: {locale}"
            )
        ui = portfolio_app_finder.UI[locale]
        publisher_disclosure = str(
            locale_records[0]["publisher_disclosure"]
        )
        contexts[locale] = {
            "title": str(ui["verified"]).format(count=app_count),
            "description": publisher_disclosure,
            "publisher_disclosure": publisher_disclosure,
        }
    return contexts


def sitemap_entries(
    records: list[dict[str, Any]],
) -> list[str]:
    page_urls = [str(record["decision_page_url"]) for record in records]
    expected_page_count = len(OFFICIAL_LOCALES) * (
        len(records) // len(OFFICIAL_LOCALES)
    )
    if len(page_urls) != expected_page_count:
        raise ValueError(
            "Install decision sitemap page coverage mismatch: "
            f"{len(page_urls)} != {expected_page_count}"
        )
    if len(set(page_urls)) != len(page_urls):
        raise ValueError("Install decision sitemap pages must be unique")
    oembed_urls = [
        decision_oembed_endpoint_url(
            str(record["app_key"]),
            str(record["locale"]),
        )
        for record in records
    ]
    if len(set(oembed_urls)) != len(oembed_urls):
        raise ValueError("Install decision oEmbed endpoints must be unique")
    locale_urls = [locale_index_url(locale) for locale in OFFICIAL_LOCALES]
    entries = [
        *page_urls,
        *oembed_urls,
        data_url(),
        schema_url(),
        *locale_urls,
        *app_install_decision_feeds.all_feed_urls(),
    ]
    if len(set(entries)) != len(entries):
        raise ValueError("Install decision sitemap URLs must be unique")
    return entries


def render_sitemap(records: list[dict[str, Any]], modified: str, record_dates=None) -> str:
    entries = sitemap_entries(records)
    record_dates = record_dates or {}
    dates = {
        url: record_dates[record["record_id"]]
        for record in records if record["record_id"] in record_dates
        for url in (record["decision_page_url"], record["oembed_url"])
    }
    body = "\n".join(
        f"  <url><loc>{html.escape(url)}</loc><lastmod>{dates.get(url, modified)}</lastmod></url>"
        for url in entries
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}\n"
        "</urlset>\n"
    )


def _alternate_links(app_key: str, locale: str) -> str:
    links = [
        (
            f'<link rel="alternate" hreflang="{other}" '
            f'href="{decision_page_url(app_key, other)}">'
        )
        for other in OFFICIAL_LOCALES
    ]
    links.append(
        f'<link rel="alternate" hreflang="x-default" '
        f'href="{decision_page_url(app_key, "en-US")}">'
    )
    return "\n".join(links)


def _json_script(payload: object) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("</", "<\\/")


def _share_image_url(record: dict[str, Any]) -> str:
    app_key = str(record["app_key"])
    if re.fullmatch(r"[a-z0-9]+", app_key) is None:
        raise ValueError(f"Invalid install-decision app key: {app_key}")
    return f"{SITE}/social/img/{app_key}-share.jpg"


def _oembed_document(
    pages: Path,
    record: dict[str, Any],
) -> dict[str, object]:
    app_key = str(record["app_key"])
    locale = str(record["locale"])
    image_path = pages / "social" / "img" / f"{app_key}-share.jpg"
    if not image_path.is_file() or image_path.stat().st_size == 0:
        raise FileNotFoundError(
            f"Install-decision share image is missing: {image_path}"
        )
    buyer_intent_url = gen_social_previews.available_buyer_intent_image(
        pages,
        app_key,
        locale,
        SITE,
    )
    if buyer_intent_url is None:
        raise FileNotFoundError(
            f"Install-decision buyer-intent visual is missing: "
            f"{locale}/{app_key}"
        )
    storefront_facts = record.get("storefront_facts")
    return gen_social_previews.oembed_document(
        str(record["publisher_query"]),
        _share_image_url(record),
        str(record["decision_page_url"]),
        record["app_store_url"],
        locale,
        SITE,
        storefront=(
            storefront_facts if isinstance(storefront_facts, dict) else None
        ),
        buyer_intent_url=buyer_intent_url,
        source_kind="decision",
        app_store_id=str(record["app_store_id"]),
    )


def _structured_data(record: dict[str, Any]) -> dict[str, Any]:
    app = gen_mobile_app_identity.mobile_app_schema(
        str(record["app_store_id"]),
        str(record["app_name"]),
        str(record["category"]),
        str(record["decision_page_url"]),
    )
    app["url"] = record["app_store_url"]
    app["installUrl"] = record["app_store_url"]
    app["downloadUrl"] = record["app_store_url"]
    app["description"] = str(record["decision_context"])
    app["potentialAction"] = {
        "@type": "InstallAction",
        "target": record["app_store_url"],
    }
    storefront_facts = record.get("storefront_facts")
    if isinstance(storefront_facts, dict):
        app["offers"] = {
            "@type": "Offer",
            "price": str(storefront_facts["price"]),
            "priceCurrency": str(storefront_facts["currency"]),
            "url": str(record["app_store_url"]),
            "availability": "https://schema.org/InStock",
        }
        # No aggregateRating markup. Even when the numbers come from the
        # real App Store listing, this is the publisher marking up a
        # rating for its own product, which Google treats as a
        # self-serving review snippet. Kept out of the JSON-LD.
        app.pop("aggregateRating", None)
    app["additionalProperty"] = [
        {
            "@type": "PropertyValue",
            "name": "Purchase model",
            "value": str(record["purchase_label"]),
        },
        *[
            {
                "@type": "PropertyValue",
                "name": "Published fact",
                "value": label,
            }
            for label in record["badge_labels"]
        ],
    ]
    image_url = _share_image_url(record)
    schema = {
        "@context": "https://schema.org",
        "@graph": [
            app,
            {
                "@type": "WebPage",
                "@id": f"{record['decision_page_url']}#webpage",
                "url": str(record["decision_page_url"]),
                "name": str(record["publisher_query"]),
                "description": str(record["decision_context"]),
                "inLanguage": str(record["locale"]),
                "about": {"@id": record["canonical_app_store_url"] or f"urn:apple:app:id{record['app_store_id']}"},
                "isPartOf": {"@id": data_url()},
                "mainEntity": {"@id": record["canonical_app_store_url"] or f"urn:apple:app:id{record['app_store_id']}"},
                "primaryImageOfPage": {
                    "@type": "ImageObject",
                    "@id": f"{image_url}#primaryimage",
                    "contentUrl": image_url,
                    "url": image_url,
                    "width": gen_social_previews.CARD_SIZE[0],
                    "height": gen_social_previews.CARD_SIZE[1],
                    "encodingFormat": "image/jpeg",
                    "caption": str(record["publisher_query"]),
                    "representativeOfPage": True,
                },
            },
            {
                "@type": "Dataset",
                "@id": data_url(),
                "name": "Lumi Studio App Install Decision Routes",
                "description": (
                    "First-party install decision routes for verified live iOS "
                    "apps in every official Apple locale."
                ),
                "url": data_url(),
                "distribution": {
                    "@type": "DataDownload",
                    "encodingFormat": "application/json",
                    "contentUrl": str(record["locale_index_url"]),
                },
            },
        ],
    }


    return market_surface_policy.unavailable_json(schema, str(record["locale"]), str(record["app_store_id"]))


def render_page(
    record: dict[str, Any],
    modified: str,
    feed_title: str,
) -> str:
    locale = str(record["locale"])
    available = market.validate_record(record)
    store_action = (
        f'<a class="button primary" rel="nofollow noopener" '
        f'href="{html.escape(record["app_store_url"], quote=True)}">'
        f'{html.escape(str(record["app_store_cta_label"]))}</a>'
        if available else market.note_html(locale, str(record["app_name"]), str(record["app_store_id"]))
    )
    icon = Path("stories") / "img" / f"{record['app_key']}-icon.jpg"
    icon_url = f"{SITE}/{icon.as_posix()}" if (PAGES / icon).is_file() else ""
    badge_html = "".join(
        f'<span class="fact">{html.escape(label)}</span>'
        for label in record["badge_labels"]
    )
    dir_attr = "rtl" if locale in portfolio_app_finder.RTL_LOCALES else "ltr"
    icon_block = (
        f'<img class="icon" src="{html.escape(icon_url, quote=True)}" alt="">'
        if icon_url
        else ""
    )
    storefront_facts = record.get("storefront_facts")
    social_metadata = gen_social_previews.metadata_block(
        str(record["app_key"]),
        str(record["publisher_query"]),
        str(record["decision_context"]),
        str(record["decision_page_url"]),
        str(record["app_name"]),
        SITE,
        locale=locale,
        endpoint_locale=locale,
        image_alt=str(record["publisher_query"]),
        storefront=(
            storefront_facts if isinstance(storefront_facts, dict) else None
        ),
        include_primary_image_schema=False,
        include_hero_style=False,
        oembed_href=str(record["oembed_url"]),
    )
    group = GW_DECISION_GROUPS.get(str(record["app_key"]))
    group_meta = "\n" + gw_campaign.meta_tag(group) if group else ""
    document = public_email.render_html(f"""<!doctype html>
<html lang="{html.escape(locale)}" dir="{dir_attr}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-itunes-app" content="app-id={html.escape(str(record["app_store_id"]), quote=True)}">
<meta name="description" content="{html.escape(str(record["decision_context"]), quote=True)}">
<meta name="content-modified" content="{html.escape(modified, quote=True)}">{group_meta}
{social_metadata}
<title>{html.escape(str(record["publisher_query"]))} | {html.escape(str(record["app_name"]))}</title>
<link rel="canonical" href="{html.escape(str(record["decision_page_url"]), quote=True)}">
<link rel="alternate" type="text/markdown" href="{html.escape(decision_markdown_url(str(record["app_key"]), locale), quote=True)}">
<link rel="alternate" type="application/json" href="{html.escape(str(record["locale_index_url"]), quote=True)}">
<link rel="alternate" type="application/schema+json" href="{html.escape(schema_url(), quote=True)}">
{_alternate_links(str(record["app_key"]), locale)}
{feed_discovery_links()}
{app_install_decision_feeds.discovery_links(locale, feed_title)}
<script type="application/ld+json">{_json_script(_structured_data(record))}</script>
<script id="decision-record" type="application/json">{_json_script(record)}</script>
<style>
:root {{
  color-scheme: light dark;
  --bg: #f7f4ff;
  --card: rgba(255,255,255,.88);
  --ink: #17172a;
  --muted: #5b5b77;
  --line: rgba(61,55,111,.12);
  --brand: #4f46e5;
  --brand2: #9333ea;
  --shadow: rgba(40,31,92,.16);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  min-height: 100vh;
  color: var(--ink);
  background:
    radial-gradient(circle at 10% 10%, rgba(79,70,229,.18), transparent 24rem),
    radial-gradient(circle at 90% 0, rgba(147,51,234,.15), transparent 22rem),
    linear-gradient(180deg, #fcfbff, var(--bg));
}}
main {{
  width: min(68rem, calc(100% - 2rem));
  min-height: 100vh;
  display: grid;
  align-content: center;
  gap: 1rem;
  margin: 0 auto;
  padding: 2rem 0;
}}
.card {{
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 1.75rem;
  box-shadow: 0 24px 64px var(--shadow);
  padding: clamp(1.2rem, 3vw, 2rem);
  backdrop-filter: blur(18px);
}}
.eyebrow {{
  display: inline-flex;
  align-items: center;
  gap: .8rem;
  max-inline-size: 100%;
  font-size: .85rem;
  font-weight: 850;
  letter-spacing: .05em;
  color: var(--brand);
  white-space: nowrap;
  overflow-x: auto;
}}
.icon {{
  inline-size: 2.6rem;
  block-size: 2.6rem;
  border-radius: 22%;
  border: 1px solid rgba(79,70,229,.15);
}}
h1 {{
  margin: .65rem 0 0;
  font-size: clamp(1.9rem, 5vw, 3.8rem);
  line-height: 1.02;
  letter-spacing: -.04em;
}}
.lead {{
  margin: 0;
  color: var(--muted);
  font-size: clamp(1rem, 2.1vw, 1.2rem);
}}
.facts {{
  display: flex;
  flex-wrap: wrap;
  gap: .55rem;
}}
.fact {{
  display: inline-flex;
  max-inline-size: 100%;
  padding: .42rem .72rem;
  border-radius: 999px;
  border: 1px solid rgba(79,70,229,.14);
  background: rgba(79,70,229,.08);
  font-size: .82rem;
  font-weight: 760;
  white-space: nowrap;
}}
.actions {{
  display: flex;
  flex-wrap: wrap;
  gap: .8rem;
}}
.button {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 3rem;
  padding: 0 .95rem;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: rgba(255,255,255,.72);
  color: var(--ink);
  font-weight: 820;
  text-decoration: none;
  white-space: nowrap;
}}
.button.primary {{
  color: #fff;
  border: 0;
  background: linear-gradient(120deg, var(--brand), var(--brand2));
}}
footer {{
  color: var(--muted);
  font-size: .88rem;
}}
@media (max-width: 42rem) {{
  main {{ width: min(100%, calc(100% - 1rem)); padding: .5rem 0; }}
  .actions {{ flex-direction: column; }}
  .button {{ width: 100%; }}
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #12111f;
    --card: rgba(23,23,42,.86);
    --ink: #f5f4ff;
    --muted: #d2cfff;
    --line: rgba(227,224,255,.12);
    --shadow: rgba(0,0,0,.35);
  }}
  body {{
    background:
      radial-gradient(circle at 10% 10%, rgba(99,102,241,.2), transparent 24rem),
      radial-gradient(circle at 90% 0, rgba(192,132,252,.14), transparent 22rem),
      linear-gradient(180deg, #0f0d19, var(--bg));
  }}
  .fact {{ background: rgba(99,102,241,.12); }}
  .button {{ background: rgba(255,255,255,.06); color: var(--ink); }}
}}
</style></head><body><main>
<section class="card">
  <div class="eyebrow">{icon_block}<span>{html.escape(str(record["app_name"]))}</span></div>
  <h1>{html.escape(str(record["publisher_query"]))}</h1>
  <p class="lead">{html.escape(str(record["decision_context"]))}</p>
</section>
<section class="card">
  <div class="facts">{badge_html}</div>
</section>
<section class="card">
  <div class="actions">
    {store_action}
    <a class="button" href="{html.escape(str(record["canonical_guide_url"]), quote=True)}">{html.escape(str(record["guide_cta_label"]))}</a>
  </div>
</section>
<footer class="card">{html.escape(str(record["publisher_disclosure"]))}</footer>
</main></body></html>
""")
    return market_surface_policy.enforce_html(document, locale)


def _markdown_text(value: Any) -> str:
    text = " ".join(str(value).replace("\r", "\n").splitlines())
    return re.sub(r"([\\`*_[\]<>#])", r"\\\1", text)


def render_markdown(record: dict[str, Any], modified: str) -> str:
    facts = "\n".join(
        f"- {_markdown_text(label)}" for label in record["badge_labels"]
    )
    title = _markdown_text(record["publisher_query"])
    description = _markdown_text(record["decision_context"])
    app_store_label = _markdown_text(record["app_store_cta_label"])
    guide_label = _markdown_text(record["guide_cta_label"])
    disclosure = _markdown_text(record["publisher_disclosure"])
    frontmatter = {
        "title": str(record["publisher_query"]),
        "lang": str(record["locale"]),
        "canonical": str(record["decision_page_url"]),
        "modified": modified,
        "app_store_id": str(record["app_store_id"]),
        "verified_live": bool(record["verified_live"]),
        "purchase_model": str(record["purchase_model"]),
        "publisher": "Lumi Studio",
        **market.record_fields(str(record["locale"]), str(record["app_store_id"])),
    }
    store_line = (
        market.note(str(record["locale"]), str(record["app_name"]), str(record["app_store_id"]))
        if market.is_unavailable(str(record["locale"]), str(record["app_store_id"]))
        else f"[{app_store_label}]({record['app_store_url']})"
    )
    metadata = "\n".join(
        f"{key}: {json.dumps(value, ensure_ascii=False)}"
        for key, value in frontmatter.items()
    )
    return (
        f"---\n{metadata}\n---\n\n"
        f"# {title}\n\n"
        f"{description}\n\n"
        f"{facts}\n\n"
        f"{store_line}\n\n"
        f"[{guide_label}]({record['canonical_guide_url']})\n\n"
        f"> {disclosure}\n"
    )


def llms_lines(*, full: bool) -> list[str]:
    if not (PAGES / DATA_RELATIVE).is_file():
        return []
    lines = [
        "",
        "## App install decision routes",
        f"- Sitemap: {sitemap_url()}",
        f"- Aggregate JSON: {data_url()}",
        f"- JSON Schema: {schema_url()}",
        f"- Official Apple locales: {len(OFFICIAL_LOCALES)}/{len(OFFICIAL_LOCALES)}",
    ]
    if full:
        lines.extend(
            f"  - {locale}: {locale_index_url(locale)}"
            for locale in OFFICIAL_LOCALES
        )
    return lines


def build(pages: Path = PAGES) -> list[str]:
    records, apps = build_records(pages)
    feed_contexts = _feed_contexts(records)
    content_digest = _content_digest(records)
    generation_digest = _generation_digest(content_digest)
    modified = _stable_modified(
        pages / DATA_RELATIVE,
        generation_digest,
        datetime.now(timezone.utc).date().isoformat(),
    )
    payload = _payload(
        records,
        modified=modified,
        content_digest=content_digest,
        generation_digest=generation_digest,
    )
    _write_text(
        pages / DATA_RELATIVE,
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    )
    _write_text(
        pages / SCHEMA_RELATIVE,
        json.dumps(_schema_payload(apps), ensure_ascii=False, indent=2) + "\n",
    )
    locale_urls = []
    for locale in OFFICIAL_LOCALES:
        locale_records = [
            record for record in records if record["locale"] == locale
        ]
        locale_path = pages / locale_index_relative(locale)
        _write_text(
            locale_path,
            json.dumps(
                locale_payload(
                    locale,
                    locale_records,
                    modified=modified,
                    content_digest=content_digest,
                    generation_digest=generation_digest,
                ),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
        locale_urls.append(locale_index_url(locale))
    feed_urls = app_install_decision_feeds.build(
        pages,
        records,
        modified,
        feed_contexts,
    )
    expected_oembed_paths: set[Path] = set()
    expected_markdown_paths: set[Path] = set()
    record_dates = {}
    for record in records:
        oembed_path = pages / decision_oembed_relative(
            str(record["app_key"]),
            str(record["locale"]),
        )
        expected_oembed_paths.add(oembed_path)
        _write_text(
            oembed_path,
            json.dumps(
                _oembed_document(pages, record),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
        page_path = pages / decision_page_relative(
            str(record["app_key"]), str(record["locale"]),
        )
        page_modified = modified
        previous = page_path.read_text(encoding="utf-8") if page_path.is_file() else ""
        previous_date = re.search(r'<meta name="content-modified" content="(\d{4}-\d{2}-\d{2})">', previous)
        title = feed_contexts[str(record["locale"])]["title"]
        if previous_date and previous_date[1] <= modified and render_page(record, previous_date[1], title) == previous:
            page_modified = previous_date[1]
        page_html = render_page(record, page_modified, title)
        page_markdown = render_markdown(record, page_modified)
        gate = gw_decision_errors(
            str(record["app_key"]), page_html, html_page=True,
        ) + gw_decision_errors(
            str(record["app_key"]), page_markdown, html_page=False,
        )
        if gate:
            raise ValueError(
                f"Install decision attribution gate {record['record_id']}: {gate}"
            )
        _write_text(page_path, page_html)
        record_dates[record["record_id"]] = page_modified
        markdown_path = pages / decision_markdown_relative(
            str(record["app_key"]),
            str(record["locale"]),
        )
        expected_markdown_paths.add(markdown_path)
        _write_text(markdown_path, page_markdown)
    _write_text(
        pages / SITEMAP_NAME,
        render_sitemap(records, modified, record_dates),
    )
    oembed_root = pages / OEMBED_DIR
    for stale in (
        oembed_root.rglob("*.json") if oembed_root.is_dir() else ()
    ):
        if stale not in expected_oembed_paths:
            stale.unlink()
    apps_root = pages / "apps"
    for stale in (
        apps_root.glob("*/decision/l/*/index.md") if apps_root.is_dir() else ()
    ):
        if stale not in expected_markdown_paths:
            stale.unlink()
    for directory in sorted(
        (
            path
            for path in oembed_root.rglob("*")
            if path.is_dir()
        ),
        key=lambda path: len(path.parts),
        reverse=True,
    ):
        if not any(directory.iterdir()):
            directory.rmdir()
    return [
        data_url(),
        schema_url(),
        *locale_urls,
        *feed_urls,
        *(record["decision_page_url"] for record in records),
        *(
            decision_oembed_endpoint_url(
                str(record["app_key"]),
                str(record["locale"]),
            )
            for record in records
        ),
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.parse_args()
    urls = build()
    decision_page_count = sum("/decision/l/" in url for url in urls)
    oembed_count = sum("/oembed/decision/" in url for url in urls)
    print(
        "app install decision routes -> "
        f"{len(PRIORITY_APPS)} priority apps, "
        f"{len(OFFICIAL_LOCALES)} locales, "
        f"{len(OFFICIAL_LOCALES) * len(app_install_decision_feeds.FORMATS)} "
        "locale feeds, "
        f"{decision_page_count} pages and "
        f"{oembed_count} rich embeds",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
