"""The final owned-surface boundary for evidence-backed unavailable markets."""
from __future__ import annotations

import html
import json
from pathlib import Path
import re

import market_availability as market


STORE = re.compile(r"https?://(?:apps|itunes)\.apple\.com/[^\s<>\"'\\)]*", re.I)
SCRIPT = re.compile(
    r'(<script\b[^>]*\btype=["\']application/(?:ld\+json|json)["\'][^>]*>)(.*?)(</script>)',
    re.I | re.S,
)
NOTE = re.compile(r'<p\b[^>]*class=["\']market-availability["\'][^>]*>.*?</p>', re.I | re.S)
MANAGED = re.compile(
    r"<!-- (app-store-facts(?:-style)?|app-store-qr(?:-card|-head|-style)?|app-store-share|mobile-store-cta|smart-app-banner):start -->"
    r".*?<!-- \1:end -->", re.S,
)
APP_TYPES = {"MobileApplication", "SoftwareApplication"}
RECORD_URL_FIELDS = {
    "canonical_app_store_url",
    "app_store_url",
    "_lumi_app_store_url",
    "storefront_url",
    "external_url",
}


def document_locale(source: str, path=None) -> str | None:
    found = re.search(r'<html\b[^>]*\blang=["\']([^"\']+)["\']', source, re.I)
    return found[1] if found else market.locale_from_path(path)


def application_ids(source: str) -> set[str]:
    result = set()
    for match in SCRIPT.finditer(source):
        try:
            payload = json.loads(match[2])
        except ValueError:
            continue
        def visit(value):
            if isinstance(value, dict):
                types = value.get("@type", [])
                types = [types] if isinstance(types, str) else types
                if isinstance(types, list) and APP_TYPES.intersection(types):
                    identity = value.get("identifier", {})
                    if isinstance(identity, dict) and identity.get("propertyID") in {"Apple App Store ID", "App Store ID"}:
                        app_id = str(identity.get("value", ""))
                        if app_id.isdigit():
                            result.add(app_id)
                    result.update(re.findall(r"urn:apple:app:id(\d+)", str(value.get("@id", ""))))
                    for field in ("@id", "url", "installUrl", "downloadUrl"):
                        result.update(re.findall(
                            r"https://(?:apps|itunes)\.apple\.com/(?:[a-z]{2}/)?app/(?:[^/?#]+/)?id(\d+)",
                            str(value.get(field, "")),
                        ))
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)
        visit(payload)
    return result


def unavailable_json(value, locale: str, app_id=None):
    if not market.is_unavailable(locale, app_id):
        return value
    if isinstance(value, list):
        return [unavailable_json(item, locale, app_id) for item in value]
    if not isinstance(value, dict):
        if isinstance(value, str) and ("apps.apple.com" in value or "itunes.apple.com" in value):
            if value == market.record_fields(locale, app_id)["market_availability"]["evidence"]["source_url"]:
                return value
            return None
        return value
    result = {}
    types = value.get("@type", [])
    types = [types] if isinstance(types, str) else types
    application = isinstance(types, list) and bool(APP_TYPES.intersection(types))
    record_url_fields = RECORD_URL_FIELDS.intersection(value)
    destinations = [value.get(key) for key in ("@id", "url", "sameAs", "installUrl", "downloadUrl")]
    app_ids = re.findall(r"(?:apps|itunes)\.apple\.com/[^\"\s]*?/id(\d+)", json.dumps(destinations, ensure_ascii=False)) if application else []
    identifier = value.get("identifier")
    apple_identity = (
        isinstance(identifier, dict) and identifier.get("propertyID") in {"Apple App Store ID", "App Store ID"}
    ) or str(value.get("@id", "")).startswith("urn:apple:app:id")
    application = application and bool(app_ids or apple_identity)
    for key, child in value.items():
        if key in record_url_fields:
            result[key] = None
            continue
        if (application and key in {"offers", "aggregateRating"}) or (
            key in {"storefront_facts", "app_store_facts"} and child is not None
        ):
            continue
        if application and key in {"installUrl", "downloadUrl", "potentialAction"}:
            continue
        if isinstance(child, dict) and child.get("@type") in ("InstallAction", "BuyAction") and (
            application or "apps.apple.com" in json.dumps(child) or "itunes.apple.com" in json.dumps(child)
        ):
            continue
        identity_ids = re.findall(r"/id(\d+)", child) if key == "@id" and isinstance(child, str) else []
        if identity_ids and "apple.com" in child:
            result[key] = f"urn:apple:app:id{identity_ids[0]}"
        else:
            result[key] = unavailable_json(child, locale, app_id)
    if application:
        if app_ids:
            result["@id"] = f"urn:apple:app:id{app_ids[0]}"
            result["identifier"] = {
                "@type": "PropertyValue", "propertyID": "Apple App Store ID", "value": app_ids[0],
            }
    if application or record_url_fields:
        result.update(market.record_fields(locale, app_id))
    return result


def enforce_html(source: str, locale: str | None, *, app_id=None, name=None) -> str:
    if app_id is None and locale in market.UNAVAILABLE_APP_MARKETS:
        ids = application_ids(source)
        if len(ids) == 1:
            app_id = next(iter(ids))
    if not market.is_unavailable(locale, app_id):
        return source
    original = source
    source = MANAGED.sub("", source)
    source = re.sub(
        r'<meta\b[^>]*name=["\']apple-itunes-app["\'][^>]*>', "", source, flags=re.I
    )
    source = re.sub(
        r'<(?:aside|div)\b[^>]*class=["\'][^"\']*(?:iag-store-facts|app-store-qr-card)[^"\']*["\'][^>]*>.*?</(?:aside|div)>',
        "", source, flags=re.I | re.S,
    )
    def script(match):
        payload = json.loads(match[2])
        payload = unavailable_json(payload, locale, app_id)
        return match[1] + json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match[3]
    source = SCRIPT.sub(script, source)
    needs_note = NOTE.search(source) is None
    def store_anchor(match):
        nonlocal needs_note
        if needs_note:
            needs_note = False
            return match[1] + market.note_html(locale, name, app_id)
        return match[1]
    source = re.sub(
        r'<a\b[^>]*\bhref=["\']https?://(?:apps|itunes)\.apple\.com/[^"\']*["\'][^>]*>(.*?)</a>',
        store_anchor, source, flags=re.I | re.S,
    )
    source = re.sub(
        r'<a\b[^>]*\bhref=["\'](?:None|null|)["\'][^>]*>.*?</a>',
        "", source, flags=re.I | re.S,
    )
    source = re.sub(
        r'<(?:img|link)\b[^>]*(?:app-store-qr|app-store-facts)[^>]*>', "", source, flags=re.I
    )
    source = re.sub(
        r'\s[\w:-]+=["\'][^"\']*(?:apps|itunes)\.apple\.com[^"\']*["\']', "", source, flags=re.I
    )
    evidence_url = market.record_fields(locale, app_id)["market_availability"]["evidence"]["source_url"]
    evidence_urls = {evidence_url, html.escape(evidence_url, quote=True)}
    source = STORE.sub(lambda match: match[0] if match[0] in evidence_urls else "", source)
    unchecked = source
    for evidence in evidence_urls:
        unchecked = unchecked.replace(evidence, "")
    if "apps.apple.com" in unchecked or "itunes.apple.com" in unchecked:
        raise ValueError("Unprocessed App Store reference in unavailable-market HTML")
    if app_id and str(app_id) not in application_ids(source):
        schema = {
            "@context": "https://schema.org", "@type": "SoftwareApplication",
            "@id": f"urn:apple:app:id{app_id}", "name": name,
            "identifier": {"@type": "PropertyValue", "propertyID": "Apple App Store ID", "value": str(app_id)},
            **market.record_fields(locale, app_id),
        }
        source = source.replace("</head>", '<script type="application/ld+json">' + json.dumps(schema, ensure_ascii=False) + "</script></head>", 1)
    existing = NOTE.search(source)
    if existing:
        # Keep the already-localized app name, but upgrade the evidence contract.
        old_text = html.unescape(re.sub("<[^>]+>", "", existing[0]))
        replacement = market.note_html(locale, name, app_id)
        if name is None and len(NOTE.findall(source)) == 1 and old_text.startswith("Apple App Store এখনো বাংলাদেশে"):
            replacement = replacement.replace(html.escape(market.note(locale, app_id=app_id)), html.escape(old_text))
        if len(NOTE.findall(source)) == 1:
            return NOTE.sub(lambda _: replacement, source)
        source = NOTE.sub("", source)
    else:
        replacement = market.note_html(locale, name, app_id)
    if "<amp-story" in source:
        anchor = "</amp-story-grid-layer>"
        source = source.replace(anchor, replacement + anchor, 1)
    else:
        if "</main>" in source:
            position = source.rfind("</main>")
            source = source[:position] + replacement + source[position:]
        else:
            source = source.replace("</body>", replacement + "</body>", 1)
    return original if source == original else source


# ---------------------------------------------------------------------------
# Reinstatement: the inverse boundary for an App that left an unavailable list.
#
# ``enforce_html`` quarantines a locale x App cell while it is listed. When the
# App later leaves the list *with* recorded recheck evidence
# (``market.reinstated_app_markets``), pages written during the quarantine still
# carry its artifacts: the ``urn:apple:app:id`` identity, the exact withdrawn
# ``market_availability`` record, nulled store-URL fields and the visible note.
# Every generator downstream treats those as conflicts, so they are reversed
# here and nowhere else. Only artifacts that byte-match what the quarantine
# wrote for that App are touched; a cell that is listed again (rollback) is no
# longer reinstated and is quarantined by ``enforce_html`` as before.
# ---------------------------------------------------------------------------

def reinstated_ids(locale: str | None) -> frozenset[str]:
    if not isinstance(locale, str) or market.is_unavailable(locale):
        return frozenset()
    return market.reinstated_app_markets().get(locale, frozenset())


def _identity_url(app_id: str) -> str:
    return f"https://apps.apple.com/app/id{app_id}"


WITHDRAWN_RECORD_FIELDS = ("market_availability", "_market_availability")


def _withdrawn_app(value, app_ids) -> tuple[str, str] | None:
    """``(field, app_id)`` when ``value`` holds the exact withdrawn record of a reinstated App."""
    if not isinstance(value, dict):
        return None
    for field in WITHDRAWN_RECORD_FIELDS:
        record = value.get(field)
        if not isinstance(record, dict):
            continue
        evidence = record.get("evidence")
        app_id = str(evidence.get("app_store_id", "")) if isinstance(evidence, dict) else ""
        if app_id in app_ids and record == market.withdrawn_app_record(app_id):
            return field, app_id
    return None


def reinstate_json(value, locale: str | None, app_ids=None):
    """Reverse quarantine artifacts for reinstated Apps inside one JSON value."""
    app_ids = reinstated_ids(locale) if app_ids is None else app_ids
    if not app_ids:
        return value
    if isinstance(value, list):
        return [reinstate_json(item, locale, app_ids) for item in value]
    if isinstance(value, str):
        found = re.fullmatch(r"urn:apple:app:id(\d+)", value)
        return _identity_url(found[1]) if found and found[1] in app_ids else value
    if not isinstance(value, dict):
        return value
    children = {key: reinstate_json(child, locale, app_ids) for key, child in value.items()}
    return reinstate_node(value, children, locale, app_ids)


def reinstate_node(value: dict, children: dict, locale: str | None, app_ids=None) -> dict:
    """Node-level reinstatement; ``children`` already holds the rewritten child values."""
    app_ids = reinstated_ids(locale) if app_ids is None else app_ids
    withdrawn = _withdrawn_app(value, app_ids)
    result = {key: child for key, child in children.items() if not (withdrawn and key == withdrawn[0])}
    identity = re.fullmatch(r"urn:apple:app:id(\d+)", str(value.get("@id", "")))
    app_id = (withdrawn[1] if withdrawn else None) or (identity[1] if identity and identity[1] in app_ids else None)
    if app_id:
        storefront = market.reinstated_storefront(locale, app_id)
        store_url = market.canonical_app_store_url_for(app_id, locale, storefront)
        if not store_url:
            raise ValueError(f"Reinstated App has no store URL: {locale} {app_id}")
        for key in RECORD_URL_FIELDS.intersection(value):
            if value[key] is None:
                # canonical_app_store_url is the countryless identity everywhere else.
                result[key] = _identity_url(app_id) if key == "canonical_app_store_url" else store_url
        types = value.get("@type", [])
        types = [types] if isinstance(types, str) else types
        if isinstance(types, list) and APP_TYPES.intersection(types) and "url" in value and value["url"] is None:
            result["url"] = store_url
        # JSON Feed item quarantined by the catalog: urn id, no external_url and
        # the note appended to content_text. Restore the store link, drop the note.
        feed_identity = re.fullmatch(r"urn:apple:app:id(\d+)", str(value.get("id", "")))
        if withdrawn and feed_identity and feed_identity[1] == app_id and "external_url" not in value:
            result["external_url"] = store_url
        note = market.APP_NOT_SOLD_NOTES.get(locale)
        text = value.get("content_text")
        if withdrawn and note and isinstance(text, str) and text.endswith(" " + note):
            result["content_text"] = text[: -len(note) - 1]
    return result


def reinstate_html(source: str, locale: str | None, path=None, anchor_url=None) -> str:
    """Reverse quarantine artifacts for reinstated Apps in one owned HTML page.

    ``anchor_url(store_url, app_id, source)`` may return the final (attributed)
    link for the re-wrapped anchor, so the first rebuild already sees the
    steady-state link; without it the clean storefront URL is used.
    """
    locale = document_locale(source) if locale is None else locale
    app_ids = reinstated_ids(locale)
    if not app_ids or not any(app_id in source for app_id in app_ids):
        return source
    original = source
    def script(match):
        try:
            payload = json.loads(match[2])
        except ValueError:
            return match[0]
        updated = reinstate_json(payload, locale, app_ids)
        if updated == payload:
            return match[0]
        return match[1] + json.dumps(updated, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match[3]
    source = SCRIPT.sub(script, source)
    owners = application_ids(source)
    if len(owners) == 1 and next(iter(owners)) in app_ids:
        app_id = next(iter(owners))
        evidence = market.withdrawn_app_record(app_id)["evidence"]["source_url"]
        note = (
            '<p class="market-availability" '
            f'data-market-state="{market.MARKET_UNAVAILABLE_OR_UNVERIFIED}" '
            f'data-market-reason="{market.REASON_APP_NOT_SOLD}" '
            f'data-market-evidence="{html.escape(evidence, quote=True)}">'
        )
        storefront = market.reinstated_storefront(locale, app_id)
        store_url = market.canonical_app_store_url_for(app_id, locale, storefront)
        cta_class = ' class="cta"' if path is not None and "answers" in Path(path).parts else ""
        while True:
            found = re.search(re.escape(note) + r"[^<]*</p>", source)
            if not found:
                break
            start, inner = _unwrapped_anchor(source, found.start())
            href = (anchor_url(store_url, app_id, source) if anchor_url else None) or store_url
            replacement = (
                f'<a{cta_class} href="{html.escape(href, quote=True)}" rel="nofollow noopener">{inner}</a>'
                if inner else ""
            )
            source = source[:start] + replacement + source[found.end():]
    return original if source == original else source


_INLINE_TAGS = {"strong", "b", "em", "i", "span", "small", "bdi", "bdo", "mark", "img", "br", "wbr"}
_TAG = re.compile(r"<(/?)([a-zA-Z][\w-]*)\b[^>]*?(/?)>")


def _unwrapped_anchor(source: str, note_start: int) -> tuple[int, str]:
    """Find the inner HTML ``enforce_html`` left in place of the removed store anchor.

    ``enforce_html`` replaced the first store ``<a>`` with its inner HTML followed
    by the note, so that inner HTML is the run of text and complete inline
    elements directly before the note. Returns ``(start, inner)``; ``inner`` is
    empty when nothing anchor-like precedes the note (the note was appended).
    """
    prefix = source[:note_start]
    stack: list[str] = []
    start = 0
    tags = list(_TAG.finditer(prefix))
    for tag in reversed(tags):
        closing, name, self_closing = tag[1], tag[2].lower(), tag[3]
        if name not in _INLINE_TAGS:
            start = tag.end()
            break
        if self_closing or name in {"img", "br", "wbr"}:
            continue
        if closing:
            stack.append(name)
        elif stack and stack[-1] == name:
            stack.pop()
        else:
            start = tag.end()
            break
    if stack:
        return note_start, ""
    fragment = prefix[start:]
    inner = fragment.strip()
    if not html.unescape(re.sub(r"<[^>]+>", "", inner)).strip():
        return note_start, ""
    return start + fragment.index(inner), inner
