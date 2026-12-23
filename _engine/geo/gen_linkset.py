#!/usr/bin/env python3
"""Generate an RFC 9264 JSON Linkset for every public app."""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "social"))
sys.path.insert(0, str(HERE))

from appstore_live import live_app_keys  # noqa: E402
import new_url_freeze  # noqa: E402
from app_store_storefronts import validated_app_store_url  # noqa: E402
import gen_image_sitemap  # noqa: E402
from videogen.registry import APPS, APPSTORE, appstore_url  # noqa: E402
from site_config import PUBLIC_SITE  # noqa: E402


PAGES = Path(os.environ.get("GEO_PAGES", HERE / "pages"))
SITE = os.environ.get(
    "GEO_SITE", PUBLIC_SITE
).rstrip("/")
LINKSET_TYPE = "application/linkset+json"
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
PRIORITY_KEYS = ("lumibopomofopro", "lumibopomofo")
# 替代路 A（審核員 12-22 定案，reports/yi_review/log.md「12-22 21:5x」）：停增網址凍結期間，
# HEAD 上凍結家族一頁都沒有的新款不新增網址，Linkset 項的錨點改指既有 en-US/<key>.html。
FROZEN_LINKSET_LIMIT = 2
FROZEN_ANCHOR_LOCALE = "en-US"
# 根項目上的標記（RFC 9264 §4.2.4.3 擴充目標屬性，值必須是字串陣列）；發文庫只對有標記的項接受
# en-US 錨點。
FROZEN_ITEM_ATTRIBUTE = "new-url-freeze"
FROZEN_ITEM_VALUE = ["exempt"]
DISCOVERY_RE = re.compile(
    r"\s*<link\b(?=[^>]*\brel=[\"'][^\"']*\blinkset\b[^\"']*[\"'])[^>]*>\s*",
    flags=re.IGNORECASE,
)
FEED_DISCOVERY_RE = re.compile(
    r"<link\b"
    r"(?=[^>]*\brel=[\"'][^\"']*\balternate\b[^\"']*[\"'])"
    r"(?=[^>]*\btype=[\"']application/"
    r"(?:atom\+xml|rss\+xml|feed\+json)[\"'])[^>]*>",
    flags=re.IGNORECASE,
)


class _PageMetadataParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.canonicals: list[str] = []
        self.alternates: list[tuple[str, str]] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag.lower() != "link":
            return
        values = {key.lower(): value for key, value in attrs if value is not None}
        relations = values.get("rel", "").lower().split()
        href = values.get("href")
        if "canonical" in relations and href:
            self.canonicals.append(href)
        if "alternate" in relations and href and values.get("hreflang"):
            self.alternates.append((href, values["hreflang"]))


def _absolute_url(value: str, context_url: str) -> str:
    return urllib.parse.urljoin(context_url, value)


def _owned_path(url: str, pages: Path, site: str) -> Path:
    parsed = urllib.parse.urlsplit(url)
    site_parts = urllib.parse.urlsplit(site)
    if (
        parsed.scheme != site_parts.scheme
        or parsed.netloc != site_parts.netloc
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"Linkset URL is not a stable owned URL: {url}")
    base_path = site_parts.path.rstrip("/")
    prefix = f"{base_path}/" if base_path else "/"
    if not parsed.path.startswith(prefix):
        raise ValueError(f"Linkset URL is outside the published site path: {url}")
    relative = urllib.parse.unquote(parsed.path[len(prefix) :])
    target = (pages / relative).resolve()
    try:
        target.relative_to(pages.resolve())
    except ValueError as error:
        raise ValueError(f"Linkset URL escapes the Pages directory: {url}") from error
    if not target.is_file() or target.stat().st_size == 0:
        raise FileNotFoundError(f"Linkset resource is missing or empty: {target}")
    return target


def _page_metadata(path: Path) -> _PageMetadataParser:
    parser = _PageMetadataParser()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser


def _ordered_keys(keys: set[str]) -> list[str]:
    priority = [key for key in PRIORITY_KEYS if key in keys]
    return priority + sorted(keys - set(priority))


def _english_title(value: str) -> list[dict[str, str]]:
    return [{"value": value, "language": "en"}]


def _store_url(key: str) -> str:
    store_url = appstore_url(key, "iag_linkset")
    try:
        validated_app_store_url(store_url, APPSTORE[key])
    except ValueError as error:
        raise ValueError(
            f"Invalid App Store Linkset target for {key}: {store_url}"
        ) from error
    if "?" in store_url and "ct=iag_linkset" not in store_url:
        raise ValueError(f"Invalid App Store Linkset campaign for {key}: {store_url}")
    return store_url


def _guide_context(
    key: str,
    pages: Path,
    site: str,
    story_map: dict[str, tuple[str, str]],
) -> tuple[dict[str, object], dict[str, str]]:
    guide_path = pages / "guides" / f"{key}.html"
    if not guide_path.is_file():
        raise FileNotFoundError(f"Public app guide is missing: {guide_path}")
    metadata = _page_metadata(guide_path)
    canonicals = list(dict.fromkeys(metadata.canonicals))
    expected_guide = f"{site}/guides/{key}.html"
    if canonicals != [expected_guide]:
        raise ValueError(
            f"{guide_path} must have canonical {expected_guide}; found {canonicals}"
        )

    alternates: dict[str, set[str]] = {}
    for href, language in metadata.alternates:
        absolute = _absolute_url(href, expected_guide)
        _owned_path(absolute, pages, site)
        alternates.setdefault(absolute, set()).add(language)
    if not alternates:
        raise ValueError(f"Public app guide has no language alternates: {guide_path}")

    if key not in story_map:
        raise ValueError(f"Public app has no canonical Web Story poster: {key}")
    story_url, poster_url = story_map[key]
    hub_url = f"{site}/hubs/{key}.html"
    _owned_path(hub_url, pages, site)

    store_url = _store_url(key)
    name = APPS[key]["name"]
    context: dict[str, object] = {
        "anchor": expected_guide,
        "alternate": [
            {
                "href": href,
                "hreflang": sorted(languages),
                "type": "text/html",
            }
            for href, languages in sorted(alternates.items())
        ],
        "related": [
            {
                "href": store_url,
                "type": "text/html",
                "title*": _english_title(f"{name} on the App Store"),
            },
            {
                "href": story_url,
                "type": "text/html",
                "title*": _english_title(f"{name} visual story"),
            },
        ],
        "collection": [
            {
                "href": hub_url,
                "type": "text/html",
                "title*": _english_title(f"{name} resource hub"),
            }
        ],
        "preview": [
            {
                "href": poster_url,
                "type": "image/jpeg",
                "title*": _english_title(f"{name} story poster"),
            }
        ],
    }
    return context, {
        "guide": expected_guide,
        "name": name,
        "store": store_url,
        "story": story_url,
        "poster": poster_url,
        "hub": hub_url,
    }


def _frozen_family_probe(key: str) -> list[re.Pattern[str]]:
    """凍結家族（答案頁、hubs、alternatives、guides、stories）任一語系的頁。

    與 (b′) outreach_scorecard 的凍結家族同一範圍，兩道閘的豁免款才會一致。
    """
    # 延後匯入：gen_smart_app_banners 等模組也匯入本檔，避免循環。
    from outreach_scorecard import is_english_answer_question, slugify
    import queries

    name = re.escape(key)
    patterns = [
        *new_url_freeze.app_page_scope("hubs")(key),
        *new_url_freeze.app_page_scope("stories")(key),
        re.compile(rf"(?:[^/]+/)?guides/{name}\.html"),
        re.compile(rf"(?:[^/]+/)?alternatives/{name}(?:-.+)?\.html"),
    ]
    slugs = {
        slugify(question)
        for question in queries.ALL.get(key, queries.CURATED.get(key, []))
        if slugify(question) and is_english_answer_question(question)
    }
    if slugs:
        joined = "|".join(re.escape(slug) for slug in sorted(slugs))
        patterns.append(re.compile(rf"(?:[^/]+/)?answers/(?:{joined})\.html"))
    return patterns


def frozen_linkset_keys(pages: Path, unlisted_keys: set[str]) -> list[str]:
    """改用 en-US 錨點入列的凍結豁免款；只看指南站 HEAD，不看工作樹。

    凍結關閉或站台非 git 根目錄時為空。超過上限直接失敗，不挑款、也不靜默略過。
    en-US 頁還沒進 HEAD 的款照舊不收（錨點不得指向尚未上線的頁）。
    """
    if not unlisted_keys:
        return []
    exempt = sorted(new_url_freeze.frozen_out_app_keys(
        pages, sorted(unlisted_keys), _frozen_family_probe,
        flag_path=new_url_freeze.FLAG_PATH,
    ))
    if len(exempt) > FROZEN_LINKSET_LIMIT:
        raise ValueError(
            f"Linkset freeze exemption refused: {len(exempt)} apps exceed the "
            f"limit of {FROZEN_LINKSET_LIMIT}: {exempt}"
        )
    tracked = new_url_freeze._head_tracked(Path(pages)) or frozenset()
    ready = [
        key for key in exempt if f"{FROZEN_ANCHOR_LOCALE}/{key}.html" in tracked
    ]
    if ready != exempt:
        print(
            f"::warning::Linkset skipped frozen apps whose {FROZEN_ANCHOR_LOCALE} "
            f"page is not in HEAD: {sorted(set(exempt) - set(ready))}",
            file=sys.stderr,
        )
    return ready


def _frozen_context(
    key: str, pages: Path, site: str
) -> tuple[dict[str, object], dict[str, str]]:
    """凍結豁免款：錨點＝既有 en-US 頁，不指向 guide、story、hub。"""
    anchor = f"{site}/{FROZEN_ANCHOR_LOCALE}/{key}.html"
    page_path = _owned_path(anchor, pages, site)
    metadata = _page_metadata(page_path)
    canonicals = list(dict.fromkeys(metadata.canonicals))
    if canonicals != [anchor]:
        raise ValueError(
            f"{page_path} must have canonical {anchor}; found {canonicals}"
        )
    tracked = new_url_freeze._head_tracked(Path(pages)) or frozenset()
    alternates: dict[str, set[str]] = {}
    for href, language in metadata.alternates:
        absolute = _absolute_url(href, anchor)
        relative = urllib.parse.unquote(absolute.removeprefix(f"{site}/"))
        if relative not in tracked:
            continue  # 只列 HEAD 已有的語系頁
        _owned_path(absolute, pages, site)
        if not re.fullmatch(rf"[^/]+/{re.escape(key)}\.html", relative):
            raise ValueError(f"Unexpected language alternate for {key}: {absolute}")
        alternates.setdefault(absolute, set()).add(language)
    if anchor not in alternates:
        raise ValueError(f"Public app page does not list itself: {page_path}")

    name = APPS[key]["name"]
    store_url = _store_url(key)
    return {
        "anchor": anchor,
        "alternate": [
            {"href": href, "hreflang": sorted(languages), "type": "text/html"}
            for href, languages in sorted(alternates.items())
        ],
        "related": [
            {
                "href": store_url,
                "type": "text/html",
                "title*": _english_title(f"{name} on the App Store"),
            }
        ],
    }, {"guide": anchor, "name": name, "store": store_url}


def build_document(
    pages: Path,
    live_keys: set[str],
    site: str = SITE,
    *,
    frozen_keys: Iterable[str] = (),
) -> tuple[dict[str, object], list[dict[str, str]]]:
    """``frozen_keys`` 只由 ``generate`` 傳入；其他呼叫者（預覽圖、橫幅）範圍不變。"""
    frozen = set(frozen_keys)
    if frozen & live_keys:
        raise ValueError(
            f"Frozen apps are also fully listed: {sorted(frozen & live_keys)}"
        )
    unknown = (live_keys | frozen) - set(APPS)
    if unknown:
        raise ValueError(f"Public app keys are missing from the registry: {unknown}")

    story_map = {
        Path(urllib.parse.urlsplit(story).path).stem: (story, poster)
        for story, poster in gen_image_sitemap.collect(pages, site)
    }
    if set(story_map) != live_keys:
        missing = sorted(live_keys - set(story_map))
        stale = sorted(set(story_map) - live_keys)
        raise ValueError(
            f"Web Story/public app mismatch; missing={missing}, stale={stale}"
        )

    records: list[dict[str, str]] = []
    contexts: list[dict[str, object]] = []
    for key in _ordered_keys(live_keys | frozen):
        context, record = (
            _frozen_context(key, pages, site)
            if key in frozen
            else _guide_context(key, pages, site, story_map)
        )
        contexts.append(context)
        records.append({"key": key, **record})

    root_path = pages / "index.html"
    if not root_path.is_file():
        raise FileNotFoundError(f"Site index is missing: {root_path}")
    root_url = f"{site}/index.html"
    root_canonicals = list(dict.fromkeys(_page_metadata(root_path).canonicals))
    if root_canonicals != [root_url]:
        raise ValueError(
            f"{root_path} must have canonical {root_url}; found {root_canonicals}"
        )

    root_resources = [
        ("alternate", "feed.xml", "application/atom+xml"),
        ("alternate", "rss.xml", "application/rss+xml"),
        ("alternate", "feed.json", "application/feed+json"),
        ("describedby", "llms-full.txt", "text/plain"),
        ("describedby", "apps/index.html", "text/html"),
    ]
    if (pages / "llms" / "index.json").is_file():
        root_resources.append(
            ("describedby", "llms/index.json", "application/json")
        )
    root_context: dict[str, object] = {
        "anchor": root_url,
        "item": [
            {
                "href": record["guide"],
                "type": "text/html",
                "title*": _english_title(record["name"]),
                **(
                    {FROZEN_ITEM_ATTRIBUTE: list(FROZEN_ITEM_VALUE)}
                    if record["key"] in frozen
                    else {}
                ),
            }
            for record in records
        ],
    }
    for relation, relative, media_type in root_resources:
        url = f"{site}/{relative}"
        _owned_path(url, pages, site)
        root_context.setdefault(relation, []).append(
            {"href": url, "type": media_type}
        )
    return {"linkset": [root_context, *contexts]}, records


def render_sitemap(site: str = SITE) -> str:
    ET.register_namespace("", SITEMAP_NS)
    root = ET.Element(f"{{{SITEMAP_NS}}}urlset")
    url = ET.SubElement(root, f"{{{SITEMAP_NS}}}url")
    ET.SubElement(url, f"{{{SITEMAP_NS}}}loc").text = f"{site}/linkset.json"
    ET.indent(root, space="  ")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f"{ET.tostring(root, encoding='unicode')}\n"
    )


def discovery_link(site: str = SITE) -> str:
    return (
        f'<link rel="linkset" type="{LINKSET_TYPE}" '
        f'href="{site}/linkset.json">'
    )


def ensure_discovery(path: Path, site: str = SITE) -> bool:
    source = path.read_text(encoding="utf-8")
    if "</head>" not in source:
        raise ValueError(f"Linkset discovery target has no closing head: {path}")
    cleaned = DISCOVERY_RE.sub("\n", source)
    social_index = cleaned.find("<!-- social-preview:start -->")
    feed_match = FEED_DISCOVERY_RE.search(cleaned)
    insert_index = (
        social_index
        if social_index >= 0
        else feed_match.start()
        if feed_match
        else cleaned.index("</head>")
    )
    updated = (
        cleaned[:insert_index].rstrip()
        + "\n"
        + discovery_link(site)
        + "\n"
        + cleaned[insert_index:].lstrip()
    )
    return _write_if_changed(path, updated)


def _write_if_changed(path: Path, content: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8")
    return True


def listable_live_keys(
    pages: Path, live_keys: set[str]
) -> tuple[set[str], set[str]]:
    """停新增網址（K1）逐頁：linkset 讀根 guide、指向根 story 與根 hub，三頁都可列（HEAD 已追蹤）
    才收該款，不讀、不指向被 enforce 刪掉的頁（_guide_context 缺 guides 頁會 FileNotFoundError）。凍結關閉或站台非 git 根目錄時 is_listable 一律 True。

    回 (可收款, 被擋款)。所有呼叫 ``build_document`` 的產生器（gen_social_previews、
    gen_smart_app_banners）共用這一個判斷，與 linkset 本身同一範圍。
    """
    unlisted = {
        key
        for key in live_keys
        if not (
            new_url_freeze.is_listable(f"guides/{key}.html", pages)
            and new_url_freeze.is_listable(f"stories/{key}.html", pages)
            and new_url_freeze.is_listable(f"hubs/{key}.html", pages)
        )
    }
    return set(live_keys) - unlisted, unlisted


def generate(
    pages: Path = PAGES,
    live_keys: set[str] | None = None,
    site: str = SITE,
) -> dict[str, int]:
    if live_keys is None:
        live_keys = set(live_app_keys(APPSTORE, str(pages), refresh=False))
    live_keys, unlisted = listable_live_keys(pages, live_keys)
    frozen = frozen_linkset_keys(pages, unlisted)
    if unlisted:
        print(
            f"new-url-freeze[linkset]: skipped_apps={len(unlisted) - len(frozen)} "
            f"{FROZEN_ANCHOR_LOCALE}_anchor_apps={frozen}"
        )
    document, records = build_document(
        pages, set(live_keys), site, frozen_keys=frozen
    )
    changed = int(
        _write_if_changed(
            pages / "linkset.json",
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        )
    )
    changed += int(
        _write_if_changed(pages / "sitemap_linkset.xml", render_sitemap(site))
    )
    discovery_paths = [pages / "index.html"] + [
        pages / "guides" / f"{record['key']}.html"
        for record in records
        if record["key"] not in frozen
    ]
    for path in discovery_paths:
        if not path.is_file():
            raise FileNotFoundError(f"Linkset discovery target is missing: {path}")
        changed += int(ensure_discovery(path, site))
    return {
        "apps": len(records),
        "contexts": len(document["linkset"]),
        "discovery_pages": len(discovery_paths),
        "changed_files": changed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pages", type=Path, default=PAGES, help="Alternate Pages checkout."
    )
    args = parser.parse_args()
    result = generate(args.pages)
    print(
        "RFC 9264 Linkset: "
        f"{result['apps']} public apps, {result['contexts']} contexts, "
        f"{result['discovery_pages']} discovery pages, "
        f"{result['changed_files']} files updated"
    )


if __name__ == "__main__":
    main()
