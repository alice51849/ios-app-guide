#!/usr/bin/env python3
"""Snapport 兩款指南站自家頁改新定位:人像照片依尺寸裁切與列印。

rulings/2026-12-26_0907_round.md 卡六第二段。頁面由多支產生器寫出,手改產出會被
重產蓋回,所以和 ``snapport_doc_gate`` 一樣在部署前只改部署產物:整頁用同一個
模板重寫,不沿用舊頁的任何宣傳文字。

* ``build``(00_GrowthEngine):從 ``aso/pending_copy``(標語)與 ``data/*_full.json``
  (線上商店描述,只讀不改)挑出不含證件字眼的句子,寫成 ``CONTENT``;Snapport Lite 讀
  ``data/snapportlite_live_desc.json``(1.0.10 線上讀回;沒有換背景、修飾、範本更新檢查)。
* ``apply``(Guide pages.yml,排在 snapport_doc_gate 之前):重寫 Snapport Lite 各語言的自家頁(付費版見 ``APPLY``)。下載鈕連結、價格句、揭露聲明沿用該語言現有自家頁。

本檔與 ``data/snapport_reposition.json`` 是正本,Guide ``_engine/geo/`` 逐 byte 鏡像。
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import sys
import unicodedata

import snapport_doc_gate as gate

GEO = Path(__file__).resolve().parent
CONTENT = GEO / "data" / "snapport_reposition.json"
APPS = {"snapport": "Snapport", "snapportlite": "Snapport Lite"}
# 付費版 1.2.7 起自家頁由產生器直接寫新文案(data/store_copy_guard.json),這裡的付費版稿還寫著
# 臉部導引與換背景,套上去會把已拿掉的功能寫回來;所以部署時只改 Lite。
APPLY = ("snapportlite",)
MARKER = gate.REPOSITIONED
SITE_PATH = "/ios-app-guide"
ORIGIN = "https://open.cait518.cc" + SITE_PATH
# 捷克、克羅埃西亞等語的「眼睛」去掉變音符號後會撞到印度 OCI 證件詞。
_EYES_RE = re.compile(r"\b[Oo]či\b")


def has_intent(text: str) -> bool:
    return gate.has_intent(_EYES_RE.sub("", unicodedata.normalize("NFC", text)))


# 兩平台偵測引擎不同(iOS 用蘋果、Android 用 Google ML Kit),站上只寫「裝置端臉部偵測」。
FACE_LINE = {
    "ar-SA": "كشف الوجه على الجهاز، مع أدلة أعلى الرأس وخط العينين والذقن",
    "bn-BD": "অন-ডিভাইস মুখ সনাক্তকরণ",
    "ca": "Detecció facial al dispositiu amb guies per al cap, els ulls i la barbeta",
    "cs": "Detekce obličeje přímo v zařízení s vodítky pro temeno, oči a bradu",
    "da": "Ansigtsgenkendelse på enheden med guider til hovedtop, øjenlinje og hage",
    "de-DE": "Gesichtserkennung auf dem Gerät, mit Linien für Kopfoberkante, Augen und Kinn",
    "el": "Ανίχνευση προσώπου στη συσκευή, με οδηγούς για κορυφή κεφαλιού, μάτια και πηγούνι",
    "en-AU": "On-device face detection with head-top, eye-line and chin guides",
    "en-CA": "On-device face detection with head-top, eye-line and chin guides",
    "en-GB": "On-device face detection with head-top, eye-line and chin guides",
    "en-US": "On-device face detection with head-top, eye-line, and chin guides",
    "es-ES": "Detección facial en el dispositivo, con guías de cabeza, ojos y mentón",
    "es-MX": "Detección facial en el dispositivo con guías para la parte superior de la cabeza, línea de ojos y barbilla",
    "fi": "Laitteessa toimiva kasvojentunnistus, jossa pään, silmien ja leuan ohjaimet",
    "fr-CA": "Détection du visage sur l’appareil avec guides du sommet de la tête, des yeux et du menton",
    "fr-FR": "Détection du visage sur l'appareil, avec repères sommet de la tête, ligne des yeux et menton",
    "gu-IN": "ડિવાઇસ પર ચહેરા શોધ, માથાની ટોચ, આંખની લાઇન, ચિન ગાઇડ્સ",
    "he": "זיהוי פנים על המכשיר, עם מדריכים לקצה הראש, קו העיניים והסנטר",
    "hi": "डिवाइस पर चेहरा पहचान; सिर-शीर्ष, आँख-रेखा और ठुड्डी गाइड",
    "hr": "Prepoznavanje lica na uređaju s vodilicama za vrh glave, oči i bradu",
    "hu": "Eszközön futó arcfelismerés fejtető-, szemvonal- és állvezetőkkel",
    "id": "Deteksi wajah di perangkat, dengan panduan puncak kepala, mata, dan dagu",
    "it": "Rilevamento del volto sul dispositivo, con guide per sommità del capo, occhi e mento",
    "ja": "端末上の顔検出と、頭頂・目線・あごのガイド",
    "kn-IN": "ಆನ್-ಡಿವೈಸ್ ಮುಖ ಪತ್ತೆ, ತಲೆಯ ಮೇಲೆ, ಕಣ್ಣು-ಸಮತಲ, ಮತ್ತು ಹನಿಯ ಮಾರ್ಗದರ್ಶಿಗಳು",
    "ko": "기기에서 얼굴을 감지하고 머리 위, 눈높이, 턱 가이드를 표시",
    "ml-IN": "ഓൺ-ഡിവൈസ് മുഖം കണ്ടെത്തൽ, തല-മുകളിൽ, കണ്ണ്-ലൈൻ, ചിൻ മാർഗ്ഗനിർദ്ദേശങ്ങൾ",
    "mr-IN": "ऑन-डिव्हाइस चेहरा शोधणे, डोके-टॉप, डोळे-रेषा, आणि हनुवटी मार्गदर्शकांसह",
    "ms": "Pengesanan wajah pada peranti dengan panduan bahagian atas kepala, garisan mata dan dagu",
    "nl-NL": "Gezichtsdetectie op het apparaat met hulplijnen voor kruin, ogen en kin",
    "no": "Ansiktsgjenkjenning på enheten med guider for hodetopp, øyelinje og hake",
    "or-IN": "ଡିଭାଇସରେ ମୁହଁ ଚିହ୍ନଟ ସହିତ ମୁଣ୍ଡ, ଆଖି ଓ ଥୋଡ଼ ଗାଇଡ୍",
    "pa-IN": "ਡਿਵਾਈਸ 'ਤੇ ਚਿਹਰਾ ਪਛਾਣ, ਸਿਰ-ਉਪਰ, ਅੱਖ-ਲਾਈਨ ਅਤੇ ਚਿਨ ਗਾਈਡ ਦੇ ਨਾਲ",
    "pl": "Wykrywanie twarzy na urządzeniu z prowadnicami czubka głowy, linii oczu i brody",
    "pt-BR": "Detecção facial no dispositivo, com guias de topo da cabeça, olhos e queixo",
    "pt-PT": "Deteção de rosto no dispositivo, com guias para topo da cabeça, linha dos olhos e queixo",
    "ro": "Detectare facială pe dispozitiv, cu ghidaje pentru creștet, linia ochilor și bărbie",
    "ru": "Распознавание лица на устройстве, с линиями макушки, глаз и подбородка",
    "sk": "Detekcia tváre v zariadení s vodidlami pre temeno, oči a bradu",
    "sl-SI": "Zaznavanje obraza na napravi z vodili za vrh glave, linijo oči in brado",
    "sv": "Ansiktsigenkänning på enheten med guider för hjässa, ögonlinje och haka",
    "ta-IN": "சாதனத்தில் முக கண்டறிதல், தலை-மேல், கண்-வரி மற்றும் தாடை வழிகாட்டிகள்",
    "te-IN": "ఆన్-డివైస్ ముఖ గుర్తింపు, హెడ్-టాప్, ఐ-లైన్, చిన్ గైడ్లు",
    "th": "ตรวจจับใบหน้าบนอุปกรณ์ พร้อมไกด์ยอดศีรษะ แนวตา และคาง",
    "tr": "Cihazda yüz algılama; baş üstü, göz hizası ve çene kılavuzları",
    "uk": "Розпізнавання облич на пристрої з напрямними для верхівки, лінії очей і підборіддя",
    "ur-PK": "ڈیوائس پر چہرہ شناخت کے ساتھ ہیڈ ٹاپ، آئی لائن، اور چن گائیڈز",
    "vi": "Nhận diện khuôn mặt trên thiết bị, có đường đỉnh đầu, mắt và cằm",
    "zh-Hans": "设备端人脸侦测，含头顶、眼线、下巴导引",
    "zh-Hant": "在裝置上偵測臉部，提供頭頂、眼線與下巴指引",
}
# 功能清單寫的是蘋果版商店描述;Play 版描述較少,清單上方標明平台。
PLATFORM_NOTE = "iPhone / iPad"


# ---------------------------------------------------------------- build

def _sections(description: str) -> list[list[str]]:
    """商店描述裡「小標＋條列」的段落;條列去掉項目符號。"""
    out = []
    for block in re.split(r"\n\s*\n", description.strip()):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if len(lines) >= 2 and all(line[0] in "•-・" for line in lines[1:]):
            out.append([lines[0]] + [line[1:].strip() for line in lines[1:]])
    return out


def _section(rows: list[str]) -> dict:
    items = [item for item in rows[1:] if not has_intent(item)]
    if not items or has_intent(rows[0]):
        raise ValueError(f"section emptied: {rows[0]!r}")
    return {"heading": rows[0], "items": items}


def locale_content(key: str, description: str, tagline: str) -> dict:
    """只挑兩款描述裡與尺寸裁切、列印、隱私有關的段落;其他(開頭段、尺寸清單、
    注意事項、語言數、Duo)一律不取。"""
    found = _sections(description)
    if key == "snapport":
        if len(found) != 5:
            raise ValueError(f"expected 5 sections, got {len(found)}")
        size, align, background, export, private = found
        # 尺寸段只取「自訂尺寸」一條:前兩條是證件範本與各國尺寸。
        size = [size[0], size[3]]
        price = []
    else:
        # 1.0.10:解鎖、尺寸、臉部、匯出是條列;隱私是「小標＋一段」。
        if len(found) != 4:
            raise ValueError(f"expected 4 sections, got {len(found)}")
        unlock, size, align, export = found
        private = [line.strip() for line in
                   re.split(r"\n\s*\n", description.strip())[-1].split("\n") if line.strip()]
        if len(private) != 2:
            raise ValueError("no privacy paragraph")
        price = unlock[1:]
    picked = [size, align, export, private]
    if key == "snapport":
        picked.insert(2, background)
    if has_intent(tagline):
        raise ValueError(f"tagline has intent words: {tagline!r}")
    return {"tagline": tagline,
            "sections": [_section(rows) for rows in picked],
            "price_items": price}


def _tagline(copy: dict) -> str:
    """副標帶證件尺寸(pt 的 3x4)時,改用名稱冒號後的那段。"""
    if not has_intent(copy["subtitle"]):
        return copy["subtitle"]
    return re.split(r"[:：]", copy["name"], maxsplit=1)[-1].strip()


def build(root: Path) -> dict:
    content = {}
    for key in APPS:
        source = "snapportlite_live_desc" if key == "snapportlite" else f"{key}_full"
        data = json.loads((root / "data" / f"{source}.json").read_text(encoding="utf-8"))
        data = data.get("locales", data)
        pending = json.loads((root / "aso" / "pending_copy" / f"{key}.json")
                             .read_text(encoding="utf-8"))["locales"]
        content[key] = {
            locale: locale_content(key, data[locale]["description"], _tagline(pending[locale]))
            for locale in sorted(pending)}
    for locale, copy in content["snapport"].items():
        copy["sections"][1]["items"][0] = FACE_LINE[locale]
    return content


# ---------------------------------------------------------------- apply

def _first(pattern: str, source: str) -> str:
    found = re.search(pattern, source, re.S)
    return found.group(0) if found else ""


def chrome(source: str, brand: str) -> dict:
    """從該語言現有自家頁取:價格句、下載小標、按鈕字、揭露聲明。冪等。"""
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", source, re.S)
    old_name = h1.group(1).strip() if h1 else brand
    download = re.search(
        r"<h2>([^<]*)</h2>\s*<p>\s*<a href=\"https://apps\.apple\.com/[^\"]*\">([^<]*)</a>", source)
    closed = None if download else re.search(
        r'<h2>([^<]*)</h2>\s*(<p class="market-availability"[^>]*>.*?</p>(?:\s*<p><a [^>]*>[^<]*</a></p>)?)',
        source, re.S)
    download = download or closed
    if not download:
        raise ValueError("no download section")
    before = source[:download.start()]
    price = re.findall(r"<h2>([^<]*)</h2>\s*<p>(.*?)</p>", before, re.S)
    if not price:
        raise ValueError("no price section")
    cta = "" if closed else download.group(2).replace(old_name, brand)
    market = closed.group(2) if closed else ""
    if not closed and (has_intent(cta) or not cta.strip()):
        raise ValueError(f"unusable button text: {cta!r}")
    return {
        "price_heading": price[-1][0], "price": price[-1][1],
        "download_heading": download.group(1), "cta": cta, "market": market,
        "banner": _first(r'<p class="first-party-disclosure"[^>]*>.*?</p>', source),
        "publisher": _first(r'<p class="publisher-disclosure"[^>]*>.*?</p>', source),
        "publisher_ld": _first(
            r'<script type="application/ld\+json" data-first-party-disclosure="publisher">.*?</script>',
            source),
    }


def store_links(source: str, fallback: str, closed: bool = False) -> tuple[str, str]:
    def find(host):
        for text in (source, fallback):
            for url in gate.STORE_RE.findall(text):
                url = url.rstrip(").,")
                if host in url and "write-review" not in url and "showAllReviews" not in url:
                    return url if "&amp;" in url else url.replace("&", "&amp;")
        return ""
    apple, play = find("apps.apple.com"), find("play.google.com")
    if closed:
        return "", ""
    if not apple:
        raise ValueError("no App Store link")
    return apple, play


def _url(relative: str) -> str:
    return f"{ORIGIN}/{relative}"


def render(relative: str, source: str, key: str, content: dict, parts: dict,
           links: tuple[str, str]) -> str:
    brand, esc = APPS[key], html.escape
    opening = re.search(r"<html\b[^>]*>", source)
    lang = re.search(r'lang="([^"]+)"', opening.group(0)) if opening else None
    lang = lang.group(1) if lang else "en"
    rtl = ' dir="rtl"' if lang.split("-")[0] in ("ar", "he", "ur") else ""
    title = f"{brand} — {content['tagline']}"
    description = f"{content['tagline']}. {content['sections'][-2]['items'][0]}"
    apple, play = links
    alternates = re.findall(r'<link rel="alternate" hreflang="[^"]*" href="[^"]*">', source)
    banner_meta = _first(r'<meta name="apple-itunes-app"[^>]*>', source)
    canonical = (_first(r'<link rel="canonical" href="[^"]*">', source)
                 or f'<link rel="canonical" href="{_url(relative)}">')
    page_url = re.search(r'href="([^"]*)"', canonical).group(1)
    image = f"{ORIGIN}/stories/img/{key}-icon.jpg"
    app_ld = json.dumps({
        "@context": "https://schema.org", "@type": "MobileApplication", "name": brand,
        "operatingSystem": "iOS", "applicationCategory": "PhotographyApplication",
        "description": description, "url": html.unescape(apple) or _url(relative)},
        ensure_ascii=False).replace("</", "<\\/")
    # 下游的 portfolio_app_catalog_api 讀自家頁的 keywords 當搜尋詞,缺了整站部署失敗。
    keywords = ",".join([brand, content["tagline"],
                         *[section["heading"] for section in content["sections"]]])
    head = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta name="{MARKER}" content="1">',
        f"<title>{esc(title)}</title>",
        f'<meta name="description" content="{esc(description)}">',
        f'<meta name="keywords" content="{esc(keywords)}">',
        '<meta name="robots" content="index,follow,max-image-preview:large">',
        canonical, *alternates, banner_meta,
        '<meta property="og:type" content="product">',
        f'<meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description)}">',
        f'<meta property="og:url" content="{page_url}">',
        f'<meta property="og:image" content="{image}">',
        '<meta name="twitter:card" content="summary">',
        f'<link rel="stylesheet" href="{SITE_PATH}/assets/guide-premium-v1.css">',
        f'<script type="application/ld+json">{app_ld}</script>',
        parts["publisher_ld"],
    ]
    body = [
        parts["banner"], "<main>",
        f"<h1>{brand}</h1>",
        f"<p><strong>{esc(content['tagline'])}</strong></p>",
        f'<p><img src="{SITE_PATH}/stories/img/{key}-icon.jpg" alt="{brand}" width="128" height="128"></p>',
    ]
    body.append(f'<p class="platform-note"><strong>{PLATFORM_NOTE}</strong></p>')
    for section in content["sections"]:
        body.append(f"<h2>{esc(section['heading'])}</h2>")
        body.append("<ul>" + "".join(f"<li>{esc(item)}</li>" for item in section["items"]) + "</ul>")
    # 價格小標、價格句要緊貼下載段:chrome() 重跑時靠這個順序認位置。
    if content["price_items"]:
        body.append("<ul>" + "".join(f"<li>{esc(item)}</li>" for item in content["price_items"]) + "</ul>")
    body.append(f"<h2>{parts['price_heading']}</h2>\n<p>{parts['price']}</p>")
    body.append(f"<h2>{parts['download_heading']}</h2>\n"
                + (parts["market"] or f'<p><a href="{apple}">{parts["cta"]}</a></p>'))
    if play:
        package = "com.snapport.app" if key == "snapport" else "com.alice51849.SnapportLite"
        body.append(f'<p class="android-play" data-android-play="{package}">Android: '
                    f'<a href="{play}" rel="noopener">Google Play</a></p>')
    body += [parts["publisher"], "</main>"]
    return (f'<!DOCTYPE html>\n<html lang="{lang}"{rtl}>\n<head>\n'
            + "\n".join(x for x in head if x) + "\n</head>\n<body>\n"
            + "\n".join(x for x in body if x) + "\n</body>\n</html>\n")


def targets(pages: Path) -> list[tuple[str, str, str]]:
    """(相對路徑, app, 語言)。本批只改各語言的自家頁;guides／hubs／stories／videos 與
    apps/ 決策頁要保留原頁型改字,另批處理。"""
    found = []
    for key in APPLY:
        for locale in json.loads(CONTENT.read_text(encoding="utf-8"))[key]:
            if (pages / locale / f"{key}.html").is_file():
                found.append((f"{locale}/{key}.html", key, locale))
    return sorted(found)


def apply_tree(pages: Path, content: dict) -> dict:
    rows = targets(pages)
    stats = {"changed": 0, "unchanged": 0, "failed": []}
    cache: dict[tuple[str, str], tuple[dict, str]] = {}
    # 先把各語言自家頁的素材讀齊,再開始改寫。
    for key in APPLY:
        for locale in content[key]:
            path = pages / locale / f"{key}.html"
            if path.is_file():
                source = path.read_text(encoding="utf-8")
                try:
                    cache[key, locale] = (chrome(source, APPS[key]), source)
                except ValueError as error:
                    stats["failed"].append(f"{locale}/{key}.html: {error}")
    for relative, key, locale in rows:
        path = pages / relative
        source = path.read_text(encoding="utf-8")
        try:
            if (key, locale) not in cache or locale not in content[key]:
                raise ValueError("no source page or copy for locale")
            parts, fallback = cache[key, locale]
            result = render(relative, source, key, content[key][locale], parts,
                            store_links(source, fallback, bool(parts["market"])))
        except ValueError as error:
            # 改不了的頁面原樣留著,後面的 snapport_doc_gate 仍會拿掉下載鈕。
            stats["failed"].append(f"{relative}: {error}")
            continue
        if result == source:
            stats["unchanged"] += 1
        else:
            path.write_text(result, encoding="utf-8")
            stats["changed"] += 1
    return stats


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "apply"))
    parser.add_argument("--pages", type=Path, help="apply:部署產物根目錄")
    parser.add_argument("--root", type=Path, default=GEO.parent, help="build:00_GrowthEngine 根目錄")
    args = parser.parse_args(argv)
    if args.command == "build":
        CONTENT.write_text(json.dumps(build(args.root), ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8")
        return 0
    if args.pages is None:
        parser.error("apply needs --pages")
    stats = apply_tree(args.pages.resolve(), json.loads(CONTENT.read_text(encoding="utf-8")))
    print(json.dumps(stats, ensure_ascii=False))
    if stats["failed"]:
        print(f"::warning::snapport_reposition: {len(stats['failed'])} page(s) not rewritten")
    return 0


if __name__ == "__main__":
    sys.exit(main())
