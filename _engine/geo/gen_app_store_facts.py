#!/usr/bin/env python3
"""Publish verified storefront price and rating facts on localized app pages."""

from __future__ import annotations

import argparse
import html
import json
import market_availability as market
import market_surface_policy
from pathlib import Path
import re
from typing import Any

from app_store_storefronts import (
    LOCALE_STOREFRONTS,
    load_storefront_availability,
    load_storefront_details,
    localized_storefront_detail,
    verified_app_store_url,
)
from appstore_live import live_app_keys
import gen_mobile_app_identity
import gen_smart_app_banners
from official_locales import OFFICIAL_LOCALES, OFFICIAL_LOCALE_SET
from videogen.registry import APPS, APPSTORE


HERE = Path(__file__).resolve().parent
PAGES = HERE / "pages"
ASSET_NAME = "app-store-facts-v1.css"
STYLE_START = "<!-- app-store-facts-style:start -->"
STYLE_END = "<!-- app-store-facts-style:end -->"
FACT_START = "<!-- app-store-facts:start -->"
FACT_END = "<!-- app-store-facts:end -->"
STYLE_RE = re.compile(
    rf"{re.escape(STYLE_START)}.*?{re.escape(STYLE_END)}",
    flags=re.DOTALL,
)
FACT_RE = re.compile(
    rf"{re.escape(FACT_START)}.*?{re.escape(FACT_END)}",
    flags=re.DOTALL,
)
HEAD_END_RE = re.compile(r"</head\s*>", flags=re.IGNORECASE)
MAIN_END_RE = re.compile(r"</main\s*>", flags=re.IGNORECASE)

ASSET_SOURCE = """.iag-store-facts{margin:1rem 0 0;max-width:100%;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.iag-store-facts::-webkit-scrollbar{display:none}
.iag-store-facts__link{display:inline-flex;align-items:center;gap:.45rem;min-height:44px;padding:.7rem .9rem;border:1px solid rgba(148,163,184,.32);border-radius:999px;background:rgba(255,255,255,.72);box-shadow:0 10px 28px rgba(15,23,42,.08);color:#0f172a;font-size:.9rem;font-weight:700;line-height:1;text-decoration:none;white-space:nowrap}
.iag-store-facts__link:focus-visible{outline:3px solid #2563eb;outline-offset:3px}
@media(hover:hover){.iag-store-facts__link:hover{border-color:rgba(37,99,235,.55);box-shadow:0 12px 32px rgba(15,23,42,.13)}}
@media(prefers-color-scheme:dark){.iag-store-facts__link{background:rgba(15,23,42,.82);border-color:rgba(148,163,184,.38);color:#f8fafc}}
"""


# Apps whose localized pages must not show a price in visible text (the
# support push check blocks visible prices; ruling 2026-11-21_rescue item 112
# point 27). JSON-LD offers stay (machine-readable, inside <script>); the
# visible facts pill keeps the rating, or is left out when there is none.
HIDE_VISIBLE_PRICE_APP_IDS = frozenset({"6780575828"})  # snapport


def shows_visible_price(app_id: object) -> bool:
    return str(app_id) not in HIDE_VISIBLE_PRICE_APP_IDS


def _style_block(site: str) -> str:
    return (
        f"{STYLE_START}\n"
        f'<link rel="stylesheet" '
        f'href="{site.rstrip("/")}/assets/{ASSET_NAME}">\n'
        f"{STYLE_END}"
    )


def _fact_block(
    detail: dict[str, object],
    store_url: str,
    *,
    show_price: bool = True,
) -> str | None:
    price = html.escape(str(detail["price"]), quote=True)
    formatted_price = html.escape(
        str(detail["formatted_price"]),
        quote=True,
    )
    store_url = html.escape(store_url, quote=True)
    rating = ""
    if "rating_value" in detail and "rating_count" in detail:
        rating_value = f"{float(detail['rating_value']):.1f}"
        rating_count = int(detail["rating_count"])
        rating = (
            '<span aria-hidden="true">&middot;</span>'
            '<span class="iag-store-facts__rating">'
            '<span aria-hidden="true">&#9733;</span> '
            f'<data value="{rating_value}">{rating_value}</data>/5 '
            '<span aria-hidden="true">&middot;</span> '
            f'<data value="{rating_count}">{rating_count}</data>'
            "</span>"
        )
    if not show_price and not rating:
        return None
    price_part = (
        '<span aria-hidden="true">&middot;</span>'
        f'<data value="{price}">{formatted_price}</data>'
        if show_price
        else ""
    )
    return (
        f"{FACT_START}\n"
        '<aside class="iag-store-facts" aria-label="App Store">\n'
        f'<a class="iag-store-facts__link" href="{store_url}" '
        'rel="nofollow noopener">\n'
        "<span>App Store</span>"
        f"{price_part}"
        f"{rating}\n"
        "</a>\n"
        "</aside>\n"
        f"{FACT_END}"
    )


def _offer(detail: dict[str, object], store_url: str) -> dict[str, object]:
    return {
        "@type": "Offer",
        "price": str(detail["price"]),
        "priceCurrency": str(detail["currency"]),
        "url": store_url,
        "availability": "https://schema.org/InStock",
    }


def _aggregate_rating(
    detail: dict[str, object],
) -> dict[str, object] | None:
    if "rating_value" not in detail or "rating_count" not in detail:
        return None
    return {
        "@type": "AggregateRating",
        "ratingValue": float(detail["rating_value"]),
        "ratingCount": int(detail["rating_count"]),
        "bestRating": 5,
        "worstRating": 1,
    }


def _update_schema(
    source: str,
    path: Path,
    app_id: str,
    detail: dict[str, object] | None,
    store_url: str,
    *,
    managed: bool,
) -> str:
    if detail is None and not managed:
        return source
    records: list[tuple[re.Match[str], Any, list[dict[str, Any]]]] = []
    matches: list[dict[str, Any]] = []
    for match in gen_mobile_app_identity.JSON_LD_RE.finditer(source):
        try:
            document = json.loads(match.group("body"))
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON-LD in {path}: {error}") from error
        nodes = list(gen_mobile_app_identity._iter_nodes(document))
        for node in nodes:
            if (
                "MobileApplication"
                in gen_mobile_app_identity._schema_types(node)
                and app_id
                in gen_mobile_app_identity._node_app_store_ids(node)
            ):
                matches.append(node)
        records.append((match, document, nodes))
    if len(matches) != 1:
        if detail is None:
            # 沒有可驗證的商店資料時,這支的職責是**移除**頁面上不實的 facts。
            # 此時若找不到預期的 MobileApplication 節點(例如該語系頁還沒完成身分
            # schema 遷移),硬性 raise 只會讓不可驗證的 facts 區塊**繼續留在已發布
            # 頁面上**,與 fail-closed 的目的正好相反 —— 實測 bn-BD 就是這個狀況:
            # 2026-09-11 把 bn-BD 改路由到 bd storefront 後,Apple 對 BD 沒有任何
            # 資料(公開 lookup resultCount=0),詳情快照因此沒有 bd,而 47 個
            # bn-BD 頁面仍掛著遷移前的 facts 區塊,這支卻在移除它們之前就先爆掉。
            #
            # 只放寬「移除」這條路徑:沒有節點可改就不改,呼叫端照樣會把 facts 與
            # style 區塊拿掉。要**寫入** facts 時(detail 不為 None)維持嚴格要求,
            # 因為那時 schema 必須存在才能接收 offers。
            return source
        raise ValueError(
            f"Expected one MobileApplication for {app_id} in {path}: "
            f"{len(matches)}"
        )
    target = matches[0]
    before = json.dumps(target, ensure_ascii=False, sort_keys=True)
    if detail is None:
        target.pop("offers", None)
        target.pop("aggregateRating", None)
    else:
        target["offers"] = _offer(detail, store_url)
        # Offers stay (price is a fact about the product a buyer needs).
        # Ratings do not: publisher-authored aggregateRating for its own app
        # is a self-serving review snippet under Google's policy.
        target.pop("aggregateRating", None)
    after = json.dumps(target, ensure_ascii=False, sort_keys=True)
    if before == after:
        return source

    parts: list[str] = []
    cursor = 0
    for match, document, nodes in records:
        parts.append(source[cursor : match.start()])
        if any(node is target for node in nodes):
            parts.extend(
                (
                    match.group("open"),
                    "\n",
                    json.dumps(document, ensure_ascii=False, indent=2),
                    "\n",
                    match.group("close"),
                )
            )
        else:
            parts.append(match.group(0))
        cursor = match.end()
    parts.append(source[cursor:])
    return "".join(parts)


def ensure_page_facts(
    path: Path,
    app_id: str,
    locale: str,
    detail: dict[str, object] | None,
    store_url: str,
    *,
    site: str,
) -> bool:
    source = path.read_text(encoding="utf-8")
    for start, end, label in (
        (STYLE_START, STYLE_END, "style"),
        (FACT_START, FACT_END, "facts"),
    ):
        start_count = source.count(start)
        end_count = source.count(end)
        if start_count != end_count or start_count > 1:
            raise ValueError(
                f"Malformed App Store {label} block in {path}"
            )
    page_url, language = gen_mobile_app_identity._page_metadata(
        source,
        path,
        site,
    )
    expected_url = f"{site.rstrip('/')}/{locale}/{path.name}"
    if page_url != expected_url or language != locale:
        raise ValueError(
            f"Unexpected localized app page identity in {path}: "
            f"{language} {page_url}"
        )
    managed = FACT_START in source
    updated = _update_schema(
        source,
        path,
        app_id,
        detail,
        store_url,
        managed=managed,
    )
    facts = (
        None
        if detail is None
        else _fact_block(
            detail,
            store_url,
            show_price=shows_visible_price(app_id),
        )
    )
    if facts is None:
        updated = STYLE_RE.sub("", updated, count=1)
        updated = FACT_RE.sub("", updated, count=1)
    else:
        style = _style_block(site)
        if STYLE_START in updated:
            updated = STYLE_RE.sub(style, updated, count=1)
        else:
            matches = list(HEAD_END_RE.finditer(updated))
            if len(matches) != 1:
                raise ValueError(
                    f"Localized app page must have one closing head: {path}"
                )
            match = matches[0]
            updated = (
                updated[: match.start()]
                + style
                + "\n"
                + updated[match.start() :]
            )
        if FACT_START in updated:
            updated = FACT_RE.sub(facts, updated, count=1)
        else:
            matches = list(MAIN_END_RE.finditer(updated))
            if len(matches) != 1:
                raise ValueError(
                    f"Localized app page must have one closing main: {path}"
                )
            match = matches[0]
            updated = (
                updated[: match.start()]
                + facts
                + "\n"
                + updated[match.start() :]
            )
    if updated == source:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def write_asset(pages: Path) -> bool:
    path = pages / "assets" / ASSET_NAME
    if path.is_file() and path.read_text(encoding="utf-8") == ASSET_SOURCE:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ASSET_SOURCE, encoding="utf-8")
    return True


def generate(
    pages: Path = PAGES,
    *,
    live_keys: set[str] | None = None,
    locales: tuple[str, ...] = OFFICIAL_LOCALES,
    site: str = gen_smart_app_banners.SITE,
) -> dict[str, int]:
    site = site.rstrip("/")
    if live_keys is None:
        live_keys = set(
            live_app_keys(APPSTORE, str(pages), refresh=False)
        )
    if not live_keys:
        raise ValueError("App Store facts require verified live apps")
    unknown = set(live_keys) - (set(APPSTORE) & set(APPS))
    if unknown:
        raise ValueError(f"Unknown live apps: {sorted(unknown)}")
    if (
        not locales
        or len(locales) != len(set(locales))
        or not set(locales).issubset(OFFICIAL_LOCALE_SET)
    ):
        raise ValueError(
            "App Store fact locales must be unique official locales"
        )

    availability = load_storefront_availability(pages)
    details = load_storefront_details(pages)
    # 停新增網址（K1）：被擋款（根 story／hub 不可列＝不在 linkset）的語系頁不會被
    # gen_mobile_app_identity 掛 MobileApplication，這裡只走「移除不可驗證 facts」路徑、不寫入。
    _listed, frozen_keys = gen_smart_app_banners.gen_linkset.listable_live_keys(
        pages, set(live_keys)
    )
    changed = 0
    facts = 0
    rated = 0
    for locale in locales:
        country = LOCALE_STOREFRONTS[locale]
        for key in sorted(live_keys):
            app_id = str(APPSTORE[key])
            path = pages / locale / f"{key}.html"
            if not path.is_file():
                raise FileNotFoundError(
                    f"Missing localized app page: {path}"
                )
            canonical_store = (
                gen_mobile_app_identity.canonical_store_url(app_id)
            )
            if market.is_unavailable(locale, app_id):
                source = path.read_text(encoding="utf-8")
                updated = market_surface_policy.enforce_html(source, locale, app_id=app_id)
                if updated != source:
                    path.write_text(updated, encoding="utf-8")
                    changed += 1
                continue
            store_url = verified_app_store_url(
                canonical_store,
                locale,
                availability,
            )
            detail = None
            if key in frozen_keys:
                changed += int(
                    ensure_page_facts(
                        path,
                        app_id,
                        locale,
                        None,
                        store_url,
                        site=site,
                    )
                )
                continue
            if app_id in availability.get(country, frozenset()):
                detail = details.get(country, {}).get(app_id)
            if detail is not None:
                detail = localized_storefront_detail(detail, locale)
                if store_url == canonical_store:
                    raise ValueError(
                        f"Verified facts require a storefront URL: "
                        f"{locale}/{key}"
                    )
                facts += 1
                rated += int("rating_value" in detail)
            changed += int(
                ensure_page_facts(
                    path,
                    app_id,
                    locale,
                    detail,
                    store_url,
                    site=site,
                )
            )
    return {
        "apps": len(live_keys),
        "locales": len(locales),
        "pages": len(live_keys) * len(locales),
        "facts": facts,
        "rated": rated,
        "without_facts": len(live_keys) * len(locales) - facts,
        "changed": changed,
        "asset_changed": int(write_asset(pages)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=Path, default=PAGES)
    parser.add_argument("--site", default=gen_smart_app_banners.SITE)
    args = parser.parse_args()
    stats = generate(args.pages, site=args.site)
    print(
        "Verified App Store facts: "
        + ", ".join(f"{key}={value}" for key, value in stats.items())
    )


if __name__ == "__main__":
    main()
