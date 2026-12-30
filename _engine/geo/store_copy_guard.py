"""Store-copy guard for an App whose store text is being resubmitted.

Pages are built from data/<app>_full.json, which mirrors the live App Store
text. While a resubmission is pending, the guard file holds a filtered copy
of the description, keywords, subtitle and name for each locale, together with the
recorded old value of each field (the description by SHA-256). Each field
is replaced only while its data value still equals that old value, so each
one retires on its own once its store text is updated and synced into data/. A missing or unreadable guard file changes nothing.

promotionalText works like keywords/subtitle (exact old value). A locale row with
"while_duo_claim_paused": true applies only while aso/duo/claim_lines.json top-level
status starts with 暫停 (paused iPhone Duo claim, 11-21 coordinator item 53), or while the
App is append-blocked (claim_lines.json append_blocked_apps, 2026-12-22 19:07 ruling, card 1).

An append-blocked App also never gains the full-screen sentence through drifted store
text: when a locale's promotionalText changed so that no exact row matches, the known
claim sentences are removed from it. A row with "existing_claim_kept": true is a locale
whose published pages already carried the sentence before the ruling; it keeps the store
text (the ruling keeps existing sentences and does not take them down).

Fields listed in a row's "always_fields" apply whether or not the claim is paused
(each still only while its data value equals the recorded old value): used for a
store line that duo_claim_rules.md section 8 blocks on the guide site until the
store text itself changes (12-01 coordinator ruling 2026-12-01_0107_extra 二之4②).
"""
import hashlib
import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD_PATH = os.path.join(HERE, "data", "store_copy_guard.json")
CLAIM_LINES_PATH = os.path.join(HERE, os.pardir, "aso", "duo", "claim_lines.json")
DUO_LIST_PATH = os.path.join(HERE, os.pardir, "aso", "duo", "duo_list.py")
DUO_WALLPAPER_KEY = "duowallpaperstudio"
CLAIM_FIELDS = ("promo_line_long", "promo_line", "description_block", "social_line")


def _sha256(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def load_guard(path=None):
    path = GUARD_PATH if path is None else path
    try:
        with open(path, encoding="utf-8") as f:
            document = json.load(f)
    except (OSError, ValueError):
        return {}
    apps = document.get("apps") if isinstance(document, dict) else None
    return apps if isinstance(apps, dict) else {}


def duo_claim_paused(path=None):
    """True while claim_lines.json top-level status starts with 暫停; unreadable = not paused."""
    path = CLAIM_LINES_PATH if path is None else path
    try:
        with open(path, encoding="utf-8") as f:
            document = json.load(f)
    except (OSError, ValueError):
        return False
    status = document.get("status") if isinstance(document, dict) else None
    return str(status or "").strip().startswith("暫停")


def append_blocked(key, claim_lines_path=None):
    """Shared per-App judgement (duo_list.append_blocked); if it cannot be read, the Duo wallpaper App is blocked."""
    path = CLAIM_LINES_PATH if claim_lines_path is None else claim_lines_path
    try:
        spec = importlib.util.spec_from_file_location("duo_list_for_store_copy_guard", DUO_LIST_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.append_blocked_at(path, key)
    except Exception:  # noqa: BLE001 - no judgement means no claim for this App; other Apps are unchanged
        return key == DUO_WALLPAPER_KEY


def _claim_sentences(locale, row, claim_lines_path=None):
    """Known claim sentences for a locale: claim_lines.json plus the prefix the guard row removes."""
    path = CLAIM_LINES_PATH if claim_lines_path is None else claim_lines_path
    found = []
    try:
        with open(path, encoding="utf-8") as f:
            document = json.load(f)
    except (OSError, ValueError):
        document = None
    for field in CLAIM_FIELDS:
        lines = document.get(field) if isinstance(document, dict) else None
        found.append(lines.get(locale) if isinstance(lines, dict) else None)
    old, new = row.get("old_promotionalText"), row.get("promotionalText")
    if isinstance(old, str) and isinstance(new, str) and new and old.endswith(new):
        found.append(old[: -len(new)])
    return sorted({s.strip() for s in found if isinstance(s, str) and s.strip()}, key=len, reverse=True)


def _without_claim(text, sentences):
    for sentence in sentences:
        if sentence in text:
            head, _, tail = text.partition(sentence)
            text = (head.rstrip() + " " + tail.lstrip()).strip() if head.strip() else tail.strip()
    return text


def _stat(path):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (path, stat.st_mtime_ns, stat.st_size)


def guard_signature(path=None):
    path = GUARD_PATH if path is None else path
    stat = _stat(path)
    if stat is None:
        return None
    return (*stat, _stat(CLAIM_LINES_PATH), _stat(DUO_LIST_PATH))


FIELDS = ("description", "keywords", "subtitle", "promotionalText", "name")


def guarded_locales(key, values, path=None, claim_lines_path=None):
    """Return values with each guarded field applied while it is still old.

    Description, keywords and subtitle are checked separately: each one is
    replaced only while its current value still equals the recorded old value
    (the description by SHA-256), so each field retires on its own once the
    store copy for that field is updated.
    """
    rows = load_guard(path).get(key)
    blocked = append_blocked(key, claim_lines_path)
    if not isinstance(rows, dict):
        if not blocked:
            return values
        rows = {}
    result = dict(values)
    paused = True if blocked else None
    for locale, row in rows.items():
        current = values.get(locale)
        if not isinstance(current, dict) or not isinstance(row, dict):
            continue
        fields = FIELDS
        if row.get("while_duo_claim_paused"):
            if paused is None:
                paused = duo_claim_paused(claim_lines_path)
            if not paused:
                always = row.get("always_fields")
                always = always if isinstance(always, list) else []
                fields = tuple(field for field in FIELDS if field in always)
                if not fields:
                    continue
        if row.get("existing_claim_kept") is True:
            continue  # published pages already carry the sentence; the ruling keeps it even when the store text is the old exact value
        updated = dict(current)
        if "description" in fields and "description" in row and _sha256(
            current.get("description", "")
        ) == row.get("old_sha256"):
            updated["description"] = row["description"]
        for field in ("keywords", "subtitle", "promotionalText", "name"):
            if field in fields and field in row and current.get(field) == row.get(f"old_{field}"):
                updated[field] = row[field]
        if updated != current:
            result[locale] = updated
    if blocked:
        _strip_claims(rows, result, claim_lines_path)
    return result


def _strip_claims(rows, result, claim_lines_path):
    for locale, current in result.items():
        row = rows.get(locale)
        row = row if isinstance(row, dict) else {}
        text = current.get("promotionalText") if isinstance(current, dict) else None
        if not isinstance(text, str) or row.get("existing_claim_kept") is True:
            continue
        clean = _without_claim(text, _claim_sentences(locale, row, claim_lines_path))
        if clean != text:
            # Generators need a non-empty value; the subtitle carries no claim.
            result[locale] = {**current, "promotionalText": clean or current.get("subtitle") or ""}
