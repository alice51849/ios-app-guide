#!/usr/bin/env python3
"""Snapport 付費版(id6780575828)改成一般照片裁切與列印後,全站收尾。

1.2.7 起付費版拿掉證件尺寸、臉部對位與檢查清單,站上不可再把它和證件照放在一起。
文案正本是 ``data/store_copy_guard.json`` 的 snapport 列(50 語名稱、副標、描述、關鍵字、
推廣文字);介紹頁、主題頁、故事頁、決策頁、目錄、動態摘要都由產生器從那裡取字。
這支處理產生器不會重寫的部分,在 Guide ``pages.yml`` 部署前、``snapport_doc_gate`` 之前跑,
只改部署產物,所以每日重建寫回舊字也不會上線:

* 自家頁(介紹、主題、故事、指南):名稱、說明、條列、結構化資料整段用現行文案重寫,不逐詞換;
  揭露與商標聲明原字保留。``own_page_problem`` 逐頁硬檢查,有一頁不對就中止部署。
* 證件照文章:文章留著,講付費版的整節、整題、整段拿掉(連同結構化資料),不留沒有對象的句子。
* 其他還連到付費版的頁:同一條目裡的證件字句換成新文案;整頁若仍有證件字,就把付費版的連結與名稱拿掉。
* 自家頁先不放 Google Play 連結(安卓版商店頁還是證件照定位),開關在
  ``data/snapport_general_photo_policy.json``。
* 檔名含 snapport 的評測、比較、替代、教學、影片頁:換成不索引的轉址頁(回該語言首頁),並從網站地圖
  拿掉;主控台有曝光的兩頁留索引、補足內容。倉庫原稿不動,關掉開關就還原。
* 只改網頁與網站地圖。資料檔不碰(見 ``handled``),由各自的產生器重產。
* ``check``:只讀。網頁還有舊字、自家頁不符、資料檔還沒重產,任一成立就回傳 1。

本檔是 00_GrowthEngine geo/ 的正本,Guide ``_engine/geo/`` 逐 byte 鏡像。
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import functools
import html
import io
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
SITE = "https://open.cait518.cc/ios-app-guide"
SKIP_DIRS = ("_engine", ".git", ".github", "node_modules")
TEXT_SUFFIXES = (".html", ".json", ".jsonld", ".jsonl", ".xml", ".csv", ".md", ".txt", ".svg")
_SITEMAP_RE = re.compile(r"sitemap[\w-]*\.xml")


def handled(relative: str) -> bool:
    """只改網頁;網站地圖只拿掉不索引頁的網址。資料檔(data/、api/、oembed/、動態摘要、llms、README)
    一律不碰:有的被部署封存或逐位元組重產比對,要改字就從各自的產生器重產。``check`` 只讀它們並列出還沒重產的。"""
    if relative.startswith("data/"):
        return False
    return relative.endswith(".html") or bool(_SITEMAP_RE.fullmatch(relative.rsplit("/", 1)[-1]))
# 臉部對位與舊尺寸也不再有;gate 的詞表只管證件詞。
_EXTRA_RE = re.compile(
    r"face[- ]?(?:align\w*|detect\w*|guide\w*)|head[- ]?top|eye[- ]?line|chin guide|ảnh thẻ|ảnh ID|"
    r"(?<![0-9])(?:2\s*[x×*]\s*2|3\s*[x×]\s*4|35\s*[x×]\s*45|45\s*[x×]\s*35|33\s*[x×]\s*48|"
    r"50\s*[x×]\s*70|51\s*[x×]\s*51)(?![0-9])", re.I)
# 瑞典文下載鈕「Visa på App Store」的 visa 是「顯示」,不是簽證。
_EYES_RE = re.compile(r"\b[Oo]či\b|\bVisa på App Store\b")
_URL_RE = re.compile(r"(?:https?://|/ios-app-guide/)[^\s\"'<>)\\]+|[\w./-]+\.(?:html|svg|jpg|png|json|xml|md)\b")
# gate 的詞表缺加泰隆尼亞、捷克、芬蘭、印度多語、烏爾都等,也沒有各語的詞尾變化與「證件照」說法。
# 只補在這支(不改 gate,Snapport Lite 的線上行為不變);比對前先去重音、去零寬連接字元。
_MORE_LATIN = (
    r"id[ -]photoprint", r"passaports?", r"fot\w* (?:de |per a |per al )?visats?", r"fot\w* d.identitat", r"document d.identitat", r"photos? d.identite", r"pieces? d.identite",
    r"fot\w* (?:de |tipo |para |do |a |pro )?(?:identifica\w*|identidad\w*|identidade|carnet?|visto|visado|visa|documentos?|passe|dni|rg|cnh)",
    r"fot\w* tipo passe", r"fototessera\w*", r"fot\w* (?:per )?(?:visto|documenti|id)", r"id[- ]?(?:kuv|fot|bild|billed|kort|kep)\w*",
    r"cestovn\w* pas\w*", r"pasov\w* (?:fot|snim|obraz)\w*", r"fot\w* pasov\w*", r"vizum\w*", r"viza", r"vizu", r"vize", r"vizov\w*", r"obcansk\w*", r"obciansk\w*",
    r"prukaz\w*", r"preukaz\w*", r"fot\w* (?:na|za) (?:doklad\w*|dokument\w*|osebno|osobnu)", r"slik\w* za (?:dokument\w*|osebno|osobnu|vizu\w*)",
    r"potn\w* list\w*", r"potnisk\w*", r"osebn\w* izkaznic\w*", r"osobn\w* iskaznic\w*",
    r"pasfoto\w*", r"pasbilled\w*", r"passfoto\w*", r"passbild\w*", r"visum\w*", r"pass?- (?:og|och|und|&)", r"legitimation\w*",
    r"legitimasjon\w*", r"k(?:o|ø)rekort\w*", r"f(?:o|ø)rerkort\w*", r"korkort\w*", r"identiteitsbewij\w*", r"identiteitskaart\w*", r"rijbewij\w*",
    r"\w*ausweis\w*", r"bewerbungsfoto\w*", r"fuhrerschein\w*", r"biometri\w*", r"passikuv\w*", r"passin kuv\w*", r"viisum\w*", r"henkilokort\w*",
    r"henkilollisyys\w*", r"ajokort\w*", r"utlevel\w*", r"igazolvany\w*", r"szemelyi igazolvany\w*", r"okmanyfot\w*",
    r"paszport\w*", r"wiz(?:a|y|e|owe|owy|owego|owych)", r"dowod\w* osobist\w*", r"legitymac\w*", r"zdje\w* do (?:dokument\w*|id|dowodu|cv)", r"zdje\w* id",
    r"pasaport\w*", r"act\w* de identitate", r"poz\w* (?:de |pentru |tip )?(?:buletin|viza|pasaport|document\w*|acte)",
    r"kimlik\w*", r"biyometrik", r"vesikalik\w*", r"ehliyet\w*", r"foto id", r"gambar pasport", r"kad pengenalan", r"ktp",
    r"can cuoc\w*", r"chung minh nhan dan", r"pasipoti", r"pasaporte\w*", r"pasporto\w*", r"asmens tapatyb\w*",
)
_MORE_SCRIPT = (
    "身分証", "身份證", "学生証", "社員証", "免許", "ID写真", "사진관 여권", "학생증", "신분증", "민증", "주민등록",
    "διαβατηρ", "βιζα", "ταυτοτητ", "פספורט", "תעודת זהות", "אשרה", "ויזה",
    "شخصية للوثائق", "بطاقة الهوية", "هويه", "پاسپورٹ", "ویزا", "ویزہ", "شناختی کارڈ", "شناختی فوٹو", "پاسپورت", "گذرنامه",
    "पासपोर्ट", "वीज़ा", "वीजा", "व्हिसा", "आईडी", "आयडी", "पहचान पत्र", "ओळखपत्र", "পাসপোর্ট", "ভিসা", "আইডি ফ", "পরিচয়পত্র",
    "પાસપોર્ટ", "વિઝા", "આઈડી", "ઓળખપત્ર", "ਪਾਸਪੋਰਟ", "ਵੀਜ਼ਾ", "ਵੀਜ਼ਾ", "ਆਈਡੀ", "ਪਛਾਣ ਪੱਤਰ", "ପାସପୋର୍ଟ", "ଭିସା", "ପରିଚୟ ପତ୍ର",
    "பாஸ்போர்ட்", "விசா பு", "விசா போ", "விசா,", "அடையாள அட்டை", "பாஸ்போர்ட", "పాస్‌పోర్ట్", "వీసా", "ఐడీ", "గుర్తింపు కార్డు",
    "ಪಾಸ್‌ಪೋರ್ಟ್", "ವೀಸಾ", "ಐಡಿ ಫೋ", "ಗುರುತಿನ ಚೀಟಿ", "പാസ്‌പോർട്ട്", "വിസ ഫോ", "വിസ,", "ഐഡി ഫോ", "തിരിച്ചറിയൽ കാർഡ്",
    "บัตรประจำตัว", "รูปถ่ายติดบัตร", "паспорт", "віза", "на візу", "визы", "фото на документ", "id-фото",
    "удостоверен", "посвідчен", "證書照", "大頭照", "身份照",
)
_ZERO_WIDTH = str.maketrans("", "", "\u200b\u200c\u200d\u2060")


def _plain(text: str) -> str:
    return gate._normal(text).translate(_ZERO_WIDTH).replace("\u2019", "'").replace("ı", "i")


_MORE_LATIN_RE = re.compile(r"(?<![a-z0-9])(?:" + "|".join(_MORE_LATIN) + r")(?![a-z0-9])")
_MORE_WORDS = tuple(sorted({_plain(word) for word in (*_MORE_SCRIPT, *gate.INTENT_SCRIPT)}))
# 阿拉伯字母的短詞用包含比對會撞到別的詞(烏爾都語「文件」دستاویزات 裡就有「簽證」ویزا):
# 五個字母以下的前面不可再接字母,只容許冠詞與連接詞(ال、لل、و、ب…)。其他文字照舊用包含比對。
_ARABIC = r"\u0600-\u06ff"
_MORE_WORDS_RE = re.compile("|".join(
    (rf"(?<![{_ARABIC}])(?:\u0648?(?:\u0627\u0644|\u0644\u0644|\u0628\u0627\u0644)|[\u0648\u0644\u0628])?"
     if re.fullmatch(rf"[{_ARABIC}]{{1,5}}", word) else "") + re.escape(word) for word in _MORE_WORDS))


def intent(text: str) -> bool:
    """證件、臉部對位或舊尺寸字樣;網址不算(文章檔名不改)。"""
    text = _URL_RE.sub(" ", _EYES_RE.sub("", unicodedata.normalize("NFC", html.unescape(text))))
    if _EXTRA_RE.search(text) or gate.has_intent(text):
        return True
    plain = _plain(text)
    return bool(_MORE_LATIN_RE.search(plain) or _MORE_WORDS_RE.search(plain))


_DATA = Path(__file__).resolve().parent / "data"


@functools.lru_cache(maxsize=1)
def policy() -> dict:
    return json.loads((_DATA / "snapport_general_photo_policy.json").read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def _kept() -> frozenset:
    """主控台有曝光的頁(名單只增不減):留收錄。"""
    pages = json.loads((_DATA / policy()["keep_indexed_evidence"]).read_text(encoding="utf-8"))["pages"]
    return frozenset(url.split("/ios-app-guide/", 1)[-1] for url in pages) | frozenset(policy()["retained_pages"])


def retired(relative: str) -> bool:
    """主題就是付費版舊功能的評測、比較、替代、教學頁。"""
    parts = relative.split("/")
    return bool(policy()["retired_noindex"] and relative.endswith(".html") and NAME_RE.search(parts[-1])
                and set(parts[:-1]) & set(policy()["retired_dirs"]) and relative not in _kept())


_PAGE_URL_RE = re.compile(r"(?:https?://open\.cait518\.cc)?/ios-app-guide/([^\s\"'<>)#?&\\]+\.html)")


def links_retired(text: str) -> bool:
    return any(retired(path) for path in _PAGE_URL_RE.findall(text))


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


_WORD_KEYS = frozenset("keywords tags".split())


def fix_node(value, row: dict | None, inside: bool = False, key: str = ""):
    """頁面內嵌的結構化資料:付費版物件裡帶證件字的字串換成現行文案;關鍵字只拿掉不換句子,空值照留。"""
    if isinstance(value, dict):
        inside = inside or _is_entry(value)
        out = {}
        for name, item in value.items():
            fixed = fix_node(item, row, inside, name)
            if fixed is not None or item is None:
                out[name] = fixed
        return out
    if isinstance(value, list):
        if inside and key in _WORD_KEYS:
            return [item for item in value if not (isinstance(item, str) and intent(item))]
        kept = [(item, fix_node(item, row, inside, key)) for item in value]
        return [new for old, new in kept if new is not None or old is None]
    if isinstance(value, str) and inside and not re.fullmatch(r"\S*(?:://|/)\S*", value) and intent(value):
        if key in _WORD_KEYS:
            return ", ".join(keywords(row)) if row else None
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
        fixed = fix_node(data, row, whole)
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
    return re.sub(r"<(?:a|img|link|meta|figure|section|div|span|p|button|amp-story)\b[^>]*>", tag, source)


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


# 文章裡提到付費版的固定寫法:先整段改順,再把還提到它的句子拿掉,不留「某 App」這種讀不通的句子。
_REPHRASE = tuple((re.compile(a, re.I | re.S), b) for a, b in (
    (r"\s*[|·]\s*Snapport\s*$", ""),
    (r"Snapport for a baby(?:'|’|&#x27;|&#39;)s photo:", "A baby&#x27;s passport photo:"),
    (r"\s*Where Snapport fits:.*$", ""),
    (r"\s*Snapport 的(?:定位|適用場合)[:：].*$", ""),
    (r",? and where Snapport fits(?=[.。]|$)", ""),
    (r"\bSnapport (?:and|or|&amp;|&) (?=Snapport Lite)", ""),
))
_SENTENCE_RE = re.compile(r"(?<=[。!?！？।])\s*|(?<=\.)\s+(?=[^a-z])|(?<=\.)$")


def without_name(text: str) -> str:
    """一段字裡提到付費版的句子拿掉;沒有提到就原樣。"""
    if not NAME_RE.search(text):
        return text
    for pattern, new in _REPHRASE:
        text = pattern.sub(new, text)
    if not NAME_RE.search(text):
        return text
    lead, tail = re.match(r"\s*", text).group(0), re.search(r"\s*$", text).group(0)
    kept = [part for part in _SENTENCE_RE.split(text.strip()) if part and not NAME_RE.search(part)]
    return lead + " ".join(kept) + tail if kept else ""


# 頁上已沒有 App,這幾句裡的「the app」要改順。
_APP_TAILS = (
    ("A background tool being available in the app does", "A background tool being available in an app does"),
    ("This guide focuses on its one-time-purchase option. Verify current pricing", "Verify current pricing"),
    (" — plus an option with no recurring payment.", "."),
)
# 只在付費版分享圖上出現的檔名:文章不再掛這幾張。
_SHARE_RE = re.compile(r"/snapport-(?:share|unfurl|poster)\.jpg|/visuals/[\w-]+/snapport\.svg|/app-store-qr/id6780575828")


# 整篇照付費版舊功能寫的文章:提到它開頭的段落整段是在講 App,整段拿掉;問 App 的常見問題也拿掉。
_APP_ARTICLES = ("make-korean-passport-photo-at-home-35x45-guides-print-sheet.html",)
_APP_LINES = (
    r"\s*Pay once, no subscription, ads or account\.", r"\s*한 번 구매[^.<\"]*(?:계정|광고)[^.<\"]*\.",
    r"\s*<p class=\"notice\">(?:This is a publisher-authored|이 안내서는 앱 개발자가)[^<]*</p>",
    r"\s*<h2>(?:Best for|최적 대상)</h2>\s*(?:<p class=\"muted\">[^<]*</p>)?",
    r"<p>(?:<span class=\"pill\">[^<]*</span>)+</p>", r"\s*<h2>(?:Helpful links|도움이 되는 링크)</h2>(?=\s*<h2)",
)
_APP_QUESTION_RE = re.compile(r"sent to a server|extra charges|서버|추가 (?:비용|요금)|구독")


def drop_app_article(source: str) -> str:
    source = re.sub(r"\s*<(p|h2)\b[^>]*>\s*Snapport(?:(?!</\1>).)*</\1>",
                    lambda m: "" if m.group(1) == "p" and "itemprop" not in m.group(0)[:80] else m.group(0), source, flags=re.S)
    for pattern in _APP_LINES:
        source = re.sub(pattern, "", source)
    source = re.sub(r"\s*<div\b[^>]*itemtype=\"https://schema.org/Question\"[^>]*>\s*<h3[^>]*>([^<]*)</h3>\s*<div[^>]*>\s*"
                    r"<p[^>]*>[^<]*</p>\s*</div>\s*</div>",
                    lambda m: "" if _APP_QUESTION_RE.search(m.group(1)) else m.group(0), source, flags=re.S)

    def script(match):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        nodes = [n for n in gate_nodes(data) if isinstance(n.get("mainEntity"), list)]
        for node in nodes:
            node["mainEntity"] = [q for q in node["mainEntity"]
                                  if not _APP_QUESTION_RE.search(str(q.get("name", "") if isinstance(q, dict) else ""))]
        return match.group(1) + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + match.group(3) if nodes else match.group(0)
    return _LD_RE.sub(script, source)


_QUESTIONS = tuple(re.compile(p, re.S) for p in (
    r"\s*<div\b[^>]*itemtype=\"https://schema\.org/Question\"[^>]*>\s*<h3[^>]*>[^<]*</h3>\s*<div[^>]*>\s*"
    r"<p[^>]*>((?:(?!</p>).)*)</p>\s*</div>\s*</div>",
    r"\s*<details\b[^>]*>\s*<summary>(?:(?!</summary>).)*</summary>\s*<p[^>]*>((?:(?!</p>).)*)</p>\s*</details>",
    r"\s*<h3>[^<]*</h3>\s*<p>((?:(?!</p>).)*)</p>",
))
# 側欄「Best for」與賣點膠囊列的是付費版賣點,App 拿掉後沒有所指。
_BEST_FOR_RE = re.compile(r"\s*<h2>[^<]*</h2>\s*<p class=\"muted\">[^<]*</p>(?=\s*</aside>)")
_PILLS_RE = re.compile(r"\s*<p>\s*(?:<span class=\"pill\">[^<]*</span>\s*)+</p>")
_NOTICE_RE = re.compile(r"\s*<p class=\"notice\">[^<]*</p>(?=(?:\s*<p>\s*<a\b[^>]*>[^<]*</a>\s*</p>)*\s*</article>)")
_BLOCK_RE = re.compile(r"\s*<(p|li)\b([^>]*)>((?:(?!</?(?:p|li|ul|ol|div|h[1-6]|table)\b).)*)</\1>", re.S)
_SECTION_RE = re.compile(r"\s*<h2\b[^>]*>((?:(?!</h2>).)*)</h2>(?:(?!<h2\b|</article>|<aside\b|</section>|</main>|<div class=\"footer\"|<footer\b).)*", re.S)
_SHORT_ANSWER = 14  # 「Yes.」「可以。」這種單獨留著沒有意義


def before_app(text: str) -> str:
    """一段字只留第一次提到付費版之前的句子。後面的句子講的都是它(「確切功能與價格請以商店頁為準」),
    留著就沒有對象,不逐句猜。"""
    if not NAME_RE.search(text):
        return text
    for pattern, new in _REPHRASE:
        text = pattern.sub(new, text)
    if not NAME_RE.search(text):
        return text
    kept = []
    for part in _SENTENCE_RE.split(text.strip()):
        if NAME_RE.search(part or ""):
            break
        if part:
            kept.append(part)
    result = "".join(kept) if kept and re.search(r"[。！？]$", kept[0]) else " ".join(kept)
    return result if len(html.unescape(_visible(result)).strip()) > _SHORT_ANSWER else ""


def drop_app_passages(source: str) -> str:
    """文章裡講付費版的整節、整題、整項、整段拿掉,頁面與結構化資料用同一條規則。首段(lead)另外逐句處理。"""
    def balanced(text):
        return all(len(re.findall(rf"<{tag}\b", text)) == text.count(f"</{tag}>") for tag in ("div", "p", "ul", "ol", "table", "a", "strong", "em"))

    def section(match):
        named = NAME_RE.search(_visible(match.group(1))) and not LITE_RE.search(match.group(1))
        return "" if named and balanced(match.group(0)) and "<h3" not in match.group(0) else match.group(0)

    def question(match):
        text = _visible(match.group(0))
        if not NAME_RE.search(text):
            return match.group(0)
        answer = match.group(1)
        kept = before_app(answer)
        return match.group(0).replace(answer, kept) if kept and balanced(kept) and not NAME_RE.search(
            _visible(match.group(0).replace(answer, ""))) else ""

    def block(match):
        tag, attrs, inner = match.groups()
        if not NAME_RE.search(_visible(inner)) or re.search(r'class="[^"]*\blead\b', attrs) or "<a " in inner:
            return match.group(0)
        if "<" not in inner:
            for pattern, new in _REPHRASE:
                inner = pattern.sub(new, inner)
        if not NAME_RE.search(_visible(inner)):
            return match.group(0).replace(match.group(3), inner)
        kept = before_app(inner) if tag == "p" else ""
        return match.group(0).replace(match.group(3), kept) if kept and balanced(kept) else ""

    head, sep, body = source.partition("<body")
    holes: list[str] = []

    def hide(match):
        holes.append(match.group(0))
        return f"\0{len(holes) - 1}\0"
    body = re.sub(r"<(script|style)\b.*?</\1>", hide, body, flags=re.S)
    body = _SECTION_RE.sub(section, body)
    for pattern in _QUESTIONS:
        body = pattern.sub(question, body)
    if "6792856304" not in body:  # 同頁還有 Snapport Lite 的商店卡片時,膠囊與說明是 Lite 的
        for pattern in (_PILLS_RE, _BEST_FOR_RE, _NOTICE_RE):
            body = pattern.sub("", body)
    body = _BLOCK_RE.sub(block, body)
    source = head + sep + re.sub(r"\0(\d+)\0", lambda m: holes[int(m.group(1))], body)

    def script(match):
        if "Question" not in match.group(2) or not NAME_RE.search(match.group(2)):
            return match.group(0)
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        for node in [n for n in gate_nodes(data) if isinstance(n.get("mainEntity"), list)]:
            kept = []
            for item in node["mainEntity"]:
                answer = item.get("acceptedAnswer") if isinstance(item, dict) else None
                if isinstance(answer, dict) and NAME_RE.search(str(item.get("name", "")) + str(answer.get("text", ""))):
                    text = before_app(str(answer.get("text", "")))
                    if not text or NAME_RE.search(str(item.get("name", ""))):
                        continue
                    answer["text"] = text
                kept.append(item)
            node["mainEntity"] = kept
        return match.group(1) + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + match.group(3)
    return _LD_RE.sub(script, source)


def drop_empty_faq(source: str) -> str:
    """問題全拿掉了就不留空的 FAQPage。"""
    def empty(node) -> bool:
        return isinstance(node, dict) and node.get("@type") == "FAQPage" and not node.get("mainEntity")

    def script(match):
        if '"FAQPage"' not in match.group(2):
            return match.group(0)
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        if empty(data):
            return ""
        before = json.dumps(data)
        for node in list(gate_nodes(data)):
            for key, value in node.items():
                if isinstance(value, list):
                    node[key] = [item for item in value if not empty(item)]
        return match.group(0) if json.dumps(data) == before else (
            match.group(1) + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + match.group(3))
    return _LD_RE.sub(script, source)


def neutral_article(source: str) -> str:
    """證件照文章:拿掉付費版名稱、分享圖與提到它的句子;網址、檔名、程式碼與 Snapport Lite 不動。"""
    heading = re.search(r"<h1[^>]*>(.*?)</h1>", source, re.S)
    title = without_name(re.sub(r"<[^>]+>", "", heading.group(1))) if heading else ""
    if _SHARE_RE.search(source):
        source = re.sub(r'\s*<meta (?:property="og:image|name="twitter:image)[^>]*>', "", source)
        source = re.sub(r'\s*<link rel="image_src"[^>]*>', "", source)
        source = source.replace('content="summary_large_image"', 'content="summary"')
    out, last = [], 0

    def words(text, before=""):
        new = without_name(text)
        if new.strip() or not text.strip():
            return new
        return html.escape(html.unescape(title)) or "iOS App Guide" if before.endswith(("<title>", "h1")) else new

    for match in re.finditer(r"<!--.*?-->|<(style|script)\b.*?</\1>|<[^>]+>", source, re.S):
        out.append(words(source[last:match.start()], source[max(0, last - 7):last]))
        tag = match.group(0)
        if re.match(r"<(?:meta|img|a|link|section|figure)\b", tag):
            tag = re.sub(r'\b(content|alt|title|aria-label)="([^"]*)"', lambda m: m.group(0) if "://" in m.group(2) else
                         f'{m.group(1)}="{words(m.group(2)) or (title if m.group(1) == "content" else "")}"'
                         if NAME_RE.search(m.group(2)) else m.group(0), tag)
        if not tag.startswith("<script"):
            tag = re.sub(r'\s+data-app-(?:store-id="6780575828"|key="snapport")', "", tag)
        out.append(tag)
        last = match.end()
    result = "".join(out) + source[last:]

    def ld(match):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)

        def walk(value):
            if isinstance(value, dict):
                if any(isinstance(v, str) and _SHARE_RE.search(v) for v in value.values()):
                    return None
                return {k: v for k, v in ((k, walk(v)) for k, v in value.items()) if v is not None}
            if isinstance(value, list):
                return [v for v in map(walk, value) if v is not None]
            if isinstance(value, str) and _SHARE_RE.search(value):
                return None
            if isinstance(value, str) and NAME_RE.search(value) and not re.fullmatch(r"\S*/\S*", value):
                return html.unescape(without_name(value)) or html.unescape(title) or None
            return value
        fixed = walk(data)
        if fixed == data:
            return match.group(0)
        if not fixed:
            return ""
        return match.group(1) + json.dumps(fixed, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match.group(3)
    result = _LD_RE.sub(ld, result)
    for old, new in _APP_TAILS:
        result = result.replace(old, new)
    if "apps.apple.com" not in result:  # 頁上已沒有任何 App,頁尾的「the app developer」沒有所指
        result = result.replace("Publisher-authored guide from Lumi Studio, the app developer.", "Publisher-authored guide from Lumi Studio.")
    # 文字拿光的段落、清單項、連結與小標不留空殼。
    previous = None
    while previous != result:
        previous = result
        result = re.sub(r"\s*<(p|li|a|h2|h3|strong|small|em)\b[^>]*>\s*</\1>", "", result)
    return result


def fix_sitemap(source: str) -> str:
    return re.sub(r"\s*<url>(?:(?!</url>).)*</url>", lambda m: "" if links_retired(
        re.search(r"<loc>(.*?)</loc>|$", m.group(0), re.S).group(1) or "") else m.group(0), source, flags=re.S)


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
        return links_retired(href) or gate.has_intent(re.sub(r"[-_/.]", " ", re.sub(r"^https?://[^/]+", "", href)))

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


def retire_page(relative: str, source: str) -> str:
    """不索引的轉址頁:回該語言首頁。檔案與網址都在,原稿在倉庫裡不動。"""
    lang = relative.split("/")[0]
    home = f"{SITE}/{lang}/index.html" if lang in copy_rows() else f"{SITE}/index.html"
    code = re.search(r'<html[^>]*\blang="([^"]+)"', source[:2000])
    note = re.search(r'<p class="first-party-disclosure".*?</p>', source, re.S)
    return f"""<!DOCTYPE html>
<html lang="{html.escape(code.group(1)) if code else "en"}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>iOS App Guide</title>
<meta name="robots" content="noindex,follow">
<meta name="iag-retired" content="snapport-general-photo">
<meta http-equiv="refresh" content="0; url={home}">
<link rel="stylesheet" href="/ios-app-guide/assets/guide-premium-v1.css">
</head><body>
{note.group(0) if note else ""}
<main class="wrap"><h1>iOS App Guide</h1><p><a href="{home}">{home}</a></p></main>
</body></html>
"""


def retained_page(relative: str, source: str, row: dict) -> str:
    """主控台有曝光、留收錄的兩頁:標題、描述、結構化資料與內文換成 data/ 裡補足的內容,頁首頁尾沿用。"""
    page = json.loads((_DATA / "snapport_retained_pages.json").read_text(encoding="utf-8"))[
        policy()["retained_pages"][relative]]
    url, esc = f"{SITE}/{relative}", html.escape
    store = "https://apps.apple.com/us/app/id6780575828?pt=118326163&ct=geo_pick&mt=8"
    paid = page["mentions_app"]
    data = [{"@context": "https://schema.org", "@type": "Article", "headline": page["title"],
             "description": page["description"], "url": url, "mainEntityOfPage": url,
             "dateModified": page["updated"], "inLanguage": "en",
             "author": {"@type": "Organization", "name": "Lumi Studio"}},
            {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in page["faq"]]}]
    if paid:
        data[0]["about"] = {"@type": "MobileApplication", "@id": f"https://apps.apple.com/app/id{APP_ID}",
                            "name": row["name"], "operatingSystem": "iOS",
                            "applicationCategory": "PhotographyApplication", "url": store,
                            "description": row["promotionalText"], "featureList": bullets(row)}
    body = [f"<h1>{esc(page['h1'])}</h1>"]
    for block in page["body"]:
        if "h2" in block:
            body.append(f"<h2>{esc(block['h2'])}</h2>")
        elif "ul" in block:
            body.append("<ul>" + "".join(f"<li>{esc(x)}</li>" for x in block["ul"]) + "</ul>")
        elif "links" in block:
            body.append("<ul>" + "".join(f'<li><a href="{esc(u)}" rel="noopener">{esc(t)}</a></li>'
                                         for t, u in block["links"]) + "</ul>")
        elif "store" in block:
            body.append(f'<p><a class="cta" href="{esc(store)}" rel="nofollow noopener">{esc(block["store"])}</a></p>')
        else:
            body.append(f"<p>{esc(block['p'])}</p>")
    body.append("<h2>Frequently asked questions</h2>")
    body += [f'<details class="faq"><summary><strong>{esc(q)}</strong></summary><p>{esc(a)}</p></details>'
             for q, a in page["faq"]]
    body.append(f'<p class="disclosure">{esc(page["disclosure"])}</p>')
    note = re.search(r'<p class="first-party-disclosure".*?</p>', source, re.S)
    feeds = "\n".join(re.findall(r'<link rel="alternate" type="application/(?:atom|rss|feed)[^>]*>', source))
    banner = f'<meta name="apple-itunes-app" content="app-id={APP_ID}">\n' if paid else ""
    ld = "\n".join('<script type="application/ld+json">' + json.dumps(d, ensure_ascii=False).replace("</", "<\\/")
                   + "</script>" for d in data)
    inner = "\n".join(body)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(page["title"])}</title>
<meta name="description" content="{esc(page["description"])}">
<meta name="robots" content="index,follow">
<link rel="canonical" href="{url}">
<meta property="og:title" content="{esc(page["title"])}">
<meta property="og:description" content="{esc(page["description"])}">
<meta property="og:url" content="{url}">
{banner}<link rel="stylesheet" href="/ios-app-guide/assets/guide-premium-v1.css">
{ld}
{feeds}
</head><body>
{note.group(0) if note else ""}
<main class="wrap">
<p><a href="{SITE}/en-US/index.html">← App Guide</a></p>
{inner}
</main>
</body></html>
"""


_PLAY_HREF = r'<a\b[^>]*\bhref="[^"]*play\.google\.com/[^"]*com\.snapport\.app(?![\w.])[^"]*"[^>]*>.*?</a>'


def drop_play(source: str) -> str:
    """自家頁拿掉 Google Play:按鈕、「Also on Android」整段、評分連結、結構化資料。"""
    source = re.sub(r'\s*<(p|a|div|li)\b[^>]*\bdata-android-play="com\.snapport\.app"[^>]*>.*?</\1>', "", source, flags=re.S)
    source = re.sub(rf"\s*(?:·|\|)\s*{_PLAY_HREF}", "", source, flags=re.S)
    source = re.sub(rf"\s*<li\b[^>]*>\s*{_PLAY_HREF}\s*</li>", "", source, flags=re.S)
    source = re.sub(rf"\s*{_PLAY_HREF}", "", source, flags=re.S)
    source = re.sub(r'\s*<meta name="google-play-app"[^>]*>', "", source)

    def play(value) -> bool:
        return isinstance(value, str) and PACKAGE in value

    def walk(value):
        if isinstance(value, dict):
            if any(play(v) for k, v in value.items() if k in ("@id", "url", "installUrl", "downloadUrl", "target",
                                                              "urlTemplate", "value")):
                return None
            out = {}
            for key, item in value.items():
                item = walk(item)
                if item is not None:
                    out[key] = re.sub(r"\s*(?:,|&|/|and)\s*Android\b.*|^Android\b(?:\s*,\s*)?", "", item) \
                        if key == "operatingSystem" and isinstance(item, str) else item
            return out
        if isinstance(value, list):
            return [v for v in map(walk, value) if v is not None]
        return None if play(value) else value

    def script(match):
        if PACKAGE not in match.group(2):
            return match.group(0)
        try:
            data = walk(json.loads(match.group(2)))
        except ValueError:
            return match.group(0)
        return "" if data in (None, [], {}) else (match.group(1) + json.dumps(data, ensure_ascii=False)
                                                  .replace("</", "<\\/") + match.group(3))
    return _LD_RE.sub(script, source)


def drop_article_items(source: str, relative: str, row: dict | None) -> str:
    """自家頁結構化資料的清單(ItemList、問答):連到證件照文章或字面是證件照的項目拿掉,空了就改連介紹頁。"""
    own = f"{SITE}/{relative}"
    guide = re.sub(r"hubs/snapport\.html$", "snapport.html", own)
    if relative == "hubs/snapport.html":
        guide = f"{SITE}/en-US/snapport.html"

    def article(value) -> bool:
        if isinstance(value, dict):
            texts = [v for v in value.values() if isinstance(v, str)]
            texts += [v.get("@id", "") + " " + str(v.get("name", "")) for v in value.values() if isinstance(v, dict)]
        else:
            texts = [value] if isinstance(value, str) else []
        for text in texts:
            for path in _PAGE_URL_RE.findall(text):
                if f"{SITE}/{path}" != own and (retired(path) or gate.has_intent(re.sub(r"[-_/.]", " ", path))):
                    return True
            if "://" not in text and intent(text) and isinstance(value, dict) \
                    and value.get("@type") in ("ListItem", "Question", "WebPage", "Article"):
                return True
        return False

    def walk(value):
        if isinstance(value, dict):
            out = {k: walk(v) for k, v in value.items()}
            items = value.get("itemListElement")
            if isinstance(items, list) and value.get("@type") != "BreadcrumbList" and out["itemListElement"] != items:
                kept = out["itemListElement"] or [{"@type": "ListItem", "url": guide,
                                                   "name": row["name"] if row else "Snapport"}]
                for index, item in enumerate(kept, 1):
                    if isinstance(item, dict):
                        item["position"] = index
                out["itemListElement"] = kept
                if "numberOfItems" in out:
                    out["numberOfItems"] = len(kept)
            return out
        if isinstance(value, list):
            return [walk(v) for v in value if not article(v)]
        return value

    def script(match):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        if isinstance(data, dict) and data.get("@type") == "BreadcrumbList":
            return match.group(0)
        fixed = walk(data)
        if fixed == data:
            return match.group(0)
        return match.group(1) + json.dumps(fixed, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match.group(3)
    return _LD_RE.sub(script, source)


# ---------------------------------------------------------------- 自家頁整段重產

def story_points(row: dict) -> list[str]:
    """故事頁四條:列印尺寸、裁切、匯出格式、拼一張紙(描述裡的功能條列,不用關鍵字)。"""
    points = bullets(row)
    return [points[i] for i in (0, 2, 4, 5)]


def keywords(row: dict) -> list[str]:
    return [word.strip() for word in re.split(r"[,,、؛]+", row["keywords"]) if word.strip()]


def _own_head(source: str, row: dict, title: str) -> str:
    """自家頁的標題、描述、分享資訊與結構化資料,全部直接寫現行文案。"""
    esc, lead = html.escape, row["promotionalText"]
    source = re.sub(r"(<title>).*?(</title>)", lambda m: m.group(1) + esc(title) + m.group(2), source, count=1, flags=re.S)
    source = re.sub(r'(<meta (?:name|property)="(?:og:|twitter:)?description" content=")[^"]*', lambda m: m.group(1) + esc(lead), source)
    source = re.sub(r'(<meta (?:name|property)="(?:og|twitter):title" content=")[^"]*', lambda m: m.group(1) + esc(title), source)
    source = re.sub(r'(<meta (?:name|property)="(?:og:image|twitter:image):alt" content=")[^"]*', lambda m: m.group(1) + esc(row["name"]), source)
    source = re.sub(r'(<meta name="keywords" content=")[^"]*', lambda m: m.group(1) + esc(", ".join(keywords(row))), source)

    def ld(match):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        for node in gate_nodes(data):
            kind = node.get("@type")
            if kind in ("MobileApplication", "SoftwareApplication") and REF_RE.search(json.dumps(node)):
                new = {"name": row["name"], "description": lead, "keywords": ", ".join(keywords(row)),
                       "featureList": bullets(row), "alternateName": "Snapport"}
                node.update({k: v for k, v in new.items() if k in node})
            elif kind in ("WebPage", "CollectionPage"):
                node.update({k: v for k, v in (("name", title), ("headline", title), ("description", lead)) if k in node})
            elif kind == "ImageObject" and "caption" in node:
                node["caption"] = row["name"]
        if isinstance(data, dict) and "localized_description" in data:
            data["localized_description"] = lead
        return match.group(1) + json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match.group(3)
    return _LD_RE.sub(ld, source)


def _once(pattern: str, new, source: str, what: str) -> str:
    source, count = re.subn(pattern, new, source, count=1, flags=re.S)
    if not count:
        raise ValueError(f"{what} layout changed")
    return source


def rebuild_intro(source: str, row: dict) -> str:
    """介紹頁:名稱、副標、說明、功能清單整段用現行文案重寫;價格、下載、揭露段沿用。"""
    esc = html.escape
    source = _own_head(source, row, f"{row['name']} — {row['subtitle']} | iOS App")
    source = _once(r"(<main\b[^>]*>\s*<h1[^>]*>).*?(</h1>\s*<p><strong>).*?(</strong></p>)",
                   lambda m: m.group(1) + esc(row["name"]) + m.group(2) + esc(row["subtitle"]) + m.group(3), source, "intro title")
    lines = "".join(f"\n  <p>{esc(line.strip())}</p>" for line in row["description"].split("\n") if line.strip())
    # 「○○是什麼?」下面第一段是一句話介紹(名稱與副標已換),其餘到下一個小標為止都是商店描述。
    source = source.replace("인쇄이란?", "인쇄란?")  # 韓文:母音結尾的詞不接「이」
    source = _once(r"(<main\b.*?<h2>[^<]*Snapport[^<]*</h2>\s*<p>[^<]*</p>)\s*(?:<p>[^<]*</p>\s*)*(?=<h2>)",
                   lambda m: m.group(1) + lines + "\n\n  ", source, "intro description")
    items = "".join(f"\n    <li>{esc(word)}</li>" for word in keywords(row)[:8])
    return _once(r"(<main\b(?:(?!</main>).)*?<h2>[^<]*</h2>\s*<ul>)(?:\s*<li>[^<]*</li>)*\s*(</ul>)",
                 lambda m: m.group(1) + items + "\n  " + m.group(2), source, "intro features")


def rebuild_story(source: str, row: dict) -> str:
    """故事頁:四個畫面的字整段重寫,條列用描述裡的功能。"""
    esc, title = html.escape, f"{row['name']}: {row['subtitle']}"
    source = _own_head(source, row, title)
    source = _once(r'(<amp-story\b[^>]*?\stitle=")[^"]*', lambda m: m.group(1) + esc(title), source, "story title")
    source = _once(r"(<h1>).*?(</h1><p class=\"lead\">).*?(</p>)",
                   lambda m: m.group(1) + esc(row["name"]) + m.group(2) + esc(row["subtitle"]) + m.group(3), source, "story hook")
    # 根目錄那頁是另一個版型(gen_webstories.py):小標寫旅行、第二畫面只有標題、條列的類別叫 b。
    source = re.sub(r'(<div class="kick">)[^<]*(</div>)', r"\1iOS\2", source)
    source = _once(r'(id="what">.*?<h2>).*?</h2>(?:<p class="lead">.*?</p>)?', lambda m: (
        f'{m.group(1)}{esc(row["subtitle"])}</h2><p class="lead">{esc(row["promotionalText"])}</p>'), source, "story what")
    name = "b" if '<p class="b">' in source else "bullet"
    points = "".join(f'<p class="{name}">{esc(point)}</p>' for point in story_points(row))
    source = _once(rf'(id="feat(?:ures)?">.*?<h2>[^<]*</h2>)(?:\s*<p class="{name}">.*?</p>)*', lambda m: m.group(1) + points, source, "story features")
    return _once(r'(id="cta">.*?<h2>).*?(</h2>)', lambda m: m.group(1) + esc(row["name"]) + m.group(2), source, "story cta")


def rebuild_hub(relative: str, source: str, row: dict) -> str:
    """主題頁:名稱、副標、描述重寫;問答清單原本全是證件照文章,改連介紹頁(那裡有這款的完整說明)。"""
    esc = html.escape
    guide = f"{SITE}/en-US/snapport.html" if relative == "hubs/snapport.html" else \
        re.sub(r"hubs/snapport\.html$", "snapport.html", f"{SITE}/{relative}")
    old = html.unescape(re.search(r"<title>(.*?)</title>", source, re.S).group(1))
    source = _own_head(source, row, row["name"] + (" · " + old.rsplit(" · ", 1)[1] if " · " in old else ""))
    source = _once(r'(<h1>).*?(</h1>\s*<p class="lead">).*?(</p>)',
                   lambda m: m.group(1) + esc(row["name"]) + m.group(2) + esc(row["subtitle"]) + m.group(3), source, "hub title")
    return _once(r'(<div class="ll">).*?(</div>)', lambda m: f'{m.group(1)}<a href="{guide}">{esc(row["name"])}</a>{m.group(2)}', source, "hub list")


_DISCLOSURE_RE = re.compile(r'<p class="(?:first-party|publisher)-disclosure"[^>]*>.*?</p>', re.S)
_HOLLOW_RE = re.compile(r'<li\b[^>]*>\s*</li>|<p class="b(?:ullet)?">\s*</p>|<h[1-3]\b[^>]*>\s*</h[1-3]>|<ul\b[^>]*>\s*</ul>|'
                        r'<div class="ll">\s*</div>|<span class="iag-decision-card__fact"[^>]*>\s*</span>', re.S)


def _old_features() -> dict:
    from snapport_reposition import FACE_LINE
    return FACE_LINE


def own_page_problem(relative: str, before: str, after: str, row: dict | None) -> str:
    """付費版自家頁上線前的硬檢查,有一項不對就中止部署:揭露與商標聲明原字保留、沒有空白條列、
    沒有舊功能與證件字、說明與故事條列等於現行文案。回空字串代表通過。"""
    if [_visible(p) for p in _DISCLOSURE_RE.findall(before)] != [_visible(p) for p in _DISCLOSURE_RE.findall(after)]:
        return "揭露聲明被改掉"
    hollow = _HOLLOW_RE.search(after)
    if hollow:
        return "空白條列 " + hollow.group(0)[:60]
    text = html.unescape(page_text(after))
    if intent(text):
        return "證件或舊功能字樣 " + (leftovers(relative, after) or "")
    if row is None:
        return ""
    locale = next((part for part in relative.split("/") if part in _old_features()), "en-US")
    if _old_features()[locale] in text:
        return "舊功能:臉部偵測"
    if row["old_name"] in text and row["old_name"] not in row["name"]:
        return "舊名稱"
    main = after[after.find("<main"):] if "<main" in after else after
    if re.fullmatch(r"[\w-]+/snapport\.html", relative) and not relative.startswith(("hubs/", "stories/", "guides/")):
        shown = [html.unescape(p) for p in re.findall(r"<p>([^<]*)</p>", main)]
        wanted = [line.strip() for line in row["description"].split("\n") if line.strip()]
        if shown[1:1 + len(wanted)] != wanted and shown[:len(wanted)] != wanted:
            return "說明與現行商店文案不同"
    if "stories/" in relative and [html.unescape(p) for p in re.findall(r'<p class="b(?:ullet)?">(.*?)</p>', after, re.S)] != story_points(row):
        return "故事條列與現行文案不同"
    return ""


# 別款頁、目錄頁的「Also on Android」只留連結:安卓版還是證件照定位,後面不可接舊短說明,也不可接 iOS 的新文案。
_PLAY_NOTE_RE = re.compile(r'(<p class="android-play" data-android-play="com\.snapport\.app">(?:(?!</a>|</p>).)*</a>)'
                           r'(?!</p>)(?:(?!</p>).)*</p>', re.S)


def drop_retired_list_items(source: str) -> str:
    """結構化清單裡通往不索引頁的項目拿掉,位置與總數重新編號,跟頁面上看到的卡片一致。"""
    def walk(value):
        if isinstance(value, list):
            return [walk(v) for v in value]
        if not isinstance(value, dict):
            return value
        out = {k: walk(v) for k, v in value.items()}
        items = value.get("itemListElement")
        if isinstance(items, list):
            keep = [v for v in out["itemListElement"] if not (isinstance(v, dict) and links_retired(json.dumps(
                [v.get("url"), v.get("item") if isinstance(v.get("item"), str) else (v.get("item") or {}).get("url")])))]
            if len(keep) != len(items):
                out["itemListElement"] = [{**v, "position": i} if "position" in v else v for i, v in enumerate(keep, 1)]
                if "numberOfItems" in out:
                    out["numberOfItems"] = len(keep)
        return out

    def script(match):
        if not links_retired(match.group(2)):
            return match.group(0)
        try:
            data = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        return (match.group(1) + json.dumps(walk(data), ensure_ascii=False, separators=(",", ":"))
                .replace("</", "<\\/") + match.group(3))
    return _LD_RE.sub(script, source)


_RETIRED_ITEM_RE = re.compile(r'<li\b[^>]*>(?:(?!</li>|<li\b).)*</li>|<article\b[^>]*>(?:(?!</article>|<article\b).)*</article>|'
                              r'<a class="lang-link"[^>]*>(?:(?!</a>).)*</a>', re.S)


def fix_html(relative: str, source: str, rows: dict) -> tuple[str, str]:
    if retired(relative):
        return retire_page(relative, source), "不索引"
    if relative in policy()["retained_pages"]:
        return retained_page(relative, source, rows["en-US"]), "補內容"
    row = row_for(relative, source, rows)
    source = re.sub(r"\(such as Snapport, (?=[A-Z])", "(such as ", source)  # 舉例清單只去掉這一款,不整句刪
    # 索引頁裡通往不索引頁的項目、影片卡片、按鈕整個拿掉,不留沒有標題的半張卡。
    source = _RETIRED_ITEM_RE.sub(lambda m: "" if links_retired(m.group(0)) else m.group(0), source)
    source = drop_retired_list_items(source)
    source = _PLAY_NOTE_RE.sub(r"\1</p>", source)
    if relative.endswith("guides/snapport.html"):
        if row is None:
            return source, ""
        result = fix_guide(source, row)
        if not policy()["own_page_play_links"]:
            result = drop_play(result)
        return _fix_attributes(_fix_ld(result, row, True), row, True), "指南頁"
    if is_article(relative, source):
        if relative.endswith(_APP_ARTICLES):
            source = drop_app_article(source)
        if mentions_paid(source):
            source = drop_app_passages(source)
        with paid_only():
            result = gate.clean_html(unlink_own_pages(drop_cards(_OLD_FEATURES_RE.sub("", source))), relative)
        return drop_empty_faq(neutral_article(drop_app_data(result))), "文章"
    original = source
    if own_page(relative):
        if row:
            source = _FACTS_RE.sub(lambda m: m.group(0) if set(html.unescape(x) for x in re.findall(
                r'__fact"[^>]*>([^<]*)<', m.group(0))) <= {*keywords(row), *bullets(row)} else "", source)
            if "hubs/" in relative:
                source = rebuild_hub(relative, source, row)
            elif "stories/" in relative:
                source = rebuild_story(source, row)
            elif relative.count("/") == 1 and relative.split("/")[0] in rows:
                source = rebuild_intro(source, row)
        source = drop_article_items(drop_article_links(source), relative, row)
        if not policy()["own_page_play_links"]:
            source = drop_play(source)
    if not intent(page_text(source)):
        return source, "自家頁" if source != original else ""
    whole = own_page(relative)
    if whole:
        # 首屏卡片的關鍵字小標:只要有一個是舊證件關鍵字,整排就是舊的(「student」「badge photo」不在詞表裡)。
        source = _FACTS_RE.sub(lambda m: "" if intent(page_text(m.group(0))) else m.group(0), source)
    result = _fix_attributes(_fix_entries(_fix_ld(source, row, whole), row, whole), row, whole)
    if not whole and not is_directory(relative, source) and intent(page_text(result)):
        with paid_only():
            dropped = gate.clean_html(result, "general/" + relative.replace("snapport", "app"))
        return neutral_article(drop_app_data(dropped)), "拿掉付費版"
    return result, "自家頁" if whole else "換字" if result != original else ""


_FACTS_RE = re.compile(r'\s*<div class="iag-decision-card__facts">(?:(?!</div>).)*</div>', re.S)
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


def swap_old_copy(source: str, row: dict | None, rows: dict, article: bool = False) -> str:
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
    parts = re.split(r"(<script\b.*?</script>)", source, flags=re.S)
    for index, part in enumerate(parts):
        forms = (quoted, str) if part.startswith("<script") else (html.escape,)
        for old, new in pairs:
            for form in forms:
                part = part.replace(form(old), form(new))
        parts[index] = part
    return "".join(parts)


def fix_file(relative: str, source: str, rows: dict) -> tuple[str, str]:
    if not handled(relative):
        return source, ""
    if not relative.endswith(".html"):
        result = fix_sitemap(source)
        return result, "網站地圖" if result != source else ""
    row = row_for(relative, source, rows)
    swapped = swap_old_copy(source, row, rows, is_article(relative, source) and not own_page(relative))
    result, kind = fix_html(relative, swapped, rows)
    return result, kind or ("換字" if result != source else "")


def walk(pages: Path):
    for directory, subdirs, files in os.walk(pages):
        subdirs[:] = sorted(d for d in subdirs if d not in SKIP_DIRS)
        for name in sorted(files):
            path = Path(directory) / name
            if name.endswith(TEXT_SUFFIXES) and not name.startswith(".") and not path.is_symlink():
                yield path


# 資料檔的識別碼、來源查詢句是固定鍵(別的檔與雜湊都用它對應),改版也不改名,檢查時不算文案。
_KEY_FIELDS = frozenset("record_id route_id route_slug slug persona_slug source_persona_query".split())
_SLUG_RE = re.compile(r"(?<![\w-])(?:[\w-]+:)*[a-z0-9]+(?:-[a-z0-9]+){2,}(?![\w-])")


def _copy_only(value):
    if isinstance(value, dict):
        return {k: _copy_only(v) for k, v in value.items() if k not in _KEY_FIELDS}
    return [_copy_only(v) for v in value] if isinstance(value, list) else value


def _data_chunks(relative: str, source: str) -> list[str]:
    def paid(text: str) -> bool:
        return bool(REF_RE.search(text)) and not LITE_RE.search(text)

    def entries(data) -> list[str]:
        return [json.dumps(_copy_only(n), ensure_ascii=False) for n in gate_nodes(data) if _is_entry(n)]
    if relative.endswith((".json", ".jsonld")):
        return entries(json.loads(source))
    if relative.endswith(".jsonl"):
        return [text for line in source.split("\n") if line.strip() and paid(line) for text in entries(json.loads(line))]
    if relative.endswith(".csv"):
        table = list(csv.reader(io.StringIO(source, newline="")))
        return [" \n ".join(cell for key, cell in zip(table[0], line) if key not in _KEY_FIELDS)
                for line in table[1:] if paid(" ".join(line))]
    if relative.endswith(".xml"):
        return [m.group(0) for m in re.finditer(r"<(item|entry|url)\b.*?</\1>", source, re.S) if paid(m.group(0))]
    if relative.endswith(".svg"):
        return [source]
    return [line for line in source.split("\n") if paid(line)]


def leftovers(relative: str, source: str) -> str:
    """連到付費版又帶證件字的那一句;沒有就回空字串。清單類檔案只看付費版自己的條目。"""
    if not REF_RE.search(source):
        return ""
    if relative.endswith(".html"):
        note = _PLAY_NOTE_RE.search(source)
        if note:
            return "安卓列後面還接著說明:" + _visible(note.group(0)).strip()[:120]
        chunks = entry_text(source) if is_directory(relative, source) and not own_page(relative) else [page_text(source)]
    else:
        chunks = [_SLUG_RE.sub(" ", _URL_RE.sub(" ", chunk)) for chunk in _data_chunks(relative, source)]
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
    stats: dict = {"scanned": 0, "changed": {}, "pinned": [], "failed": [], "left": {}, "own": {}, "data_left": {}}
    for path in walk(pages):
        relative = path.relative_to(pages).as_posix()
        if dry_run is False and not handled(relative):
            continue
        try:
            source = path.read_bytes().decode("utf-8", errors="surrogateescape")
        except OSError:
            continue
        if not mentions_paid(source):
            continue
        stats["scanned"] += 1
        if relative in pinned:
            stats["pinned"].append(relative)
            continue
        own = relative.endswith(".html") and own_page(relative) and not retired(relative)
        try:
            result, kind = fix_file(relative, source, rows)
            left = leftovers(relative, result)
            problem = own_page_problem(relative, source, result, row_for(relative, source, rows)) if own else ""
        except Exception as error:  # noqa: BLE001 別的頁改不動不該擋下整站部署;自家頁改不動就中止
            if own:
                stats["own"][relative] = f"{type(error).__name__} {error}"
            else:
                stats["failed"].append(f"{relative}: {type(error).__name__} {error}")
            continue
        if problem:
            stats["own"][relative] = problem
        if left:
            stats["left" if handled(relative) else "data_left"][relative] = left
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
                      "pinned": len(stats["pinned"]), "failed": stats["failed"][:20], "left": len(stats["left"]),
                      "own": len(stats["own"]), "data_left": len(stats["data_left"])}, ensure_ascii=False))
    for name in ("own", "left", "data_left"):
        for relative, text in list(stats[name].items())[:20]:
            print(f"{name} {relative}: {text}")
    if stats["own"]:
        # 付費版自家頁有一頁不對就中止:審核員會點進來看,不可帶著舊功能或缺揭露的頁上線。
        print(f"::error::snapport_general_photo: {len(stats['own'])} own pages do not match the current store copy")
        return 1
    if args.command == "apply":
        # 其他頁單頁沒改好不擋整站;由 check 與每日巡查抓。
        if stats["left"] or stats["failed"]:
            print(f"::warning::snapport_general_photo: {len(stats['left'])} left, {len(stats['failed'])} failed")
        return 0
    return 1 if stats["left"] or stats["failed"] or stats["data_left"] or any(stats["changed"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
