#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Keep only App-Store-reachable locales in the search index, and keep sitemaps honest.

The site ships ~1,000 locale directories, but Apple only sells in ~50 store
languages.  Pages written in a language the App Store does not support cannot
convert, are near-duplicates of the official-locale pages, and — at 20k+ URLs —
they dominate the crawl budget and dilute the domain's quality signal.  They stay
published and crawlable (``noindex,follow`` keeps their outbound link value) but
they leave the index and the sitemaps.

This runs as a pipeline step, *after* the page generators and *before* the sitemap
lastmod pass.  Editing the built files by hand does not work: the generators
overwrite them within the same publish.  It also fixes two sitemap defects found
in the same audit — URLs pointing at files that no longer exist, and indexable
pages that no sitemap ever listed.

    python geo/gen_locale_indexation.py            # apply
    python geo/gen_locale_indexation.py --check    # report only
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from official_locales import OFFICIAL_LOCALES  # noqa: E402
from canonical_urls import canonical_url_for_html  # noqa: E402
from site_tree_index import SiteTreeIndex  # noqa: E402
from site_config import PUBLIC_SITE  # noqa: E402
import scaled_content_gate  # noqa: E402
import new_url_freeze  # noqa: E402
import indexation_priority  # noqa: E402

PAGES = Path(os.environ.get("GEO_PAGES", HERE / "pages"))
SITE = os.environ.get("GEO_SITE", PUBLIC_SITE).rstrip("/")

# The locales we actually localize App Store metadata in, plus base English.
# Deliberately *not* base-language matching: fr-BF or en-ZW is readable French /
# English, but the page is a near-duplicate of fr-FR / en-US and can never be
# paired with localized store metadata, so it costs crawl budget and adds a
# duplicate-content signal without being able to convert.
INDEXABLE_LOCALES = set(OFFICIAL_LOCALES) | {"en"}

ROBOTS_META_RE = re.compile(
    r'<meta[^>]*\bname="robots"[^>]*>', re.I
)
HEAD_CLOSE_RE = re.compile(r"</head>", re.I)
MARK = "<!-- non-store-locale -->"
NOINDEX_META = f'{MARK}<meta name="robots" content="noindex,follow">'
ALTERNATE_RE = re.compile(
    r'\s*<link[^>]+rel="alternate"[^>]+hreflang="([^"]+)"[^>]*>', re.I
)
LOC_BLOCK_RE = re.compile(r"[ \t]*<url>.*?</url>\s*", re.DOTALL)
LOC_RE = re.compile(r"<loc>([^<]+)</loc>")
SITEMAP_BLOCK_RE = re.compile(r"[ \t]*<sitemap>.*?</sitemap>\s*", re.DOTALL)
SITEMAP_ENTRY_RE = re.compile(
    r"<(?:[A-Za-z_][\w.-]*:)?(?:url|sitemap)(?:\s|>)",
    re.IGNORECASE,
)
ORPHAN_SITEMAP = "sitemap_orphans.xml"
# 路線 99（2026-11-21）：優先網站地圖由本支每輪重產，排在索引第一條；
# oembed／api 資料格式子地圖移出索引（檔案保留）。規則正本在 indexation_priority.py。
PRIORITY_SITEMAP = indexation_priority.PRIORITY_SITEMAP
INDEX_EXCLUDED_SITEMAPS = indexation_priority.INDEX_EXCLUDED_SITEMAPS


@dataclass
class IndexationResult:
    tree: SiteTreeIndex
    dead_locales: set[str]
    indexable_relatives: set[str]
    canonical_by_relative: dict[str, str]
    page_stats: dict[str, int]
    sitemap_stats: dict[str, int]
    dropped_sitemaps: int
    orphan_urls: int
    scaled_gated: frozenset[str] = frozenset()
    priority_urls: int = 0


# ------------------------------------------------------------------ locale model
def first_html(
    directory: Path,
    tree: SiteTreeIndex | None = None,
) -> Path | None:
    if tree is not None:
        relatives = tree.html_relatives_under(directory.name)
        return tree.path(relatives[0]) if relatives else None
    for path in sorted(directory.rglob("*.html")):
        return path
    return None


def true_locale_dirs(
    pages: Path,
    tree: SiteTreeIndex | None = None,
) -> dict[str, bool]:
    """Map top-level directory -> is-a-locale-directory.

    A directory is a locale only when its pages declare that exact language.
    Matching on "not in OFFICIAL_LOCALES" instead would sweep in the English
    content directories (answers/, apps/, tools/ ...) and the real store-locale
    aliases (ja-JP, zh-CN, nb-NO ...).
    """
    tree = tree or SiteTreeIndex.scan(pages)
    result: dict[str, bool] = {}
    for child in sorted(pages.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        sample = first_html(child, tree)
        if sample is None:
            result[child.name] = False
            continue
        facts = tree.basic_facts(tree.relative(sample))
        result[child.name] = facts.lang == child.name
    return result


def non_store_locales(
    pages: Path,
    tree: SiteTreeIndex | None = None,
) -> set[str]:
    return {
        name
        for name, is_locale in true_locale_dirs(pages, tree).items()
        if is_locale and name not in INDEXABLE_LOCALES
    }


# ------------------------------------------------------------------ page rewrite
def apply_noindex(text: str) -> str:
    if MARK in text:
        return text
    if ROBOTS_META_RE.search(text):
        return ROBOTS_META_RE.sub(NOINDEX_META, text, count=1)
    match = HEAD_CLOSE_RE.search(text)
    if match:
        return text[: match.start()] + NOINDEX_META + text[match.start() :]
    return NOINDEX_META + text


def remove_noindex(text: str) -> str:
    """Undo our own stamp if a locale later becomes store-supported."""
    if MARK not in text:
        return text
    return text.replace(NOINDEX_META, "").replace(MARK, "")


def strip_dead_alternates(text: str, dead: set[str]) -> str:
    if not dead or 'rel="alternate"' not in text:
        return text

    def drop(match: re.Match[str]) -> str:
        return "" if match.group(1) in dead else match.group(0)

    return ALTERNATE_RE.sub(drop, text)


def rewrite_pages(
    pages: Path,
    dead: set[str],
    check: bool,
    tree: SiteTreeIndex | None = None,
    gated: frozenset[str] = frozenset(),
) -> dict[str, int]:
    tree = tree or SiteTreeIndex.scan(pages)
    noindexed = 0
    alternates_cleaned = 0
    reindexed = 0
    scaled_noindexed = 0
    scaled_reindexed = 0
    for rel in tree.html_relatives():
        path = tree.path(rel)
        text = path.read_text(encoding="utf-8", errors="ignore")
        updated = text
        locale = rel.split("/")[0] if "/" in rel else ""
        if locale in dead:
            updated = apply_noindex(updated)
            if updated != text:
                noindexed += 1
        elif MARK in updated:
            updated = remove_noindex(updated)
            reindexed += 1
        # Localized copies that only repeat an indexable English page
        # (scaled_content_gate.py): noindex,follow, reversible by our own mark.
        if rel in gated:
            before = updated
            updated = scaled_content_gate.apply_noindex(updated)
            if updated != before:
                scaled_noindexed += 1
        elif scaled_content_gate.MARK in updated:
            updated = scaled_content_gate.remove_noindex(updated)
            scaled_reindexed += 1
        before = updated
        updated = strip_dead_alternates(updated, dead)
        updated = scaled_content_gate.strip_gated_alternates(updated, gated, SITE)
        if updated != before:
            alternates_cleaned += 1
        if updated != text and not check:
            path.write_text(updated, encoding="utf-8")
            tree.update_source(rel, updated)
        else:
            tree.update_source(rel, text)
    return {
        "noindexed": noindexed,
        "reindexed": reindexed,
        "alternates_cleaned": alternates_cleaned,
        "scaled_noindexed": scaled_noindexed,
        "scaled_reindexed": scaled_reindexed,
    }


# ------------------------------------------------------------------ sitemap hygiene
def url_to_relative(url: str) -> str | None:
    prefix = SITE + "/"
    return url[len(prefix) :] if url.startswith(prefix) else None


def url_to_content_relative(url: str) -> str | None:
    rel = url_to_relative(url)
    if rel is None:
        return None
    if not rel or rel.endswith("/"):
        return f"{rel}index.html"
    return rel


def is_noindex_html(
    path: Path,
    tree: SiteTreeIndex | None = None,
) -> bool:
    if tree is not None:
        relative = tree.relative(path)
        if tree.contains(relative):
            return tree.facts(relative).noindex
    try:
        with path.open(encoding="utf-8", errors="ignore") as page:
            text = page.read(262144)
    except OSError:
        return False
    close = HEAD_CLOSE_RE.search(text)
    head = text[: close.start()] if close else text[:262144]
    robots = ROBOTS_META_RE.search(head)
    return bool(robots and "noindex" in robots.group(0).lower())


def sitemap_has_entries(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="ignore") as sitemap:
            tail = ""
            while chunk := sitemap.read(65536):
                source = tail + chunk
                if SITEMAP_ENTRY_RE.search(source):
                    return True
                tail = source[-128:]
    except OSError:
        return False
    return False


def sitemap_candidates(
    pages: Path,
    tree: SiteTreeIndex | None = None,
    *,
    include_index_excluded: bool = False,
) -> list[Path]:
    """可掛進網站地圖索引的子地圖。

    路線 99（11-21）把 oembed／api 子地圖移出索引、檔案保留
    （INDEX_EXCLUDED_SITEMAPS），所以它們不是索引候選。清死連結仍要掃它們：
    prune_sitemaps 以 include_index_excluded=True 呼叫，但它們的網址不算覆蓋，
    可索引的頁才會落到 sitemap_orphans.xml。
    """
    excluded_names = {"sitemap_index.xml", ORPHAN_SITEMAP, PRIORITY_SITEMAP}
    excluded_relatives = (
        frozenset() if include_index_excluded else INDEX_EXCLUDED_SITEMAPS
    )
    candidates = (
        tuple(
            pages / path.relative_to(tree.root)
            for path in tree.sitemap_paths()
        )
        if tree is not None
        else tuple(pages.rglob("sitemap*.xml"))
    )
    # 點開頭目錄線上 404（同路線 99 規則）：裡面的 sitemap*.xml 不是本站地圖，
    # 不改寫也不掛進索引。部署時 GrowthEngine 會檢出在 .high-intent-growth-source，
    # 改到它的 support_push 暫存地圖會讓部署判「GrowthEngine source is dirty」（11-21）。
    return [
        candidate
        for candidate in sorted(candidates)
        if candidate.name not in excluded_names
        and candidate.relative_to(pages).as_posix() not in excluded_relatives
        and not indexation_priority.is_unpublished_relative(
            candidate.relative_to(pages).as_posix()
        )
    ]


def prune_sitemaps(
    pages: Path,
    dead: set[str],
    check: bool,
    tree: SiteTreeIndex | None = None,
    gated: frozenset[str] = frozenset(),
) -> dict[str, int]:
    removed_dead = 0
    removed_ghost = 0
    removed_noindex = 0
    removed_unpublished = 0
    emptied: set[str] = set()
    kept_urls: set[str] = set()
    for path in sitemap_candidates(pages, tree, include_index_excluded=True):
        source = path.read_text(encoding="utf-8")
        stats = {"dead": 0, "ghost": 0, "noindex": 0, "unpublished": 0, "kept": 0}
        # 移出索引的子地圖照樣清死連結，但它的網址不算已被網站地圖覆蓋。
        file_kept: set[str] = set()

        def keep(match: re.Match[str]) -> str:
            body = match.group(0)
            loc = LOC_RE.search(body)
            if not loc:
                return body
            content_rel = url_to_content_relative(loc.group(1))
            if content_rel is None:
                stats["kept"] += 1
                file_kept.add(loc.group(1))
                return body
            locale = (
                content_rel.split("/")[0]
                if "/" in content_rel
                else ""
            )
            if locale in dead:
                stats["dead"] += 1
                return ""
            if indexation_priority.is_unpublished_relative(content_rel):
                stats["unpublished"] += 1
                return ""
            target = pages / content_rel
            target_exists = (
                tree.contains(content_rel)
                if tree is not None and content_rel.endswith(".html")
                else target.is_file()
            )
            if content_rel.endswith(".html") and not target_exists:
                stats["ghost"] += 1
                return ""
            if content_rel.endswith(".html") and is_noindex_html(target, tree):
                stats["noindex"] += 1
                return ""
            stats["kept"] += 1
            file_kept.add(loc.group(1))
            # A gated page must not stay in a kept URL's hreflang cluster.
            return scaled_content_gate.strip_gated_sitemap_alternates(
                body, gated, SITE
            )

        updated = LOC_BLOCK_RE.sub(keep, source)
        if path.relative_to(pages).as_posix() not in INDEX_EXCLUDED_SITEMAPS:
            kept_urls.update(file_kept)
        removed_dead += stats["dead"]
        removed_ghost += stats["ghost"]
        removed_noindex += stats["noindex"]
        removed_unpublished += stats["unpublished"]
        if stats["kept"] == 0:
            emptied.add(path.relative_to(pages).as_posix())
        if updated != source and not check:
            path.write_text(updated, encoding="utf-8")
    return {
        "urls_dropped_non_store": removed_dead,
        "urls_dropped_missing_file": removed_ghost,
        "urls_dropped_noindex": removed_noindex,
        "urls_dropped_unpublished": removed_unpublished,
        "sitemaps_emptied": len(emptied),
        "_emptied": emptied,
        "_kept": kept_urls,
    }


def indexable_pages(
    pages: Path,
    dead: set[str],
    tree: SiteTreeIndex | None = None,
) -> set[str]:
    tree = tree or SiteTreeIndex.scan(pages)
    out: set[str] = set()
    for rel in tree.html_relatives():
        locale = rel.split("/")[0] if "/" in rel else ""
        if locale in dead:
            continue
        # 點開頭目錄（.github/growth/drafts/…）線上 404：不算可索引、不進孤兒地圖。
        if indexation_priority.is_unpublished_relative(rel):
            continue
        if tree.facts(rel).noindex:
            continue
        out.add(rel)
    return out


def canonical_url_for_relative(
    pages: Path,
    relative: str,
    fallback: str,
    tree: SiteTreeIndex | None = None,
) -> str:
    if tree is None or not tree.contains(relative):
        return canonical_url_for_html(pages / relative, fallback, SITE)
    canonical = tree.canonical(relative)
    if canonical == SITE:
        return f"{SITE}/"
    if canonical and canonical.startswith(f"{SITE}/"):
        return canonical
    return fallback


def indexable_canonical_map(
    pages: Path,
    relatives: set[str],
    tree: SiteTreeIndex | None = None,
) -> dict[str, str]:
    return {
        relative: canonical_url_for_relative(
            pages,
            relative,
            f"{SITE}/{relative}",
            tree,
        )
        for relative in sorted(relatives)
    }


def write_orphan_sitemap(
    pages: Path,
    missing: list[str],
    check: bool,
    covered_urls: set[str] | None = None,
    tree: SiteTreeIndex | None = None,
) -> int:
    path = pages / ORPHAN_SITEMAP
    urls = {
        canonical_url_for_relative(
            pages,
            relative,
            f"{SITE}/{relative}",
            tree,
        )
        for relative in missing
    }
    urls.difference_update(covered_urls or set())
    if not urls:
        if path.is_file() and not check:
            path.unlink()
        return 0
    body = "".join(
        f"  <url><loc>{url}</loc></url>\n" for url in sorted(urls)
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}</urlset>\n"
    )
    if not check and (not path.is_file() or path.read_text(encoding="utf-8") != content):
        path.write_text(content, encoding="utf-8")
    return len(urls)


def write_priority_sitemap(
    pages: Path,
    indexable: set[str],
    canonical_by_relative: dict[str, str],
    check: bool,
) -> int:
    """優先網站地圖：只放站上可索引的優先頁，對照組一律不放。"""
    path = pages / PRIORITY_SITEMAP
    control = indexation_priority.load_control_relatives()
    relatives = indexation_priority.priority_relatives(indexable, control=control)
    urls = list(
        dict.fromkeys(
            canonical_by_relative.get(rel, f"{SITE}/{rel}") for rel in relatives
        )
    )
    if not urls:
        if path.is_file() and not check:
            path.unlink()
        return 0
    content = indexation_priority.render_urlset(urls)
    if not check and (
        not path.is_file() or path.read_text(encoding="utf-8") != content
    ):
        path.write_text(content, encoding="utf-8")
    return len(urls)


def update_sitemap_index(
    pages: Path,
    emptied: set[str],
    add_orphans: bool,
    check: bool,
    tree: SiteTreeIndex | None = None,
    add_priority: bool = False,
) -> int:
    path = pages / "sitemap_index.xml"
    if not path.is_file():
        return 0
    source = path.read_text(encoding="utf-8")
    previous: set[str] = set()
    for url in LOC_RE.findall(source):
        rel = url_to_relative(url)
        if rel is not None:
            previous.add(rel)

    candidates = previous | {
        candidate.relative_to(pages).as_posix()
        for candidate in sitemap_candidates(pages, tree)
    }
    if add_orphans:
        candidates.add(ORPHAN_SITEMAP)
    else:
        candidates.discard(ORPHAN_SITEMAP)
    if add_priority:
        candidates.add(PRIORITY_SITEMAP)
    else:
        candidates.discard(PRIORITY_SITEMAP)
    valid = indexation_priority.sitemap_index_order([
        rel
        for rel in sorted(candidates)
        if (
            rel not in emptied
            and (pages / rel).is_file()
            and sitemap_has_entries(pages / rel)
        )
    ])
    items = "\n".join(
        f"  <sitemap><loc>{SITE}/{rel}</loc></sitemap>"
        for rel in valid
    )
    updated = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{items}\n</sitemapindex>\n"
    )
    if updated != source and not check:
        path.write_text(updated, encoding="utf-8")
    return len(previous - set(valid))


def update_robots(pages: Path, add_orphans: bool, check: bool) -> bool:
    path = pages / "robots.txt"
    if not path.is_file():
        return False
    source = path.read_text(encoding="utf-8")
    line = f"Sitemap: {SITE}/{ORPHAN_SITEMAP}"
    if add_orphans and line not in source:
        updated = source.rstrip("\n") + "\n" + line + "\n"
    elif not add_orphans and line in source:
        updated = "\n".join(l for l in source.splitlines() if l.strip() != line) + "\n"
    else:
        return False
    if not check:
        path.write_text(updated, encoding="utf-8")
    return True


def run_indexation(
    pages: Path,
    *,
    check: bool = False,
    tree: SiteTreeIndex | None = None,
    rewrite_html: bool = True,
) -> IndexationResult:
    pages = pages.resolve()
    tree = tree or SiteTreeIndex.scan(pages)
    dead = non_store_locales(pages, tree)
    gated: frozenset[str] = frozenset()
    if rewrite_html:
        gate = scaled_content_gate.evaluate(pages, tree, site=SITE)
        gated = gate.gated
        # 停新增網址期間，閘門自己蓋的 noindex 只加不解：解除後該頁要進網站地圖，
        # 但凍結守門會把 HEAD 網站地圖沒有的網址剝掉，留下可索引卻不在地圖的頁。
        # 標記以「工作樹或 HEAD 任一帶閘門標記」為準：整頁重產的步驟會洗掉檔內標記
        # （12-07 id／pt-PT／tr／vi 語系頁被 curated 詞典重寫），只看工作樹會漏。
        if new_url_freeze.freeze_applies(pages):
            head_marked = new_url_freeze.head_changed_containing(
                pages, scaled_content_gate.MARK
            )
            held = (gate.marked | head_marked) - gated
            if held:
                print(
                    f"new-url-freeze[locale-indexation]: held_scaled_noindex={len(held)} "
                    f"held_from_head={len(head_marked - gate.marked - gated)}"
                )
                gated = gated | held
    page_stats = (
        rewrite_pages(pages, dead, check, tree, gated)
        if rewrite_html
        else {
            "noindexed": 0,
            "reindexed": 0,
            "alternates_cleaned": 0,
            "scaled_noindexed": 0,
            "scaled_reindexed": 0,
        }
    )
    sitemap_stats = prune_sitemaps(pages, dead, check, tree, gated)
    kept_urls = sitemap_stats.pop("_kept")
    kept = {
        rel
        for rel in (
            url_to_content_relative(url)
            for url in kept_urls
        )
        if rel
    }
    covered_urls = {
        canonical_url_for_relative(
            pages,
            relative,
            url,
            tree,
        )
        if relative and relative.endswith(".html")
        else url
        for url in kept_urls
        for relative in [url_to_content_relative(url)]
    }
    emptied = sitemap_stats.pop("_emptied")
    indexable = indexable_pages(pages, dead, tree)
    missing = sorted(indexable - kept)
    orphans = write_orphan_sitemap(
        pages,
        missing,
        check,
        covered_urls,
        tree,
    )
    canonical_by_relative = indexable_canonical_map(
        pages,
        indexable,
        tree,
    )
    priority_urls = write_priority_sitemap(
        pages,
        indexable,
        canonical_by_relative,
        check,
    )
    dropped_sitemaps = update_sitemap_index(
        pages,
        emptied,
        bool(orphans),
        check,
        tree,
        add_priority=bool(priority_urls),
    )
    update_robots(pages, bool(orphans), check)
    return IndexationResult(
        tree=tree,
        dead_locales=dead,
        indexable_relatives=indexable,
        canonical_by_relative=canonical_by_relative,
        page_stats=page_stats,
        sitemap_stats=sitemap_stats,
        dropped_sitemaps=dropped_sitemaps,
        orphan_urls=orphans,
        scaled_gated=gated,
        priority_urls=priority_urls,
    )


def print_result(result: IndexationResult) -> None:
    print(
        "locale-indexation: non_store_locales={dead} "
        "pages_noindexed={noindexed} pages_reindexed={reindexed} "
        "pages_alternates_cleaned={alternates_cleaned}".format(
            dead=len(result.dead_locales),
            **result.page_stats,
        )
    )
    print(
        "scaled-content-gate: gated={gated} pages_noindexed={scaled_noindexed} "
        "pages_reindexed={scaled_reindexed}".format(
            gated=len(result.scaled_gated),
            **result.page_stats,
        )
    )
    print(
        "sitemap-hygiene: dropped_non_store={urls_dropped_non_store} "
        "dropped_missing_file={urls_dropped_missing_file} "
        "dropped_noindex={urls_dropped_noindex} "
        "dropped_unpublished={urls_dropped_unpublished} "
        "sitemaps_unhooked={dropped} orphan_urls_added={orphans} "
        "priority_urls={priority}".format(
            dropped=result.dropped_sitemaps,
            orphans=result.orphan_urls,
            priority=result.priority_urls,
            **result.sitemap_stats,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages-dir", type=Path, default=PAGES)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    print_result(
        run_indexation(
            args.pages_dir,
            check=args.check,
        )
    )


if __name__ == "__main__":
    main()
