#!/usr/bin/env python3
"""指南站部署前:證件尺寸意圖頁拿掉 Snapport／Snapport Lite 的下載鈕與推薦。

rulings/2026-12-26_0907_round.md 卡六第一段(12-17 卡三、業主限制:站外不出現證件
用途的導流)。頁面由很多支產生器寫出,逐支改會漏、手改產出會被重產蓋回,所以放在
Guide ``.github/workflows/pages.yml`` 部署前、只改部署產物(同 k9_first_screen、
click_beacon):``python3 _engine/geo/snapport_doc_gate.py apply --pages .``

* 目標頁:有 Snapport 兩款的商店連結,而且(主推就是這兩款,或檔名／標題／h1／描述
  是證件尺寸意圖,或是指定的兩頁)。頁面本身不刪、不加 noindex、不動 sitemap。
* 所有目標頁:拿掉這兩款的 App Store／Google Play 連結、下載卡、QR、橫幅、
  結構化資料裡的商店物件。
* 主題就是這兩款的頁(檔名含 snapport:自家頁、評測、比較;12-30 前另改寫)只拿
  按鈕;其他頁連提到 Snapport 的句子、清單項、卡片一併拿掉,同段其他句子留著。
* 按位元組釘選的頁面(click_beacon._pinned_paths)不碰,另列在 ``pinned_left``。

本檔是 00_GrowthEngine geo/ 的正本,Guide ``_engine/geo/`` 是逐 byte 鏡像。
"""
from __future__ import annotations

import argparse
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

IDS = ("6780575828", "6792856304")
PACKAGES = ("com.snapport.app", "com.alice51849.SnapportLite")
NAMED_PAGES = frozenset({
    "ja/snapport.html",
    "tools/private-passport-photo-print-sheet-maker.html",
})

_STORE = (
    r"(?:https?://)?(?:apps\.apple\.com/[^\"'\s<>]*id(?:" + "|".join(IDS) + r")(?!\d)"
    r"|play\.google\.com/store/apps/details\?id=(?:"
    + "|".join(re.escape(p) for p in PACKAGES) + r")(?![\w.]))[^\"'\s<>]*"
)
STORE_RE = re.compile(_STORE)
# snapport_reposition 整頁重寫過的頁(新定位,不含證件字眼)保留下載鈕。
REPOSITIONED = "iag-snapport-reposition"
_APP_REF_RE = re.compile(
    r"(?<!\d)(?:" + "|".join(IDS) + r")(?!\d)|"
    + "|".join(re.escape(p) + r"(?![\w.])" for p in PACKAGES))
_NAME_RE = re.compile(r"snapport", re.I)
# 整段受管區塊:裡面指到兩款就整塊拿掉(網頁安裝工具的資料與腳本要一起走)。
_MANAGED_RE = re.compile(
    r"<!-- webmcp-install-tool:start -->.*?<!-- webmcp-install-tool:end -->", re.S)
# 推薦段落拿掉後落單的小標與空區塊。
_ORPHAN_RE = re.compile(
    r"<h2(?:\s[^>]*)?>(?:(?!</?h[23]).)*?</h2>\s*(?=<h2[\s>]|</article>|</section>)", re.S)
_EMPTY_RE = re.compile(r"<(section|article|ul|ol)(?:\s[^>]*)?>\s*</\1>")

# 意圖詞:比 ops/compliance/store_copy_lint.py 的證件詞多幾個尺寸／申請件說法。
INTENT_LATIN = (
    r"passports?", r"visas?", r"id[ -]?photos?", r"photo[ -]?ids?", r"id[ -]cards?",
    r"identity cards?", r"national id", r"driver'?s? licen[cs]es?", r"green cards?",
    r"biometric", r"document photos?", r"id[ -]size", r"immigration", r"citizenship",
    r"residence permit", r"pan card", r"oci", r"brp", r"rirekisho", r"resume photos?",
    r"2x2", r"3x4", r"35x45", r"reisepass\w*", r"pass(?:foto|fotos|bild|bilder)", r"visum",
    r"ausweis\w*", r"fuhrerschein", r"passeports?", r"carte d'identite",
    r"photos? d'identite", r"permis de conduire", r"titre de sejour", r"pasaportes?",
    r"visados?", r"carnet", r"documento de identidad", r"cedula", r"passaportes?",
    r"passaporto", r"identidade", r"foto(?:s)? de documento", r"tessera", r"carta d'identita",
    r"pasfoto\w*", r"paspoort\w*", r"paszport\w*", r"ho chieu", r"paspor", r"pasport",
    r"pasaport", r"vesikalik", r"utlevel", r"putovnic\w*", r"pas foto", r"pas photo",
)
INTENT_SCRIPT = (
    "護照", "护照", "簽證", "签证", "證件", "证件", "身分證", "身份證", "身份证", "居留",
    "健保卡", "駕照", "驾照", "證照", "证照", "免冠", "一寸", "二寸", "一吋", "二吋",
    "パスポート", "旅券", "ビザ", "証明写真", "履歴書", "免許証", "マイナンバー", "在留カード",
    "여권", "비자", "증명사진", "신분증", "جواز", "تأشيرة", "فيزا", "هوية",
    "พาสปอร์ต", "หนังสือเดินทาง", "วีซ่า", "บัตรประชาชน", "รูปติดบัตร", "ใบขับขี่",
    "διαβατηρ", "βίζ", "ταυτότητ", "דרכון", "פספורט", "ויזה",
    "पासपोर्ट", "वीज़ा", "वीजा", "পাসপোর্ট", "ভিসা", "паспорт", "виза", "визу",
)
_INTENT_RE = re.compile(r"(?<![a-z0-9])(?:" + "|".join(INTENT_LATIN) + r")(?![a-z0-9])")

VOID = frozenset("area base br col embed hr img input link meta source track wbr".split())
CONTAINER_CLASSES = frozenset({
    "cta-card", "iag-decision-card", "app-store-qr-card", "app-store-review",
    "mobile-store-cta", "android-play", "app-badge",
})
TEXT_BLOCKS = frozenset("p li tr h2 h3 h4 dt dd details figure blockquote".split())
SENTENCE_BLOCKS = frozenset(("p", "li", "dd", "blockquote"))
_SPLIT_RE = re.compile(r"(<[^>]*>)|([。！？!?؟।]+\s*|\.+(?:\s+|(?=<)|$))")


class _Node:
    __slots__ = ("tag", "attrs", "start", "open_end", "end", "children")

    def __init__(self, tag, attrs, start, open_end):
        self.tag, self.attrs, self.start, self.open_end = tag, attrs, start, open_end
        self.end = open_end
        self.children = []


class _Tree(HTMLParser):
    """只記每個元素在原始字串裡的起訖位置,之後整段切掉,其餘位元組不動。"""

    def __init__(self, source: str):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.offsets = [0]
        for line in source.split("\n"):
            self.offsets.append(self.offsets[-1] + len(line) + 1)
        self.root = _Node("", {}, 0, 0)
        self.root.end = len(source)
        self.stack = [self.root]
        self.feed(source)
        self.close()

    def _at(self) -> int:
        line, column = self.getpos()
        return self.offsets[line - 1] + column

    def _add(self, tag, attrs):
        start = self._at()
        node = _Node(tag, {k: v or "" for k, v in attrs}, start,
                     start + len(self.get_starttag_text()))
        self.stack[-1].children.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        node = self._add(tag, attrs)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._add(tag, attrs)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                close = self.source.find(">", self._at())
                self.stack[index].end = close + 1
                del self.stack[index:]
                return


def _normal(text: str) -> str:
    text = unicodedata.normalize("NFKD", html.unescape(text))
    return "".join(c for c in text if not unicodedata.combining(c) or ord(c) > 0x36F).lower()


def has_intent(text: str) -> bool:
    plain = _normal(text)
    composed = unicodedata.normalize("NFC", plain)
    return bool(_INTENT_RE.search(plain)) or any(word in composed for word in INTENT_SCRIPT)


def _own_page(relative: str) -> bool:
    parts = relative.split("/")
    return (parts[-1] in ("snapport.html", "snapportlite.html")
            or any(a == "apps" and b in ("snapport", "snapportlite")
                   for a, b in zip(parts, parts[1:])))


def _topic_page(relative: str) -> bool:
    """主題就是這兩款的頁:自家頁,或檔名含 snapport 的評測／比較頁(不靠各語言詞表)。"""
    return _own_page(relative) or "snapport" in relative.rsplit("/", 1)[-1].lower()


def is_target(relative: str, source: str) -> bool:
    if not STORE_RE.search(source) or f'<meta name="{REPOSITIONED}"' in source:
        return False
    # 付費版 1.2.7 起自家頁已是一般照片文案(snapport_general_photo 先跑):整頁沒有證件字就留鈕。
    import snapport_general_photo as general
    if (_own_page(relative) or relative in general.policy()["retained_pages"]) and IDS[1] not in source:
        if not general.intent(general.page_text(source)):
            return False
    if relative in NAMED_PAGES or _topic_page(relative):
        return True
    banner = re.search(r'name="apple-itunes-app" content="app-id=(\d+)', source)
    if banner and banner.group(1) in IDS:
        return True
    head = [relative.rsplit("/", 1)[-1][:-5].replace("-", " ")]
    for pattern in (r"<title>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>",
                    r'<meta name="description" content="([^"]*)"'):
        found = re.search(pattern, source, re.S)
        if found:
            head.append(re.sub(r"<[^>]+>", "", found.group(1)))
    return has_intent(" \n ".join(head))


def _banned(text: str, names: bool) -> bool:
    return bool(STORE_RE.search(html.unescape(text)) or (names and _NAME_RE.search(text)))


def _keep_sentences(inner: str, names: bool) -> str | None:
    """只拿掉帶兩款的句子;標籤跨句拆不開、或沒有剩下可讀文字就回 None(整塊拿掉)。"""
    # 先只拿指向兩款(或連名稱)的連結;同段的其他按鈕(免費工具)不跟著走。
    inner = re.sub(r"<a\b[^>]*>.*?</a>", lambda m: "" if _banned(m.group(0), names) else m.group(0),
                   inner, flags=re.S)
    sentences, current, depth, last = [], [], 0, 0
    for match in _SPLIT_RE.finditer(inner):
        current.append(inner[last:match.start()])
        current.append(match.group(0))
        last = match.end()
        tag = match.group(1)
        if tag:
            name = re.match(r"</?\s*([a-zA-Z0-9]*)", tag).group(1).lower()
            if tag.startswith("</"):
                depth -= 1
            elif name and name not in VOID and not tag.endswith("/>"):
                depth += 1
        elif depth == 0:
            sentences.append("".join(current))
            current = []
    sentences.append("".join(current) + inner[last:])
    kept = [part for part in sentences if not _banned(part, names)]
    result = "".join(kept).strip()
    return result if re.sub(r"<[^>]+>|\s", "", result) else None


def _renumber(rows: list) -> list:
    if rows and all(isinstance(r, dict) and isinstance(r.get("position"), int) for r in rows):
        return [dict(r, position=i) for i, r in enumerate(rows, 1)]
    return rows


def _prune_json(value, names: bool):
    """拿掉 JSON-LD 裡指向兩款商店頁的物件(names=True 時連提到名稱的問答也拿)。"""
    if isinstance(value, list):
        kept = [_prune_json(v, names) for v in value]
        kept = [v for v in kept if v is not None]
        return _renumber(kept) if len(kept) != len(value) else kept
    if not isinstance(value, dict):
        if isinstance(value, str) and _banned(value, names):
            return None if STORE_RE.fullmatch(value) else _keep_sentences(value, names)
        return value
    if names and value.get("@type") in ("Question", "ListItem") and _NAME_RE.search(
            json.dumps(value, ensure_ascii=False)):
        return None
    if value.get("@type") in ("MobileApplication", "SoftwareApplication", "Offer") and STORE_RE.search(
            json.dumps(value, ensure_ascii=False)):
        return None
    out = {}
    for key, item in value.items():
        pruned = _prune_json(item, names)
        if pruned is not None and pruned != {}:
            out[key] = pruned
    # 步驟、問答、清單項的本文整個拿掉後,整個物件一起拿,不留空殼。
    for kind, key in (("HowToStep", "text"), ("Answer", "text"), ("Question", "acceptedAnswer"),
                      ("HowToDirection", "text"), ("HowToTip", "text")):
        if value.get("@type") == kind and key in value and key not in out:
            return None
    # 清單整個拿空的 ItemList／FAQPage／HowTo 也整個拿掉,不留空殼。
    for kind, key in (("ItemList", "itemListElement"), ("FAQPage", "mainEntity"), ("HowTo", "step"),
                      ("BreadcrumbList", "itemListElement")):
        if value.get("@type") == kind and value.get(key) and not out.get(key):
            return None
    if isinstance(out.get("itemListElement"), list) and isinstance(out.get("numberOfItems"), int):
        if len(out["itemListElement"]) != len(value["itemListElement"]):
            out["numberOfItems"] = len(out["itemListElement"])
    return out


def _script_replacement(source: str, node: _Node, names: bool):
    """回傳要取代整個 script 元素的字串;None=不動。"""
    whole = source[node.start:node.end]
    if "data-app-store-share" in node.attrs:
        return "" if _APP_REF_RE.search(whole) else None
    body_end = whole.rfind("</")
    opening, body = whole[:node.open_end - node.start], whole[node.open_end - node.start:body_end]
    if node.attrs.get("type") == "application/ld+json":
        if not (STORE_RE.search(body) or (names and _NAME_RE.search(body))):
            return None
        try:
            data = json.loads(body)
        except ValueError:
            return ""
        pruned = _prune_json(data, names)
        if pruned == data:
            return None
        if not pruned:
            return ""
        text = json.dumps(pruned, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        return opening + text + whole[body_end:]
    if STORE_RE.search(body):
        return opening + STORE_RE.sub("", body) + whole[body_end:]
    return None


def clean_html(source: str, relative: str) -> str:
    """回傳拿掉下載鈕(與推薦)後的頁面;非目標頁請先用 is_target 擋掉。冪等。"""
    buttons_only = _topic_page(relative) or relative == "tools/private-passport-photo-print-sheet-maker.html"
    names = not buttons_only
    edits: list[tuple[int, int, str]] = []
    source = _MANAGED_RE.sub(lambda m: "" if _APP_REF_RE.search(m.group(0)) else m.group(0), source)

    def visit(node: _Node):
        slice_ = source[node.start:node.end]
        tag, attrs = node.tag, node.attrs
        if tag == "script":
            replacement = _script_replacement(source, node, names)
            if replacement is not None:
                edits.append((node.start, node.end, replacement))
            return
        if tag == "meta":
            if _APP_REF_RE.search(attrs.get("content", "")) and (
                    attrs.get("name", "").startswith(("apple-itunes", "twitter:app", "al:"))
                    or attrs.get("property", "").startswith("al:")):
                edits.append((node.start, node.end, ""))
            return
        if tag not in ("html", "head", "body", "main", "h1", ""):
            classes = set(attrs.get("class", "").split())
            drop = False
            if (classes & CONTAINER_CLASSES or "data-android-play" in attrs
                    or "data-mobile-store-cta" in attrs):
                drop = bool(_APP_REF_RE.search(slice_))
            elif tag == "a":
                # 商店連結;推薦頁上連名稱的站內導流連結(「免費版→付費版」等)也算推薦。
                drop = bool(STORE_RE.search(html.unescape(attrs.get("href", "")))
                            or (names and _NAME_RE.search(re.sub(r"<[^>]+>", "", slice_))))
            if not drop and names and (
                    tag in TEXT_BLOCKS or attrs.get("itemtype", "").endswith("/Question")):
                visible = re.sub(r"<(script|style)\b.*?</\1>", "", slice_, flags=re.S)
                drop = bool(_NAME_RE.search(visible))
            if not drop and tag in ("p", "li") and STORE_RE.search(slice_):
                drop = True
            if drop and tag in SENTENCE_BLOCKS and not classes & CONTAINER_CLASSES:
                close = slice_.rfind("</")
                opening = node.open_end - node.start
                kept = _keep_sentences(slice_[opening:close], names) if close >= opening else None
                if kept is not None:
                    edits.append((node.start, node.end, slice_[:opening] + kept + slice_[close:]))
                    return
            if drop:
                edits.append((node.start, node.end, ""))
                return
        for child in node.children:
            visit(child)

    visit(_Tree(source).root)
    out, last = [], 0
    for start, end, replacement in sorted(edits):
        out.append(source[last:start])
        out.append(replacement)
        last = end
    out.append(source[last:])
    result = "".join(out)
    if names and edits:
        previous = None
        while previous != result:
            previous = result
            result = _EMPTY_RE.sub("", _ORPHAN_RE.sub("", result))
    return result


def apply_tree(pages: Path, dry_run: bool = False) -> dict:
    import click_beacon

    pinned = click_beacon._pinned_paths(pages)
    stats = {"targets": 0, "changed": 0, "pinned_left": [], "residual": []}
    for directory, subdirs, files in os.walk(pages):
        subdirs[:] = sorted(d for d in subdirs if d not in ("_engine", ".git", ".github", "node_modules"))
        for name in sorted(files):
            path = Path(directory) / name
            if not name.endswith(".html") or path.is_symlink():
                continue
            source = path.read_bytes().decode("utf-8", errors="surrogateescape")
            relative = path.relative_to(pages).as_posix()
            if not is_target(relative, source):
                continue
            stats["targets"] += 1
            if relative in pinned:
                stats["pinned_left"].append(relative)
                continue
            result = clean_html(source, relative)
            if STORE_RE.search(result):
                stats["residual"].append(relative)
            if result != source:
                stats["changed"] += 1
                if not dry_run:
                    path.write_bytes(result.encode("utf-8", errors="surrogateescape"))
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=("apply", "check"))
    parser.add_argument("--pages", type=Path, required=True)
    args = parser.parse_args(argv)
    stats = apply_tree(args.pages.resolve(), dry_run=args.command == "check")
    print(json.dumps(stats, ensure_ascii=False))
    # residual＝目標頁還留著商店連結:擋部署,不讓它悄悄上線。
    return 1 if stats["residual"] or (args.command == "check" and stats["changed"]) else 0


if __name__ == "__main__":
    sys.exit(main())
