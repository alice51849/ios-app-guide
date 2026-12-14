"""Materialize the unavailable-market contract without removing owned content."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import market_availability as market
import market_surface_policy as policy


URL_FIELDS = {
    "app_store_url", "canonical_app_store_url", "_lumi_app_store_url",
    "storefront_url", "installUrl", "downloadUrl",
}


def rewrite_document(value, locale=None):
    if isinstance(value, list):
        return [rewrite_document(child, locale) for child in value]
    if not isinstance(value, dict):
        return policy.unavailable_json(value, locale) if market.is_unavailable(locale) else value
    declared = next((
        value.get(field) for field in ("locale", "lang", "language", "inLanguage", "_lumi_locale")
        if isinstance(value.get(field), str)
    ), None)
    local = declared or locale
    app_id = value.get("app_store_id", value.get("app_id"))
    result = {
        key: rewrite_document(child, key if key in market.UNAVAILABLE_MARKETS else local)
        for key, child in value.items()
    }
    if market.is_unavailable(local, app_id):
        result = policy.unavailable_json(result, local, app_id)
        if URL_FIELDS.intersection(value):
            for field in URL_FIELDS.intersection(value):
                result[field] = None
            result.update(market.record_fields(local, app_id))
        if market.is_unavailable(local) and isinstance(value.get("version"), str) and "jsonfeed.org" in value["version"]:
            result["items"] = []
            if "_lumi_catalog" in result:
                result["_lumi_catalog"].update(market.record_fields(local))
            else:
                result["_market_availability"] = market.record_fields(local)["market_availability"]
    if result.get("records") != value.get("records") and "content_digest" in value:
        result["content_digest"] = hashlib.sha256(json.dumps(
            result["records"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()).hexdigest()
    return result


def _paths(pages):
    for directory, dirs, files in os.walk(pages):
        dirs[:] = sorted(name for name in dirs if not name.startswith((".", "_")))
        for name in sorted(files):
            path = Path(directory) / name
            if not path.is_symlink() and not name.startswith("."):
                yield path


def generate(pages: Path, *, check=False, paths=None):
    changed = []
    checked = 0
    candidates_to_check = [pages / path for path in paths] if paths is not None else _paths(pages)
    for path in candidates_to_check:
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(pages.resolve()):
            raise ValueError(f"Not an existing owned file: {path}")
        relative = path.relative_to(pages)
        locale = market.locale_from_path(relative)
        if path.suffix not in {".html", ".json", ".jsonld", ".xml", ".md", ".txt", ".csv"}:
            continue
        if locale is None and path.suffix not in {".json", ".jsonld", ".csv"}:
            continue
        source = path.read_text(encoding="utf-8")
        if locale is None and "bn-BD" not in source and not (
            "zh-Hans" in source and any(
                app_id in source for app_id in market.UNAVAILABLE_APP_MARKETS["zh-Hans"]
            )
        ):
            continue
        checked += 1
        updated = source
        if path.suffix == ".html":
            updated = policy.enforce_html(source, locale)
        elif path.suffix in {".json", ".jsonld"}:
            original = json.loads(source)
            document = rewrite_document(original, locale)
            if document != original:
                indent = 2 if "\n  " in source else 4 if "\n    " in source else None
                updated = json.dumps(document, ensure_ascii=False, indent=indent) + ("\n" if source.endswith("\n") else "")
        elif path.suffix == ".csv":
            reader = csv.DictReader(io.StringIO(source))
            fields = reader.fieldnames or []
            rows = list(reader)
            def row_app_id(row):
                return row.get("app_store_id", row.get("app_id"))

            if "locale" in fields and any(
                market.is_unavailable(row["locale"], row_app_id(row))
                for row in rows
            ):
                if "market_availability" not in fields:
                    fields = [*fields, "market_availability"]
                for row in rows:
                    app_id = row_app_id(row)
                    if not market.is_unavailable(row["locale"], app_id):
                        continue
                    for field in URL_FIELDS.intersection(row):
                        row[field] = ""
                    row["market_availability"] = json.dumps(
                        market.record_fields(
                            row["locale"],
                            app_id,
                        )["market_availability"],
                        ensure_ascii=False,
                    )
                output = io.StringIO(newline="")
                writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
                updated = output.getvalue()
        elif market.is_unavailable(locale):
            if path.suffix == ".xml":
                root = ET.fromstring(source)
                for node in root.iter():
                    for key, value in list(node.attrib.items()):
                        if "apps.apple.com" in value or "itunes.apple.com" in value:
                            del node.attrib[key]
                    if node.text and ("apps.apple.com" in node.text or "itunes.apple.com" in node.text):
                        if "<" in node.text:
                            wrapped = policy.enforce_html("<html><head></head><body>" + node.text + "</body></html>", locale)
                            node.text = wrapped.split("<body>", 1)[1].rsplit("</body>", 1)[0]
                        else:
                            node.text = policy.STORE.sub("", node.text)
                updated = ET.tostring(root, encoding="unicode") + "\n"
                if "apps.apple.com" not in source and "itunes.apple.com" not in source:
                    updated = source
            else:
                updated = policy.STORE.sub("", source)
        if updated != source:
            changed.append(relative.as_posix())
            if not check:
                path.write_text(updated, encoding="utf-8")
    candidates = {
        path.name: path for path in (pages / "assets/app-store-qr").glob("*.svg")
        if "apps.apple.com/bd/" in path.read_text(encoding="utf-8")
    }
    references = {}
    if candidates:
        for path in _paths(pages):
            if path.suffix not in {".html", ".json", ".jsonl", ".xml", ".md", ".txt", ".csv"}:
                continue
            source = path.read_text(encoding="utf-8")
            for name in set(re.findall(r"id\d+-[a-f0-9]+\.svg", source)).intersection(candidates):
                references.setdefault(name, []).append(str(path.relative_to(pages)))
        if references:
            raise ValueError(f"Unavailable QR still referenced: {references}")
        for path in candidates.values():
            changed.append(path.relative_to(pages).as_posix())
            if not check:
                path.unlink()
    return {"checked": checked, "changed": len(changed), "paths": changed}


def _json_indent(source: str):
    """The file's own indent width (first indented line), or ``None`` for compact JSON."""
    found = re.search(r"\n( +)\S", source)
    return len(found[1]) if found else None


def reinstate_document(value, locale=None):
    """JSON 版的復原:沿用 rewrite_document 的宣告 locale 規則逐層判斷。"""
    if isinstance(value, list):
        return [reinstate_document(child, locale) for child in value]
    if not isinstance(value, dict):
        return policy.reinstate_json(value, locale)
    declared = next((
        value.get(field) for field in ("locale", "lang", "language", "inLanguage", "_lumi_locale")
        if isinstance(value.get(field), str)
    ), None)
    local = declared or locale
    children = {key: reinstate_document(child, local) for key, child in value.items()}
    result = policy.reinstate_node(value, children, local)
    if result.get("records") != value.get("records") and "content_digest" in value:
        result["content_digest"] = hashlib.sha256(json.dumps(
            result["records"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()).hexdigest()
    return result


def _attributed_anchor_url(pages: Path):
    """Final store link for a re-wrapped anchor, exactly as gen_store_attribution stamps it.

    Without the publication provider token this returns ``None`` and the clean
    storefront URL is used; the stamper then attributes it later in the run.
    """
    import gen_store_attribution as attribution

    provider = attribution.resolve_provider_token() or None
    if provider is None or attribution.PROVIDER_TOKEN_RE.fullmatch(provider) is None:
        return None
    availability = attribution.load_storefront_availability(pages) or None

    def factory(relative: Path, locale: str):
        def anchor_url(store_url: str, app_id: str, source: str) -> str | None:
            token = attribution.page_token(relative.as_posix(), source)
            if token is None:
                return None
            return attribution.final_store_url(
                store_url, token, provider,
                locale=locale, availability=availability, app_id=app_id,
            )
        return anchor_url
    return factory


def reinstate(pages: Path, *, check=False):
    """把已移出名單(有複查證據)的 locale × App 的舊隔離痕跡復原成可售狀態。

    只動 ``market.reinstated_app_markets()`` 列出的格,而且只動與當初隔離時逐字
    相同的痕跡;名單裡的格(含依停損加回的)完全不碰,照舊由 enforce_html 隔離。
    其餘商店連結、價格 facts、CTA 由後面的產生器照可售市場正常補回。
    """
    markets = market.reinstated_app_markets()
    if any(locale in market.UNAVAILABLE_MARKETS for locale in markets):
        raise ValueError("Locale-level unavailable markets are never reinstated")
    app_ids = sorted({app_id for ids in markets.values() for app_id in ids})
    changed, checked = [], 0
    if not app_ids:
        return {"reinstated": {}, "checked": 0, "changed": 0, "paths": []}
    markers = tuple(app_ids)
    anchor_factory = _attributed_anchor_url(pages)
    for path in _paths(pages):
        if path.suffix not in {".html", ".json", ".jsonld"}:
            continue
        relative = path.relative_to(pages)
        locale = market.locale_from_path(relative)
        if locale is not None and locale not in markets:
            continue
        source = path.read_text(encoding="utf-8")
        if not any(marker in source for marker in markers) or not (
            "urn:apple:app:id" in source or market.REASON_APP_NOT_SOLD in source
        ):
            continue
        checked += 1
        if path.suffix == ".html":
            if locale is None:
                continue
            updated = policy.reinstate_html(
                source, locale, relative,
                anchor_factory(relative, locale) if anchor_factory else None,
            )
        else:
            original = json.loads(source)
            if isinstance(original, dict) and "_owned_feed" in original:
                # Item-digest-sealed owned feeds are rebuilt by owned_app_feeds from
                # the reinstated pages; rewriting a sealed item would break its seal.
                continue
            document = reinstate_document(original, locale)
            updated = source
            if document != original:
                indent = _json_indent(source)
                updated = json.dumps(document, ensure_ascii=False, indent=indent) + ("\n" if source.endswith("\n") else "")
        if updated != source:
            changed.append(relative.as_posix())
            if not check:
                path.write_text(updated, encoding="utf-8")
    return {
        "reinstated": {locale: sorted(ids) for locale, ids in sorted(markets.items())},
        "checked": checked,
        "changed": len(changed),
        "paths": changed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--path", action="append", help="Only refresh these existing relative paths.")
    parser.add_argument(
        "--reinstate", action="store_true",
        help="Reverse stale quarantine artifacts for Apps that left the list with recheck evidence.",
    )
    args = parser.parse_args()
    if args.reinstate:
        if args.path:
            parser.error("--reinstate scans the whole tree; --path is not supported")
        report = reinstate(args.pages, check=args.check)
        print(json.dumps(report, ensure_ascii=False))
        return int(args.check and report["changed"] > 0)
    report = generate(args.pages, check=args.check, paths=args.path)
    print(json.dumps(report, ensure_ascii=False))
    return int(args.check and report["changed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
