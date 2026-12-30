#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每-app「可被 AI 引用」指南頁生成器(做到極致 · 全 20 app)。

為每個 app 產一個獨特、誠實、有用、schema 豐富的「怎麼選 X app + 推薦」頁,
鎖定最高購買意圖查詢,讓 ChatGPT/Google/Perplexity 有可引用的來源並點名你的 app。
內容由 OpenAI 依「真實功能(registry+ASO 描述)+ AI 實際推的競品(aeo_sov.json)」生成,
誠實、不灌詞、不對競品做不實宣稱、不捏造評分。

不碰 app code。

    python geo/aeo_guide.py                 # 全部 app(英文)
    python geo/aeo_guide.py scanto cyca     # 指定
    python geo/aeo_guide.py --publish       # 並 git push + IndexNow
"""
import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "social"))
from videogen.registry import APPS, APPSTORE, appstore_url  # noqa: E402
from appstore_live import live_app_keys  # noqa: E402
import gen_store_attribution  # noqa: E402
import new_url_freeze  # noqa: E402
import store_copy_guard  # noqa: E402

# Campaign token for this page family.  gen_store_attribution.py is the
# single authority on ?ct= for the whole tree and it runs last, *after*
# gen_app_store_qr_ctas.py has already hashed the page's first App Store
# link into the QR image file name.  Minting a different token here would
# leave the printed QR code pointing at a campaign the button no longer
# uses, so take the final token from the same function the rewrite uses.
GUIDE_CAMPAIGN = gen_store_attribution.campaign_token("guides/page.html")
from answer_personas import PERSONAS  # noqa: E402
from site_config import PUBLIC_SITE  # noqa: E402

PAGES = os.environ.get("GEO_PAGES", os.path.join(HERE, "pages"))
GUIDES = os.path.join(PAGES, "guides")
DATA = os.path.join(ROOT, "data")
SITE = os.environ.get("GEO_SITE", PUBLIC_SITE).rstrip("/")
SOV = os.path.join(HERE, "reports", "aeo_sov.json")
try:
    OPENAI_KEY = open(os.path.expanduser("~/.openai_key")).read().strip()
except OSError:
    OPENAI_KEY = ""  # 免費 batch(Copilot 親撰內容)不需 key;僅 OpenAI 生成路徑才用得到
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
e = html.escape

KEY2DATA = {
    "snapport": "snapport_full.json", "sononote": "sono_full.json", "cvdesk": "cv_full.json",
    "picclear": "picclear_full.json", "scanto": "scanto_full.json", "cyca": "cyca_full.json",
    "gmoney": "gmoney_full.json", "hourstag": "hourstag_full.json", "lockhour": "lockhour_full.json",
    "unblurry": "unblurry_full.json", "photocream": "photocream_full.json",
    "lumiletters": "letters_lite_full.json", "lumimath": "math_planet_full.json",
    "lumimission": "mission_routines_full.json", "lumiweather": "weather_full.json",
    "lumiletterspro": "letters_pro_full.json", "lumimathpro": "math_pro_full.json",
    "lumimissionpro": "mission_pro_full.json", "lumibopomofo": "bopomofo_full.json",
    "lumibopomofopro": "bopomofo_pro_full.json",
    "wordmate": "wordmate_full.json",
}
SCHEMA_CAT = {"photo-utility": "MultimediaApplication", "productivity": "BusinessApplication",
              "finance": "FinanceApplication", "health": "HealthApplication",
              "education": "EducationalApplication", "kids": "EducationalApplication"}

# 2026-09-23:JSON-LD 加真實 price(2026-10-31 起不輸出評分;AEO 優化 —— AI 助理引用時更容易判斷「這是
# 可信的實際商品」)。資料只認 ~/.growth-private/app_store_facts_cache.json(來源
# itunes.apple.com/lookup 的真實回應,見該檔 "source" 欄位),絕不捏造。快取不存在、
# 該 app 沒有條目、或資料超過 60 天沒更新,一律不寫這兩個欄位(寧可缺,不可假)。
FACTS_CACHE_PATH = os.path.expanduser("~/.growth-private/app_store_facts_cache.json")
FACTS_MAX_AGE_DAYS = 60


def _load_facts_cache():
    try:
        with open(FACTS_CACHE_PATH, encoding="utf-8") as fh:
            return json.load(fh).get("entries", {})
    except (OSError, json.JSONDecodeError):
        return {}


_FACTS = _load_facts_cache()


def real_offer_and_rating(key):
    """回傳 (offers, None) — offers 為 dict 或 None。只用實測快取,絕不捏造;評分不輸出。"""
    app_id = APPSTORE.get(key, "")
    entry = _FACTS.get(f"{app_id}|US") if app_id else None
    if not entry or not entry.get("live"):
        return None, None
    retrieved = entry.get("retrieved_at", "")
    try:
        age_days = (date.today() - date.fromisoformat(retrieved[:10])).days
    except ValueError:
        age_days = FACTS_MAX_AGE_DAYS + 1
    if age_days > FACTS_MAX_AGE_DAYS:
        return None, None
    offers = None
    price = entry.get("app_binary_price")
    currency = entry.get("currency")
    if price is not None and currency:
        offers = {"@type": "Offer", "price": price, "priceCurrency": currency,
                  "availability": "https://schema.org/InStock"}
    # 不輸出評分:發行者替自家 App 標的 aggregateRating 屬於 Google 評論摘要規範
    # 禁止的自我評論標記(同 gen_app_store_facts.py 只留 offers 的做法)。
    # 保留雙值回傳只為相容既有呼叫端,評分一律 None。
    return offers, None


def en_desc(key):
    # 新 app 不必逐一登記:預設用 <key>_full.json,KEY2DATA 只保留檔名不同的例外
    fn = KEY2DATA.get(key) or f"{key}_full.json"
    if not os.path.exists(os.path.join(DATA, fn)):
        return ""
    d = json.load(open(os.path.join(DATA, fn), encoding="utf-8"))
    d = store_copy_guard.guarded_locales(key, d)
    return (d.get("en-US", {}).get("description") or "")[:700]


def reviewed_content(key, locale):
    """已審定稿(data/guide_reviewed/<key>.json)優先:重產不得讓模型帶回不實功能宣稱。"""
    path = os.path.join(HERE, "data", "guide_reviewed", f"{key}.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh).get(locale)


def competitors(key):
    if not os.path.exists(SOV):
        return []
    data = json.load(open(SOV, encoding="utf-8"))
    for r in data.get("results", []):
        if r["key"] == key:
            return [c for c, _ in r.get("top_competitors", [])][:5]
    return []


def gaps(key):
    if not os.path.exists(SOV):
        return []
    data = json.load(open(SOV, encoding="utf-8"))
    for r in data.get("results", []):
        if r["key"] == key:
            return r.get("gap_queries", [])[:5]
    return []


def openai_json(system, user, max_tokens=900, retries=3):
    body = json.dumps({"model": OPENAI_MODEL,
                       "messages": [{"role": "system", "content": system},
                                    {"role": "user", "content": user}],
                       "response_format": {"type": "json_object"},
                       "temperature": 0.5, "max_tokens": max_tokens}).encode()
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=body,
                                         headers={"Authorization": f"Bearer {OPENAI_KEY}",
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(json.loads(r.read().decode())["choices"][0]["message"]["content"])
        except Exception as ex:  # noqa: BLE001
            last = ex
            time.sleep(1.5 * (attempt + 1))
    raise last


SYS = ("You write honest, genuinely useful 'how to choose + recommendation' guide content for "
       "iOS apps, the kind that AI assistants and Google would cite. Be specific and truthful. "
       "Do NOT invent ratings/stats. Do NOT make false claims about competitors (mention them "
       "neutrally as reference points only). Only claim 'pay once / no subscription / on-device / "
       "no ads' if the provided app facts support it. Output strict JSON.")


def gen_content(key):
    reviewed = reviewed_content(key, "en")
    if reviewed:
        return reviewed
    a = APPS[key]
    comps = competitors(key)
    g = gaps(key)
    user = (f"APP: {a['name']}\nOne-liner: {(a.get('sub') or '').replace(chr(10),' ')}\n"
            f"Category: {a.get('category')}\nKey facts (true): {', '.join(a.get('cta_bullets', []))}\n"
            f"Keywords: {', '.join(a.get('keywords', [])[:8])}\n"
            f"App Store description (excerpt): {en_desc(key)}\n"
            f"Competitors AI currently names: {', '.join(comps) or 'n/a'}\n"
            f"High-intent user questions to answer: {', '.join(g) or 'n/a'}\n\n"
            'Return JSON: {"title": "<=60 chars, includes the category + iPhone", '
            '"meta": "<=155 chars", "intro": "2-3 sentences on the problem and who it is for", '
            '"criteria": ["4-6 honest things to look for in this kind of app"], '
            '"why": "2-3 sentences honestly positioning THIS app and why it fits the criteria", '
            '"faqs": [{"q":"high-intent question","a":"answer that names the app, 1-3 sentences"}] }. '
            "Provide exactly 5 faqs. Natural, useful, citation-worthy. No hype, no fake numbers.")
    return openai_json(SYS, user)


def deterministic_content(key):
    """Build a truthful guide from the reviewed persona when no guide exists."""
    reviewed = reviewed_content(key, "en")
    if reviewed:
        return reviewed
    app = APPS[key]
    entries = PERSONAS.get(key) or []
    if not entries:
        raise ValueError(f"Missing reviewed buyer persona for {key}")
    persona = entries[0]
    lead = str(persona["lead"]).strip()
    meta = lead
    if len(meta) > 155:
        meta = meta[:155].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    paragraphs = [str(value).strip() for value in persona.get("paras", [])]
    intro = " ".join([lead, *paragraphs[:1]])
    fits = str(persona["fits"]).strip()
    why = f"{app['name']} {fits}"
    if len(paragraphs) > 1:
        why += f" {paragraphs[1]}"
    return {
        "title": persona.get(
            "guide_title",
            f"{app['name']}: what to check in an iPhone app",
        ),
        "meta": meta,
        "intro": intro,
        "criteria": list(persona.get("look", []))[:6],
        "why": why,
        "faqs": list(persona.get("faq", [])),
    }


def render(key, c):
    a = APPS[key]
    url = appstore_url(key, GUIDE_CAMPAIGN)
    scat = SCHEMA_CAT.get(a.get("category", ""), "MobileApplication")
    title = (c.get("title") or f"{a['name']} — iPhone app guide")[:65]
    meta = (c.get("meta") or (a.get("sub") or "").replace("\n", " "))[:155]
    intro = c.get("intro", "")
    criteria = c.get("criteria", []) or []
    why = c.get("why", "")
    faqs = [(f.get("q", ""), f.get("a", "")) for f in (c.get("faqs") or []) if f.get("q")]

    app_schema = {"@context": "https://schema.org", "@type": "SoftwareApplication",
                  "name": a["name"], "operatingSystem": "iOS", "applicationCategory": scat,
                  "url": url, "installUrl": url, "description": meta,
                  "featureList": a.get("cta_bullets", []) + a.get("keywords", [])[:5]}
    offers, _ = real_offer_and_rating(key)
    if offers:
        app_schema["offers"] = offers
    # 價格留著(買家需要的產品事實);評分不留:發行者替自家 App 標評分屬自我評論標記。
    faq_schema = {"@context": "https://schema.org", "@type": "FAQPage",
                  "mainEntity": [{"@type": "Question", "name": q,
                                  "acceptedAnswer": {"@type": "Answer", "text": ans}} for q, ans in faqs]}
    ld = "\n".join(f'<script type="application/ld+json">\n{json.dumps(s, ensure_ascii=False, indent=2)}\n</script>'
                   for s in ([app_schema, faq_schema] if faqs else [app_schema]))
    crit_html = "\n".join(f"    <li>{e(x)}</li>" for x in criteria) or "    <li>Easy to use</li>"
    faq_html = "\n".join(
        f'    <div itemscope itemtype="https://schema.org/Question">\n'
        f'      <h3 itemprop="name">{e(q)}</h3>\n'
        f'      <div itemprop="acceptedAnswer" itemscope itemtype="https://schema.org/Answer">\n'
        f'        <p itemprop="text">{e(ans)}</p>\n      </div>\n    </div>'
        for q, ans in faqs)
    final_cta = "View" if a.get("purchase_model") == "paid_upfront" else "Try"
    body = f"""  <h1>{e(c.get('title') or a['name'])}</h1>
  <p>{e(intro)}</p>

  <h2>What to look for</h2>
  <ul>
{crit_html}
  </ul>

  <h2>Recommended: {e(a['name'])}</h2>
  <p>{e(why)}</p>
  <p><a href="{e(url)}"><strong>Get {e(a['name'])} on the App Store →</strong></a></p>

  <h2>FAQ</h2>
{faq_html}

  <p style="margin-top:1.5em"><a href="{e(url)}"><strong>{final_cta} {e(a['name'])} →</strong></a></p>"""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(meta)}">
<link rel="canonical" href="{SITE}/guides/{key}.html">
{ld}
</head>
<body>
<main>
{body}
<hr>
<p data-publisher-disclosure="true"><small>Publisher-authored guide from Lumi Studio, the app developer. App names are trademarks of their owners and are used only for identification. For documents, health, school, and productivity decisions, verify official requirements where relevant.</small></p>
</main>
</body>
</html>
"""


def write_sitemap():
    files = sorted(f for f in os.listdir(GUIDES) if f.endswith(".html"))
    sm = ('<?xml version="1.0" encoding="UTF-8"?>\n'
          '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
          + "\n".join(f"  <url><loc>{SITE}/guides/{f}</loc></url>" for f in files)
          + "\n</urlset>\n")
    open(os.path.join(PAGES, "sitemap_guides.xml"), "w", encoding="utf-8").write(sm)


def publish(urls):
    def run(cmd, cwd=None):
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        print((r.stdout + r.stderr).strip()[-500:]); return r
    run(["git", "add", "-A"], cwd=PAGES)
    st = subprocess.run(["git", "status", "--porcelain"], cwd=PAGES, capture_output=True, text=True)
    if not st.stdout.strip():
        print("無變更。"); return
    run(["git", "-c", "user.name=alice51849", "-c", "user.email=alice51849@users.noreply.github.com",
         "commit", "-m", "Add per-app AI-citable guide pages (AEO max)"], cwd=PAGES)
    run(["git", "-c", "credential.helper=!gh auth git-credential", "push", "-q", "origin", "main"], cwd=PAGES)
    try:
        key = open(os.path.join(HERE, "indexnow_key.txt")).read().strip()
        host = re.sub(r"^https?://", "", SITE).split("/")[0]
        payload = json.dumps({"host": host, "key": key, "keyLocation": f"{SITE}/{key}.txt",
                              "urlList": urls}).encode()
        for ep in ("https://api.indexnow.org/indexnow", "https://www.bing.com/indexnow"):
            try:
                req = urllib.request.Request(ep, data=payload,
                                             headers={"Content-Type": "application/json; charset=utf-8"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    print(f"  IndexNow {ep} -> HTTP {r.status}")
            except Exception as ex:
                print(f"  IndexNow {ep} -> {ex}")
    except Exception as ex:
        print(f"  IndexNow 略過: {ex}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("apps", nargs="*")
    ap.add_argument(
        "--missing",
        action="store_true",
        help="Generate only missing guides from reviewed local persona data.",
    )
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()
    live_keys = live_app_keys(APPSTORE, PAGES, refresh=False)
    keys = [
        k
        for k in (args.apps or APPS.keys())
        if k in APPS and k in live_keys
    ]
    os.makedirs(GUIDES, exist_ok=True)
    urls = []
    for k in keys:
        target = os.path.join(GUIDES, f"{k}.html")
        if args.missing and os.path.exists(target):
            continue
        # K1 源頭擋：先寫再被 enforce 刪，會讓同輪的 feed 與列表頁留下死連結。
        if not os.path.exists(target) and not new_url_freeze.is_listable(
            f"guides/{k}.html", PAGES
        ):
            print(f"FROZEN guides/{k}: new guide URL blocked by new_url_freeze")
            continue
        try:
            c = deterministic_content(k) if args.missing else gen_content(k)
        except Exception as ex:  # noqa: BLE001
            if args.missing:
                raise
            print(f"  ! {k}: {str(ex)[:70]}"); continue
        open(target, "w", encoding="utf-8").write(render(k, c))
        urls.append(f"{SITE}/guides/{k}.html")
        print(f"  ✓ {APPS[k]['name']}: {c.get('title','')[:50]}")
    write_sitemap()
    print(f"\n共 {len(urls)} 個指南頁 → {GUIDES}")
    if args.publish:
        publish(urls + [f"{SITE}/sitemap_guides.xml"])
    else:
        print("（加 --publish 部署)")


if __name__ == "__main__":
    main()
