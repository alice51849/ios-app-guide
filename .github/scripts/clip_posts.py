#!/usr/bin/env python3
"""Post the day's 7-second hook clip to Telegram and Instagram Reels.

The clips are rendered and uploaded by the private Growth Engine
(shorts/scripts/publish_clips.py); .github/growth/clips.json lists their
public video URLs, the App Store link with a per-clip campaign token, the
hook line and the App Store search term shown on the end card.

The runner fetches every clip itself before a platform sees it (2026-10-22: the clips-mirror release url
answers with a 302 and application/octet-stream, and Telegram answered "failed to get HTTP URL content"):
clip_source.py downloads it (clips-mirror first, catbox second, redirects, Range resume, retries) and checks it
is a whole mp4. Telegram gets the bytes as a multipart sendVideo file. Instagram Login has no byte upload
(resumable upload is for Facebook Login apps only), so the Reel's video_url is the address that just served the
checked clip, redirect already followed (the release's signed download url, valid about an hour). A clip no
source serves is red and posts nothing. Threads still takes the clips.json url.

clips.json carries a pre-planned schedule: every entry names the date, the
slot and the channel of exactly one clip. A clip is scheduled at most once per
channel, so nothing is ever re-posted, and the pacing is decided when the
schedule is written, not here. A slot without an entry posts nothing. The
daily volume climbs by .github/growth/volume-ramp.json (volume_ramp.py): the
planner adds slots stage by stage, and this script checks the day's allowance
right before posting, so a plan written before an automatic throttle never
posts more than the ramp allows today. A rate-limit, spam or action-block
answer from a platform drops that channel one stage (volume_ramp.handle_error)
and opens a volume-throttle GitHub issue.

Captions are search-first (search_caption.py): the problem line, benefit and
keyword line from clips.json, then a few keyword hashtags (Telegram, Bluesky: no keyword line and no
hashtags, see _caption); the hook variant
rotates across platforms and days and is recorded in clip-posts.json so
post_performance.py can rank variants.

Download links (owner rules 2026-10-17, download_links.py): the Telegram caption holds the full App Store
URL (plus Google Play when the app is on Android), the Threads video keeps its links in the first reply
(account-limit history) and that reply is retried and checked. Instagram cannot tap a caption URL, so the
Reels caption carries none: it ends with the localized "📲 Download via the link in bio" line and leads its
hashtags with the app's brand hashtag (#Mochi; ig_bio.py - the profile link is the hub ig_bio_hub.py builds).
The QA gate (post_qa.py) refuses a caption that breaks its platform's rule, and ensure_download_link() /
ig_bio.caption() are the last guards at the send call, so nothing goes out wrong silently.

    python3 clip_posts.py telegram --slot 1     # sendVideo + App Store button
    python3 clip_posts.py instagram --slot 15   # Reels via the official API
    python3 clip_posts.py preview --slot 1      # print what would be posted
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import channel_rotation as CR
import clip_progress
import clip_source as CS
import download_links as DL
import duo_line
import ig_bio as IGB
import post_qa
import review_links
import threads_topics
import trial_offer_gate
import search_caption as SC
import segment_ct
import threads_cap
import threads_series
import volume_ramp
from social_post_common import SnapshotMissing, play_store_url

HERE = Path(__file__).resolve().parent
CLIPS = HERE.parent / "growth" / "clips.json"
GRAPH = "https://graph.instagram.com/v21.0"
# Reviewed scenario texts for the short-video posts (quality audit 2026-12-29), rows in the manual-queue shape:
# app, locale, text, text_sha256, reviewer_model, review_receipt_path, not_before, not_after.
SCENARIOS = HERE.parent / "growth" / "scenario_captions.json"
SENDER_ROOM = 40   # characters the other repo's sender adds under a Bluesky / Mastodon caption (its link line)

TEXT = {
    "en": {"search": "Search “{s}” on the App Store", "button": "Get it on the App Store"},
    "zh-Hant": {"search": "在 App Store 搜尋「{s}」", "button": "在 App Store 下載"},
    "ja": {"search": "App Storeで「{s}」を検索", "button": "App Storeで入手"},
    "ko": {"search": "App Store에서 '{s}' 검색", "button": "App Store에서 받기"},
    "de": {"search": "Im App Store nach „{s}“ suchen", "button": "Im App Store laden"},
    "fr": {"search": "Recherchez « {s} » sur l'App Store", "button": "Télécharger sur l'App Store"},
    "es": {"search": "Busca «{s}» en el App Store", "button": "Descargar en el App Store"},
    "id": {"search": "Cari “{s}” di App Store", "button": "Unduh di App Store"},
    "vi": {"search": "Tìm “{s}” trên App Store", "button": "Tải trên App Store"},
    "th": {"search": "ค้นหา “{s}” ใน App Store", "button": "ดาวน์โหลดใน App Store"},
    "pt-BR": {"search": "Pesquise “{s}” na App Store", "button": "Baixar na App Store"},
    "zh-Hans": {"search": "在 App Store 搜索“{s}”", "button": "在 App Store 下载"},
    "cs": {"search": "Vyhledejte „{s}“ v App Storu", "button": "Stáhnout z App Storu"},
    "pl": {"search": "Wyszukaj „{s}” w App Store", "button": "Pobierz z App Store"},
    "nl": {"search": "Zoek op ‘{s}’ in de App Store", "button": "Download in de App Store"},
    "da": {"search": "Søg efter “{s}” i App Store", "button": "Hent i App Store"},
    "nb": {"search": "Søk etter «{s}» i App Store", "button": "Last ned i App Store"},
    "el": {"search": "Αναζητήστε «{s}» στο App Store", "button": "Λήψη από το App Store"},
    "ar": {"search": "ابحث عن «{s}» في App Store", "button": "حمّله من App Store"},
    "ru": {"search": "Найдите «{s}» в App Store", "button": "Загрузить в App Store"},
    "sk": {"search": "Vyhľadajte „{s}“ v App Store", "button": "Stiahnuť v App Store"},
}


def text_for(locale):
    return TEXT.get(locale) or TEXT.get(locale.split("-")[0]) or TEXT["en"]


def load(path=CLIPS):
    return json.loads(path.read_text(encoding="utf-8"))


def posted_log():
    """Every logged post (clip-posts.json)."""
    path = CLIPS.parent / "clip-posts.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("posts", [])


def already_posted(channel, posts=None):
    """Clip keys already posted on this channel (clip-posts.json), so a backup
    run (clip-backup.yml) that fills a slot GitHub dropped never re-posts.

    A post marked "taken_down" (video_takedown.py: a non-compliant cut taken down) does not count: its entry stays
    as history, and a new compliant real-recording cut of the same clip key can go out on this channel again."""
    posts = posted_log() if posts is None else posts
    return {p["clip"] for p in posts if p.get("channel") == channel and not p.get("taken_down")}


def scheduled(data, day, slot, channel):
    """The clip planned for this date, slot and channel, or None (also None
    once it has been posted)."""
    done = already_posted(channel)
    for entry in data.get("schedule", []):
        if entry["clip"] in done:
            continue
        if entry["date"] == day.isoformat() and entry["slot"] == slot and entry["channel"] == channel:
            clip = data["clips"].get(entry["clip"])
            if clip and clip.get("url"):
                return clip
    return None


# A locale segment of an older clip token (h7_<app>_<locale>): en, ja, zh-Hant, pt-BR ...
CLIP_LOCALE_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


def clip_campaign(token):
    """The clip's App Store campaign without its locale: h7_<app>[_b]_<locale> -> h7_<app>[_b].
    Apple reveals a campaign (per app) only past 5 first-time downloads; per-locale tokens never got
    there, so the token stays at clip x platform and the locale lives in the post log
    (00_GrowthEngine agent/ct_codes.py reads the result)."""
    parts = (token or "h7").split("_")
    if len(parts) >= 3 and parts[0] == "h7" and CLIP_LOCALE_RE.fullmatch(parts[-1]):
        return "_".join(parts[:-1])
    return token or "h7"


def clip_channel_campaign(url, channel, day=None):
    """The ct label a clip's link carries on one platform: h7_<app>[_b]_<channel>, or for Cute To-Do on its
    segment exits (Instagram, Telegram, Bluesky, YouTube Shorts) the day's audience-segment token
    ln_mochi_<segment>_<country>_<channel>_<MMDD> (segment_ct.py; 00_GrowthEngine ops/company/audience/mochi.md):
    the country is the post's target market, the link's own storefront (apps.apple.com/<cc>/), the date the posting
    day (UTC)."""
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url or "").query))
    storefront = SC.STOREFRONT.search(url or "")
    return (segment_ct.segment_token(DL.app_store_id(url), channel, day,
                                     country=storefront.group(1) if storefront else None)
            or f"{clip_campaign(query.get('ct', 'h7'))}_{channel}"[:40])


def with_campaign(url, channel, day=None):
    """The clip's App Store link for one platform, with that channel's ct at the app's level
    (download_links.app_campaign: one campaign per app and merged channel; the clip, variant and locale stay in
    the post log; Cute To-Do's segment exits carry the day's segment token, clip_channel_campaign)."""
    parts = urllib.parse.urlsplit(url)
    query = dict(urllib.parse.parse_qsl(parts.query))
    query["ct"] = DL.app_campaign(clip_channel_campaign(url, channel, day), DL.app_store_id(url))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


PLAY_LINE = {"en": "Also on Google Play", "zh-Hant": "Android 版在 Google Play", "ja": "AndroidはGoogle Playで",
             "ko": "Android는 Google Play에서", "de": "Auch bei Google Play", "fr": "Aussi sur Google Play",
             "es": "También en Google Play", "pt-BR": "Também no Google Play",
             "id": "Juga ada di Google Play", "vi": "Có cả trên Google Play", "th": "มีบน Google Play ด้วย",
             "zh-Hans": "安卓版在 Google Play", "cs": "Také na Google Play", "pl": "Także w Google Play",
             "nl": "Ook op Google Play", "da": "Også på Google Play", "nb": "Også på Google Play",
             "el": "Και στο Google Play", "ar": "متوفر أيضًا على Google Play",
             "ru": "Также в Google Play", "sk": "Aj na Google Play"}


def ios_id(clip):
    m = re.search(r"/id(\d+)", clip.get("store_url", ""))
    return m.group(1) if m else ""


def play_url(clip, channel, day=None):
    """Google Play link for the clip's app (same ct token), or None if not on Android."""
    return play_store_url(ios_id(clip), clip_channel_campaign(clip.get("store_url", ""), channel, day))


CHANNEL_CT = {"instagram": "ig", "telegram": "tg", "threads": "th"}   # ct suffix per channel (agent/ct_codes.py)
# An Instagram surface with its own row (store_shot_cards.py carousels: h7_<app>_igc), so Reels and carousels are
# told apart in App Store Connect; pass it as caption(..., tag=...). (Instagram captions carry no URL any more, so
# the tag only names the surface there; the profile-link hub has its own ig_bio_<app> campaign.)
LINK_IN_CAPTION = ("telegram",)   # Threads keeps its links in the first reply; Instagram points to the bio link


def play_label(clip):
    return PLAY_LINE.get(clip["locale"]) or PLAY_LINE.get(clip["locale"].split("-")[0]) or PLAY_LINE["en"]


# Slots moved into the Taipei 14-18 exposure gap (UTC 06-10; 2026-11-07, 00_GrowthEngine
# reports/yi30/window_shift_card_2026-11-07.md): their App Store links carry ct=au_<app>_hook (agent/ct_codes.py
# "window_hook") so the 7-day read can tell the gap apart; every other slot keeps its own token.
WINDOW_SLOTS = {"telegram": (8,)}


def window_ct(clip):
    """The gap slots' App Store ct: au_<app>_hook (download_links leaves an unknown token as it is)."""
    app = re.sub(r"[^a-z0-9]", "", str(clip.get("app") or "").lower()) or "app"
    return f"au_{app}"[:35] + "_hook"


def with_window(clip, channel, slot):
    """The clip marked with window_ct when `slot` is one of the channel's gap slots, else the clip unchanged."""
    return dict(clip, window_ct=window_ct(clip)) if slot in WINDOW_SLOTS.get(channel, ()) else clip


def download_urls(clip, channel, tag=None):
    """(App Store URL, Google Play URL or None) with the channel's own ct token (tag: another surface's suffix);
    a clip marked by with_window carries window_ct on its App Store link instead (Google Play unchanged)."""
    tag = tag or CHANNEL_CT.get(channel, channel)
    store = with_campaign(clip["store_url"], tag)
    if clip.get("window_ct"):
        parts = urllib.parse.urlsplit(store)
        query = dict(urllib.parse.parse_qsl(parts.query))
        query["ct"] = DL.app_campaign(clip["window_ct"], DL.app_store_id(store))
        store = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))
    return store, play_url(clip, tag)


def link_lines(clip, channel, tag=None):
    """The "label: URL" lines that carry the direct download link(s) in a caption."""
    store, play = download_urls(clip, channel, tag)
    lines = [f"{text_for(clip['locale'])['button']}: {store}"]
    if play:
        lines.append(f"{play_label(clip)}: {play}")
    return lines


# Channels whose caption this module sends as is. The feed's other channels (social_extra.py: Bluesky, ...) get no
# line here: their sender adds its own text after the caption (threads-autopilot media_post.py adds the Duo line
# itself, only when the whole post fits), so a line here could make it trim the caption.
DUO_CHANNELS = ("telegram", "instagram", "threads")


def caption(clip, channel, variant=None, tag=None):
    """Search-first caption (search_caption.py): problem line, benefit and keyword line inside the first
    125 characters, app name + App Store search line, then a few keyword hashtags. The channels in
    SC.SENTENCE_HOOK_CHANNELS differ (see _caption): no keyword line (only its payment disclosure) and no
    hashtags. tag: the ct suffix of a
    surface with its own row (default: the channel's, CHANNEL_CT).

    The iPhone Duo line (duo_line.py, copy of 00_GrowthEngine aso/duo/duo_line.py: only an App duo_list.load() can
    claim, the reviewed social_line of the clip's language, live version re-read) goes after the search line, only
    when the caption without it plus the line still fits the channel's limit (post_qa.LIMITS), so it never makes
    the link guard cut a hashtag or a line; on any error the caption is the one without it. No URL in it."""
    plain = _caption(clip, channel, variant, tag)
    if channel not in DUO_CHANNELS:
        return plain
    try:
        duo = duo_line.line(ios_id(clip), clip.get("locale"))
        limit = post_qa.LIMITS.get(channel)
        if not duo or duo_line.NAME in plain:
            return plain
        with_line = _caption(clip, channel, variant, tag, duo)
        # Taken only when it is the plain caption with the one line added: nothing trimmed, within the limit.
        if (limit and len(with_line) > limit) or with_line.replace(f"\n{duo}", "", 1) != plain:
            return plain
        return with_line
    except Exception as error:  # noqa: BLE001 - no Duo line rather than no post
        print(f"clip: iPhone Duo line skipped ({error.__class__.__name__})")
        return plain


def scenario_texts(clip, day):
    """The reviewed scenario texts for this app and locale that may go out on `day`: the row names its reviewer
    and receipt, the hash still matches the text and `day` is inside its window. Link lines are dropped (the
    poster attaches the download links itself)."""
    try:
        rows = json.loads(SCENARIOS.read_text(encoding="utf-8")).get("rows") or []
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for row in rows:
        try:
            if ((row["app"], row["locale"]) != (clip.get("app"), clip.get("locale"))
                    or not row["reviewer_model"] or not row["review_receipt_path"]
                    or not row["not_before"] <= day.isoformat() <= row["not_after"]
                    or hashlib.sha256(row["text"].encode("utf-8")).hexdigest() != row["text_sha256"]):
                continue
            text = "\n".join(x for x in row["text"].split("\n") if "http" not in x).strip()
        except (KeyError, TypeError, AttributeError):
            continue
        if text:
            out.append(text)
    return out


# A web address written without a scheme (apps.apple.com/…, example.tw) as well as with one.
ADDRESS = re.compile(r"https?://|www\.|(?<![a-z0-9.-])(?:[a-z0-9-]+\.)+"
                     r"(?:com|net|org|io|app|me|co|cc|ly|tw|jp|gl|to|page|dev|link)(?![a-z0-9-])", re.IGNORECASE)


def scenario_problems(clip, channel, text, scenario):
    """Why a scenario text may not go out. `scenario` itself: no trial offer (rule 4.4), no medical or banned
    word in a health app (rule 1.9), no hashtag, no web address. `text` (the whole caption): the word checks
    post_qa.clip_problems makes offline (links are added by the poster and checked there)."""
    out = []
    trial = trial_offer_gate.trial_offer_match(clip.get("locale", ""), scenario)
    if trial:
        out.append(f"trial offer wording {trial!r}")
    if SC.health_app(clip) and (SC.medical(scenario) or SC.health_banned(scenario)):
        out.append("medical or banned word in a health app")
    if "#" in scenario or "\uff03" in scenario:
        out.append("hashtag")
    if ADDRESS.search(scenario):
        out.append("web address")
    facts = "\n".join([clip.get("name", ""), clip.get("keyline", "")])
    return out + post_qa.text_problems(text, clip.get("locale", ""), channel, facts=facts,
                                 allowed=(clip.get("name", ""), clip.get("search", ""))) + \
        post_qa.stale_claim_problems(text, clip.get("store_url", ""))


def _caption(clip, channel, variant=None, tag=None, duo=""):
    """Channels in SC.SENTENCE_HOOK_CHANNELS get a reviewed scenario text when one fits, else the storyboard's
    problem line and benefit: no keyword line and no split-out hashtags. The other channels keep both."""
    variant = variant or SC.variants(clip)[0]
    if channel not in SC.SENTENCE_HOOK_CHANNELS:
        return _compose(clip, channel, SC.body(clip, variant), SC.tags(clip, SC.TAG_LIMIT.get(channel, 5)), tag, duo)
    limit = post_qa.LIMITS[channel] - (0 if channel in LINK_IN_CAPTION else SENDER_ROOM)
    for scenario in scenario_texts(clip, SC.today()):
        try:
            lines = scenario.split("\n")
            paid = SC.disclosure(clip)
            if paid and paid not in scenario:
                lines.append(paid)  # the payment disclosure the template would have carried
            text = _compose(clip, channel, lines, [], tag, duo)
        except DL.MissingDownloadLink:
            continue
        if len(text) <= limit and not scenario_problems(clip, channel, text, scenario):
            return text
    lines = [SC.tidy(variant.get("lead", "")), SC.tidy(variant.get("benefit", "")), SC.disclosure(clip)]
    return _compose(clip, channel, [x for x in lines if x], [], tag, duo)


def _compose(clip, channel, lines, tags, tag, duo):
    t = text_for(clip["locale"])
    lines = [*lines, clip["name"], t["search"].format(s=SC.clip_search(clip))]
    lines = SC.dedupe(lines)  # a keyline the app name already says ("可愛待辦清單" / "Mochi: 可愛待辦清單") goes
    if duo:
        lines.append(duo)
    if channel == "instagram":
        return instagram_caption(clip, lines)
    if channel in LINK_IN_CAPTION:
        lines += link_lines(clip, channel, tag)  # the direct download link(s), in the text itself
    elif play_store_url(ios_id(clip), "h7"):
        lines.append(play_label(clip))  # Threads: the links are in the first reply
    if channel == "telegram":
        # Clickable existing-user review link: the review_links.json pair line, else the same neutral
        # line for any App in a reviewed locale (Threads posts carry none).
        lines += review_links.lines(review_links.for_clip(clip, any_app=True))
    if tags:
        lines += ["", " ".join(tags)]
    text = "\n".join(lines)
    if channel in LINK_IN_CAPTION:
        # Keeps the links when a long caption would pass the platform limit (hashtags go first).
        store, play = download_urls(clip, channel, tag)
        text = DL.ensure_download_link(text, store, play, max_len=post_qa.LIMITS.get(channel),
                                       app_store_label=t["button"], play_label=play_label(clip),
                                       label=f"{clip.get('app')}/{clip.get('locale')} {channel}")
    return text


def instagram_caption(clip, lines):
    """The Instagram caption (owner 2026-10-17): the search-first lines, "Also on Google Play" (words only) when the
    app is on Android, then "📲 Download via the link in bio" in the clip's language, then the hashtags led by the
    app's brand hashtag (#Mochi) - no URL, Instagram cannot tap one (the profile-link hub has both store buttons).
    ig_bio.caption() checks it and raises MissingDownloadLink when it cannot be made so."""
    try:
        on_play = bool(play_store_url(ios_id(clip), "h7"))
    except SnapshotMissing:   # no link rides on it here: without the snapshot the line is just left out
        on_play = False
    lines = [*lines, *([play_label(clip)] if on_play else []), IGB.bio_line(clip["locale"])]
    limit = SC.TAG_LIMIT.get("instagram", 5)
    tags = IGB.hashtags(lambda n: SC.tags(clip, n), clip["name"], clip.get("store_url"), limit)
    text = "\n".join(lines + (["", " ".join(tags)] if tags else []))
    return IGB.caption(text, clip["name"], clip["locale"], clip.get("store_url"),
                       max_len=post_qa.LIMITS["instagram"], tag_limit=limit,
                       label=f"{clip.get('app')}/{clip.get('locale')} instagram")


def _open(req, timeout):
    """The JSON answer; an HTTP error carries the API's reason (never the token) so a rate limit or
    block is recognisable (volume_ramp.is_throttle_error)."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {body}") from None


def _multipart(fields):
    """multipart/form-data body and its Content-Type: a clip_source.Upload field goes as the file's bytes."""
    boundary = f"----lumiclip{uuid.uuid4().hex}"
    parts = []
    for name, value in fields.items():
        if isinstance(value, CS.Upload):
            parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{value.filename}"\r\n'
                      f"Content-Type: {value.content_type}\r\n\r\n".encode(), value.read(), b"\r\n"]
        else:
            parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                      str(value).encode("utf-8"), b"\r\n"]
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _post(url, fields, timeout=60):
    """POST fields: url-encoded, or multipart when a field is a clip_source.Upload (the clip's bytes)."""
    headers = {"User-Agent": "lumi-clip-poster/1.0"}
    if any(isinstance(v, CS.Upload) for v in fields.values()):
        data, headers["Content-Type"] = _multipart(fields)
        timeout = max(timeout, 300)
    else:
        data = urllib.parse.urlencode(fields).encode()
    return _open(urllib.request.Request(url, data=data, headers=headers), timeout)


def _get(url, timeout=60):
    return _open(urllib.request.Request(url, headers={"User-Agent": "lumi-clip-poster/1.0"}), timeout)


def local_clip(clip, channel):
    """The clip downloaded to this runner and checked as a whole mp4 (clip_source.py), as an Upload: Telegram
    gets the bytes, never the url (it could not fetch the clips-mirror url)."""
    label = f"{clip.get('app')}/{clip.get('locale')} {channel}"
    return CS.Upload(CS.fetch_clip(clip["url"], tempfile.mkdtemp(prefix="clip-"), label=label))


def checked_clip_url(clip, channel):
    """The url Instagram fetches: the clip is downloaded and checked here first, and the address that served it,
    redirect already followed, is handed on (no 302 for Instagram to follow; a clip no source serves raises
    clip_source.ClipUnavailable before Instagram is asked)."""
    label = f"{clip.get('app')}/{clip.get('locale')} {channel}"
    return CS.fetch_clip_url(clip["url"], tempfile.mkdtemp(prefix="clip-"), label=label)[1]


def post_telegram(clip, variant=None):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("clip: Telegram secrets missing, skipped")
        return None
    store, play_link = download_urls(clip, "telegram")   # a gap slot's clip: ct=au_<app>_hook (with_window)
    row = [{"text": text_for(clip["locale"])["button"], "url": store}]
    if play_link:
        row.append({"text": "Google Play", "url": play_link})
    button = {"inline_keyboard": [row]}
    text = DL.ensure_download_link(caption(clip, "telegram", variant), store, play_link,
                                   max_len=post_qa.LIMITS["telegram"], app_store_label=text_for(clip["locale"])["button"],
                                   play_label=play_label(clip), label=f"{clip.get('app')}/{clip.get('locale')} telegram")
    # Uploaded as a file (multipart), not a url Telegram has to fetch.
    result = _post(f"https://api.telegram.org/bot{token}/sendVideo", {
        "chat_id": chat,
        "video": local_clip(clip, "telegram"),
        "caption": text,
        "supports_streaming": "true",
        "reply_markup": json.dumps(button),
    })
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendVideo failed: {result}")
    message = result["result"]
    username = (message.get("chat") or {}).get("username")
    link = f"https://t.me/{username}/{message['message_id']}" if username else None
    return {"id": message["message_id"], "link": link}


IG_TRIAL = CLIPS.parent / "ig-trial-reels.json"
TRIAL_STRATEGIES = ("MANUAL", "SS_PERFORMANCE")
COUNTED = ("trial", "refused")  # results that used up a try (a transient server error does not)


def trial_plan(clip, day=None, posts=None, cfg=None):
    """The trial_params for this Reel, or None for an ordinary Reel.

    Trial Reels (Instagram API, create media, "Applies to all versions" since 2025-12-03) are shown to
    non-followers first; graduation_strategy SS_PERFORMANCE shares one with followers automatically when it
    performs well. ig-trial-reels.json switches it on per app from a start date (the slot's date) for at most
    max_posts Reels per app: every Reel whose try got a clear answer (result "trial" = accepted, "refused" =
    refused and posted as an ordinary Reel) is marked "ig_trial" in clip-posts.json and counts; "transient" (server
    or network error, rate limit, not ready) does not. So the first check is one Reel and widening it is a config
    change. Any config problem turns the trial off, it never blocks the post."""
    try:
        if cfg is None:
            cfg = json.loads(IG_TRIAL.read_text(encoding="utf-8"))
        strategy = cfg.get("graduation_strategy", "SS_PERFORMANCE")
        apps = cfg.get("apps")
        if cfg.get("enabled") is not True or not isinstance(apps, list) or clip.get("app") not in apps \
                or strategy not in TRIAL_STRATEGIES:
            return None
        day = day or dt.datetime.now(dt.timezone.utc).date()
        if cfg.get("start") and day < dt.date.fromisoformat(cfg["start"]):
            return None
        limit = cfg.get("max_posts", 1)
        if not isinstance(limit, int) or isinstance(limit, bool):
            return None
        posts = posted_log() if posts is None else posts
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    prefix = f"{clip.get('app')}/"
    tried = sum(1 for p in posts if p.get("channel") == "instagram" and str(p.get("clip", "")).startswith(prefix)
                and (p.get("ig_trial") or {}).get("result") in COUNTED)
    return {"graduation_strategy": strategy} if tried < limit else None


NOT_READY = {9007, 2207027}  # "media not ready for publishing": timing, not a refusal


def _refusal(exc):
    """True when Instagram answered with a lasting error object (HTTP 4xx that is not a rate limit, a transient
    error or "not ready"): a refusal of the trial that uses up the try. False = transient."""
    text = str(exc)
    if not re.match(r"HTTP 4\d\d\b", text) or re.match(r"HTTP (408|429)\b", text) or volume_ramp.is_throttle_error(exc):
        return False
    err = volume_ramp._error_json(text)
    err = err.get("error") if isinstance(err.get("error"), dict) else err
    try:
        code = int(err.get("code") or 0)
    except (TypeError, ValueError, AttributeError):
        code = 0
    return not (code in NOT_READY or code < 0 or (isinstance(err, dict) and err.get("is_transient")))


def _reel(user, fields, token, wait, tries):
    """Open one Reels container and wait for it; the container id."""
    container = _post(f"{GRAPH}/{user}/media", {**fields, "access_token": token})["id"]
    for _ in range(tries):
        status = _get(f"{GRAPH}/{container}?fields=status_code&access_token={token}").get("status_code")
        if status == "FINISHED":
            return container
        if status == "ERROR":
            raise RuntimeError("Instagram could not process the video")
        time.sleep(wait)
    raise RuntimeError("Instagram processing timed out")


def _publish_reel(user, fields, token, trial, wait=5, tries=60):
    """Publish the Reel, as a Trial Reel first when `trial` is set; (media id, ig_trial note or None).

    Any failure while the trial container is created or processed (refused, server or network error) falls back
    once to an ordinary Reel: nothing was published, so nothing goes out twice and today's post is not lost. When
    the trial's media_publish answers with a lasting refusal (_refusal), the container's own status_code is read:
    only "FINISHED" (not published) falls back; PUBLISHED, anything else, a failed read or a transient answer raises. A publish that did not answer
    with an error object may have gone out, so it is never retried (it fails red as before)."""
    if not trial:
        container = _reel(user, fields, token, wait, tries)
        return _post(f"{GRAPH}/{user}/media_publish", {"creation_id": container, "access_token": token})["id"], None
    note = {"graduation_strategy": trial["graduation_strategy"]}
    # Trial Reels are not shown to followers, so the feed flag stays off for the try.
    trial_fields = {k: v for k, v in fields.items() if k != "share_to_feed"}
    trial_fields["trial_params"] = json.dumps(trial)
    try:
        # A third of the poll budget: a stuck trial must leave room for the ordinary Reel inside the job timeout.
        container = _reel(user, trial_fields, token, wait, max(1, tries // 3))
    except DL.MissingDownloadLink:
        raise
    except Exception as exc:  # nothing is published yet: any failure here falls back
        result = "refused" if _refusal(exc) or "could not process" in str(exc) else "transient"
        note.update(result=result, error=f"{exc.__class__.__name__}: {exc}"[:200])
    else:
        try:
            media = _post(f"{GRAPH}/{user}/media_publish", {"creation_id": container, "access_token": token})["id"]
        except RuntimeError as exc:
            if not _refusal(exc):  # transient / ambiguous: it may still go out, never replaced (red as before)
                raise
            # A lasting refusal: did it go out after all? Only a container still FINISHED (unpublished) is replaced.
            state = _get(f"{GRAPH}/{container}?fields=status_code&access_token={token}").get("status_code")
            if state != "FINISHED":
                raise
            note.update(result="refused", error=str(exc)[:200])
        else:
            print(f"clip: Instagram accepted the Trial Reel ({trial['graduation_strategy']})")
            return media, {**note, "result": "trial"}
    print(f"::warning::Instagram Trial Reel not taken ({note['result']}), posting an ordinary Reel: {note['error']}")
    container = _reel(user, fields, token, wait, tries)
    media = _post(f"{GRAPH}/{user}/media_publish", {"creation_id": container, "access_token": token})["id"]
    return media, note


def post_instagram(clip, variant=None, wait=5, tries=60, day=None):
    token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    if not token:
        print("clip: IG_ACCESS_TOKEN not set yet, Reels skipped")
        return None
    # Long-lived tokens last 60 days; refreshing on every run keeps them alive.
    try:
        _get(f"https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token={token}")
    except Exception as exc:  # a refresh failure must not block today's post
        print(f"clip: token refresh skipped ({exc.__class__.__name__})")
    me = _get(f"{GRAPH}/me?fields=user_id,username&access_token={token}")
    user = me.get("user_id") or me.get("id")
    # The last guard at the send call: no URL, the profile-link line, the brand hashtag (ig_bio.py).
    text = IGB.caption(caption(clip, "instagram", variant), clip["name"], clip["locale"], clip.get("store_url"),
                       max_len=post_qa.LIMITS["instagram"], tag_limit=SC.TAG_LIMIT.get("instagram", 5),
                       label=f"{clip.get('app')}/{clip.get('locale')} instagram")
    media, trial = _publish_reel(user, {
        "media_type": "REELS",
        "video_url": checked_clip_url(clip, "instagram"),  # downloaded and checked first, redirect followed
        "caption": text,  # Reels take no alt_text (image posts only)
        "share_to_feed": "true",
        # Cover = the hook frame once its slam has settled (frame 9), before the first cut: the pain point,
        # full size, inside the 3:4 profile-grid crop.
        "thumb_offset": str(COVER_MS),
    }, token, trial_plan(clip, day), wait, tries)
    try:
        link = _get(f"{GRAPH}/{media}?fields=permalink&access_token={token}").get("permalink")
    except Exception as exc:  # the Reel is up; a missing link must not fail the run
        print(f"clip: permalink lookup skipped ({exc.__class__.__name__})")
        link = None
    return {"id": media, "link": link, **({"ig_trial": trial} if trial else {})}


THREADS = "https://graph.threads.net/v1.0"
COVER_MS = 300  # Reels cover frame (ms): hook settled (its slam ends at frame 7), phone already in view


# A new Threads container is not ready to publish at once (publishing answers "(#24) The requested resource does
# not exist"); threads_post.publish_post waits 35 s and publishes again 25 s apart, the reply here does the same.
REPLY_WAIT = 35
REPLY_RETRY_WAIT = 25


def own_link_reply_exists(token, media, store, play):
    """True when our own reply under `media` already carries the download link (a retry must not double it),
    False when it does not, None when the look itself failed (then nothing more is posted: a second reply
    could double the first, link_backfill.py looks again later)."""
    try:
        rows = _get(f"{THREADS}/{media}/replies?fields=text,is_reply_owned_by_me&access_token={token}").get("data", [])
    except Exception:
        return None
    return DL.has_download_link(" ".join(r.get("text", "") for r in rows if r.get("is_reply_owned_by_me")), store, play)


def post_threads(clip, variant=None, wait=5, tries=60):
    """Video post with the hook caption; store links go in the first reply.

    Right before the video is published, the account cap (threads_cap.py: 3 top-level posts in 24 hours, every
    pipeline on the account included) is read: full -> None (a skip, the step stays green); count unknown ->
    threads_cap.QuotaUnknown (nothing posted, main() ends the step red so the slot is run again)."""
    token = os.environ.get("THREADS_TOKEN", "").strip()
    user = os.environ.get("THREADS_USER_ID", "").strip()
    if not token or not user:
        print("clip: Threads secrets missing, skipped")
        return None
    # The token's own account id (the THREADS_USER_ID secret can point at an old account).
    user = _get(f"{THREADS}/me?fields=id&access_token={token}").get("id") or user
    t = text_for(clip["locale"])
    text = caption(clip, "threads", variant)
    fields = {"media_type": "VIDEO", "video_url": clip["url"], "text": text, "access_token": token}
    app_id = review_links.store_app_id(clip.get("store_url", ""))
    topic = threads_topics.for_post(app_id, text, clip.get("locale"), clip.get("topic_tag"))
    container = None
    if topic:  # threads_topics.py: one topic per post; a refused topic never stops the post
        try:
            container = _post(f"{THREADS}/{user}/threads", dict(fields, topic_tag=topic))["id"]
        except RuntimeError as exc:  # _open turns an HTTP error into "HTTP <code>: ..."; only a 4xx refusal retries
            if not str(exc).startswith("HTTP 4"):
                raise
            print(f"::warning::clip: Threads refused the topic tag {topic!r} ({exc.__class__.__name__}); "
                  "posted without a topic")
    if container is None:
        container = _post(f"{THREADS}/{user}/threads", fields)["id"]
    for _ in range(tries):
        status = _get(f"{THREADS}/{container}?fields=status,error_message&access_token={token}")
        if status.get("status") == "FINISHED":
            break
        if status.get("status") == "ERROR":
            raise RuntimeError(f"Threads could not process the video: {status.get('error_message')}")
        time.sleep(wait)
    else:
        raise RuntimeError("Threads processing timed out")
    status = threads_cap.account_status(token, user, label=f"clip {clip.get('app')}/{clip.get('locale')} threads")
    if status == threads_cap.FULL:
        return None
    if status != threads_cap.ROOM:
        raise threads_cap.QuotaUnknown("the account's 24-hour post count could not be read")
    media = _post(f"{THREADS}/{user}/threads_publish", {"creation_id": container, "access_token": token})["id"]
    store, play = download_urls(clip, "threads")
    links = [f"{t['button']}: {store}"]
    if play:
        links.append(f"Google Play: {play}")
    reply_text = threads_topics.review_tail("\n".join(links), app_id, clip.get("locale"), text)
    reply_ok = False
    problems = DL.threads_reply_problems(reply_text, store, play)
    if problems:
        DL.refuse(f"{clip.get('app')}/{clip.get('locale')} threads", problems)
    else:
        reply = None
        for attempt in range(3):  # the video is up: the download link reply is retried, never silently dropped
            if attempt:
                exists = own_link_reply_exists(token, media, store, play)
                if exists:  # an earlier try published after all
                    reply_ok = True
                    break
                if exists is None:  # cannot tell whether it is there: no second reply
                    print("clip: could not check for an earlier link reply; not posting another")
                    break
            try:
                if reply is None:  # a retry publishes the same container again, it never opens a second one
                    reply = _post(f"{THREADS}/{user}/threads", {
                        "media_type": "TEXT", "text": reply_text, "reply_to_id": media, "access_token": token,
                    })["id"]
                    time.sleep(REPLY_WAIT)  # a new container is not ready to publish at once
                _post(f"{THREADS}/{user}/threads_publish", {"creation_id": reply, "access_token": token})
                reply_ok = True
                break
            except Exception as exc:
                print(f"clip: Threads link reply attempt {attempt + 1} failed ({exc.__class__.__name__})")
                time.sleep(REPLY_RETRY_WAIT * (attempt + 1))
    if not reply_ok:
        DL.refuse(f"{clip.get('app')}/{clip.get('locale')} threads",
                  ["the Threads video is up but its download link reply was not posted (link_backfill.py adds it)"])
    try:
        link = _get(f"{THREADS}/{media}?fields=permalink&access_token={token}").get("permalink")
    except Exception as exc:
        print(f"clip: permalink lookup skipped ({exc.__class__.__name__})")
        link = None
    return {"id": media, "link": link, "link_reply": reply_ok}


# Threads clip slots that give way to the evening conversion post (threads-post.yml slot 1, Asia 01:40 UTC).
EVENING_YIELD_SLOTS = (1,)


def yields_to_evening(channel, slot, day, queue=None):
    """The evening conversion post that the Threads hook clip of `slot` gives way to, or None.
    The account takes 3 Threads posts a day (threads-autopilot at Taiwan midnight, slot 1, slot 3),
    so on a date growth/threads-evening-queue.json has a valid post for, the morning hook clip
    (reduce in channel_funnel) leaves the third place to the 13:00 UTC bm_*_th conversion post
    for the top paying markets. Telegram and Instagram post as usual. Slot 1 fires at 09:40 in
    Taiwan, so its UTC date is the Taiwan date the queue is keyed on."""
    if channel != "threads" or slot not in EVENING_YIELD_SLOTS:
        return None
    queue = threads_series.load_evening_queue(threads_series.EVENING_QUEUE) if queue is None else queue
    queued = threads_series.evening_queued(day, queue)
    if queued and not threads_series.evening_queue_problems([queued]):
        return queued
    return None


# 2026-11-18 外宣十倍令（「同款同文不跨語言原樣重貼」）：一個 Instagram 帳號只有一群追蹤者，同一款換個語言再貼同一個
# 開場句（hook a 的翻譯）等於原文重貼。Instagram 上同一款（含 _b 等分身）近 FRESH_HOOK_DAYS 天用過的開場句，這次
# 換一個沒用過的；全部用過就挑最久以前用的。其他通路照舊。
FRESH_HOOK_CHANNELS = ("instagram",)
FRESH_HOOK_DAYS = 14


def fresh_hook(clip, channel, preferred, day, posts=None, days=FRESH_HOOK_DAYS):
    """The hook to post: `preferred` unless the same listing already opened with it on this channel in the last `days`
    days (any language); then the variant this listing used least recently there (never-used first)."""
    hooks = SC.variants(clip)
    if channel not in FRESH_HOOK_CHANNELS or len(hooks) < 2:
        return preferred
    listing = volume_ramp.listing_of(f"{clip.get('app')}/{clip.get('locale')}")
    since = (day - dt.timedelta(days=days)).isoformat()
    last = {}
    for p in posted_log() if posts is None else posts:
        if p.get("channel") != channel or not p.get("variant") or str(p.get("clip", "")).startswith(("feed/", "utility/")):
            continue
        at = str(p.get("posted_at", ""))[:10]
        if at >= since and volume_ramp.listing_of(p.get("clip")) == listing:
            last[p["variant"]] = max(last.get(p["variant"], ""), at)
    if preferred.get("id") not in last:
        return preferred
    pick = min(hooks, key=lambda h: (h.get("id") in last, last.get(h.get("id"), "")))
    if pick.get("id") != preferred.get("id"):
        print(f"clip: hook {preferred.get('id')} already opened {listing} on {channel} "
              f"({last[preferred.get('id')]}); posting hook {pick.get('id')} instead")
    return pick


def qa_variant(clip, channel, preferred, online=True):
    """(variant, problems): the preferred hook variant when its caption passes the pre-post QA gate
    (post_qa.py), else the first variant that does; (None, problems) when none may go out."""
    hooks = SC.variants(clip)
    order = [preferred] + [h for h in hooks if h is not preferred and h.get("id") != preferred.get("id")]
    if channel in SC.SENTENCE_HOOK_CHANNELS:  # no fragment-led fallback there: refused means not posted
        order = order[:1]
    first = None
    for v in order:
        try:
            text = caption(clip, channel, v)
        except (KeyError, ValueError) as exc:  # DL.MissingDownloadLink is a ValueError: no link, no post
            return None, [f"caption cannot be built: {exc}"]
        problems = post_qa.clip_problems(clip, channel, text, online=online)
        if not problems:
            if v is not preferred:
                print(f"clip: hook {preferred.get('id')} refused by QA, posting hook {v.get('id')} instead")
            return v, []
        first = first or problems
        if any("dead store link" in p or "media URL" in p or p.startswith("clip has no") for p in problems):
            break  # the asset itself is broken: no caption can fix it
    return None, first


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("channel", choices=["telegram", "instagram", "threads", "preview"])
    ap.add_argument("--slot", type=int, required=True)
    ap.add_argument("--date", help="YYYY-MM-DD, default today (UTC)")
    args = ap.parse_args()
    day = dt.date.fromisoformat(args.date) if args.date else CR.today_utc()
    if not CLIPS.exists():
        print("clip: no clips.json yet, nothing to post")
        return 0
    channel = "instagram" if args.channel == "preview" else args.channel
    if args.channel != "preview" and CR.paused_notice(channel, day):  # channel rotation holdout week
        return 0
    clip = scheduled(load(), day, args.slot, channel)
    if not clip:
        print(f"clip: nothing scheduled for {channel} on {day} slot {args.slot}")
        return 0
    clip = with_window(clip, channel, args.slot)
    queued = yields_to_evening(channel, args.slot, day)
    if queued and args.channel != "preview":
        print(f"clip: Threads slot {args.slot} gives way to tonight's conversion post "
              f"({queued['app']} {queued['ct']}); Telegram and Instagram are unaffected")
        return 0
    allowed, done, left = volume_ramp.room(volume_ramp.load(), channel, day, posted_log(),
                                          clip=f"{clip['app']}/{clip['locale']}")
    if left is not None and left <= 0 and args.channel != "preview":
        print(f"clip: {channel} already made {done} of today's {allowed} clip posts (volume-ramp.json); slot skipped")
        return 0
    preferred = fresh_hook(clip, channel, SC.choose(clip, channel, day), day)
    variant, problems = qa_variant(clip, channel, preferred, online=args.channel != "preview")
    if variant is None:
        post_qa.gate(problems, f"clip {clip['app']}/{clip['locale']} {channel}")
        return 1
    print(f"clip: {clip['app']} {clip['locale']} hook {variant['id']} {clip['url']}")
    if args.channel == "preview":
        print(caption(clip, "instagram", variant))
        return 0
    try:
        if args.channel == "instagram":  # the slot's date gates the Trial Reel start (trial_plan)
            posted = post_instagram(clip, variant, day=day)
        else:
            posted = {"telegram": post_telegram, "threads": post_threads}[args.channel](clip, variant)
    except threads_cap.QuotaUnknown:
        # Nothing was posted (the ::warning:: says why). Red, so threads_backfill.py / the watchdog run the slot
        # again later the same Taiwan day, through the same cap check.
        return 1
    except CS.ClipUnavailable as exc:
        # The clip host failed, not the platform: no ramp throttle (a host's 429 is not Instagram's), red step.
        print(f"::error::{exc}; nothing was posted")
        return 1
    except Exception as exc:
        # A "slow down" answer drops the channel one ramp stage (committed by the workflow) and opens an issue;
        # any failure still fails the step so it shows red.
        volume_ramp.handle_error(channel, exc, day=day)
        raise
    print(f"clip: posted {posted}")
    if posted:
        # The promotion page (office.cait518.cc) lists every post's link; the variant id feeds the
        # hook A/B ranking in post_performance.py.
        clip_progress.record_post(channel, f"{clip['app']}/{clip['locale']}", posted.get("link"),
                                  media_id=posted.get("id"), variant=variant["id"], ig_trial=posted.get("ig_trial"))
        if posted.get("link_reply") is False:
            # The post is up and recorded. A red step would only make the watchdog re-dispatch the slot and post
            # it twice, so the step stays green: the ::error:: above is the alert and link_backfill.py (the
            # sweeper, link-backfill.yml) adds the missing reply under the post.
            print(f"::error::{clip['app']}/{clip['locale']} {channel}: posted without its download link reply; "
                  "link-backfill adds it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
