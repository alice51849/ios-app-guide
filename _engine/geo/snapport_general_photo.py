#!/usr/bin/env python3
"""Snapport 付費版(id6780575828)改成一般照片裁切與列印後,全站收尾。

1.2.7 起付費版拿掉證件尺寸、臉部對位與檢查清單,站上不可再把它和證件照放在一起。
文案正本是 ``data/store_copy_guard.json`` 的 snapport 列(50 語名稱、副標、描述、關鍵字、
推廣文字);介紹頁、主題頁、故事頁、決策頁、目錄、動態摘要都由產生器從那裡取字。
這支處理產生器不會重寫的部分,在 Guide ``pages.yml`` 部署前、``snapport_doc_gate`` 之前跑,
只改部署產物,所以每日重建寫回舊字也不會上線:

* ``<語系>/guides/snapport.html``:整頁內文換成新文案。
* 自家頁(介紹、主題、故事、決策):拿掉連到證件照文章的清單項。
* 證件照文章:文章留著,拿掉付費版的連結、按鈕、橫幅與名稱。
* 其他還連到付費版的頁:同一條目裡的證件字句換成新文案;整頁若仍有證件字,
  就把付費版的連結與名稱拿掉。
* ``check``:連到付費版的檔不可再有證件字;有就回傳 1。

本檔是 00_GrowthEngine geo/ 的正本,Guide ``_engine/geo/`` 逐 byte 鏡像。
"""
from __future__ import annotations

import argparse
import contextlib
import html
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

import snapport_doc_gate as gate
from store_copy_guard import load_guard

APP_ID, PACKAGE = "6780575828", "com.snapport.app"
LITE_RE = re.compile(r"snapport[\s_-]*lite", re.I)
NAME_RE = re.compile(r"snapport(?![\s_-]*lite)", re.I)
REF_RE = re.compile(r"(?<!\d)6780575828(?!\d)|com\.snapport\.app(?![\w.])")
STORE_RE = re.compile(
    r"(?:https?://)?(?:apps\.apple\.com/[^\"'\s<>]*id6780575828(?!\d)"
    r"|play\.google\.com/store/apps/details\?id=com\.snapport\.app(?![\w.]))[^\"'\s<>]*")
NEUTRAL = "iPhone App"
SITE = "https://open.cait518.cc/ios-app-guide"
SKIP_DIRS = ("_engine", ".git", ".github", "node_modules")
TEXT_SUFFIXES = (".html", ".json", ".jsonld", ".jsonl", ".xml", ".csv", ".md", ".txt", ".svg")
# 臉部對位與舊尺寸也不再有;gate 的詞表只管證件詞。
_EXTRA_RE = re.compile(
    r"face[- ]?(?:align\w*|detect\w*|guide\w*)|head[- ]?top|eye[- ]?line|chin guide|"
    r"(?<![0-9])(?:2\s*[x×*]\s*2|3\s*[x×]\s*4|35\s*[x×]\s*45|45\s*[x×]\s*35|33\s*[x×]\s*48|"
    r"50\s*[x×]\s*70|51\s*[x×]\s*51)(?![0-9])", re.I)
_EYES_RE = re.compile(r"\b[Oo]či\b")
_URL_RE = re.compile(r"(?:https?://|/ios-app-guide/)[^\s\"'<>)\\]+|[\w./-]+\.(?:html|svg|jpg|png|json|xml|md)\b")


def intent(text: str) -> bool:
    """證件、臉部對位或舊尺寸字樣;網址不算(文章檔名不改)。"""
    text = _URL_RE.sub(" ", _EYES_RE.sub("", unicodedata.normalize("NFC", html.unescape(text))))
    return bool(_EXTRA_RE.search(text)) or gate.has_intent(text)


def copy_rows() -> dict:
    return load_guard().get("snapport") or {}


_BASE = {"en": "en-US", "zh": "zh-Hant", "pt": "pt-BR", "es": "es-ES", "fr": "fr-FR"}


def row_for(relative: str, source: str, rows: dict) -> dict | None:
    """這一頁語言的新文案;沒有這個語言就回 None(不拿別的語言頂替)。"""
    for part in relative.split("/"):
        stem = part.rsplit(".", 1)[0]
        if stem in rows:
            return rows[stem]
    found = re.search(r'<html[^>]*\blang="([^"]+)"|xml:lang="([^"]+)"|"language":\s*"([^"]+)"', source[:4000])
    lang = next((g for g in found.groups() if g), "") if found else "en"
    if lang in rows:
        return rows[lang]
    base = lang.split("-")[0]
    if base in _BASE:
        return rows.get(_BASE[base]) if (base != "zh" or lang in ("zh", "zh-TW", "zh-HK")) else rows.get("zh-Hans")
    return next((rows[k] for k in rows if k.split("-")[0] == base), None)


def bullets(row: dict) -> list[str]:
    out = []
    for line in row["description"].split("\n"):
        found = re.match(r"\s*[•・\-]\s*(.+)", line)
        if found:
            out.append(found.group(1).strip())
    return out


def intro(row: dict) -> str:
    return row["description"].split("\n\n")[0].strip()


@contextlib.contextmanager
def paid_only():
    """借用 snapport_doc_gate 的切除邏輯,但只認付費版、不碰 Snapport Lite。"""
    saved = gate.STORE_RE, gate._APP_REF_RE, gate._NAME_RE
    gate.STORE_RE, gate._APP_REF_RE, gate._NAME_RE = STORE_RE, REF_RE, NAME_RE
    try:
        yield
    finally:
        gate.STORE_RE, gate._APP_REF_RE, gate._NAME_RE = saved


# ---------------------------------------------------------------- 結構化資料

_NAME_KEYS = frozenset("name title app_name appName headline alternateName caption app".split())


def _own_strings(value) -> str:
    """這個物件自己的字串與識別欄(identifier、offers、潛在動作),不含子項目的其他 App。"""
    return " ".join(v for v in value.values() if isinstance(v, str))


def _is_entry(value: dict) -> bool:
    text = json.dumps(value, ensure_ascii=False)
    if not (REF_RE.search(text) or NAME_RE.search(_own_strings(value))):
        return False
    ids = set(re.findall(r"(?:/id|\")(\d{9,10})(?!\d)", text))
    return ids <= {APP_ID} and not LITE_RE.search(text)


def fix_json(value, row: dict | None, inside: bool = False, key: str = ""):
    if isinstance(value, dict):
        inside = inside or _is_entry(value)
        out = {}
        for name, item in value.items():
            fixed = fix_json(item, row, inside, name)
            if fixed is not None:
                out[name] = fixed
        return out
    if isinstance(value, list):
        kept = [fix_json(item, row, inside, key) for item in value]
        kept = [item for item in kept if item is not None]
        if inside and kept != value:
            seen, unique = set(), []
            for item in kept:
                mark = json.dumps(item, ensure_ascii=False, sort_keys=True)
                if mark not in seen:
                    seen.add(mark)
                    unique.append(item)
            return unique
        return kept
    if isinstance(value, str) and inside and not re.fullmatch(r"\S*(?:://|/)\S*", value) and intent(value):
        if row is None:
            return "Snapport" if key in _NAME_KEYS else None
        return row["name"] if key in _NAME_KEYS else row["promotionalText"]
    return value


# ---------------------------------------------------------------- HTML

_LD_RE = re.compile(r'(<script\b[^>]*type="application/(?:ld\+)?json"[^>]*>)(.*?)(</script>)', re.S)


def _fix_ld(source: str, row: dict | None, whole: bool = False) -> str:
    def replace(match):
        body = match.group(2)
        if not whole and not (REF_RE.search(body) or NAME_RE.search(body)):
            return match.group(0)
        try:
            data = json.loads(body)
        except ValueError:
            return match.group(0)
        fixed = fix_json(data, row, whole)
        if fixed == data:
            return match.group(0)
        pretty = "\n" in body.strip()
        text = json.dumps(fixed, ensure_ascii=False, indent=2 if pretty else None,
                          separators=None if pretty else (",", ":")).replace("</", "<\\/")
        return match.group(1) + ("\n" + text + "\n" if pretty else text) + match.group(3)
    return _LD_RE.sub(replace, source)


_ENTRY_TAGS = frozenset("li p tr td article section div details figure dd dt h2 h3 h4 blockquote a span".split())


def _visible(text: str) -> str:
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.S)
    return re.sub(r"<[^>]+>", " ", text)


def _fix_entries(source: str, row: dict | None, whole: bool = False) -> str:
    """最小的付費版條目裡,帶證件字的文字節點換成新文案(第一個換描述,其餘拿掉)。"""
    edits: list[tuple[int, int, str]] = []

    def mentions(slice_: str) -> bool:
        return bool(REF_RE.search(slice_) or NAME_RE.search(_visible(slice_)))

    def alone(slice_: str) -> bool:
        ids = set(re.findall(r"/id(\d{9,10})(?!\d)", slice_))
        packages = set(re.findall(r"details\?id=([\w.]+)", slice_))
        return ids <= {APP_ID} and packages <= {PACKAGE} and not LITE_RE.search(slice_)

    def visit(node):
        slice_ = source[node.start:node.end]
        if node.tag in ("script", "style") or not mentions(slice_):
            return
        if node.tag in _ENTRY_TAGS and alone(slice_):
            if intent(_visible(slice_)):
                rewrite(node)
            return
        for child in node.children:
            visit(child)

    def rewrite(node):
        used = False
        for match in re.finditer(r">([^<]+)<", source[node.start:node.end]):
            text = match.group(1)
            if not text.strip() or not intent(text):
                continue
            start = node.start + match.start(1)
            before = source[node.start:start]
            if before.rfind("<script") > before.rfind("</script") or before.rfind("<style") > before.rfind("</style"):
                continue
            named = (NAME_RE.search(text) and len(text) < 90
                     or re.search(r"<(?:title|h1|h2|h3|strong|figcaption)\b[^>]*>$", before))
            linked = before.rfind("<a ") > before.rfind("</a")
            if named or linked:
                new = html.escape(row["name"]) if row else "Snapport"
            elif row and not used:
                new, used = html.escape(row["promotionalText"]), True
            else:
                new = ""
            edits.append((start, start + len(text), new))

    root = gate._Tree(source).root
    if whole:
        rewrite(root)
    else:
        visit(root)
    out, last = [], 0
    for start, end, new in sorted(edits):
        if start < last:
            continue
        out += [source[last:start], new]
        last = end
    return "".join(out) + source[last:]


def _fix_attributes(source: str, row: dict | None, whole: bool = False) -> str:
    """付費版標籤上的替代文字與說明(alt、title、aria-label、meta)。"""
    whole_page = whole

    def tag(match):
        whole = match.group(0)
        if not whole_page and not (REF_RE.search(whole) or NAME_RE.search(whole)) or LITE_RE.search(whole):
            return whole
        long = re.search(r'(?:name|property)="[^"]*description"', whole)
        new = html.escape(row["promotionalText"] if long else row["name"]) if row else "Snapport"
        return re.sub(r'\b(alt|title|aria-label|content|data-title)="([^"]*)"',
                      lambda m: f'{m.group(1)}="{new}"'
                      if intent(m.group(2)) and "://" not in m.group(2) else m.group(0), whole)
    return re.sub(r"<(?:a|img|link|meta|figure|section|div)\b[^>]*>", tag, source)


def fix_guide(source: str, row: dict) -> str:
    """選購指南頁:標題、分享資訊、結構化資料、導言與條列整個換掉,連結與版面不動。"""
    title = row["name"]
    lead = row["promotionalText"]
    esc = html.escape
    source = re.sub(r"(<title>).*?(</title>)", lambda m: m.group(1) + esc(title) + m.group(2), source, count=1, flags=re.S)
    source = re.sub(r"(<h1[^>]*>).*?(</h1>)", lambda m: m.group(1) + esc(title) + m.group(2), source, count=1, flags=re.S)
    for name in ('name="description"', 'property="og:description"', 'name="twitter:description"'):
        source = re.sub(rf'(<meta {name} content=")[^"]*', lambda m: m.group(1) + esc(lead), source)
    for name in ('property="og:title"', 'name="twitter:title"'):
        source = re.sub(rf'(<meta {name} content=")[^"]*', lambda m: m.group(1) + esc(title), source)
    source = re.sub(r'(<link rel="alternate" type="application/json\+oembed"[^>]* title=")[^"]*',
                    lambda m: m.group(1) + esc(title), source)

    def ld(match):
        data = json.loads(match.group(2))
        for node in gate_nodes(data):
            if node.get("@type") == "MobileApplication" and REF_RE.search(json.dumps(node)):
                node["description"] = lead
                if "featureList" in node:
                    node["featureList"] = bullets(row)
            elif node.get("@type") == "WebPage":
                node.update({k: v for k, v in (("name", title), ("description", lead)) if k in node})
        return match.group(1) + "\n" + json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/") + "\n" + match.group(3)
    source = _LD_RE.sub(lambda m: ld(m) if REF_RE.search(m.group(2)) or '"WebPage"' in m.group(2) else m.group(0), source)
    head, body = source.split("</h1>", 1)
    body, count = re.subn(r"<p>(?:(?!</p>).)*</p>", lambda m: f"<p>{esc(intro(row))}</p>", body, count=1, flags=re.S)
    items = "".join(f"\n    <li>{esc(b)}</li>" for b in bullets(row))
    body, listed = re.subn(r"<ul>.*?</ul>", lambda m: f"<ul>{items}\n  </ul>", body, count=1, flags=re.S)
    # 「Recommended: Snapport」下面那段是證件規定聲明,換成一次買斷說明。
    once = next((p.split("\n", 1)[1] for p in row["description"].split("\n\n")
                 if "\n" in p and not re.search(r"\n\s*[•・\-]", p)), lead)
    body, noted = re.subn(r"(<h2>[^<]*Snapport[^<]*</h2>\s*)<p>(?:(?!</p>|<a ).)*</p>",
                          lambda m: m.group(1) + f"<p>{esc(once)}</p>", body, count=1, flags=re.S)
    if not (count and listed and noted):
        raise ValueError("guide layout changed")
    body = re.sub(r"(</a>)\s*— [^<]*(</p>)", r"\1\2", body)
    return head + "</h1>" + body


def gate_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from gate_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from gate_nodes(child)


def neutral_article(source: str) -> str:
    """證件照文章:付費版名稱換成泛稱,網址、檔名與 Snapport Lite 不動。"""
    def words(text):
        return NAME_RE.sub(NEUTRAL, text)
    out, last = [], 0
    for match in re.finditer(r"<!--.*?-->|<style\b.*?</style>|<[^>]+>", source, re.S):
        out.append(words(source[last:match.start()]) if not _in_script(out) else source[last:match.start()])
        tag = match.group(0)
        if re.match(r"<(?:meta|img|a|link|section|figure)\b", tag):
            tag = re.sub(r'\b(content|alt|title|aria-label)="([^"]*)"',
                         lambda m: m.group(0) if "/" in m.group(2) else f'{m.group(1)}="{words(m.group(2))}"', tag)
        out.append(re.sub(r'\s+data-app-(?:store-id="6780575828"|key="snapport")', "", tag))
        last = match.end()
    result = "".join(out) + source[last:]

    def ld(match):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)

        def walk(value):
            if isinstance(value, dict):
                return {k: walk(v) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v) for v in value]
            return words(value) if isinstance(value, str) and not re.fullmatch(r"\S*/\S*", value) else value
        fixed = walk(data)
        if fixed == data:
            return match.group(0)
        return match.group(1) + json.dumps(fixed, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match.group(3)
    return _LD_RE.sub(ld, result)


def _in_script(parts: list[str]) -> bool:
    return bool(parts) and parts[-1].startswith("<script")


# ---------------------------------------------------------------- 純文字格式

def fix_lines(source: str, row: dict | None) -> str:
    """Markdown／llms 清單:同一行提到付費版又帶證件字,就只留名稱、連結與新文案。"""
    out, own = [], False
    for line in source.split("\n"):
        if re.match(r"#{1,4} ", line):
            own = bool(NAME_RE.search(line)) and not LITE_RE.search(line)
        mine = (REF_RE.search(line) or NAME_RE.search(_URL_RE.sub(" ", line)) or own) and not LITE_RE.search(line)
        if not mine or not intent(line):
            out.append(line)
            continue
        name = row["name"] if row else "Snapport"
        line = re.sub(r"\[([^\]]*)\]\(", lambda m: f"[{name}](" if intent(m.group(1)) else m.group(0), line)
        if intent(line):
            parts = re.split(r"(\s—\s|\):\s|\s\|\s|(?<=[.。!?])\s+)", line)
            used, kept = False, []
            for part in parts:
                if not intent(part):
                    kept.append(part)
                elif re.match(r"\W*(?:Q:|#|\*\*)", part) or (NAME_RE.search(part) and len(part) < 60):
                    kept.append(re.match(r"\W*(?:Q:\s*)?", part).group(0) + name)
                elif row and not used:
                    kept.append(row["promotionalText"])
                    used = True
                else:
                    kept.append("")
            line = "".join(kept).rstrip()
        if not intent(line):
            out.append(line)
    return "\n".join(out)


def fix_xml(source: str, row: dict | None) -> str:
    def block(match):
        whole = match.group(0)
        if not (REF_RE.search(whole) or NAME_RE.search(_URL_RE.sub(" ", whole))) or LITE_RE.search(whole) or not intent(whole):
            return whole

        def leaf(m):
            if not intent(m.group(3)):
                return m.group(0)
            if row is None:
                new = "Snapport"
            else:
                new = row["name"] if re.search(r"title|name|caption", m.group(1), re.I) else row["promotionalText"]
            return f"<{m.group(1)}{m.group(2)}>{html.escape(new)}</{m.group(1)}>"
        return re.sub(r"<([\w:]+)([^<>]*)>([^<]*)</\1>", leaf, whole)
    return re.sub(r"<(item|entry|url|image:image)\b.*?</\1>", block, source, flags=re.S)


def fix_csv(source: str, row: dict | None, rows: dict) -> str:
    import csv
    import io
    table = list(csv.reader(io.StringIO(source, newline="")))
    if not table:
        return source
    head, changed = table[0], False
    for line in table[1:]:
        text = " ".join(line)
        if not (REF_RE.search(text) or NAME_RE.search(_URL_RE.sub(" ", text))) or LITE_RE.search(text) or not intent(text):
            continue
        mine = next((rows[cell] for cell in line if cell in rows), row)
        for index, cell in enumerate(line):
            if "://" not in cell and intent(cell):
                name = index < len(head) and re.search(r"name|title", head[index], re.I)
                line[index] = (mine["name"] if name else mine["promotionalText"]) if mine else "Snapport"
                changed = True
    if not changed:
        return source
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\r\n" if "\r\n" in source else "\n").writerows(table)
    return out.getvalue()


# ---------------------------------------------------------------- 逐檔

def mentions_paid(source: str) -> bool:
    return bool(REF_RE.search(source) or NAME_RE.search(source))


def is_article(relative: str, source: str) -> bool:
    """證件照文章:檔名、標題、h1 或描述就是證件意圖,或主題是「付費版評測／比較」。"""
    name = relative.rsplit("/", 1)[-1]
    if name == "snapport.html" or "/decide/snapport/" in relative or relative.startswith("apps/snapport/"):
        return False
    if NAME_RE.search(name):
        return True
    head = [name[:-5].replace("-", " ")]
    for pattern in (r"<title>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>", r'<meta name="description" content="([^"]*)"'):
        found = re.search(pattern, source, re.S)
        if found:
            head.append(re.sub(r"<[^>]+>", "", found.group(1)))
    return intent(" \n ".join(head))


def page_text(source: str) -> str:
    """讀者與搜尋看得到的字:內文、標題、meta、替代文字、結構化資料。"""
    source = re.sub(r"<style\b.*?</style>|<!--.*?-->", " ", source, flags=re.S)
    attrs = " \n ".join(re.findall(r'\b(?:content|alt|title|aria-label)="([^"]*)"', source))
    data = " \n ".join(m.group(2) for m in _LD_RE.finditer(source))
    return _visible(source) + " \n " + attrs + " \n " + data


def own_page(relative: str) -> bool:
    return (relative.rsplit("/", 1)[-1] == "snapport.html" or "/decide/snapport/" in "/" + relative
            or relative.startswith("apps/snapport/"))


def _descend(node):
    yield node
    for child in node.children:
        yield from _descend(child)


def drop_article_links(source: str) -> str:
    """自家頁的清單項、連結:連到證件照文章就整項拿掉,空了的清單與小標一起拿。"""
    edits: list[tuple[int, int]] = []

    def doc_link(node) -> bool:
        href = node.attrs.get("href", "")
        if node.tag != "a" or "apps.apple" in href or "play.google" in href:
            return False
        return gate.has_intent(re.sub(r"[-_/.]", " ", re.sub(r"^https?://[^/]+", "", href)))

    def visit(node):
        if node.tag in ("script", "style", "head"):
            return
        slice_ = source[node.start:node.end]
        if node.tag in ("li", "a") and not REF_RE.search(slice_) and (
                any(doc_link(n) for n in _descend(node)) or intent(_visible(slice_))):
            edits.append((node.start, node.end))
            return
        for child in node.children:
            visit(child)

    visit(gate._Tree(source).root)
    out, last = [], 0
    for start, end in sorted(edits):
        out.append(source[last:start])
        last = end
    result = "".join(out) + source[last:]
    if edits:
        previous = None
        while previous != result:
            previous = result
            result = gate._EMPTY_RE.sub("", gate._ORPHAN_RE.sub("", result))
            result = re.sub(r"<h2(?:\s[^>]*)?>[^<]*</h2>\s*(?=</main>)", "", result)
    return result


def fix_html(relative: str, source: str, rows: dict) -> tuple[str, str]:
    row = row_for(relative, source, rows)
    if relative.endswith("guides/snapport.html"):
        if row is None:
            return source, ""
        result = fix_guide(source, row)
        return _fix_attributes(_fix_ld(result, row, True), row, True), "指南頁"
    if is_article(relative, source):
        with paid_only():
            result = gate.clean_html(unlink_own_pages(drop_cards(_OLD_FEATURES_RE.sub("", source))), relative)
        return neutral_article(drop_app_data(result)), "文章"
    original = source
    if own_page(relative):
        source = drop_article_links(source)
        if row and "hubs/" in relative:
            # 主題頁的問答清單全是證件照文章;拿掉後改連介紹頁(那裡有這款的常見問題),不留空卡片。
            guide = re.sub(r"hubs/snapport\.html$", "snapport.html", f"{SITE}/{relative}")
            if relative == "hubs/snapport.html":
                guide = f"{SITE}/en-US/snapport.html"
            source = re.sub(r'(<div class="ll">)\s*(</div>)', lambda m: (
                f'{m.group(1)}<a href="{guide}">{html.escape(row["name"])}</a>{m.group(2)}'), source, count=1)
    if not intent(page_text(source)):
        return source, "自家頁" if source != original else ""
    whole = own_page(relative)
    result = _fix_attributes(_fix_entries(_fix_ld(source, row, whole), row, whole), row, whole)
    if not whole and not is_directory(relative, source) and intent(page_text(result)):
        with paid_only():
            dropped = gate.clean_html(result, "general/" + relative.replace("snapport", "app"))
        return neutral_article(drop_app_data(dropped)), "拿掉付費版"
    return result, "自家頁" if whole else "換字" if result != original else ""


_CARD_TAGS = frozenset(("li", "tr", "div", "section", "article", "figure"))


_OWN_HREF = (r'<a\b[^>]*\bhref="[^"]*(?:/snapport\.html|/decide/snapport/|(?:^|/|")apps/snapport/)[^"]*"[^>]*>')


def unlink_own_pages(source: str) -> str:
    """文章裡連到付費版自家頁的站內連結:單獨成項整項拿掉,夾在句中只留字,只寫名稱的整個拿掉。"""
    source = re.sub(rf"<li\b[^>]*>\s*{_OWN_HREF}(?:(?!</li>).)*</li>", "", source, flags=re.S)
    return re.sub(rf"{_OWN_HREF}(.*?)</a>",
                  lambda m: "" if NAME_RE.search(_visible(m.group(1))) else m.group(1), source, flags=re.S)


# 手寫文章裡描述付費版舊功能(臉部導引、換背景)的段落:沒有 App 名稱,上面幾步抓不到。
_OLD_FEATURES_RE = re.compile(
    r"<h2>What the paid download includes</h2>\s*<p>One purchase includes size templates(?:(?!</p>).)*</p>", re.S)


def drop_cards(source: str) -> str:
    """文章裡推薦付費版的整張卡片(小標、說明、按鈕在同一個容器)整張拿掉,不留沒頭沒尾的說明。"""
    edits: list[tuple[int, int]] = []

    def visit(node):
        slice_ = source[node.start:node.end]
        if node.tag in ("script", "style", "head") or not REF_RE.search(slice_):
            return
        ids = set(re.findall(r"/id(\d{9,10})(?!\d)", slice_))
        if (node.tag in _CARD_TAGS and ids == {APP_ID} and "<h1" not in slice_ and not LITE_RE.search(slice_)
                and re.search(r"<(?:h[2-4]|strong|b)\b[^>]*>[^<]*[Ss]napport", slice_)
                and len(_visible(slice_)) < 900 and len(slice_) * 2 < len(source)):
            edits.append((node.start, node.end))
            return
        for child in node.children:
            visit(child)

    visit(gate._Tree(source).root)
    out, last = [], 0
    for start, end in sorted(edits):
        out.append(source[last:start])
        last = end
    return "".join(out) + source[last:]


def drop_app_data(source: str) -> str:
    """沒有上架的市場沒有商店連結,結構化資料只剩 App 編號:付費版的 App 物件整個拿掉。"""
    def paid(value) -> bool:
        return isinstance(value, dict) and bool(REF_RE.search(" ".join((
            str(value.get("@id", "")), json.dumps(value.get("identifier", "")), str(value.get("app_store_id", ""))))))

    def walk(value):
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items() if not paid(v)}
        if isinstance(value, list):
            return [walk(v) for v in value if not paid(v)]
        return value

    def script(match):
        if not REF_RE.search(match.group(2)):
            return match.group(0)
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        if paid(data):
            return ""
        return (match.group(1) + json.dumps(walk(data), ensure_ascii=False, separators=(",", ":"))
                .replace("</", "<\\/") + match.group(3))
    return _LD_RE.sub(script, source)


def is_directory(relative: str, source: str) -> bool:
    """全款並列的目錄頁:只看付費版自己的條目,別款(例如履歷、Snapport Lite)的字不算。
    只列幾款的索引、比較頁不算目錄:那裡還有證件照文章的連結,就把付費版拿掉。"""
    return len(set(re.findall(r"apps\.apple\.com/[^\"'\s<>]*id(\d{9,10})", source))) >= DIRECTORY_MIN_APPS


DIRECTORY_MIN_APPS = 20


def entry_text(source: str) -> list[str]:
    """目錄頁裡付費版自己的條目(可見文字與結構化資料)。"""
    found: list[str] = []

    def visit(node):
        slice_ = source[node.start:node.end]
        if node.tag in ("script", "style") or not (REF_RE.search(slice_) or NAME_RE.search(_visible(slice_))):
            return
        ids = set(re.findall(r"/id(\d{9,10})(?!\d)", slice_))
        if node.tag in _ENTRY_TAGS and ids <= {APP_ID} and not LITE_RE.search(slice_):
            found.append(_visible(slice_))
            return
        for child in node.children:
            visit(child)

    visit(gate._Tree(source).root)
    for match in _LD_RE.finditer(source):
        with contextlib.suppress(ValueError):
            found += [json.dumps(n, ensure_ascii=False) for n in gate_nodes(json.loads(match.group(2))) if _is_entry(n)]
    return found


_LINE_FIELDS = ("name", "subtitle", "promotionalText")


def swap_old_copy(source: str, row: dict | None, rows: dict, article: bool = False, markup: bool = False) -> str:
    """付費版舊的名稱、副標、推廣文字逐字換成新的。副標常只寫「學生證照片」這類詞表沒有的字,要靠逐字比對。
    文章裡舊名稱只留 App 名(後面再換成泛稱),副標與推廣文字不換成新文案。"""
    def quoted(text):
        return json.dumps(text, ensure_ascii=False)[1:-1]

    pairs = []
    for mine in filter(None, (row, rows.get("en-US"))):
        for field in _LINE_FIELDS:
            old = mine.get("old_" + field) or ""
            if len(old) >= 8 and not (article and field != "name"):
                pairs.append((old, "Snapport" if article else mine[field]))
    if not any(form(old) in source for old, _ in pairs for form in (str, html.escape, quoted)):
        return source
    parts = re.split(r"(<script\b.*?</script>)", source, flags=re.S) if markup else [source]
    for index, part in enumerate(parts):
        forms = (html.escape,) if markup and not part.startswith("<script") else (quoted, str)
        for old, new in pairs:
            for form in forms:
                part = part.replace(form(old), form(new))
        parts[index] = part
    return "".join(parts)


def fix_file(relative: str, source: str, rows: dict) -> tuple[str, str]:
    row = row_for(relative, source, rows)
    if relative.endswith(".html"):
        swapped = swap_old_copy(source, row, rows, is_article(relative, source) and not own_page(relative),
                                markup=True)
        result, kind = fix_html(relative, swapped, rows)
        return result, kind or ("換字" if result != source else "")
    original, source = source, swap_old_copy(source, row, rows)
    if relative.endswith((".json", ".jsonld")):
        data = json.loads(source)
        fixed = fix_json(data, row)
        if fixed == data:
            return source, "換字" if source != original else ""
        indent = re.match(r"[\[{]\n( +)", source)
        text = json.dumps(fixed, ensure_ascii=False, indent=len(indent.group(1)) if indent else None,
                          separators=None if indent or '": ' in source[:400] else (",", ":"))
        return text + ("\n" if source.endswith("\n") else ""), "換字"
    if relative.endswith(".jsonl"):
        lines = []
        for line in source.split("\n"):
            if line.strip() and mentions_paid(line) and intent(line):
                data = json.loads(line)
                mine = rows.get(str(data.get("locale") or data.get("language") or ""), row)
                line = json.dumps(fix_json(data, mine), ensure_ascii=False,
                                  separators=None if '": ' in line[:200] else (",", ":"))
            lines.append(line)
        result = "\n".join(lines)
    elif relative.endswith(".csv"):
        result = fix_csv(source, row, rows)
    elif relative.endswith((".md", ".txt")):
        result = fix_lines(source, row)
    elif relative.endswith(".xml"):
        result = fix_xml(source, row)
    else:
        result = source
    return result, "換字" if result != original else ""


def walk(pages: Path):
    for directory, subdirs, files in os.walk(pages):
        subdirs[:] = sorted(d for d in subdirs if d not in SKIP_DIRS)
        for name in sorted(files):
            path = Path(directory) / name
            if name.endswith(TEXT_SUFFIXES) and not name.startswith(".") and not path.is_symlink():
                yield path


def leftovers(relative: str, source: str) -> str:
    """連到付費版又帶證件字的那一句;沒有就回空字串。清單類檔案只看付費版自己的條目。"""
    if not REF_RE.search(source):
        return ""
    if relative.endswith(".html"):
        chunks = entry_text(source) if is_directory(relative, source) and not own_page(relative) else [page_text(source)]
    elif relative.endswith((".json", ".jsonld")):
        chunks = [json.dumps(n, ensure_ascii=False) for n in gate_nodes(json.loads(source)) if _is_entry(n)]
    elif relative.endswith(".xml"):
        chunks = [m.group(0) for m in re.finditer(r"<(item|entry|url)\b.*?</\1>", source, re.S)
                  if REF_RE.search(m.group(0)) and not LITE_RE.search(m.group(0))]
    elif relative.endswith(".svg"):
        chunks = [source]
    else:
        chunks = [line for line in source.split("\n") if REF_RE.search(line) and not LITE_RE.search(line)]
    for chunk in chunks:
        if intent(chunk):
            clean = re.sub(r"\s+", " ", _URL_RE.sub(" ", chunk))
            for piece in re.split(r"(?<=[.。!?\n])\s|\"", clean):
                if intent(piece):
                    return piece.strip()[:160]
            return clean[:160]
    return ""


def apply_tree(pages: Path, dry_run: bool = False) -> dict:
    import click_beacon
    pinned, rows = click_beacon._pinned_paths(pages), copy_rows()
    stats: dict = {"scanned": 0, "changed": {}, "pinned": [], "failed": [], "left": {}}
    for path in walk(pages):
        try:
            source = path.read_bytes().decode("utf-8", errors="surrogateescape")
        except OSError:
            continue
        if not mentions_paid(source):
            continue
        stats["scanned"] += 1
        relative = path.relative_to(pages).as_posix()
        if relative in pinned:
            stats["pinned"].append(relative)
            continue
        try:
            result, kind = fix_file(relative, source, rows)
            left = leftovers(relative, result)
        except Exception as error:  # noqa: BLE001 一頁改不動不該擋下整站部署
            stats["failed"].append(f"{relative}: {type(error).__name__} {error}")
            continue
        if left:
            stats["left"][relative] = left
        if result != source:
            stats["changed"].setdefault(kind, []).append(relative)
            if not dry_run:
                path.write_bytes(result.encode("utf-8", errors="surrogateescape"))
    return stats


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=("apply", "check"))
    parser.add_argument("--pages", type=Path, required=True)
    parser.add_argument("--report", type=Path, help="逐檔處置寫到這個 JSON")
    args = parser.parse_args(argv)
    stats = apply_tree(args.pages.resolve(), dry_run=args.command == "check")
    if args.report:
        args.report.write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"scanned": stats["scanned"], "changed": {k: len(v) for k, v in stats["changed"].items()},
                      "pinned": len(stats["pinned"]), "failed": stats["failed"][:20], "left": len(stats["left"])},
                     ensure_ascii=False))
    for relative, text in list(stats["left"].items())[:20]:
        print(f"{relative}: {text}")
    if args.command == "apply":
        # 部署步驟不因單頁沒改好擋下整站;改不動的頁原樣留著,由 check 與每日巡查抓。
        if stats["left"] or stats["failed"]:
            print(f"::warning::snapport_general_photo: {len(stats['left'])} left, {len(stats['failed'])} failed")
        return 0
    return 1 if stats["left"] or stats["failed"] or any(stats["changed"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
