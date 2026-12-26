#!/usr/bin/env python3
"""Daily countdown cards for the big dates people count down to (zero token).

One card a day for the nearest active event (수능, 學測, 共通テスト, Christmas,
New Year, Lunar New Year), in that event's language, branded CountDaysNow.
Students and parents check and share these every day, and each card is new
content, so it never reads as a repeated post.

    python3 countdown_cards.py make --out card.jpg   # writes card.jpg + card.json
    python3 countdown_cards.py active                 # exit 0 if a card is due today
    python3 countdown_cards.py post --card card.jpg --url <public jpg url> [--receipt posted.json]
    python3 countdown_cards.py done --receipt posted.json [--only CHANNEL]
                                                      # exit 0 if today's card is already out everywhere

Once a day (2026-11-19): countdown-daily.yml keeps the day's posted receipt (posted-YYYYMMDD.json, Taiwan date,
{"date", "event", "channels": {channel: post id}}) on the countdown-cards branch. `post --receipt` skips, and
says why, every channel the receipt already holds for today, and records each channel the moment it is out; a
second run the same day (a rerun, a manual dispatch) therefore posts only the channels that missed, never the
card twice. `done` lets the workflow stop before drawing when every channel is already in the receipt.

Posting: Telegram (photo upload + App Store button), Threads (image, store
links in the first reply) and Instagram (image) with the existing secrets.

Download links (owner rules 2026-10-17, download_links.py): the Telegram text holds the full App Store URL
(and Google Play), the Threads link reply is retried (one container, published again) and the send calls
re-check the text (ensure_download_link). Instagram cannot tap a caption URL, so its text carries none: it
ends with "📲 Download via the link in bio" in the card's language and the #CountDaysNow brand hashtag leads
its hashtags (ig_bio.py; instagram_image() re-checks that at the send call).
A Threads reply that still fails is reported with ::error:: and kept in LINK_FAILURES; the step stays green
(the post is already out and a red step would only make the watchdog post the card twice) and
link_backfill.py adds the reply within hours.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from social_post_common import play_store_url  # noqa: E402
import channel_rotation as CR  # noqa: E402
import download_links as DL  # noqa: E402
import threads_cap  # noqa: E402

LINK_FAILURES = []   # Threads posts whose link reply did not go out (::error:: now, link_backfill.py adds it later)
# A new Threads container is not ready to publish at once (publishing answers "(#24) The requested resource does
# not exist"); threads_post.publish_post waits 35 s and publishes again 25 s apart, the reply here does the same.
REPLY_WAIT = 35
REPLY_RETRY_WAIT = 25

APP_ID = "6807079789"  # CountDaysNow
STORE = {"ko": "kr", "zh-Hant": "tw", "ja": "jp", "en": "us"}
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
ASSETS = HERE.parent / "growth" / "assets" / "countdown"  # localized App Store screenshots
FONT_INDEX = {"ja": 0, "ko": 1, "zh-Hans": 2, "zh-Hant": 3, "en": 0}
TW = dt.timezone(dt.timedelta(hours=8))

# Dates checked 2026-10-14: 수능 2026-11-19 (교육부), 學測 2027-01-22~24
# (大考中心 116 學年度簡章), 共通テスト 2027-01-16~17 (大学入試センター).
EVENTS = [
    {"id": "suneung2027", "date": "2026-11-19", "locale": "ko", "window": 60,
     "title": "2027학년도 수능", "count": "D-{n}", "today": "오늘 수능,\n모두 응원해요", "when": "11월 19일 (목)",
     "lines": ["남은 날을 계획으로", "오늘도 한 걸음", "끝까지 페이스 유지", "할 수 있어요"],
     "colors": ("#1d2b64", "#4b6cb7", "#ffd166")},
    {"id": "gsat2027", "date": "2027-01-22", "locale": "zh-Hant", "window": 100,
     "title": "116 學測", "count": "倒數 {n} 天", "today": "學測加油！", "when": "1/22（五）～1/24（日）",
     "lines": ["把剩下的天數變成計畫", "今天也前進一步", "穩住節奏到最後", "一起撐過去"],
     "colors": ("#3a1c71", "#d76d77", "#ffaf7b")},
    {"id": "kyotsu2027", "date": "2027-01-16", "locale": "ja", "window": 60,
     "title": "大学入学共通テスト", "count": "あと{n}日", "today": "共通テスト当日、\n応援しています", "when": "2027年1月16日(土)・17日(日)",
     "lines": ["残りの日数を計画に", "今日も一歩ずつ", "最後までペースを守って", "応援しています"],
     "colors": ("#0f2027", "#2c5364", "#7ee8fa")},
    # US Thanksgiving = fourth Thursday of November (36 U.S.C. 6103); 2026-11-26 checked with datetime (Thu).
    {"id": "thanksgiving2026", "date": "2026-11-26", "locale": "en", "window": 21,
     "title": "Thanksgiving", "count": "{n} days to go", "count_one": "{n} day to go", "today": "Happy Thanksgiving!", "when": "November 26 (Thu)",
     "lines": ["Book the trip home early", "Plan the menu backwards", "Count down together"],
     "colors": ("#7c2d12", "#c2410c", "#fde68a")},
    # JLPT 2026 second session 2026-12-06 (Sun): jlpt.jp top page, read 2026-11-16 ("2026年12月6日（日）（第2回）").
    {"id": "jlpt202612", "date": "2026-12-06", "locale": "zh-Hant", "window": 30,
     "title": "日檢 JLPT", "count": "倒數 {n} 天", "today": "日檢加油！", "when": "2026/12/6（日）",
     "lines": ["把剩下的天數變成讀書計畫", "單字、文法、聽解一天一點", "穩住節奏到考場"],
     "colors": ("#1e3a5f", "#3b6ea5", "#ffd166")},
    {"id": "christmas2026", "date": "2026-12-25", "locale": "en", "window": 30,
     "title": "Christmas", "count": "{n} days to go", "count_one": "{n} day to go", "today": "Merry Christmas!", "when": "December 25",
     "lines": ["Plan the gifts backwards", "Order early, relax later", "Cards, cake, travel: on track"],
     "colors": ("#7f1d1d", "#b91c1c", "#fde68a")},
    # 2027-01-01 is a Friday (Gregorian calendar, fixed date; checked with datetime.date(2027, 1, 1).weekday()).
    {"id": "newyear2027", "date": "2027-01-01", "locale": "en", "window": 30,
     "title": "New Year 2027", "count": "{n} days to go", "count_one": "{n} day to go", "today": "Happy New Year!", "when": "January 1, 2027 (Fri)",
     "lines": ["Close the year on your terms", "Set three goals for 2027", "Count down together"],
     "colors": ("#0f172a", "#1e3a8a", "#facc15")},
    {"id": "shogatsu2027", "date": "2027-01-01", "locale": "ja", "window": 30,
     "title": "2027年 お正月", "count": "あと{n}日", "today": "あけまして\nおめでとうございます", "when": "2027年1月1日(金)",
     "lines": ["大掃除と年賀状を計画的に", "帰省の準備も早めに", "よい年を迎えましょう"],
     "colors": ("#7a0a0a", "#b91c1c", "#f5c542")},
    {"id": "yuandan2027", "date": "2027-01-01", "locale": "zh-Hant", "window": 30,
     "title": "2027 元旦", "count": "倒數 {n} 天", "today": "新年快樂！", "when": "2027/1/1（五）",
     "lines": ["跨年計畫排起來", "替 2027 寫下三個目標", "一起倒數"],
     "colors": ("#0f172a", "#1e3a8a", "#facc15")},
    {"id": "lunar2027", "date": "2027-02-06", "locale": "zh-Hant", "window": 30,
     "title": "農曆新年", "count": "倒數 {n} 天", "today": "新年快樂！", "when": "2027/2/6（除夕 2/5）",
     "lines": ["年貨、車票、紅包，一項項排好", "回家的路倒數中", "提前準備，過個好年"],
     "colors": ("#7a0a0a", "#c0392b", "#f5c542")},
]
TEXT = {
    "ko": {"by": "CountDaysNow 카운트다운", "search": "App Store에서 'CountDaysNow' 검색", "both": "App Store · Google Play에서 'CountDaysNow' 검색",
           "button": "App Store에서 받기"},
    "zh-Hant": {"by": "CountDaysNow 倒數", "search": "App Store 搜尋「CountDaysNow」", "both": "App Store／Google Play 搜尋「CountDaysNow」",
                "button": "在 App Store 下載"},
    "ja": {"by": "CountDaysNow カウントダウン", "search": "App Storeで「CountDaysNow」を検索", "both": "App Store・Google Playで「CountDaysNow」を検索",
           "button": "App Storeで入手"},
    "en": {"by": "CountDaysNow countdown", "search": "Search “CountDaysNow” on the App Store", "both": "Search “CountDaysNow” on App Store or Google Play",
           "button": "Get it on the App Store"},
}


WHITE = (255, 255, 255)
MIN_TEXT = 34  # px on the 1080-wide card: ~12pt once the feed shows it at phone width
AA = 4.5  # WCAG AA contrast for normal text


def _lum(rgb):
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio of two RGB colours (1-21)."""
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def legible(bg, ink=WHITE, ratio=AA):
    """The background colour, darkened just enough (same hue) that `ink` text on it reaches `ratio`."""
    bg = tuple(int(c) for c in bg)
    k = 1.0
    while contrast(ink, tuple(int(c * k) for c in bg)) < ratio and k > 0:
        k -= 0.005
    return tuple(int(c * max(k, 0)) for c in bg)


def gradient(draw, w, h, top, bottom):
    """Vertical card gradient whose every row keeps white text at AA contrast."""
    for y in range(h):
        k = y / h
        draw.line([(0, y), (w, y)], fill=legible(tuple(top[i] + (bottom[i] - top[i]) * k for i in range(3))))


def wrap(draw, text, font_for, size, max_w, min_size=MIN_TEXT):
    """(lines, size): shrink to `min_size` at most, then wrap (by word, or by character for CJK)."""
    while size > min_size and draw.textlength(text, font=font_for(size)) > max_w:
        size -= 2
    font = font_for(size)
    if draw.textlength(text, font=font) <= max_w:
        return [text], size
    # CJK sentence: break after the punctuation nearest the middle when both halves fit (no orphaned tail).
    cuts = [i + 1 for i, ch in enumerate(text[:-1]) if ch in "。、，．！？；：,"]
    for i in sorted(cuts, key=lambda i: abs(i - len(text) / 2)):
        halves = [text[:i].strip(), text[i:].strip()]
        if all(draw.textlength(h, font=font) <= max_w for h in halves):
            return halves, size
    units = text.split(" ") if " " in text.strip() else list(text)
    sep = " " if " " in text.strip() else ""
    lines, line = [], ""
    for u in units:
        trial = (line + sep + u) if line else u
        if line and draw.textlength(trial, font=font) > max_w:
            lines.append(line)
            line = u
        else:
            line = trial
    lines.append(line)
    return lines, size


def footer_band(img, top_rgb_bottom, h=330):
    """Fade the phone's lower part into a darkened band so the store pill and the line under it read."""
    from PIL import Image, ImageDraw
    W, H = img.size
    band = legible(top_rgb_bottom, WHITE, 7.0)
    fade = Image.new("RGBA", (W, h), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fade)
    for i in range(h):
        fd.line([(0, i), (W, i)], fill=band + (int(255 * min(1, i / 200)),))
    img.paste(fade, (0, H - h), fade)
    return band


def today_tw():
    return dt.datetime.now(TW).date()


def due(day):
    """Today's event: events in their final 10 days come first (nearest wins);
    otherwise the active events take turns day by day. None if nothing is active."""
    active = sorted(((e, (dt.date.fromisoformat(e["date"]) - day).days) for e in EVENTS),
                    key=lambda x: x[1])
    # No card on the day itself (2026-12-26 ruling, card 14): all that is left then is a greeting or a planning line
    # that is already too late ("Merry Christmas! Order early, relax later", Telegram 1284).
    active = [(e, n) for e, n in active if 0 < n <= e["window"]]
    if not active:
        return None
    if active[0][1] <= 10:
        return active[0]
    return active[day.toordinal() % len(active)]


def count_label(e, n):
    """The countdown line for n days left ("1 day to go", not "1 days to go")."""
    return (e.get("count_one", e["count"]) if n == 1 else e["count"]).format(n=n)


def campaign(channel):
    """One CountDaysNow campaign per platform (cd_<platform>): per-event tokens split the same downloads
    into rows Apple never reveals (it shows a campaign only past 5 first-time downloads)."""
    return f"cd_{channel}"[:40]


def store_url(e, channel):
    # Sent at the app's level (download_links.app_campaign): cd_<platform> stays the post log's label.
    query = urllib.parse.urlencode({"pt": "118326163", "ct": DL.app_campaign(campaign(channel), APP_ID), "mt": "8"})
    return f"https://apps.apple.com/{STORE[e['locale']]}/app/id{APP_ID}?{query}"


CHANNEL_CT = {"instagram": "ig", "telegram": "tg", "threads": "th"}


def download_urls(e, channel):
    """(App Store URL, Google Play URL or None) for one channel."""
    ch = CHANNEL_CT.get(channel, channel)
    return store_url(e, ch), play_store_url(APP_ID, campaign(ch))


def link_lines(e, channel):
    """The "label: URL" lines that carry the direct download link(s) in the post text."""
    store, play = download_urls(e, channel)
    lines = [f"{TEXT[e['locale']]['button']}: {store}"]
    if play:
        lines.append(f"Google Play: {play}")
    return lines


def caption(e, n, day):
    t = TEXT[e["locale"]]
    head = e["today"].replace("\n", " ") if n == 0 else f"{e['title']} {count_label(e, n)}"
    line = e["lines"][day.toordinal() % len(e["lines"])]
    store = t["both"] if play_store_url(APP_ID, "cd") else t["search"]
    return f"{head}\n{line}\n\n{store}"


def make(out, day):
    from PIL import Image, ImageDraw, ImageFont
    hit = due(day)
    if not hit:
        return None
    e, n = hit
    W, H = 1080, 1350
    top, bottom, accent = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in e["colors"])
    img = Image.new("RGB", (W, H))
    gradient(ImageDraw.Draw(img), W, H, top, bottom)
    draw = ImageDraw.Draw(img)
    idx = FONT_INDEX.get(e["locale"], 0)
    f = lambda size: ImageFont.truetype(FONT, size, index=idx)

    def center(text, y, size, fill):
        font = f(size)
        for line in text.split("\n"):
            w = draw.textlength(line, font=font)
            while w > W - 120 and size > 30:
                size -= 6
                font = f(size)
                w = draw.textlength(line, font=font)
            draw.text(((W - w) / 2, y), line, font=font, fill=fill)
            y += int(size * 1.25)
        return y

    t = TEXT[e["locale"]]
    center(e["title"], 80, 64, (255, 255, 255))
    big = e["today"] if n == 0 else count_label(e, n)
    y = center(big, 175, 190 if n else 104, accent)
    y = center(e["when"], max(y + 20, 430), 46, (255, 255, 255))
    center(e["lines"][day.toordinal() % len(e["lines"])], y + 14, 50, (255, 255, 255))
    # The real app screen (localized App Store screenshot) rising from the bottom.
    shot = ASSETS / f"countdaysnow_{e['locale']}.png"
    if not shot.exists():
        shot = ASSETS / "countdaysnow_en.png"
    phone = Image.open(shot).convert("RGBA")
    pw = 540
    phone = phone.resize((pw, int(phone.height * pw / phone.width)), Image.LANCZOS)
    shadow = Image.new("RGBA", (pw + 80, phone.height + 80), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([40, 50, pw + 40, phone.height + 40], radius=70, fill=(0, 0, 0, 110))
    from PIL import ImageFilter
    shadow = shadow.filter(ImageFilter.GaussianBlur(24))
    top_y = 640
    img.paste(shadow, ((W - pw) // 2 - 40, top_y - 40), shadow)
    img.paste(phone, ((W - pw) // 2, top_y), phone)
    # Fade the phone's lower part into a darkened band so the store pill and the brand line read.
    footer_band(img, bottom)
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([90, 1160, W - 90, 1260], radius=50, fill=(255, 255, 255))
    store = t["both"] if play_store_url(APP_ID, "cd") else t["search"]
    font = f(40)
    size = 40
    while draw.textlength(store, font=font) > W - 240 and size > MIN_TEXT - 4:
        size -= 2
        font = f(size)
    draw.text(((W - draw.textlength(store, font=font)) / 2, 1210 - size * 0.62), store, font=font,
              fill=legible(top, WHITE) if contrast(top, WHITE) < AA else top)
    center(t["by"], 1278, 36, (255, 255, 255))
    img.save(out, "JPEG", quality=90)
    meta = {"event": e["id"], "locale": e["locale"], "days": n, "date": day.isoformat(),
            "caption": caption(e, n, day)}
    Path(out).with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def _post(url, fields, timeout=60):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "lumi-countdown/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:  # surface the API's reason, never the token
        raise RuntimeError(f"HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}") from None


def _get(url, timeout=60):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "lumi-countdown/1.0"}), timeout=timeout) as r:
        return json.loads(r.read())


def guarded(text, guard, limit, label):
    """`text` with the download link(s) of guard = (App Store URL, Google Play URL or None); a post whose
    link cannot be attached raises MissingDownloadLink (nothing is sent). guard None = a legacy caller."""
    if guard is None:
        return text
    return DL.ensure_download_link(text, guard[0], guard[1], max_len=limit, label=label)


def send_photo(card, caption, row, label="countdown", guard=None):
    """Upload the card to the Telegram channel with a row of link buttons; the API result or None."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        print(f"{label}: Telegram secrets missing")
        return None
    caption = guarded(caption, guard, 1024, f"{label} telegram")
    boundary = "lumicountdown"
    parts = []
    for k, v in {"chat_id": chat, "caption": caption, "reply_markup": json.dumps({"inline_keyboard": [row]})}.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"card.jpg\"\r\n"
                 "Content-Type: image/jpeg\r\n\r\n".encode() + Path(card).read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendPhoto", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        result = json.loads(r.read())
    print(f"{label}: telegram", result.get("ok"))
    return result


def own_link_reply_exists(api, token, media, links):
    """True when our own reply under `media` already holds every link of `links` (a retry must not double it),
    False when it does not, None when the look itself failed (then nothing more is posted)."""
    try:
        rows = _get(f"{api}/{media}/replies?fields=text,is_reply_owned_by_me&access_token={token}").get("data", [])
    except Exception:
        return None
    mine = " ".join(r.get("text", "") for r in rows if r.get("is_reply_owned_by_me"))
    return DL.links_covered(mine, "\n".join(links))


def threads_image(url, text, links, label="countdown"):
    """Image post on Threads, store links in the first reply; the media id or None."""
    token, user = os.environ.get("THREADS_TOKEN", ""), os.environ.get("THREADS_USER_ID", "")
    if not token or not user:
        print(f"{label}: Threads secrets missing")
        return None
    # The 3-posts-a-day cap is per account (hook clips, queued posts, backfills,
    # threads-autopilot and manual posts all count), so check the live count
    # right before posting; an unknown count holds the post.
    import threads_series
    if not threads_series.has_room(token, threads_series.load()["daily_cap"]):
        print(f"{label}: Threads account at its daily cap (or count unknown); Threads skipped")
        return None
    api = "https://graph.threads.net/v1.0"
    user = _get(f"{api}/me?fields=id&access_token={token}").get("id") or user  # secret may be stale
    c = _post(f"{api}/{user}/threads", {"media_type": "IMAGE", "image_url": url, "text": text, "access_token": token})["id"]
    time.sleep(30)
    # Right before publishing: Threads' own 24-hour count of top-level posts (threads_cap.py, every pipeline on
    # the account). Full is a skip; an unknown count posts nothing either (::warning::). The other channels go on.
    if threads_cap.account_status(token, user, label=f"{label} threads") != threads_cap.ROOM:
        return None
    media = _post(f"{api}/{user}/threads_publish", {"creation_id": c, "access_token": token})["id"]
    reply_ok, r = False, None
    for attempt in range(3):  # the image is up: the download link reply is retried, never silently dropped
        if attempt:
            exists = own_link_reply_exists(api, token, media, links)
            if exists:  # an earlier try published after all
                reply_ok = True
                break
            if exists is None:  # cannot tell whether it is there: no second reply
                print(f"{label}: could not check for an earlier link reply; not posting another")
                break
        try:
            if r is None:  # a retry publishes the same container again, it never opens a second one
                r = _post(f"{api}/{user}/threads", {"media_type": "TEXT", "text": "\n".join(links), "reply_to_id": media, "access_token": token})["id"]
                time.sleep(REPLY_WAIT)  # a new container is not ready to publish at once
            _post(f"{api}/{user}/threads_publish", {"creation_id": r, "access_token": token})
            reply_ok = True
            break
        except Exception as exc:
            print(f"{label}: Threads link reply attempt {attempt + 1} failed ({exc.__class__.__name__})")
            time.sleep(REPLY_RETRY_WAIT * (attempt + 1))
    if not reply_ok:
        LINK_FAILURES.append(media)
        DL.refuse(f"{label} threads", ["the Threads post is up but its download link reply was not posted "
                                       "(link_backfill.py adds it)"])
    print(f"{label}: threads", media)
    return media


def instagram_image(url, text, label="countdown", alt=None, app=None):
    """Image post on Instagram (with alt text when given: accessibility + search); the media id or None.

    app = (store name, locale, App Store id or link) of the app the post is about: the text is held to the
    Instagram rule at the send call (owner 2026-10-17: no URL, the profile-link line, the brand hashtag;
    ig_bio.caption). Without it the text cannot be checked, so nothing is sent (MissingDownloadLink)."""
    import ig_bio
    if not app:
        raise DL.MissingDownloadLink(f"{label} instagram: no app given, the Instagram text cannot be checked")
    text = ig_bio.caption(text, app[0], app[1], app[2], max_len=2200, label=f"{label} instagram")
    token = os.environ.get("IG_ACCESS_TOKEN", "")
    if not token:
        print(f"{label}: IG_ACCESS_TOKEN missing")
        return None
    api = "https://graph.instagram.com/v21.0"
    me = _get(f"{api}/me?fields=user_id&access_token={token}")
    user = me.get("user_id") or me.get("id")
    fields = {"image_url": url, "caption": text, "access_token": token}
    if alt:
        fields["alt_text"] = alt[:1000]
    c = _post(f"{api}/{user}/media", fields)["id"]
    time.sleep(10)
    media = _post(f"{api}/{user}/media_publish", {"creation_id": c, "access_token": token}).get("id")
    print(f"{label}: instagram", media)
    return media


def post_telegram(card, meta, e):
    """The Telegram message id, or None when nothing went out."""
    row = [{"text": TEXT[e["locale"]]["button"], "url": store_url(e, "tg")}]
    play = play_store_url(APP_ID, campaign("tg"))
    if play:
        row.append({"text": "Google Play", "url": play})
    result = send_photo(card, telegram_text(meta, e), row, guard=download_urls(e, "telegram"))
    if not (result or {}).get("ok"):
        return None
    return str((result.get("result") or {}).get("message_id") or "ok")


# The card has the account's 03:00 UTC share (threads-post.yml skips its picture post on a countdown day), so on
# Threads it posts only inside that slot: from 03:00 UTC to the slot's grace end (threads_cap.slot_deadline, 06:00
# UTC), the same share threads_cap gives the 03:00 slot. 2026-12-07 / 12-08 the run started 13:06Z / 14:13Z, became
# the account's 3rd post of the rolling 24 hours and made threads-autopilot's 15 UTC slot a cap skip both days; a
# post later in the morning holds the rolling 24 hours into the next day and the 13:00 evening slot (its cap skips
# 11-27, 12-02, 12-03, 12-05 in growth/threads-cap-skips.json). Coordinator ruling 2026-12-09 09:07 card 1: post
# only in its own 03:xx slot, a late run skips Threads. GitHub usually starts this workflow at 08:47-09:54Z
# (line_watchdog.py), so on most days the card now goes to Telegram and Instagram only and the day's 03:00 share
# stays unused (::notice:: says so). The account cap itself is unchanged.
COUNTDOWN_THREADS_SLOT = dt.time(3, 0)


def threads_slot_open(now=None):
    """True while the card's Threads share (today's 03:00 UTC slot, to its grace end) is open; naive = UTC."""
    now = threads_cap._utc(now or dt.datetime.now(dt.timezone.utc))
    start = dt.datetime.combine(now.date(), COUNTDOWN_THREADS_SLOT, tzinfo=dt.timezone.utc)
    return start <= now < threads_cap.slot_deadline(start)


def post_threads(url, meta, e, now=None):
    """The Threads media id, or None when nothing went out."""
    if not threads_slot_open(now):
        start = threads_cap.slot_deadline(dt.datetime.combine(dt.date(2000, 1, 1), COUNTDOWN_THREADS_SLOT,
                                                              tzinfo=dt.timezone.utc))
        print(f"::notice::countdown: 倒數卡的 Threads 格是世界時 {COUNTDOWN_THREADS_SLOT.strftime('%H:%M')}"
              f"～{start.strftime('%H:%M')}，這次晚跑不發 Threads（免得佔到 13:00 晚間格與 threads-autopilot"
              " 15 UTC 那格的額度，當天 03:00 份額空著）；Telegram、Instagram 照常")
        return None
    from threads_post import queued_today
    if queued_today():
        print("countdown: a queued Threads post has today's slot; Threads skipped")
        return None
    return threads_image(url, meta["caption"], link_lines(e, "threads"))


# ---- once a day: the posted receipt ------------------------------------------

CHANNELS = ("telegram", "threads", "instagram")


def load_receipt(path, day):
    """{channel: post id} already out on `day` per the receipt at `path`; {} when there is none for that day.
    An unreadable receipt is reported and treated as empty (the workflow writes it, so that is a bug to see)."""
    if not path or not Path(path).is_file():
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"::warning::countdown: receipt {path} unreadable ({exc.__class__.__name__}); treated as empty")
        return {}
    if not isinstance(data, dict) or data.get("date") != day.isoformat():
        return {}
    chans = data.get("channels")
    return {k: str(v) for k, v in chans.items() if k in CHANNELS and v} if isinstance(chans, dict) else {}


def record_receipt(path, day, meta, channel, ref):
    """Add `channel` (post id `ref`) to today's receipt at once, so a crash later in the run still keeps it."""
    if not path:
        return
    chans = load_receipt(path, day)
    chans[channel] = str(ref)
    Path(path).write_text(json.dumps({"date": day.isoformat(), "event": meta.get("event", ""), "channels": chans},
                                     ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def already_done(path, day, only=None):
    """True when every wanted channel is already in today's receipt (printed with the reason)."""
    wanted = [only] if only else list(CHANNELS)
    seen = load_receipt(path, day)
    if all(ch in seen for ch in wanted):
        print(f"countdown: today's card ({day.isoformat()}) is already out on {', '.join(wanted)} "
              f"per the receipt {seen}; nothing to post again")
        return True
    return False


def event_of(meta):
    return next(x for x in EVENTS if x["id"] == meta["event"])


def telegram_text(meta, e=None):
    """The Telegram caption: the card text plus the clickable download link(s)."""
    e = e or event_of(meta)
    return meta["caption"] + "\n" + "\n".join(link_lines(e, "telegram"))


def instagram_text(meta, e=None):
    """The Instagram caption (owner 2026-10-17: no URL, Instagram cannot tap one): the card text, "📲 Download via
    the link in bio" in the card's language, then the hashtags led by #CountDaysNow (ig_bio.py)."""
    import ig_bio
    import search_caption as SC
    e = e or event_of(meta)
    # keyword hashtags from the planner's seo table, after the brand hashtag
    tags = ig_bio.hashtags(lambda n: SC.card_tags("countdaysnow", meta["locale"], n), "CountDaysNow", APP_ID)
    text = meta["caption"] + "\n" + ig_bio.bio_line(meta["locale"]) + ("\n\n" + " ".join(tags) if tags else "")
    return ig_bio.caption(text, "CountDaysNow", meta["locale"], APP_ID, tag_limit=SC.TAG_LIMIT.get("instagram", 5),
                          label=f"countdown {meta.get('event', '')} instagram")


def qa_problems(meta, e, channel, image=None, online=True):
    """Pre-post QA (post_qa.py): the exact text this channel gets, the image, the live store link."""
    import post_qa
    text = {"instagram": instagram_text, "telegram": telegram_text}.get(channel, lambda m, ev: m["caption"])(meta, e)
    return post_qa.card_problems(text, e["locale"], channel, store_url=store_url(e, "qa"), name="CountDaysNow",
                                 image=image, online=online, require_bio=True)


def post_instagram(url, meta, e=None):
    import search_caption as SC
    e = e or event_of(meta)
    return instagram_image(url, instagram_text(meta, e), alt=SC.card_alt("CountDaysNow", meta["caption"], "countdaysnow", meta["locale"]),
                    app=("CountDaysNow", meta["locale"], APP_ID))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["make", "active", "post", "done"])
    ap.add_argument("--out", default="card.jpg")
    ap.add_argument("--card", default="card.jpg")
    ap.add_argument("--url", help="public URL of the card (Threads and Instagram fetch it)")
    ap.add_argument("--date", help="YYYY-MM-DD (Taiwan date), default today")
    ap.add_argument("--only", help="post to this channel only (telegram, threads or instagram)")
    ap.add_argument("--receipt", help="today's posted receipt (read, then updated per channel posted)")
    args = ap.parse_args()
    day = dt.date.fromisoformat(args.date) if args.date else today_tw()
    if args.cmd == "active":
        return 0 if due(day) else 1
    if args.cmd == "done":
        return 0 if already_done(args.receipt, day, args.only) else 1
    if args.cmd == "make":
        meta = make(args.out, day)
        print(json.dumps(meta, ensure_ascii=False) if meta else "countdown: no event today")
        return 0
    meta = json.loads(Path(args.card).with_suffix(".json").read_text(encoding="utf-8"))
    e = next(x for x in EVENTS if x["id"] == meta["event"])
    seen = load_receipt(args.receipt, day)
    for name, fn in (("telegram", lambda: post_telegram(args.card, meta, e)),
                     ("threads", lambda: post_threads(args.url, meta, e)),
                     ("instagram", lambda: post_instagram(args.url, meta, e))):
        if args.only and name != args.only:
            continue
        if name in seen:  # once a day: a second run never posts the card again where it is already out
            print(f"countdown: {name} skipped, already posted today ({day.isoformat()}, id {seen[name]}, "
                  f"receipt {args.receipt})")
            continue
        if CR.paused_notice(name):  # channel rotation holdout week: only this channel sits out
            continue
        import post_qa
        if not post_qa.gate(qa_problems(meta, e, name, image=args.card), f"countdown {name}"):
            continue  # a broken card or caption never goes out
        try:
            ref = fn()
        except Exception as exc:  # one channel failing never blocks the others
            print(f"countdown: {name} failed ({exc})")
            continue
        if ref:
            record_receipt(args.receipt, day, meta, name, ref)
    # A post whose link reply failed is already out (DL.refuse printed the ::error::). A red step would only make
    # the watchdog re-dispatch the slot and post the card twice, so the run stays green; link_backfill.py adds it.
    if LINK_FAILURES:
        print(f"countdown: {len(LINK_FAILURES)} Threads post(s) wait for their link reply (link_backfill.py): {LINK_FAILURES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
