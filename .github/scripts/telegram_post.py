#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Telegram 三時區輪播；原生憑證與送前保留存於獨立 Git ledger。"""
import argparse
import base64
import copy
import datetime as _dt
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import channel_rotation as CR
import download_links as DL
from social_post_common import (
    AMERICAS_LOCALES,
    ASIA_LOCALES,
    CHANNEL_ORDER,
    EUROPE_MIDDLE_EAST_LOCALES,
    HTTPStatusError,
    OFFICIAL_SOCIAL_LOCALES,
    RequestError,
    campaign_app_store_url,
    legacy_play_store_url,
    play_store_url,
    canonical_app_store_url,
    canonical_social_image_url,
    channel_candidates,
    item_footer,
    item_image_url,
    request_json,
)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = Path(HERE).parents[1]
GEO_ENGINE = REPO_ROOT / "_engine" / "geo"
if str(GEO_ENGINE) not in sys.path:
    sys.path.insert(0, str(GEO_ENGINE))

import market_availability as market  # noqa: E402
import review_links  # noqa: E402
import duo_line  # noqa: E402

INTENT_CATALOG_PATH = (
    REPO_ROOT
    / "data"
    / "lumi-studio-publisher-search-intent-catalog.json"
)
INTENT_I18N_PATH = (
    REPO_ROOT / "_engine" / "geo" / "publisher_intent_catalog_i18n.json"
)
SOCIAL_IMAGE_DIR = REPO_ROOT / "social" / "img"
SITE_URL = "https://open.cait518.cc/ios-app-guide"
PUBLISHER_LABEL = "First-party publisher catalog"

# 依 3 個排程時段(01/09/15 UTC)發對應時區的在地語言,讓各國看到自己語言的貼文。
TZ_LANGS = {
    "asia": list(ASIA_LOCALES),                    # 09:00 台灣 / 亞洲(21–05 UTC)
    "eu_me": list(EUROPE_MIDDLE_EAST_LOCALES),    # 歐洲早 / 中東(05–13 UTC)
    "americas": list(AMERICAS_LOCALES),           # 美洲(13–21 UTC)
}

REPOSITORY = "alice51849/ios-app-guide"
PUBLIC_CHANNEL = "LumiApps2026"
LEDGER_BRANCH = "telegram-native-ledger"
PRODUCTION_EVENTS = ("schedule", "workflow_dispatch")
LEDGER_FILE = "telegram-ledger.json"
RUN_EVIDENCE = Path(".telegram-ledger-run")
SLOT_HOURS = (1, 9, 15)
SNAPSHOT_SHA256 = "ae8d6542ff37f77c8bb8f42e9c32daa596956d5a1a9f6d344b425b8dc7ca5242"

# Frozen official GET identities from platform-exact47-20260911. These are
# replay protection, not invented receipts: bootstrap must re-read every ID.
LEGACY_APP_MESSAGES = {
    "6754218117": (26, 40, 109, 177, 193, 229),
    "6755782939": (36, 43, 55, 75, 88, 133, 176),
    "6773017109": (84, 111, 135, 180, 196),
    "6775773117": (78, 92, 159, 230, 269),
    "6776958488": (17, 21, 61, 87, 138, 200, 232),
    "6778269699": (79, 113, 182),
    "6778491147": (46, 93, 160, 231),
    "6778748533": (85, 112, 136, 181, 197),
    "6779552704": (116, 140, 186, 202),
    "6779745474": (115, 139, 185, 201),
    "6779750237": (44, 80, 95, 120, 162),
    "6779977651": (67, 100, 187),
    "6780107485": (24, 56, 76, 91, 158, 267),
    "6780223070": (48, 119, 143, 207),
    "6780575828": (33, 50, 68, 101, 164, 190, 211),
    "6781337213": (19, 23, 53, 73, 107, 131, 224),
    "6781808054": (99, 121, 240, 274),
    "6782139553": (31, 37, 146, 191, 212),
    "6782251621": (32, 39, 154, 260),
    "6782275018": (28, 35, 41, 60, 148, 167, 213, 247),
    "6784974530": (27, 72, 129, 151, 171, 220, 255),
    "6785004775": (47, 117),
    "6787193643": (63, 96, 163, 235),
    "6787754435": (20, 51, 103, 192),
    "6788236641": (29, 57, 123, 144, 208, 244),
    "6789917808": (52, 128, 150, 217),
    "6790418321": (81, 108, 132, 175),
    "6790467886": (71, 104, 127),
    "6790800323": (65, 142, 203, 237),
    "6791299610": (59, 69, 125, 147, 166, 246),
    "6791658210": (105,),
    "6792850916": (64, 97, 236),
    "6792856304": (124, 245),
    "6793414462": (168, 216),
    "6793436548": (156, 226),
    "6794039979": (83, 89, 134, 266),
    "6794178671": (152, 172, 259),
    "6794725568": (155, 225, 262),
    "6797601720": (251,),
    "6798813048": (170, 253),
    "6798814385": (206,),
    "6801956402": (273,),
    "6802423998": (221,),
    "6802505528": (241, 276),
}
LEGACY_PRODUCTION_LOCALES = {
    211: ("en-US", 33320085183), 212: ("en-AU", 33348068683),
    213: ("en-GB", 33378416460), 216: ("en-CA", 33412272678),
    217: ("zh-Hant", 33458692581), 220: ("fr-FR", 33492789074),
    221: ("en-CA", 33526342634), 224: ("zh-Hant", 33580243465),
    225: ("de-DE", 33615839990), 226: ("en-CA", 33650091388),
    229: ("zh-Hant", 33703754179), 230: ("de-DE", 33739308085),
    231: ("en-CA", 33772510832), 232: ("vi", 33826641534),
    235: ("de-DE", 33859665816), 236: ("en-US", 33904282934),
    237: ("zh-Hant", 33936358707), 240: ("en-GB", 33961136636),
    241: ("en-US", 33974799922), 244: ("ja", 34004149150),
    245: ("ru", 34025212791), 246: ("en-US", 34042559731),
    247: ("ja", 34074512072), 251: ("fr-FR", 34107252025),
    253: ("en-US", 34153897626), 255: ("ko", 34177308333),
    259: ("fr-FR", 34210940476), 260: ("en-US", 34244731449),
    262: ("ms", 34310610556), 266: ("pl", 34334999157),
    267: ("en-CA", 34370151357), 269: ("en-AU", 34425767802),
    273: ("da", 34461015520), 274: ("en-US", 34497353888),
    276: ("en-AU", 34550919089),
}
LEGACY_IDENTITIES = {
    message_id: app_id
    for app_id, message_ids in LEGACY_APP_MESSAGES.items()
    for message_id in message_ids
}
EXACT47_APP_IDS = frozenset(LEGACY_APP_MESSAGES) | {
    "6792483140", "6802166527", "6806776579",
}
# Reviewed roster contract roster-20261012: the 53 verified-live Apps in the
# deployed linkset, .appstore_live_state.json and the publisher intent catalog
# (53 × 50 = 2,650 records). 2026-10-21: EasyAM (6821790092) went live and is in
# the catalog (54 × 50 = 2,700 records). 2026-10-23: GBAGo (6804564400) went live and
# is in the catalog (55 × 50 = 2,750 records). 2026-10-24: Foldable Wallpaper Studio
# (6824946559) went live and is in the catalog (56 × 50 = 2,800 records). 2026-11-04: Metro Time
# Helper (6819061896) went live and is in the catalog (57 × 50 = 2,850 records). 2026-11-05: TripBee Cute
# (6826987407) went live and is in the catalog (58 × 50 = 2,900 records). 2026-11-06: Meow Party (foldparty,
# 6829184924) was already in the live catalog (59 × 50 = 2,950 records); added so the roster equals the
# catalog. 2026-11-13: Kumo (6830824515, live 11-11) went live and is in the catalog (60 × 50 = 3,000 records).
# 2026-11-23: JellyDay (6835673714) went live and is in the catalog (61 × 50 = 3,050 records).
# 2026-12-30: Keymochi (6840740260) is in the live linkset (freeze-exempt) and the catalog (62 × 50 = 3,100 records).
# Versus exact47: Aim990 Plus (6792483140) retired; 9 Apps added. EXACT47 stays the proof roster of the protected ledger snapshot.
CURRENT_ROSTER_APP_IDS = frozenset({
    "6754218117", "6755782939", "6773017109", "6775773117", "6776958488",
    "6778269699", "6778491147", "6778748533", "6779552704", "6779745474",
    "6779750237", "6779977651", "6780107485", "6780223070", "6780575828",
    "6781337213", "6781808054", "6782139553", "6782251621", "6782275018",
    "6784974530", "6785004775", "6787193643", "6787754435", "6788236641",
    "6789917808", "6790418321", "6790467886", "6790800323", "6791299610",
    "6791658210", "6792850916", "6792856304", "6793414462", "6793436548",
    "6794039979", "6794178671", "6794725568", "6797601720", "6798813048",
    "6798814385", "6801956402", "6802166527", "6802423998", "6802505528",
    "6806639602", "6806776579", "6806779853", "6806826699", "6807079789",
    "6807335593", "6814035888", "6818607603", "6821790092", "6804564400",
    "6824946559", "6819061896", "6826987407", "6829184924", "6830824515",
    "6835673714", "6840740260",
})
CURRENT_ROSTER_LOCALE_RECORDS = 3100
# Ledger intents may name a historical roster App or a current one.
LEDGER_APP_IDS = EXACT47_APP_IDS | CURRENT_ROSTER_APP_IDS

# 付費/免費分流(lumibopomofopro-07):台灣(zh-Hant)流量導向免費起步的
# Lumi Bopomofo,買斷版 Pro 不在 zh-Hant 推播;Pro 只留給海外、無內購與離線
# 語境的其他語系。鍵為 (官方語系, App Store id)。
MARKET_ROUTING_EXCLUSIONS = frozenset({
    ("zh-Hant", "6775773117"),  # Lumi Bopomofo Pro → 台灣導向 Lumi Bopomofo
})


def routed_away(item):
    return (str(item.get("lang")), str(item.get("app"))) in MARKET_ROUTING_EXCLUSIONS


# 頁面就緒門檻(hourstaglite-03):商店頁 iPhone 截圖少於 3 張的 App 接不住貼文
# 帶來的點擊,先跳過,截圖補齊後自動恢復。每次執行只做一次批次 lookup;
# Apple 讀不到時一律放行(fail open),絕不讓每日貼文因此失敗。
APPLE_LOOKUP_URL = "https://itunes.apple.com/lookup"
PAGE_READY_MIN_SCREENSHOTS = 3
PAGE_READY_STOREFRONT = "us"
PAGE_READY_BATCH = 100
PAGE_READY_PAUSE_SECONDS = 2
PAGE_READY_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Safari/605.1.15"
)


def _json_bytes(value):
    return (json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ) + "\n").encode("utf-8")


def _digest(text):
    # Identical caption/text is never replayed, even if the image/source changes.
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("missing evidence timestamp")
    result = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("evidence timestamp must include timezone")
    return result.astimezone(_dt.timezone.utc)


def _sha(value, length=40):
    if not isinstance(value, str) or not re.fullmatch(
        rf"[0-9a-f]{{{length}}}", value
    ):
        raise ValueError("invalid evidence digest")
    return value


def _delivery_id(message_id):
    if type(message_id) is not int or message_id <= 0:
        raise ValueError("invalid native message_id")
    return f"{PUBLIC_CHANNEL}/{message_id}"


def _app_ids(urls):
    result = set()
    for url in urls:
        parsed = urllib.parse.urlsplit(url)
        match = re.search(r"/id([0-9]+)$", parsed.path)
        if parsed.scheme == "https" and parsed.hostname == "apps.apple.com" and match:
            result.add(match.group(1))
    return result


class PublicMessages(HTMLParser):
    """Read only message bodies/IDs/times, never channel UI or storefront locale."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.messages = []
        self.depth = 0
        self.current = None
        self.text_depth = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            self.depth += 1
            native = re.fullmatch(
                rf"{PUBLIC_CHANNEL}/([1-9][0-9]*)", attrs.get("data-post", "")
            )
            if native:
                self.current = {
                    "message_id": int(native.group(1)), "depth": self.depth,
                    "parts": [], "urls": [],
                }
            if self.current and "tgme_widget_message_text" in attrs.get("class", "").split():
                self.text_depth = self.depth
        if not self.current:
            return
        if tag == "time" and attrs.get("datetime"):
            self.current["timestamp"] = _timestamp(attrs["datetime"]).isoformat()
        if self.text_depth is not None:
            if tag == "br":
                self.current["parts"].append("\n")
            if tag == "a" and attrs.get("href"):
                self.current["urls"].append(attrs["href"])

    def handle_data(self, data):
        if self.current and self.text_depth is not None:
            self.current["parts"].append(data)

    def handle_endtag(self, tag):
        if tag != "div":
            return
        if self.text_depth == self.depth:
            self.text_depth = None
        if self.current and self.current["depth"] == self.depth:
            record = self.current
            record["text"] = "".join(record.pop("parts")).strip()
            record["app_ids"] = sorted(_app_ids(record.pop("urls")))
            record.pop("depth")
            self.messages.append(record)
            self.current = None
        self.depth -= 1


def read_public_history(required_ids=(), since=None):
    required = set(required_ids)
    messages = {}
    before = None
    for _page in range(40):
        url = f"https://t.me/s/{PUBLIC_CHANNEL}"
        if before is not None:
            url += f"?before={before}"
        request = urllib.request.Request(
            url, headers={"User-Agent": "LumiStudio-Telegram-Receipt-Reader/1.0"}
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.geturl() != url:
                raise RequestError("Telegram public history redirected")
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise RequestError("Telegram public history exceeds read limit")
        parser = PublicMessages()
        parser.feed(raw.decode("utf-8"))
        if not parser.messages:
            break
        observed = _dt.datetime.now(_dt.timezone.utc).isoformat()
        for message in parser.messages:
            message["evidence"] = {
                "kind": "telegram_official_get", "url": url,
                "response_sha256": hashlib.sha256(raw).hexdigest(),
                "observed_at": observed,
            }
            messages.setdefault(message["message_id"], message)
        oldest = min(message["message_id"] for message in parser.messages)
        complete = required.issubset(messages)
        if complete and (
            since is None or any(
                _timestamp(message["timestamp"]) < since
                for message in parser.messages if message.get("timestamp")
            )
        ):
            return messages
        if before is not None and oldest >= before:
            raise RequestError("Telegram public history cursor did not advance")
        before = oldest
    if not required and messages:
        # Partial readback cannot release an unknown reservation, but it must
        # not stop unrelated Apps when an old uncertain send leaves the window.
        return messages
    raise RequestError("Telegram native history is incomplete; publication blocked")


class SourceDrift(ValueError):
    """main moved past this run's reviewed checkout; this run never sends."""


DRIFT_RETRY_OUTPUT = "drift_retry"


def offer_drift_retry(error, context, ledger):
    """Tell the workflow it may dispatch this slot once more, on the new main.

    Only for a drift found before this slot holds any intent (the startup check,
    or the check before the reservation): nothing was reserved or sent, so the
    one re-dispatch (telegram-daily.yml drift_retry job) runs every gate again on
    the reviewed new main and the ledger still keeps one intent a slot. A drift
    after the reservation leaves the slot reserved (status not_sent): no retry.
    """
    if not isinstance(error, SourceDrift) or context is None:
        return False
    if ledger is not None and context["slot"] in ledger.get("intents", {}):
        return False
    output = os.environ.get("GITHUB_OUTPUT", "")
    if not output:
        return False
    with open(output, "a", encoding="utf-8") as handle:
        handle.write(f"{DRIFT_RETRY_OUTPUT}=true\n")
    print(
        "::warning::Telegram source drifted before this slot was reserved; "
        "the workflow re-dispatches the slot once on the new main"
    )
    return True


class GitHubLedger:
    """CAS updates on an orphan data branch; never write the publisher branch."""

    def __init__(self, token):
        if not token:
            raise ValueError("GITHUB_TOKEN is required for durable receipts")
        self.token = token
        self.blob_sha = None

    def api(self, path, method="GET", body=None):
        request = urllib.request.Request(
            f"https://api.github.com/repos/{REPOSITORY}/{path}",
            data=None if body is None else _json_bytes(body),
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        return request_json(
            request, label="Telegram durable ledger", timeout=30,
            attempts=3 if method == "GET" else 1,
        )

    def assert_current_source(self, source_sha):
        current = self.api("git/ref/heads/main")
        if current.get("object", {}).get("sha") != _sha(source_sha):
            raise SourceDrift("publisher source drifted from current main; no send")

    def historical_source(self, run_id):
        try:
            run = self.api(f"actions/runs/{int(run_id)}")
        except HTTPStatusError as error:
            if error.status == 404:
                return None
            raise
        if (
            run.get("path") != ".github/workflows/telegram-daily.yml"
            or run.get("head_repository", {}).get("full_name") != REPOSITORY
            or run.get("head_branch") != "main"
        ):
            raise ValueError("historical production run identity mismatch")
        return _sha(run.get("head_sha"))

    def load(self):
        try:
            file = self.api(f"contents/{LEDGER_FILE}?ref={LEDGER_BRANCH}")
        except HTTPStatusError as error:
            if error.status != 404:
                raise
            try:
                self.api(f"git/ref/heads/{LEDGER_BRANCH}")
            except HTTPStatusError as branch_error:
                if branch_error.status == 404:
                    return None
                raise
            raise ValueError("existing ledger branch lost its state; no bootstrap")
        self.blob_sha = _sha(file.get("sha"))
        if file.get("encoding") != "base64":
            file = self.api(f"git/blobs/{self.blob_sha}")
        if file.get("encoding") != "base64":
            raise ValueError("ledger blob is not readable")
        raw = base64.b64decode(file["content"])
        if hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != self.blob_sha:
            raise ValueError("ledger blob digest mismatch")
        ledger = json.loads(raw)
        validate_ledger(ledger)
        return ledger

    def save(self, ledger):
        validate_ledger(ledger)
        raw = _json_bytes(ledger)
        write_run_evidence("ledger.json", ledger)
        expected = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        if self.blob_sha is None:
            blob = self.api("git/blobs", "POST", {
                "content": raw.decode("utf-8"), "encoding": "utf-8",
            })
            if blob.get("sha") != expected:
                raise ValueError("bootstrap blob digest mismatch")
            tree = self.api("git/trees", "POST", {"tree": [{
                "path": LEDGER_FILE, "mode": "100644",
                "type": "blob", "sha": expected,
            }]})
            commit = self.api("git/commits", "POST", {
                "message": "建立 Telegram 原生憑證台帳，保護已確認訊息",
                "tree": _sha(tree.get("sha")), "parents": [],
            })
            path, method, body = "git/refs", "POST", {
                "ref": f"refs/heads/{LEDGER_BRANCH}",
                "sha": _sha(commit.get("sha")),
            }
        else:
            path, method, body = f"contents/{LEDGER_FILE}", "PUT", {
                "message": "保存 Telegram 送前保留與原生回執，避免雙發",
                "branch": LEDGER_BRANCH, "sha": self.blob_sha,
                "content": base64.b64encode(raw).decode("ascii"),
            }
        try:
            self.api(path, method, body)
        except RequestError:
            # A lost GitHub response is reconciled by GET, never by another send.
            file = self.api(f"contents/{LEDGER_FILE}?ref={LEDGER_BRANCH}")
            if file.get("sha") != expected:
                raise RequestError("ledger CAS not confirmed; publication blocked")
        file = self.api(f"contents/{LEDGER_FILE}?ref={LEDGER_BRANCH}")
        if file.get("sha") != expected:
            raise RequestError("ledger durable readback mismatch; publication blocked")
        self.blob_sha = expected


def write_run_evidence(name, value):
    RUN_EVIDENCE.mkdir(parents=True, exist_ok=True)
    target = RUN_EVIDENCE / name
    staging = RUN_EVIDENCE / f"{name}.writing"
    with staging.open("wb") as output:
        os.chmod(staging, 0o600)
        output.write(_json_bytes(value))
        output.flush()
        os.fsync(output.fileno())
    os.replace(staging, target)


def validate_ledger(ledger):
    if (
        not isinstance(ledger, dict) or ledger.get("schema_version") != 1
        or ledger.get("channel") != PUBLIC_CHANNEL
        or ledger.get("protected_snapshot_sha256") != SNAPSHOT_SHA256
        or not isinstance(ledger.get("receipts"), dict)
        or not isinstance(ledger.get("intents"), dict)
    ):
        raise ValueError("invalid Telegram durable ledger")
    for key, receipt in ledger["receipts"].items():
        if (
            not isinstance(receipt, dict)
            or key != _delivery_id(receipt.get("message_id"))
            or receipt.get("channel") != PUBLIC_CHANNEL
            or not re.fullmatch(r"[0-9]+", str(receipt.get("app_store_id", "")))
            or receipt.get("official_locale") not in (None, *OFFICIAL_SOCIAL_LOCALES)
            or receipt.get("locale") != receipt.get("official_locale")
        ):
            raise ValueError("invalid Telegram native receipt")
        _sha(receipt.get("payload_digest"), 64)
        _timestamp(receipt.get("timestamp"))
        evidence = receipt.get("evidence", {})
        if evidence.get("kind") not in {
            "telegram_official_get", "telegram_production_response",
        }:
            raise ValueError("native receipt has no official evidence")
        _sha(evidence.get("response_sha256"), 64)
        _timestamp(evidence.get("observed_at"))
        if receipt.get("source_sha") is not None:
            _sha(receipt["source_sha"])
        if evidence["kind"] == "telegram_production_response" and (
            receipt.get("official_locale") not in OFFICIAL_SOCIAL_LOCALES
            or receipt.get("source_sha") is None
            or type(receipt.get("channel_id")) is not int
            or receipt["channel_id"] >= 0
        ):
            raise ValueError("production receipt is missing its locale/source/channel")
    for message_id, app_id in LEGACY_IDENTITIES.items():
        if ledger["receipts"].get(_delivery_id(message_id), {}).get("app_store_id") != app_id:
            raise ValueError("protected historical receipt was lost or changed")
    for slot, intent in ledger["intents"].items():
        stamp = _timestamp(slot)
        if (
            stamp.hour not in SLOT_HOURS or stamp.minute or stamp.second
            or intent.get("slot") != slot
            or intent.get("status") not in {
                "reserved", "unknown", "confirmed", "rejected", "not_sent",
            }
            or intent.get("official_locale") not in OFFICIAL_SOCIAL_LOCALES
            or intent.get("official_locale") not in TZ_LANGS[_zone(stamp.hour)]
            or intent.get("app_store_id") not in LEDGER_APP_IDS
            or intent.get("payload_digest") != _digest(intent.get("text", ""))
        ):
            raise ValueError("invalid Telegram send reservation")
        _sha(intent.get("source_sha"))
        _timestamp(intent.get("reserved_at"))
        if intent["status"] == "confirmed":
            receipt = ledger["receipts"].get(intent.get("delivery_id"), {})
            if any(
                receipt.get(field) != intent.get(field)
                for field in ("app_store_id", "official_locale", "source_sha", "payload_digest")
            ):
                raise ValueError("confirmed reservation lost its native receipt")


def bootstrap_ledger(messages, source_sha, historical_source):
    receipts = {}
    for message_id, expected_app in LEGACY_IDENTITIES.items():
        message = messages.get(message_id, {})
        if message.get("app_ids") != [expected_app] or not message.get("text"):
            raise ValueError(f"protected Telegram message {message_id} is not verified")
    for message_id, message in messages.items():
        app_ids = message.get("app_ids", [])
        if len(app_ids) != 1 or not message.get("text") or not message.get("timestamp"):
            continue
        locale, run_id = LEGACY_PRODUCTION_LOCALES.get(message_id, (None, None))
        receipt = {
            "channel": PUBLIC_CHANNEL, "message_id": message_id,
            "app_store_id": app_ids[0], "official_locale": locale, "locale": locale,
            "payload_digest": _digest(message["text"]),
            "payload_digest_kind": "sha256:utf8-caption-or-text",
            "source_sha": historical_source(run_id) if run_id else None,
            "timestamp": message["timestamp"],
            "evidence": message["evidence"],
            "readback_source_sha": source_sha,
            "locale_evidence": (
                {"production_run_id": run_id, "snapshot_sha256": SNAPSHOT_SHA256}
                if run_id else None
            ),
        }
        receipts[_delivery_id(message_id)] = receipt
    ledger = {
        "schema_version": 1, "channel": PUBLIC_CHANNEL,
        "protected_snapshot_sha256": SNAPSHOT_SHA256,
        "receipts": receipts, "intents": {},
    }
    validate_ledger(ledger)
    return ledger


def _zone(hour_utc):
    if 5 <= hour_utc < 13:
        return "eu_me"
    if 13 <= hour_utc < 21:
        return "americas"
    return "asia"  # 21–05 UTC(含 01:00 排程)


def _one_line(value, label):
    if (
        not isinstance(value, str)
        or not value.strip()
        or "\n" in value
        or "\r" in value
    ):
        raise ValueError(f"{label} must be a non-empty single line")
    return value.strip()


def split_live_apps(apps):
    """({App id: reviewed App}, {ids set aside}) of the live linkset Apps.

    An App the linkset marks as freeze-exempt that is not in the reviewed roster
    yet is set aside, not posted, so it cannot stop the reviewed roster. Any
    other difference between the linkset and the roster still fails.
    """
    live_apps = {app.app_id: app for app in apps}
    set_aside = frozenset(
        app_id for app_id, app in live_apps.items()
        if app.freeze_exempt and app_id not in CURRENT_ROSTER_APP_IDS
    )
    reviewed = {
        app_id: app for app_id, app in live_apps.items() if app_id not in set_aside
    }
    if set(reviewed) != CURRENT_ROSTER_APP_IDS:
        raise ValueError("Telegram current source must match the pinned reviewed roster App IDs")
    return reviewed, set_aside


def current_catalog_matches_roster(catalog, set_aside):
    """The catalog is the reviewed roster × exact50, plus only set-aside Apps in full."""
    extra = {
        app_id: sum(
            str(record.get("app_store_id") or "") == app_id
            for record in catalog.get("records") or []
        )
        for app_id in set_aside
    }
    listed = [count for count in extra.values() if count]
    return (
        all(count == len(OFFICIAL_SOCIAL_LOCALES) for count in listed)
        and catalog.get("app_count") == len(CURRENT_ROSTER_APP_IDS) + len(listed)
        and catalog.get("record_count") == CURRENT_ROSTER_LOCALE_RECORDS + sum(listed)
    )


def _plain_cta(value):
    return " ".join(str(value or "").replace("\u2190", " ").replace("\u2192", " ").split()).casefold()


def intent_headline(record, english):
    """(first line, reason it may not be posted automatically) of one catalog record. `english` is the same App's
    en-US record. A raw "best ..." search phrase is never the title (the live App name is); a non-English post whose
    search phrase or CTA was never translated is not posted at all (6.1: one language per post)."""
    query = str(record.get("publisher_query") or "").strip()
    blocked = None
    if not str(record.get("locale") or "").startswith("en") and english:
        cta = _plain_cta(record.get("app_store_cta_label"))
        if query.casefold() == str(english.get("publisher_query") or "").strip().casefold():
            blocked = "search phrase is untranslated English"
        elif cta.startswith("get ") or cta == _plain_cta(english.get("app_store_cta_label")):
            blocked = "download line is untranslated English"
    if re.match(r"(?i)best\b", query):
        return str(record.get("app_name") or "").strip(), blocked
    return query, blocked


def _load_intent_pool(live_apps, set_aside=frozenset()):
    with open(INTENT_CATALOG_PATH, encoding="utf-8") as catalog_file:
        catalog = json.load(catalog_file)
    with open(INTENT_I18N_PATH, encoding="utf-8") as i18n_file:
        i18n = json.load(i18n_file)

    locales = catalog.get("locales")
    records = catalog.get("records")
    localizations = i18n.get("localizations")
    if (
        not isinstance(locales, list)
        or len(locales) != 50
        or set(locales) != set(OFFICIAL_SOCIAL_LOCALES)
        or not isinstance(records, list)
        or not isinstance(localizations, dict)
    ):
        raise ValueError("publisher intent catalog does not cover 50 locales")

    expected = {
        (app_id, locale)
        for app_id in live_apps
        for locale in OFFICIAL_SOCIAL_LOCALES
    }
    observed = set()
    pool = []
    english_records = {
        str(record.get("app_store_id") or ""): record
        for record in records
        if isinstance(record, dict) and record.get("locale") == "en-US"
    }
    for record in records:
        if not isinstance(record, dict) or record.get("verified_live") is not True:
            raise ValueError("publisher intent record is not verified live")
        app_id = str(record.get("app_store_id") or "")
        if app_id in set_aside:
            continue
        locale = str(record.get("locale") or "")
        key = str(record.get("app_key") or "")
        pair = (app_id, locale)
        if (
            app_id not in live_apps
            or locale not in OFFICIAL_SOCIAL_LOCALES
            or pair in observed
            or re.fullmatch(r"[a-z0-9]+", key) is None
        ):
            raise ValueError(f"invalid publisher intent social record: {pair}")
        publishable = market.validate_record(record)
        observed.add(pair)
        if not publishable:
            continue
        canonical = canonical_app_store_url(
            record.get("canonical_app_store_url")
        )
        if canonical != live_apps[app_id].appstore_url():
            raise ValueError(f"publisher intent App Store mismatch: {pair}")
        image_path = SOCIAL_IMAGE_DIR / f"{key}-share.jpg"
        if not image_path.is_file() or image_path.stat().st_size <= 0:
            raise ValueError(f"missing social image for {key}")
        image_url = canonical_social_image_url(
            f"{SITE_URL}/social/img/{key}-share.jpg"
        )
        translations = localizations.get(locale)
        if not isinstance(translations, dict):
            raise ValueError(f"missing publisher label localization: {locale}")
        publisher_label = _one_line(
            translations.get(PUBLISHER_LABEL),
            f"publisher label {locale}",
        )
        query = _one_line(record.get("publisher_query"), f"query {pair}")
        cta = _one_line(
            record.get("app_store_cta_label"),
            f"App Store CTA {pair}",
        )
        headline, blocked = intent_headline(record, english_records.get(app_id))
        headline = _one_line(headline, f"headline {pair}")
        pool.append(
            {
                "lang": locale,
                "app": app_id,
                "app_key": key,
                "text": f"{headline}\n{cta}",
                "url": canonical,
                "image_url": image_url,
                "footer": f"— Lumi Studio · {publisher_label}",
                "source": "publisher_intent_catalog",
                **({"auto_blocked": blocked} if blocked else {}),
                # what went out before the headline rule, so replay protection still recognises it
                **({"legacy_text": f"{query}\n{cta}"} if headline != query else {}),
            }
        )
    if observed != expected:
        missing = sorted(expected - observed)
        unexpected = sorted(observed - expected)
        raise ValueError(
            "publisher intent social coverage mismatch: "
            f"missing={missing[:5]}, unexpected={unexpected[:5]}"
        )
    return pool


def load_pool():
    with open(os.path.join(HERE, "telegram_posts.json"), encoding="utf-8") as f:
        static_pool = json.load(f)
    import portfolio_daily

    live_apps, set_aside = split_live_apps(portfolio_daily.load_public_apps())
    if set_aside:
        print(
            "::warning::Telegram set aside freeze-exempt Apps that are not in the "
            f"reviewed roster: {', '.join(sorted(set_aside))}",
            file=sys.stderr,
        )
    pool = _load_intent_pool(live_apps, set_aside)
    for item in static_pool:
        app_id = str(item.get("app") or "")
        if app_id not in live_apps:
            continue
        normalized = dict(item)
        normalized["app"] = app_id
        normalized["url"] = canonical_app_store_url(
            f"https://apps.apple.com/app/id{app_id}"
        )
        pool.append(normalized)
    return pool


def candidates(pool, now=None):
    now = (
        _dt.datetime.now(_dt.timezone.utc)
        if now is None
        else now
    )
    zone = _zone(
        now.hour if now.tzinfo is None else now.astimezone(_dt.timezone.utc).hour
    )
    return channel_candidates(pool, f"telegram:{zone}", now)


def pick(pool, now=None):
    return candidates(pool, now)[0]


# App Store campaign of a single Telegram post. Apple reports campaigns per app and reveals one only past
# 5 first-time downloads (00_GrowthEngine agent/ct_codes.py, conversion_drop_2026-10-16 action 5), so the
# token carries the app key and leaves the locale to the ledger receipt (official_locale) by default;
# TG_CT_WITH_LOCALE = True splits it to soc_tg_<app>_<lang> (ct_codes reads both, and soc_tg_guide).
LEGACY_TG_CT = "soc_tg_guide"
TG_CT_WITH_LOCALE = False
TG_CT_MAX = 30  # social_post_common.APP_STORE_CAMPAIGN_RE


def telegram_campaign(item, with_locale=None):
    """soc_tg_<app_key>[_<lang>], only [a-z0-9_] and at most TG_CT_MAX characters; soc_tg_guide when the
    item has no publisher app key. A hand-written reviewed row (MANUAL_SOURCE) names its own token."""
    if item.get("source") == MANUAL_SOURCE:
        return item["ct"]
    key = str(item.get("app_key") or "")
    if re.fullmatch(r"[a-z0-9]+", key) is None:
        return LEGACY_TG_CT
    with_locale = TG_CT_WITH_LOCALE if with_locale is None else with_locale
    lang = re.sub(r"[^a-z0-9]", "", str(item.get("lang") or "").lower()) if with_locale else ""
    suffix = f"_{lang}" if lang else ""
    return f"soc_tg_{key[:TG_CT_MAX - len('soc_tg_') - len(suffix)]}{suffix}"


TG_CAPTION_MAX = 1024   # sendPhoto caption
TG_TEXT_MAX = 4096      # sendMessage text


def with_duo(item, tail, known=None):
    """The item's text with the iPhone Duo line after it (duo_line.py, copy of 00_GrowthEngine aso/duo/duo_line.py:
    only an App duo_list.load() can claim, the reviewed social_line of its language, live version re-read), when the
    whole post (`tail`: links and footer) still fits Telegram's limit (the caption one when the post has a picture).
    Left as it is otherwise or on any error: no Duo line rather than a failed post or a dropped link. known: a line
    of duo_line.known_lines() put after the text with no list / live-version check, only to rebuild a text that may
    have gone out with it (_sent_digests), never to send."""
    if known is not None:
        return f"{item['text']}\n\n{known}"
    try:
        limit = TG_CAPTION_MAX if item_image_url(item) else TG_TEXT_MAX
        return duo_line.append(item["text"], item.get("app"), item.get("lang"), limit - len(tail))
    except Exception as error:  # noqa: BLE001
        print(f"Telegram: iPhone Duo line skipped ({error.__class__.__name__})", file=sys.stderr)
        return item["text"]


def compose_text(item, android=True, review=True, ct=None, legacy_play=False, channel_level=True, duo=True):
    # duo: True (the line when due), False (none), or a line of duo_line.known_lines() (rebuild only, see with_duo)
    """The post text. Its links carry the Telegram campaign (download_links.coarse_campaign turns the label,
    soc_tg_<app> by default, into "telegram"); channel_level=False rebuilds a text sent before 2026-10-17 with the
    label itself as ct, so _sent_digests still recognises it; duo=False rebuilds a text without the iPhone Duo line
    (texts sent before 2026-10-21, or while the line was not due). A hand-written reviewed row (MANUAL_SOURCE)
    leaves with its own tg_<app>_<market>_<angle> token as written, so the post can be told apart (owner rule
    2.11); every other text keeps the channel-level campaign."""
    if item.get("source") == MANUAL_SOURCE and item.get("bundle"):
        # a bundle row: the bundle's own link with the row token as written, no Google Play link (a bundle is
        # iOS only), no member review link, no iPhone Duo line; the same text whatever rebuild is asked for
        return f"{item['text']}\n\n👉 {item['bundle_url']}\n{MANUAL_BUNDLE_DEVICES}\n\n{item_footer(item)}"
    if ct is None and item.get("source") == MANUAL_SOURCE:
        channel_level = False
    ct = telegram_campaign(item) if ct is None else ct
    url = campaign_app_store_url(item.get("url"), ct, channel_level=channel_level)
    if item.get("source") == MANUAL_SOURCE and item.get("ppid"):
        url = f"{url}&ppid={item['ppid']}"   # a reviewed Custom Product Page of MANUAL_PPIDS (manual_item)
    if not android:
        play = None
    elif legacy_play:
        play = legacy_play_store_url(item.get("app"), ct)
    else:
        play = play_store_url(item.get("app"), ct, channel_level=channel_level)
    links = f"👉 {url}" + (f"\n🤖 Google Play: {play}" if play else "")
    # Existing-user review link: the review_links.json pair line, else the same neutral
    # line for any App in a reviewed locale; one per post, no ct, no reward.
    rate = review_links.for_official(item.get("app"), item.get("lang"), any_app=True) if review else None
    if rate:
        links += "\n📝 " + "\n".join(review_links.lines(rate))
    tail = f"\n\n{links}\n\n{item_footer(item)}"
    if isinstance(duo, str):
        return f"{with_duo(item, tail, known=duo)}{tail}"
    return f"{with_duo(item, tail) if duo else item['text']}{tail}"


def pick_postable(pool, now=None):
    # load_pool() only contains apps from the verified live linkset. Avoid
    # probing the full portfolio again and tripping Apple's HTTP 429 limit.
    return candidates(pool, now)[0]


def _send_message(token, chat, text):
    data = urllib.parse.urlencode({
        "chat_id": chat,
        "text": text,
        "disable_web_page_preview": "false",
    }).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data,
        headers={"User-Agent": "Mozilla/5.0 (Lumi Apps poster)"},
    )
    return request_json(
        req,
        label="Telegram sendMessage",
        timeout=25,
        attempts=1,
    )


def _send_photo(token, chat, text, image_url):
    image_url = canonical_social_image_url(image_url)
    data = urllib.parse.urlencode({
        "chat_id": chat,
        "photo": image_url,
        "caption": text,
    }).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=data,
        headers={"User-Agent": "Mozilla/5.0 (Lumi Apps poster)"},
    )
    return request_json(
        req,
        label="Telegram sendPhoto",
        timeout=30,
        attempts=1,
    )


def _local_image_path(image_url):
    image_url = canonical_social_image_url(image_url)
    image_path = SOCIAL_IMAGE_DIR / Path(
        urllib.parse.urlsplit(image_url).path
    ).name
    if not image_path.is_file() or image_path.stat().st_size <= 0:
        raise ValueError(f"Telegram local image is missing: {image_path.name}")
    return image_path


def _multipart_photo_body(chat, text, image_path, boundary):
    body = bytearray()
    for name, value in (("chat_id", chat), ("caption", text)):
        body.extend(f"--{boundary}\r\n".encode("ascii"))
        body.extend(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            .encode("ascii")
        )
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")
    body.extend(f"--{boundary}\r\n".encode("ascii"))
    body.extend(
        (
            'Content-Disposition: form-data; name="photo"; '
            f'filename="{image_path.name}"\r\n'
            "Content-Type: image/jpeg\r\n\r\n"
        ).encode("ascii")
    )
    body.extend(image_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode("ascii"))
    return bytes(body)


def _send_photo_file(token, chat, text, image_path):
    image_path = Path(image_path)
    if not image_path.is_file() or image_path.stat().st_size <= 0:
        raise ValueError(f"Telegram local image is missing: {image_path.name}")
    boundary = f"LumiTelegram{secrets.token_hex(16)}"
    data = _multipart_photo_body(chat, text, image_path, boundary)
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=data,
        headers={
            "User-Agent": "Mozilla/5.0 (Lumi Apps poster)",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    return request_json(
        req,
        label="Telegram local sendPhoto",
        timeout=30,
        attempts=1,
    )


def _publish_item(token, chat, text, item):
    image_url = item_image_url(item)
    if not image_url:
        return _send_message(token, chat, text)
    try:
        return _send_photo(token, chat, text, image_url)
    except HTTPStatusError as remote_error:
        if remote_error.status != 400:
            raise
        print(
            "Telegram remote image rejected; retrying the verified local JPEG: "
            f"{remote_error}",
            file=sys.stderr,
        )
    try:
        image_path = _local_image_path(image_url)
        return _send_photo_file(token, chat, text, image_path)
    except HTTPStatusError as local_error:
        if local_error.status != 400:
            raise
        print(
            "Telegram local image rejected; falling back to a text post: "
            f"{local_error}",
            file=sys.stderr,
        )
        return _send_message(token, chat, text)
    except (OSError, ValueError) as local_error:
        print(
            "Telegram local image unavailable; falling back to a text post: "
            f"{local_error}",
            file=sys.stderr,
        )
        return _send_message(token, chat, text)


def production_context(now=None):
    from social_slot_gate import slot_start

    now = now or _dt.datetime.now(_dt.timezone.utc)
    expected = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_REPOSITORY": REPOSITORY,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_WORKFLOW_REF": (
            f"{REPOSITORY}/.github/workflows/telegram-daily.yml@refs/heads/main"
        ),
    }
    # The natural slot, or the cron dispatcher's catch-up when GitHub dropped it
    # (workflow_dispatch with cron = TELEGRAM_SCHEDULE). Either way the slot
    # below must be the one the clock is in, and the ledger keeps one intent a slot.
    if os.environ.get("GITHUB_EVENT_NAME") not in PRODUCTION_EVENTS or any(
        os.environ.get(key) != value for key, value in expected.items()
    ):
        raise ValueError("only the production scheduled Telegram owner may publish")
    slot = _timestamp(os.environ.get("TELEGRAM_SLOT"))
    if (
        slot != slot_start(now, SLOT_HOURS)
        or os.environ.get("TELEGRAM_SCHEDULE") != f"0 {slot.hour} * * *"
    ):
        raise ValueError("delayed/wrong Telegram schedule cannot borrow another slot")
    source_sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True,
    ).strip()
    if _sha(source_sha) != os.environ.get("GITHUB_SHA"):
        raise ValueError("checkout does not match the scheduled production source")
    subprocess.run(
        ["git", "diff", "--quiet", "HEAD"], cwd=REPO_ROOT, check=True,
    )
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not re.fullmatch(r"[1-9][0-9]*", run_id) or not re.fullmatch(r"[1-9][0-9]*", attempt):
        raise ValueError("missing production workflow identity")
    with INTENT_CATALOG_PATH.open(encoding="utf-8") as source:
        catalog = json.load(source)
    import portfolio_daily

    _, set_aside = split_live_apps(portfolio_daily.load_public_apps())
    if not current_catalog_matches_roster(catalog, set_aside):
        raise ValueError("current publisher catalog is not the reviewed roster × exact50")
    return {
        "source_sha": source_sha, "slot": slot.isoformat(), "now": now,
        "run_id": run_id, "run_attempt": attempt,
        "generation_digest": _sha(catalog.get("generation_digest"), 64),
        "catalog_digest": hashlib.sha256(INTENT_CATALOG_PATH.read_bytes()).hexdigest(),
        "roster_digest": hashlib.sha256(_json_bytes(sorted(CURRENT_ROSTER_APP_IDS))).hexdigest(),
    }


def assert_current_slot(context):
    from social_slot_gate import slot_start

    if _timestamp(context["slot"]) != slot_start(
        _dt.datetime.now(_dt.timezone.utc), SLOT_HOURS
    ):
        raise ValueError("Telegram preflight crossed a slot boundary; no send")


def read_native_chat(token, configured_chat):
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/getChat?"
        + urllib.parse.urlencode({"chat_id": configured_chat}),
    )
    response = request_json(
        request, label="Telegram getChat", timeout=25, attempts=3,
    )
    if not isinstance(response, dict) or not isinstance(response.get("result"), dict):
        raise RequestError("Telegram getChat returned no native chat")
    chat = response.get("result", {})
    if (
        response.get("ok") is not True or chat.get("type") != "channel"
        or type(chat.get("id")) is not int or chat["id"] >= 0
        or str(chat.get("username", "")).lower() != PUBLIC_CHANNEL.lower()
    ):
        raise ValueError("official getChat did not confirm the production channel")
    return chat


def page_unready_apps(app_ids, country=PAGE_READY_STOREFRONT, opener=None, sleeper=None):
    """App IDs whose live listing shows < 3 iPhone screenshots; unknown passes."""
    app_ids = sorted({
        str(app_id) for app_id in app_ids if re.fullmatch(r"[0-9]+", str(app_id))
    })
    unready = set()
    for start in range(0, len(app_ids), PAGE_READY_BATCH):
        if start:
            (time.sleep if sleeper is None else sleeper)(PAGE_READY_PAUSE_SECONDS)
        batch = app_ids[start:start + PAGE_READY_BATCH]
        request = urllib.request.Request(
            f"{APPLE_LOOKUP_URL}?" + urllib.parse.urlencode({
                "id": ",".join(batch), "country": country, "entity": "software",
            }),
            headers={"User-Agent": PAGE_READY_USER_AGENT, "Accept": "application/json"},
        )
        try:
            # One attempt: 403/429 means stop asking Apple, never retry harder.
            payload = request_json(
                request, label="App Store lookup (page-ready gate)",
                timeout=20, attempts=1, opener=opener,
            )
        except (RequestError, OSError, ValueError) as error:
            print(
                f"Telegram page-ready gate: lookup unavailable, fail open: {error}",
                file=sys.stderr,
            )
            break
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            print(
                "Telegram page-ready gate: lookup returned no results list, fail open",
                file=sys.stderr,
            )
            break
        for result in results:
            if not isinstance(result, dict):
                continue
            app_id = str(result.get("trackId") or "")
            screenshots = result.get("screenshotUrls")
            # Missing listing or field is unknown, not "unready": never block on it.
            if app_id in batch and isinstance(screenshots, list) and (
                len(screenshots) < PAGE_READY_MIN_SCREENSHOTS
            ):
                unready.add(app_id)
    return frozenset(unready)


def _sent_digests(item):
    """Every payload digest this item has gone out as: the current text, and the texts sent before the
    Google Play line, with the older Play referrer shape, before the review line (review_links.json), with the
    shared soc_tg_guide token, or with a per-app / per-locale token as ct (before the channel-level campaign), and
    with or without the iPhone Duo line (so adding it never re-sends a text that went out without it)."""
    versions = [item]
    if item.get("legacy_text"):
        versions.append({**item, "text": item["legacy_text"]})
    return {
        _digest(compose_text(version, android=android, review=review, ct=ct, legacy_play=legacy,
                             channel_level=channel_level, duo=duo))
        for version in versions
        for ct in dict.fromkeys((telegram_campaign(item), telegram_campaign(item, True), LEGACY_TG_CT))
        for android, legacy in ((True, False), (True, True), (False, False))
        for review in (True, False)
        for channel_level in (True, "channel", False)
        for duo in (True, False, *_known_duo_lines(item))
    }


def _known_duo_lines(item):
    """The iPhone Duo lines a text of this item may have gone out with (duo_line.known_lines: no list or live-version
    check), so a text sent with the line still counts as sent when the line is not due any more (live version not
    readable, App off the list)."""
    try:
        return tuple(duo_line.known_lines(item.get("lang")))
    except Exception:  # noqa: BLE001
        return ()


# Paying markets first (00_GrowthEngine reports/conversion_focus_2026-10-16.md: 7-day paid storefronts
# US 7 / BR 4 / CA 2 / KR 1 for Mochi, TW for Lumi Bopomofo, Wordmate, gMoney, Zipbox, JP / DE / US for
# Snapport; reports/channel_funnel.md). Each zone has one slot a day; on three days of four the selected
# app goes out in the zone's paid locale of the day (weighted cycle), on the fourth the existing rotation
# keeps every other locale in turn. A paid locale already sent for that app falls to the next one.
PAID_LOCALE_CYCLE = {
    "asia": ("zh-Hant", "ja", "zh-Hant", "ko", "zh-Hant", "ja"),
    "eu_me": ("de-DE",),
    "americas": ("en-US", "pt-BR", "en-US", "pt-BR", "en-US", "en-CA"),
}
LONG_TAIL_EVERY = 4  # every 4th day per zone keeps the plain locale rotation


def paid_locale_of_day(zone, day):
    """The zone's paid locale for `day` (a date), or None on a long-tail day."""
    n = day.toordinal()
    if n % LONG_TAIL_EVERY == LONG_TAIL_EVERY - 1:
        return None
    cycle = PAID_LOCALE_CYCLE.get(zone, ())
    if not cycle:
        return None
    return cycle[(n - n // LONG_TAIL_EVERY) % len(cycle)]


def paid_market_first(eligible, zone, day):
    """`eligible` with each app's items reordered so the day's paid locale leads, then the zone's other
    paid locales; the app order (the fair rotation) and every item are kept."""
    target = paid_locale_of_day(zone, day)
    if target is None:
        return list(eligible)
    paid = list(dict.fromkeys((target, *PAID_LOCALE_CYCLE[zone])))
    groups = {}
    for item in eligible:
        groups.setdefault(str(item.get("app")), []).append(item)
    rank = {lang: i for i, lang in enumerate(paid)}
    return [
        item
        for items in groups.values()
        for item in sorted(items, key=lambda it: rank.get(it.get("lang"), len(paid)))
    ]


# New-listing priority (coordinator ruling 2026-11-07): Apps listed in 00_GrowthEngine ops/company/
# launch_blitz_apps.json (mirrored byte for byte to _engine/geo/data/launch_blitz_apps.json) for at most
# LAUNCH_PRIORITY_DAYS after their 上架 date lead the slot, but they take at most half of the day's slots
# (floor(len(SLOT_HOURS) / 2), at least 1), so the other Apps keep their rotation. Same daily cap, no new copy.
# An unreadable or malformed list means no priority (the plain rotation), never a blocked post.
LAUNCH_LIST_PATH = GEO_ENGINE / "data" / "launch_blitz_apps.json"
LAUNCH_PRIORITY_DAYS = 28
LAUNCH_DAILY_SLOTS = max(1, len(SLOT_HOURS) // 2)


def launch_apps(day, path=None):
    """{App Store id or app key: 上架 date} of the Apps listed at most LAUNCH_PRIORITY_DAYS before `day`;
    {} when the list is missing or malformed (fail-safe: the plain rotation)."""
    try:
        with open(LAUNCH_LIST_PATH if path is None else path, encoding="utf-8") as list_file:
            entries = json.load(list_file)["apps"]
        if not isinstance(entries, list):
            raise ValueError("apps is not a list")
        out = {}
        for entry in entries:
            launched = _dt.date.fromisoformat(str(entry["上架"])[:10])
            if not 0 <= (day - launched).days <= LAUNCH_PRIORITY_DAYS:
                continue
            for field in ("appId", "名冊key", "key"):
                value = entry.get(field)
                if isinstance(value, str) and value:
                    out[value] = launched
        return out
    except Exception as error:  # noqa: BLE001
        print(f"Telegram: new-listing priority off ({error.__class__.__name__})", file=sys.stderr)
        return {}


def _launch_date(item, launched):
    return launched.get(str(item.get("app") or "")) or launched.get(str(item.get("app_key") or ""))


def launch_first(eligible, pool, ledger, day, launched_today, launched=None):
    """(ordered eligible, whether a new-listing App leads). While today's launch share is open (fewer launch
    Apps posted or reserved today than LAUNCH_DAILY_SLOTS) the new-listing Apps come first; once it is used up
    they are dropped (unless nothing else is eligible). Among new Apps: the one whose last Telegram receipt is
    oldest (never posted first), then the older listing, then the rotation order. `launched_today`: App ids
    already posted or reserved today."""
    launched = launch_apps(day) if launched is None else launched
    launch_ids = {str(item.get("app")) for item in pool if _launch_date(item, launched)}
    fresh = [item for item in eligible if str(item.get("app")) in launch_ids]
    rest = [item for item in eligible if str(item.get("app")) not in launch_ids]
    if not fresh:
        return list(eligible), False
    if len(set(launched_today) & launch_ids) >= LAUNCH_DAILY_SLOTS:
        return (rest, False) if rest else (fresh, True)
    last = {}
    for receipt in ledger["receipts"].values():
        app_id = receipt["app_store_id"]
        if app_id in launch_ids:
            stamp = _timestamp(receipt["timestamp"])
            last[app_id] = max(last.get(app_id, stamp), stamp)
    floor = _dt.datetime.min.replace(tzinfo=_dt.timezone.utc)
    order = {app_id: i for i, app_id in enumerate(dict.fromkeys(str(item.get("app")) for item in fresh))}
    fresh.sort(key=lambda item: (
        last.get(str(item.get("app")), floor), _launch_date(item, launched), order[str(item.get("app"))],
    ))
    return fresh + rest, True


def _slot_blocks(pool, ledger, now, channel):
    """(covered, today_apps, blocked_apps, used) of this slot: the Apps with any native receipt, the Apps posted
    today, the Apps this slot may not post (posted today, first pick of another channel today, or held by an
    unresolved reservation) and every payload digest that went out or is reserved. One reading for the
    automatic rotation and the hand-written queue, so both keep the same daily App cap and replay protection."""
    other_channel_apps = {
        str(channel_candidates(pool, other, now)[0]["app"])
        for other in CHANNEL_ORDER if other != channel
    }
    receipts = list(ledger["receipts"].values())
    covered = {receipt["app_store_id"] for receipt in receipts}
    today_apps = {
        receipt["app_store_id"] for receipt in receipts
        if _timestamp(receipt["timestamp"]).date() == now.date()
    }
    unresolved = [
        intent for intent in ledger["intents"].values()
        if intent["status"] in {"reserved", "unknown"}
    ]
    blocked_apps = today_apps | other_channel_apps | {
        intent["app_store_id"] for intent in unresolved
    }
    used = {receipt["payload_digest"] for receipt in receipts} | {
        intent["payload_digest"] for intent in ledger["intents"].values()
        if intent["status"] in {"reserved", "unknown", "confirmed"}
    }
    return covered, today_apps, blocked_apps, used


def choose_unpublished(pool, ledger, now, slot=None, skip_apps=frozenset()):
    from social_slot_gate import slot_start

    now = now.astimezone(_dt.timezone.utc)
    scheduled = slot_start(now, SLOT_HOURS) if slot is None else _timestamp(slot)
    if scheduled != slot_start(now, SLOT_HOURS):
        raise ValueError("candidate selection must use the current authoritative slot")
    zone = _zone(scheduled.hour)
    channel = f"telegram:{zone}"
    covered, today_apps, blocked_apps, used = _slot_blocks(pool, ledger, now, channel)
    eligible = [
        item for item in channel_candidates(pool, channel, now)
        if item.get("source") == "publisher_intent_catalog"
        and item.get("lang") in TZ_LANGS[zone]
        and str(item.get("app")) not in blocked_apps
        and str(item.get("app")) not in skip_apps
        and not routed_away(item)
        and not item.get("auto_blocked")
        and not _sent_digests(item) & used
    ]
    eligible = paid_market_first(eligible, zone, scheduled.date())
    launched_today = today_apps | {
        intent["app_store_id"] for intent in ledger["intents"].values()
        if intent["status"] in {"reserved", "unknown", "confirmed"}
        and _timestamp(intent["slot"]).date() == scheduled.date()
    }
    eligible, launch_leads = launch_first(eligible, pool, ledger, scheduled.date(), launched_today)
    if launch_leads:
        return eligible[0]
    # Native gaps get the next eligible existing slot, never additional sends.
    return next(
        (item for item in eligible if str(item["app"]) not in covered),
        eligible[0] if eligible else None,
    )


def download_link_problems(item, text):
    """Why `text` does not carry the direct download link of the app `item` promotes (empty list = it does).

    Owner rule 2026-10-17: every promo post carries the app's App Store link, plus its Google Play link when
    the app is in the Android snapshot. The links are looked up by the app id (item["app"]), so a text that
    links another app fails. The existing-user write-a-review link also points at the app's store page; it is
    cut out before the check because it is not the download link.
    """
    if item.get("source") == MANUAL_SOURCE and item.get("bundle"):
        return manual_bundle_link_problems(item, text)
    ct = telegram_campaign(item)
    play = play_store_url(item.get("app"), ct)
    body = text
    for line in review_links.lines(review_links.for_official(item.get("app"), item.get("lang"), any_app=True)):
        body = body.replace(line, "")
    return DL.link_problems(body, f"https://apps.apple.com/app/id{item.get('app')}", play,
                            label=f"Telegram {item.get('app')}/{item.get('lang')}")


def manual_bundle_link_problems(item, text):
    """Why a bundle row's post does not carry exactly its bundle link (empty list = it does): the validated link
    of the row's bundle in its locale with the row token, rebuilt from the guide's page, and no App or Google
    Play link beside it."""
    label = f"Telegram {item.get('manual_id')}/{item.get('lang')}"
    try:
        expected = manual_bundle_url(item["bundle"], item["lang"], item["manual_id"])
    except Exception as error:  # noqa: BLE001
        return [f"{label}: no validated bundle link ({error})"]
    problems = []
    if item.get("bundle_url") != expected or expected not in text:
        problems.append(f"{label}: the post does not carry the {item['bundle']} bundle link {expected}")
    urls = re.findall(r"https?://\S+", text)
    if [url for url in urls if url != expected]:
        problems.append(f"{label}: a bundle post carries only its bundle link, found {urls}")
    return problems


# ---------------------------------------------------------------- hand-written reviewed posts (manual queue)
#
# Since the exact-50 launch (2026-07-19) the production sender only posts publisher intent catalog records
# (choose_unpublished: source == "publisher_intent_catalog"): the catalog is the reviewed, market-checked list
# of App x locale pairs, and telegram_posts.json rows (no source, language keys such as "en" / "de" outside the
# 50 official locales, never reviewed row by row) are deliberately not sent. Hand-written posts that passed
# review therefore had no way out. telegram-manual-queue.json is that way out, and it widens nothing:
#
# * a row only replaces the words of a pair the catalog can already post (same App, same official locale, same
#   canonical link, picture and market check); an App outside the verified live roster has no pair, so its rows
#   are refused, and "hold_apps" refuses an App by id on top of that (coordinator rulings);
# * a row carries its review seal (receipt path, date, sha256 of the reviewed text): words changed after the
#   review are refused until they are reviewed and sealed again;
# * it takes one of the three existing slots, never an extra send: at most MANUAL_DAILY_CAP rows a UTC day,
#   the slot of the row's own language zone, the same daily App cap, other-channel spread, page-ready gate
#   and replay protection as the rotation (_slot_blocks), and the same download-link check (make_intent);
# * post_qa.py reads the words before the slot is taken (language, leftovers, superlatives, competitor names,
#   claims the live product page does not back, store-copy drift); a refused row is skipped with ::error:: and
#   the slot goes to the automatic rotation, so a bad row never stops the daily post.
#
# The row id is its App Store campaign token (tg_<app>_<market>_<angle>, registered in 00_GrowthEngine
# agent/ct_codes.py PREFIXES as telegram) and leaves as written (compose_text), and the ledger intent and
# receipt name the row (manual_id), so a post is read back by message id, row and token.
# Under .github/growth (like threads-queue.json): a push that only adds rows does not start the Pages workflow.
MANUAL_QUEUE_PATH = REPO_ROOT / ".github" / "growth" / "telegram-manual-queue.json"
MANUAL_SOURCE = "reviewed_manual_queue"
MANUAL_DAILY_CAP = 2       # of the three daily slots; the rotation keeps at least one (2026-11-26: 1 -> 2,
                           # a self-set number, not a platform limit or a throttle step-down)
MANUAL_MAX_REJECTS = 2     # a row Telegram definitely refused twice is not tried again
MANUAL_ID_RE = re.compile(r"tg_[a-z0-9]+(?:_[a-z0-9]+){1,4}")
MANUAL_URL_RE = re.compile(r"https?://|www\.", re.I)
# Snapport and Snapport Lite (coordinator ruling 2026-11-21, items 96 / 99): background change and removal,
# brightness / contrast / colour temperature / sharpness and skin smoothing leave both Apps, so no
# hand-written row may name them.
_SNAPPORT_BANNED = re.compile(
    r"換背景|去背|背景(?:移除|更換|替換|顏色)|换背景|抠图|亮度|調亮|提亮|對比|对比|色溫|色温|白平衡|銳利|锐利|膚質|柔膚|柔化|美肌|編修|编修|"
    r"background|backdrop|brightness|brighten|contrast|colou?r temperature|white balance|sharp(?:en|ness)|"
    r"skin[- ]?(?:smooth|soften|retouch)|soften skin|retouch|"
    r"背景(?:を|の)?(?:変更|削除|除去|切り替え|変え|透過|色)|明るさ|コントラスト|色温度|ホワイトバランス|シャープ|肌補正|レタッチ|"
    r"배경|밝기|대비|색온도|선명|피부\s?보정|"
    r"hintergrund|helligkeit|kontrast|farbtemperatur|schärfe|hautglättung|"
    r"arrière-plan|luminosité|contraste|température de couleur|netteté|lissage|"
    r"fondo|brillo|temperatura de(?:l)? color|nitidez|suaviza|fundo|brilho|latar|kecerahan|kontras|sfondo|luminosità",
    re.I,
)
MANUAL_BANNED_COPY = {"6780575828": _SNAPPORT_BANNED, "6792856304": _SNAPPORT_BANNED}

# Custom Product Pages a hand-written row may land on ("ppid", optional): {App id: {ppid: (page name, locales)}}.
# Only pages read back APPROVED and visible in 00_GrowthEngine ops/company/cpp_ppids/<app>.json and answering 200
# with the ppid on the live App Store page; the row's lang must be one the page was made for. Any other ppid, a
# ppid on a bundle row or on another App refuses the row (no silent fallback to the default product page).
MANUAL_PPID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
MANUAL_PPIDS = {
    # Mochi: Cute Checklist, "US Cute To-Do List" (T5; cpp_ppids/mochi.json APPROVED, live read back 2026-11-25)
    "6785004775": {"f3475620-28f9-41bc-8758-e4e7927c187d": ("US Cute To-Do List", frozenset({"en-US"}))},
}

# App bundle rows (組合包補齊單 ⑤, 00_GrowthEngine reports/outreach_scale/bundle_lines_audit_2026-11-23.md): a row
# with "bundle" (lumi / lang / travel) promotes one of our App Store bundles. Its id is the bundle draft token
# bundle_<pack>_tg_<lang>_d<day> (00_GrowthEngine agent/ct_codes.py BUNDLE_DRAFT_RE, kept as written by
# download_links.coarse_campaign), its "app" is a member of that bundle in the catalog (so the roster, market,
# hold, routing, daily App cap, page-ready and replay gates of the member still apply), and the sender attaches
# the bundle's own storefront link, read from the guide's bundle page of the row's locale and validated by
# _engine/geo/app_store_storefronts.validated_app_bundle_url, instead of the member's App Store and Google Play
# links (a bundle is iOS only). Banned copy and store-copy drift are read for every member of the bundle, and at
# most MANUAL_BUNDLE_DAILY_CAP bundle rows go out a UTC day on top of MANUAL_DAILY_CAP. A row without "bundle"
# is read exactly as before.
MANUAL_BUNDLE_ID_RE = re.compile(r"bundle_(?P<pack>lumi|lang|travel)_tg_[a-z]{2,4}_d[0-9]{1,2}")
MANUAL_BUNDLE_PAGES = {"lumi": "lumi", "lang": "language", "travel": "travel"}
MANUAL_BUNDLE_DAILY_CAP = 1
MANUAL_BUNDLE_DEVICES = "📱 iPhone / iPad"
_BUNDLE_PAGE_LINK_RE = re.compile(r"https://apps\.apple\.com/([a-z]{2})/app-bundle/id([0-9]{9,12})")


def _bundle_members(pack):
    import app_store_storefronts as storefronts

    return storefronts.APP_BUNDLE_MEMBERS[pack]


def manual_bundle_url(pack, lang, token):
    """The bundle's direct App Store link for this locale with `token` as ct: the bundle id and storefront are
    read from the guide's own bundle page (<lang>/bundles/<page>.html), never written here; ValueError when the
    page is missing, names no or several bundle links, or the link fails validated_app_bundle_url."""
    import app_store_storefronts as storefronts

    page = REPO_ROOT / lang / "bundles" / f"{MANUAL_BUNDLE_PAGES[pack]}.html"
    if not page.is_file():
        raise ValueError(f"the guide has no {lang} page for the {pack} bundle")
    found = set(_BUNDLE_PAGE_LINK_RE.findall(page.read_text(encoding="utf-8")))
    if len(found) != 1:
        raise ValueError(f"the guide's {lang} {pack} bundle page names {len(found)} bundle links, not one")
    (country, bundle_id), = found
    from social_post_common import DEFAULT_APP_STORE_PROVIDER_TOKEN

    provider = os.environ.get("APP_STORE_PROVIDER_TOKEN", DEFAULT_APP_STORE_PROVIDER_TOKEN).strip()
    url = (f"https://apps.apple.com/{country}/app-bundle/id{bundle_id}?"
           + urllib.parse.urlencode({"pt": provider, "ct": token, "mt": "8"}))
    return storefronts.validated_app_bundle_url(url, expected_locale=lang, provider_token=provider)


def _lang_zone(lang):
    return next(zone for zone, langs in TZ_LANGS.items() if lang in langs)


def _manual_footer(lang):
    from social_post_common import FOOTERS

    return FOOTERS.get(lang) or FOOTERS.get(str(lang).split("-")[0]) or FOOTERS["en"]


def _iso_date(value):
    try:
        return _dt.date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def _catalog_names():
    """{(App Store id, locale): (store name, storefront App Store URL)} of the publisher intent catalog."""
    with open(INTENT_CATALOG_PATH, encoding="utf-8") as catalog_file:
        records = json.load(catalog_file).get("records") or []
    return {
        (str(record.get("app_store_id")), str(record.get("locale"))): (
            str(record.get("app_name") or ""), record.get("app_store_url"),
        )
        for record in records if isinstance(record, dict)
    }


def manual_item(row, pairs, names, hold, seen):
    """(postable item, problems) of one telegram-manual-queue.json row; the item is None when a problem is found.
    `pairs`: {(App id, locale): catalog pool item}, `names`: _catalog_names(), `hold`: {App id: reason},
    `seen`: the ids and texts of the rows before it."""
    if not isinstance(row, dict):
        return None, ["row is not an object"]
    row_id, lang, app, text = row.get("id"), row.get("lang"), str(row.get("app") or ""), row.get("text")
    problems = []
    pack = row.get("bundle")
    if "bundle" in row:
        if pack not in MANUAL_BUNDLE_PAGES:
            return None, [f"bundle must be one of {', '.join(MANUAL_BUNDLE_PAGES)}"]
        bundle_id = MANUAL_BUNDLE_ID_RE.fullmatch(row_id) if isinstance(row_id, str) else None
        if bundle_id is None or bundle_id["pack"] != pack or len(row_id) > TG_CT_MAX:
            return None, [
                f"a bundle row's id must be bundle_{pack}_tg_<lang>_d<day> in [a-z0-9_], at most {TG_CT_MAX} characters"
            ]
        if app not in _bundle_members(pack):
            problems.append(f"App {app} is not a member of the {pack} bundle")
    elif (
        not isinstance(row_id, str) or MANUAL_ID_RE.fullmatch(row_id) is None or len(row_id) > TG_CT_MAX
    ):
        return None, [f"id must be tg_<app>_<market>_<angle> in [a-z0-9_], at most {TG_CT_MAX} characters"]
    if row_id in seen:
        problems.append("id is used by an earlier row")
    if lang not in OFFICIAL_SOCIAL_LOCALES:
        problems.append(
            f"lang {lang!r} is not one of the 50 official locales (write en-US / en-GB / en-AU, de-DE, fr-FR ...)"
        )
    if not isinstance(text, str) or not text.strip() or text != text.strip():
        problems.append("text must be a non-empty string without leading or trailing space")
        text = ""
    elif MANUAL_URL_RE.search(text):
        problems.append("text carries a URL: the download links are attached by the sender, never written by hand")
    elif text in seen:
        problems.append("text repeats an earlier row")
    if app in hold:
        problems.append(f"App {app} is on hold: {hold[app]}")
    base = pairs.get((app, lang))
    if base is None and lang in OFFICIAL_SOCIAL_LOCALES and app not in hold:
        problems.append(
            f"no publishable catalog record for App {app} in {lang}: the App is not in the verified live roster, "
            "or it is not sold in that market"
        )
    review = row.get("review")
    if (
        not isinstance(review, dict)
        or not isinstance(review.get("receipt"), str) or not review["receipt"].strip()
        or _iso_date(review.get("reviewed_on")) is None
    ):
        problems.append("review must name its receipt (path) and reviewed_on (YYYY-MM-DD)")
    elif review.get("text_sha256") != _digest(text):
        problems.append("review.text_sha256 is not the sha256 of this text: the words changed after the review")
    for field in ("not_before", "expires"):
        if row.get(field) is not None and _iso_date(row[field]) is None:
            problems.append(f"{field} must be a YYYY-MM-DD date")
    for member in sorted(_bundle_members(pack)) if pack else (app,):
        banned = MANUAL_BANNED_COPY.get(member)
        hit = banned.search(text) if banned else None
        if hit:
            problems.append(f"names a feature App {member} no longer has ({hit.group(0)!r})")
    ppid = row.get("ppid")
    if "ppid" in row:
        page = MANUAL_PPIDS.get(app, {}).get(ppid) if isinstance(ppid, str) else None
        if pack:
            problems.append("a bundle row takes no ppid: the bundle link has no Custom Product Page")
        elif not isinstance(ppid, str) or MANUAL_PPID_RE.fullmatch(ppid) is None:
            problems.append("ppid must be a lowercase Custom Product Page UUID")
        elif page is None:
            problems.append(f"ppid {ppid} is not a reviewed Custom Product Page of App {app} (MANUAL_PPIDS)")
        elif lang not in page[1]:
            problems.append(f"ppid {ppid} ({page[0]}) is not made for {lang}")
    bundle_url = None
    if pack and lang in OFFICIAL_SOCIAL_LOCALES:
        try:
            bundle_url = manual_bundle_url(pack, lang, row_id)
        except Exception as error:  # noqa: BLE001 - no validated bundle link, no row
            problems.append(f"no validated {pack} bundle link for {lang}: {error}")
    if problems:
        return None, problems
    name, storefront = names.get((app, lang), ("", None))
    item = {
        "lang": lang, "app": app, "app_key": base.get("app_key"), "text": text, "url": base["url"],
        "footer": _manual_footer(lang), "source": MANUAL_SOURCE, "manual_id": row_id, "ct": row_id,
        "review": {
            "receipt": review["receipt"].strip(), "reviewed_on": review["reviewed_on"],
            "text_sha256": review["text_sha256"],
        },
        "app_name": name, "storefront_url": storefront or base["url"],
    }
    if base.get("image_url"):
        item["image_url"] = base["image_url"]
    if pack:
        item["bundle"], item["bundle_url"] = pack, bundle_url
    if ppid:
        item["ppid"] = ppid
    for field in ("not_before", "expires"):
        if row.get(field) is not None:
            item[field] = row[field]
    if routed_away(item):
        return None, [f"App {app} is routed away from {lang} (MARKET_ROUTING_EXCLUSIONS)"]
    try:
        composed = compose_text(item)
        problems = download_link_problems(item, composed)
    except ValueError as error:
        return None, [f"the post cannot be composed: {error}"]
    if len(composed) > TG_CAPTION_MAX:
        problems.append(f"the composed post is {len(composed)} characters; a Telegram caption takes {TG_CAPTION_MAX}")
    return (None, problems) if problems else (item, [])


def load_manual_queue(pool, path=None, names=None):
    """(items in file order, {row id or position: problems}) of telegram-manual-queue.json against `pool`
    (telegram_post.load_pool()). A missing file is an empty queue; a file that is not the expected shape raises
    ValueError (manual_queue() turns that into ::error:: and an empty queue)."""
    path = MANUAL_QUEUE_PATH if path is None else Path(path)
    if not path.is_file():
        return [], {}
    with open(path, encoding="utf-8") as queue_file:
        data = json.load(queue_file)
    if (
        not isinstance(data, dict) or data.get("schema_version") != 1
        or not isinstance(data.get("posts"), list) or not isinstance(data.get("hold_apps", {}), dict)
    ):
        raise ValueError("telegram-manual-queue.json is not a schema_version 1 queue")
    hold = {str(app): str(reason) for app, reason in data.get("hold_apps", {}).items()}
    pairs = {
        (str(item.get("app")), item.get("lang")): item
        for item in pool if item.get("source") == "publisher_intent_catalog"
    }
    names = _catalog_names() if names is None else names
    items, refused, seen = [], {}, set()
    for position, row in enumerate(data["posts"], 1):
        item, problems = manual_item(row, pairs, names, hold, seen)
        label = row.get("id") if isinstance(row, dict) and isinstance(row.get("id"), str) else f"row {position}"
        if isinstance(row, dict):
            seen.update(value for value in (row.get("id"), row.get("text")) if isinstance(value, str))
        if item is None:
            refused.setdefault(label, []).extend(problems)
        else:
            items.append(item)
    return items, refused


def manual_queue(pool, path=None):
    """The postable hand-written rows; every refused row (or an unreadable queue) is an ::error:: line and the
    automatic rotation goes on without it."""
    try:
        items, refused = load_manual_queue(pool, path)
    except Exception as error:  # noqa: BLE001 - the hand-written queue never blocks the automatic post
        print(f"::error::Telegram manual queue unreadable, skipped: {error.__class__.__name__}: {error}")
        return []
    for label, problems in refused.items():
        for problem in problems:
            print(f"::error::Telegram manual {label}: refused: {problem}")
    return items


# Holds kept when telegram-manual-queue.json cannot be read: fail closed for Apps under a coordinator hold.
UNREADABLE_HOLD_FALLBACK = {
    "6835673714": "hold file unreadable: fail closed",
    "6780575828": "hold file unreadable: fail closed",  # Snapport
    "6792856304": "hold file unreadable: fail closed",  # Snapport Lite
}


def held_apps(path=None):
    """{App id: reason} of telegram-manual-queue.json "hold_apps" (coordinator rulings). The rotation skips these
    Apps too (main() adds them to the page-ready skip set), so a held App that is already in the verified roster
    (e.g. JellyDay before the coordinator lifts its hold) gets no post while every other App keeps posting. A
    missing file holds nothing; an unreadable one is ::error:: and fails closed to UNREADABLE_HOLD_FALLBACK (the
    other Apps keep posting)."""
    path = MANUAL_QUEUE_PATH if path is None else Path(path)
    if not path.is_file():
        return {}
    try:
        with open(path, encoding="utf-8") as queue_file:
            hold = json.load(queue_file).get("hold_apps", {})
        if not isinstance(hold, dict):
            raise ValueError("hold_apps is not an object")
    except Exception as error:  # noqa: BLE001 - a bad queue file never blocks the automatic post
        print(f"::error::Telegram hold_apps unreadable: {error.__class__.__name__}: {error}")
        return dict(UNREADABLE_HOLD_FALLBACK)
    return {str(app): str(reason) for app, reason in hold.items()}


# Held Apps that also come off what is not a single-App Telegram post: the daily all-App catalog
# (portfolio_daily.py) and the utility cards (utility_cards.py, social_extra.py). hold_apps stays the one
# switch: taking the App's line out of it lifts this too. Other held Apps (JellyDay) keep their listings.
LISTING_HOLD_APPS = frozenset({"6780575828", "6792856304"})  # Snapport, Snapport Lite (coordinator 2026-12-23)


def held_listing_apps(path=None):
    """LISTING_HOLD_APPS that hold_apps still holds (an unreadable hold file: all of them)."""
    return LISTING_HOLD_APPS & set(held_apps(path))


def manual_qa_problems(item):
    """post_qa.py on the words of a hand-written row: language, template leftovers, hashtags, superlatives,
    competitor names, claims the live product page does not back (free / no ads / no subscription / one-time
    purchase), and features the live page dropped (store-copy drift). The one-line hook rule of the clip and
    card captions (first_line) does not apply to a paragraph post; its length is checked on the composed
    post (manual_item). With POST_QA_OFFLINE=1 the product page is not read, so only the App name backs a claim."""
    import post_qa

    name = item.get("app_name") or ""
    if item.get("bundle"):
        return _manual_bundle_qa_problems(item, post_qa)
    if post_qa.offline():
        facts, price = name, None
    else:
        facts, price = post_qa.product_facts(item.get("storefront_url") or item["url"], (name,))
    problems = post_qa.text_problems(
        item["text"], item["lang"], "telegram", allowed=(name,), facts=facts, price=price,
        first_line=False, length=False,
    )
    return problems + post_qa.stale_claim_problems(item["text"], item["url"])


def _manual_bundle_qa_problems(item, post_qa):
    """manual_qa_problems of a bundle row: the words name every member, so the facts are the product pages of
    all members (the price stays the row's own member), and the store-copy drift guard reads every member."""
    names = _catalog_names()
    members = sorted(_bundle_members(item["bundle"]))
    member_names, member_urls = [], []
    for member in members:
        name, storefront = names.get((member, item["lang"]), ("", None))
        member_names.append(name)
        member_urls.append(storefront or f"https://apps.apple.com/app/id{member}")
    allowed = tuple(name for name in member_names if name)
    if post_qa.offline():
        facts, price = "\n".join(allowed), None
    else:
        parts, price = [], None
        for member, url in zip(members, member_urls):
            member_facts, member_price = post_qa.product_facts(url, allowed)
            parts.append(member_facts)
            if member == str(item["app"]):
                price = member_price
        facts = "\n".join(parts)
    problems = post_qa.text_problems(
        item["text"], item["lang"], "telegram", allowed=allowed, facts=facts, price=price,
        first_line=False, length=False,
    )
    for url in member_urls:
        problems += post_qa.stale_claim_problems(item["text"], url)
    return problems


def choose_manual(queue, pool, ledger, now, slot=None, skip_apps=frozenset(), qa=None):
    """The hand-written row that takes this slot, or None (the automatic rotation posts).

    At most MANUAL_DAILY_CAP rows a UTC day, never two in one slot. The queue is first in, first out: the first
    row in file order that can go out today (inside its dates, never sent, App not blocked today, post_qa clean)
    owns a manual slot of the day, the slot of its own language zone; an earlier slot of the day leaves that
    slot to it and, while the day still has manual room (rows already taken today plus slots owned later today
    stay under the cap), goes on down the queue for a row of its own zone; a later slot (the row's slot already
    passed) moves on to the next row. A row whose zone slot is already owned by an earlier row waits a day."""
    from social_slot_gate import slot_start

    if not queue:
        return None
    now = now.astimezone(_dt.timezone.utc)
    scheduled = slot_start(now, SLOT_HOURS) if slot is None else _timestamp(slot)
    if scheduled != slot_start(now, SLOT_HOURS):
        raise ValueError("candidate selection must use the current authoritative slot")
    zone, day = _zone(scheduled.hour), scheduled.date()
    intents = [intent for intent in ledger["intents"].values() if intent.get("manual_id")]
    taken_today = sum(
        intent["status"] in {"reserved", "unknown", "confirmed", "rejected"}
        and _timestamp(intent["slot"]).date() == day
        for intent in intents
    )
    if taken_today >= MANUAL_DAILY_CAP:
        return None
    sent = {
        intent["manual_id"] for intent in intents if intent["status"] in {"reserved", "unknown", "confirmed"}
    } | {receipt["manual_id"] for receipt in ledger["receipts"].values() if receipt.get("manual_id")}
    rejects = [intent["manual_id"] for intent in intents if intent["status"] == "rejected"]
    _covered, _today_apps, blocked_apps, used = _slot_blocks(pool, ledger, now, f"telegram:{zone}")
    slot_hour = {_zone(hour): hour for hour in SLOT_HOURS}
    qa = manual_qa_problems if qa is None else qa
    bundles_today = sum(
        intent["status"] in {"reserved", "unknown", "confirmed", "rejected"}
        and _timestamp(intent["slot"]).date() == day
        and MANUAL_BUNDLE_ID_RE.fullmatch(str(intent["manual_id"])) is not None
        for intent in intents
    )
    owned_later, owned_apps, bundles_later = set(), set(), 0  # later slots of today owned by earlier rows
    for item in queue:
        app = str(item["app"])
        if item.get("bundle") and bundles_today + bundles_later >= MANUAL_BUNDLE_DAILY_CAP:
            continue
        if (
            item["manual_id"] in sent
            or rejects.count(item["manual_id"]) >= MANUAL_MAX_REJECTS
            or app in blocked_apps or app in skip_apps
            or (item.get("not_before") and day < _dt.date.fromisoformat(item["not_before"]))
            or (item.get("expires") and day > _dt.date.fromisoformat(item["expires"]))
            or _sent_digests(item) & used
        ):
            continue
        problems = qa(item)
        if problems:
            for problem in problems:
                print(f"::error::Telegram manual {item['manual_id']}: QA refused: {problem}")
            continue
        row_zone = _lang_zone(item["lang"])
        if row_zone in owned_later or app in owned_apps:
            continue  # that slot (or that App's one post of the day) already belongs to an earlier row today
        if row_zone == zone:
            return item
        if slot_hour[row_zone] > scheduled.hour:
            owned_later.add(row_zone)  # a manual slot of the day belongs to this row, later today
            owned_apps.add(app)
            bundles_later += bool(item.get("bundle"))
            if taken_today + len(owned_later) >= MANUAL_DAILY_CAP:
                return None
    return None


def make_intent(item, context):
    if item["lang"] not in TZ_LANGS[_zone(_timestamp(context["slot"]).hour)]:
        raise ValueError("Telegram locale does not belong to the authoritative slot")
    text = compose_text(item)
    problems = download_link_problems(item, text)
    if problems:
        # Fail closed before the slot is reserved: nothing is sent, the step goes red (main() returns 1).
        DL.refuse(f"Telegram {item.get('app')}/{item.get('lang')}", problems)
        raise DL.MissingDownloadLink("; ".join(problems))
    manual = {} if item.get("source") != MANUAL_SOURCE else {
        "manual_id": item["manual_id"], "manual_review": dict(item["review"]),
    }
    return {
        **manual,
        "slot": context["slot"], "status": "reserved",
        "app_store_id": str(item["app"]), "official_locale": item["lang"],
        "text": text, "payload_digest": _digest(text),
        "source_sha": context["source_sha"],
        "generation_digest": context["generation_digest"],
        "catalog_digest": context["catalog_digest"],
        "roster_digest": context["roster_digest"],
        "run_id": context["run_id"], "run_attempt": context["run_attempt"],
        "reserved_at": context["now"].isoformat(),
    }


def _receipt(intent, message_id, timestamp, evidence):
    return {
        **({"manual_id": intent["manual_id"]} if intent.get("manual_id") else {}),
        "channel": PUBLIC_CHANNEL, "message_id": message_id,
        "app_store_id": intent["app_store_id"],
        "official_locale": intent["official_locale"],
        "locale": intent["official_locale"],
        "payload_digest": intent["payload_digest"],
        "payload_digest_kind": "sha256:utf8-caption-or-text",
        "source_sha": intent["source_sha"], "timestamp": timestamp,
        "generation_digest": intent["generation_digest"],
        "catalog_digest": intent["catalog_digest"],
        "roster_digest": intent["roster_digest"],
        "slot": intent["slot"], "evidence": evidence,
    }


def receipt_from_response(intent, response, chat):
    if not isinstance(response, dict) or not isinstance(response.get("result"), dict):
        raise RequestError("Telegram publication returned no native message")
    message = response.get("result", {})
    native_chat = message.get("chat", {})
    if not isinstance(native_chat, dict):
        raise RequestError("Telegram publication returned no native channel")
    message_id = message.get("message_id")
    _delivery_id(message_id)
    if (
        response.get("ok") is not True
        or native_chat.get("id") != chat["id"]
        or type(native_chat.get("id")) is not int
        or native_chat.get("type") != "channel"
        or (
            native_chat.get("username") is not None
            and str(native_chat["username"]).lower() != PUBLIC_CHANNEL.lower()
        )
        or type(message.get("date")) is not int
        or message.get("caption", message.get("text")) != intent["text"]
    ):
        raise RequestError("Telegram production response did not confirm the exact payload/channel")
    timestamp = _dt.datetime.fromtimestamp(message["date"], _dt.timezone.utc)
    if (
        timestamp < _timestamp(intent["reserved_at"]) - _dt.timedelta(seconds=5)
        or timestamp > _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=60)
    ):
        raise RequestError("Telegram production response timestamp is not current")
    receipt = _receipt(intent, message_id, timestamp.isoformat(), {
        "kind": "telegram_production_response",
        "production_run_id": intent["run_id"],
        "run_attempt": intent["run_attempt"],
        "response_sha256": hashlib.sha256(_json_bytes(response)).hexdigest(),
        "observed_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    })
    receipt["channel_id"] = native_chat["id"]
    return receipt


def confirm_intent(ledger, slot, receipt):
    key = _delivery_id(receipt["message_id"])
    previous = ledger["receipts"].get(key)
    if previous and any(
        previous.get(field) != receipt.get(field)
        for field in ("app_store_id", "payload_digest", "timestamp")
    ):
        raise ValueError("native message identity collision; receipt not overwritten")
    ledger["receipts"][key] = receipt
    ledger["intents"][slot]["status"] = "confirmed"
    ledger["intents"][slot]["delivery_id"] = key


def reconcile_pending(ledger, store):
    pending = [
        intent for intent in ledger["intents"].values()
        if intent["status"] in {"reserved", "unknown"}
    ]
    if not pending:
        return
    since = min(_timestamp(intent["reserved_at"]) for intent in pending)
    try:
        messages = read_public_history(since=since - _dt.timedelta(seconds=5))
    except (RequestError, OSError, ValueError):
        print(
            "Telegram official GET unavailable; uncertain App reservations remain blocked",
            file=sys.stderr,
        )
        return
    for intent in pending:
        matches = [
            message for message in messages.values()
            if message.get("app_ids") == [intent["app_store_id"]]
            and message.get("text") == intent["text"]
            and message.get("timestamp")
            and _timestamp(message["timestamp"]) >= (
                _timestamp(intent["reserved_at"]) - _dt.timedelta(seconds=5)
            )
        ]
        if len(matches) != 1:
            continue
        message = matches[0]
        receipt = _receipt(
            intent, message["message_id"], message["timestamp"], {
                **message["evidence"],
                "matched_reserved_run_id": intent["run_id"],
                "locale_source": "exact_reserved_production_payload",
            },
        )
        confirm_intent(ledger, intent["slot"], receipt)
        store.save(ledger)


def publish_once(pool, ledger, store, context, token, chat, unready_apps=frozenset(), manual=()):
    slot = context["slot"]
    if slot in ledger["intents"]:
        print(f"Telegram slot {slot} already reserved; no resend")
        return
    item = None
    if manual:
        try:
            item = choose_manual(manual, pool, ledger, context["now"], slot=slot, skip_apps=unready_apps)
        except Exception as error:  # noqa: BLE001 - the hand-written queue never blocks the automatic post
            print(f"::error::Telegram manual queue skipped this slot: {error.__class__.__name__}: {error}")
    if item is not None:
        print(
            f"Telegram manual row {item['manual_id']} takes this slot "
            f"(at most {MANUAL_DAILY_CAP} of {len(SLOT_HOURS)} slots a UTC day)"
        )
    else:
        item = choose_unpublished(
            pool, ledger, context["now"], slot=slot, skip_apps=unready_apps,
        )
    if item is None:
        print("Telegram no eligible new payload in this slot; no send")
        return
    store.assert_current_source(context["source_sha"])
    intent = make_intent(item, context)
    ledger["intents"][slot] = intent
    store.save(ledger)
    attempted = False
    try:
        store.assert_current_source(context["source_sha"])
        assert_current_slot(context)
        attempted = True
        response = _publish_item(token, chat["id"], intent["text"], item)
        write_run_evidence(
            f"response-{context['run_id']}-{context['run_attempt']}.json",
            {"intent": intent, "production_response": response},
        )
        receipt = receipt_from_response(intent, response, chat)
        confirm_intent(ledger, slot, receipt)
        store.save(ledger)
        print("telegram_native_receipt:", json.dumps(receipt, ensure_ascii=False, sort_keys=True))
        print(
            "posted ok, message_id:", receipt["message_id"],
            "| lang:", receipt["official_locale"], "| app:", receipt["app_store_id"],
        )
    except (RequestError, ValueError, KeyError, TypeError, OSError) as error:
        if intent["status"] != "confirmed":
            # Unknown outcomes never expire into retries. Only official GET may
            # confirm them; other Apps may still use subsequent legal slots.
            rejected = isinstance(error, HTTPStatusError) and error.status in {
                400, 401, 403, 404, 413, 422, 429,
            }
            intent["status"] = (
                ("rejected" if rejected else "unknown") if attempted else "not_sent"
            )
            try:
                store.save(ledger)
            except (RequestError, ValueError, OSError):
                print("Telegram reservation retained; ACK persistence needs GET reconciliation", file=sys.stderr)
        raise


def self_test():
    """Keep regression fixtures in this owner's file, with all network denied."""
    import io
    import unittest
    from unittest import mock
    from social_slot_gate import slot_start

    module = sys.modules[__name__]

    class LedgerTests(unittest.TestCase):
        def setUp(self):
            self.now = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
            self.context = {
                "now": self.now, "slot": slot_start(self.now, SLOT_HOURS).isoformat(),
                "source_sha": "1" * 40, "generation_digest": "2" * 64,
                "catalog_digest": "3" * 64, "roster_digest": "4" * 64,
                "run_id": "1001", "run_attempt": "1",
            }
            self.item = {
                "app": "6792483140",
                "lang": TZ_LANGS[_zone(_timestamp(self.context["slot"]).hour)][0],
                "text": "Fixture, not a post",
                "source": "publisher_intent_catalog",
                "url": "https://apps.apple.com/app/id6792483140",
            }
            self.chat = {"id": -1001234567, "type": "channel", "username": PUBLIC_CHANNEL}
            self.messages = {
                mid: {
                    "message_id": mid, "app_ids": [app],
                    "text": f"Fixture {mid} https://apps.apple.com/app/id{app}",
                    "timestamp": "2026-07-16T01:00:00+00:00",
                    "evidence": {
                        "kind": "telegram_official_get",
                        "url": f"https://t.me/s/{PUBLIC_CHANNEL}?before={mid + 1}",
                        "response_sha256": "5" * 64,
                        "observed_at": self.now.isoformat(),
                    },
                }
                for mid, app in LEGACY_IDENTITIES.items()
            }
            self.ledger = bootstrap_ledger(
                self.messages, self.context["source_sha"], lambda _run: "6" * 40,
            )
            self.intent = make_intent(self.item, self.context)
            self.response = {"ok": True, "result": {
                "message_id": 900001, "chat": self.chat,
                "date": int(self.now.timestamp()), "text": self.intent["text"],
            }}
            self.store = mock.Mock(spec=GitHubLedger)
            self.saves = []
            self.store.save.side_effect = lambda ledger: self.saves.append(copy.deepcopy(ledger))

        def publish(self):
            with (
                mock.patch.object(module, "choose_unpublished", return_value=self.item),
                mock.patch.object(module, "_publish_item", return_value=self.response) as send,
                mock.patch.object(module, "write_run_evidence"),
            ):
                publish_once([], self.ledger, self.store, self.context, "fixture-token", self.chat)
            return send

        def pool(self):
            return [
                {
                    "app": app, "lang": locale,
                    "text": f"Fixture {app} {locale}",
                    "url": f"https://apps.apple.com/app/id{app}",
                    "source": "publisher_intent_catalog",
                }
                for app in sorted(EXACT47_APP_IDS) for locale in OFFICIAL_SOCIAL_LOCALES
            ]

        def test_frozen_175_native_ids_44_apps_and_35_proven_locales(self):
            self.assertEqual((175, 44, 47), (
                len(LEGACY_IDENTITIES), len(LEGACY_APP_MESSAGES), len(EXACT47_APP_IDS),
            ))
            self.assertEqual(175, len(self.ledger["receipts"]))
            self.assertEqual(35, sum(
                row["official_locale"] is not None
                for row in self.ledger["receipts"].values()
            ))
            self.assertEqual({"6792483140", "6802166527", "6806776579"}, EXACT47_APP_IDS - {
                row["app_store_id"] for row in self.ledger["receipts"].values()
            })

        def test_bootstrap_requires_every_protected_native_identity(self):
            for change in ("missing", "wrong_app", "no_text"):
                with self.subTest(change=change):
                    messages = copy.deepcopy(self.messages)
                    mid = min(messages)
                    if change == "missing":
                        del messages[mid]
                    elif change == "wrong_app":
                        messages[mid]["app_ids"] = ["6806776579"]
                    else:
                        messages[mid]["text"] = ""
                    with self.assertRaises(ValueError):
                        bootstrap_ledger(messages, "1" * 40, lambda _run: None)

        def test_html_never_infers_locale_from_ui_or_storefront(self):
            mid = min(LEGACY_IDENTITIES)
            app = LEGACY_IDENTITIES[mid]
            for storefront in ("us", "tw", "in"):
                parser = PublicMessages()
                parser.feed(
                    f'<html lang="ja"><div lang="de" data-post="{PUBLIC_CHANNEL}/{mid}">'
                    '<div class="tgme_widget_message_text js-message_text">Fixture<br/>'
                    f'<a href="https://apps.apple.com/{storefront}/app/id{app}?ct=shared">'
                    'App Store</a></div><time datetime="2026-07-16T01:00:00Z"></time></div></html>'
                )
                self.assertEqual([app], parser.messages[0]["app_ids"])
                self.assertNotIn("official_locale", parser.messages[0])
                self.assertEqual("Fixture\nApp Store", parser.messages[0]["text"])
                parser = PublicMessages()
                parser.feed('<div data-post="OtherChannel/17"><div class="tgme_widget_message_text">No</div></div>')
                self.assertEqual([], parser.messages)

        def test_official_get_paginates_without_mutation(self):
            def html(mid):
                return (
                    f'<div data-post="{PUBLIC_CHANNEL}/{mid}">'
                    '<div class="tgme_widget_message_text">Fixture</div>'
                    '<time datetime="2026-07-16T01:00:00Z"></time></div>'
                ).encode()

            def opener(request, timeout):
                self.assertEqual("GET", request.get_method())
                raw = html(26 if "before=" not in request.full_url else 17)
                response = mock.MagicMock()
                response.__enter__.return_value = response
                response.read.return_value = raw
                response.geturl.return_value = request.full_url
                return response

            with mock.patch.object(urllib.request, "urlopen", side_effect=opener) as get:
                messages = read_public_history({17, 26})
            self.assertEqual({17, 26}, set(messages))
            self.assertEqual(2, get.call_count)
            self.assertEqual("telegram_official_get", messages[17]["evidence"]["kind"])

        def test_lost_protected_receipt_and_lost_confirmed_receipt_fail_closed(self):
            del self.ledger["receipts"][_delivery_id(min(LEGACY_IDENTITIES))]
            with self.assertRaises(ValueError):
                validate_ledger(self.ledger)
            self.setUp()
            self.publish()
            del self.ledger["receipts"][_delivery_id(900001)]
            with self.assertRaises(ValueError):
                validate_ledger(self.ledger)

        def test_invalid_native_or_locale_evidence_fails_closed(self):
            for field, value in (
                ("message_id", True), ("official_locale", "en"),
                ("payload_digest", "not-a-digest"), ("timestamp", "2026-07-01"),
                ("source_sha", "***"), ("evidence", {"kind": "workflow_success"}),
            ):
                with self.subTest(field=field):
                    ledger = copy.deepcopy(self.ledger)
                    next(iter(ledger["receipts"].values()))[field] = value
                    with self.assertRaises(ValueError):
                        validate_ledger(ledger)

        def test_only_production_schedule_and_current_checkout_are_authorized(self):
            slot = _timestamp(self.context["slot"])
            env = {
                "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "schedule",
                "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_REF": "refs/heads/main",
                "GITHUB_WORKFLOW_REF": f"{REPOSITORY}/.github/workflows/telegram-daily.yml@refs/heads/main",
                "GITHUB_SHA": "1" * 40, "GITHUB_RUN_ID": "1001", "GITHUB_RUN_ATTEMPT": "1",
                "TELEGRAM_SLOT": slot.isoformat(), "TELEGRAM_SCHEDULE": f"0 {slot.hour} * * *",
            }
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(subprocess, "check_output", return_value="1" * 40),
                mock.patch.object(subprocess, "run"),
            ):
                self.assertEqual("1" * 40, production_context(self.now)["source_sha"])
                # The cron dispatcher's catch-up of the current slot is that slot's run.
                with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch"}):
                    self.assertEqual("1" * 40, production_context(self.now)["source_sha"])
                other = (slot.hour + 8) % 24
                for key, value in (
                    ("GITHUB_EVENT_NAME", "push"),
                    ("GITHUB_EVENT_NAME", "workflow_run"),
                    ("GITHUB_EVENT_NAME", "pull_request"),
                    ("GITHUB_EVENT_NAME", ""),
                    ("GITHUB_REF", "refs/heads/feature/test"),
                    ("GITHUB_SHA", "9" * 40),
                    ("TELEGRAM_SCHEDULE", "0 23 * * *"),
                    ("GITHUB_RUN_ATTEMPT", "0"),
                ):
                    with self.subTest(key=key), mock.patch.dict(os.environ, {key: value}):
                        with self.assertRaises(ValueError):
                            production_context(self.now)
                # A catch-up can never name another slot, or none.
                for schedule in (f"0 {other} * * *", ""):
                    with self.subTest(schedule=schedule), mock.patch.dict(
                        os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch", "TELEGRAM_SCHEDULE": schedule},
                    ):
                        with self.assertRaises(ValueError):
                            production_context(self.now)

        def test_official_chat_read_never_uses_masked_secret_as_identity(self):
            for result in (
                {"id": "***", "type": "channel", "username": PUBLIC_CHANNEL},
                {"id": -1001, "type": "channel", "username": "WrongChannel"},
            ):
                with mock.patch.object(module, "request_json", return_value={"ok": True, "result": result}):
                    with self.assertRaises(ValueError):
                        read_native_chat("fixture-token", "***")
            with mock.patch.object(module, "request_json", return_value={"ok": True, "result": self.chat}) as request:
                self.assertEqual(self.chat, read_native_chat("fixture-token", "@LumiApps2026"))
            self.assertEqual("GET", request.call_args.args[0].get_method())

        def test_success_has_all_native_fields_and_durable_reservation_first(self):
            send = self.publish()
            self.assertEqual(1, send.call_count)
            self.assertEqual("reserved", self.saves[0]["intents"][self.context["slot"]]["status"])
            receipt = self.saves[-1]["receipts"][_delivery_id(900001)]
            for field in (
                "channel", "message_id", "app_store_id", "official_locale",
                "payload_digest", "source_sha", "timestamp",
                "generation_digest", "catalog_digest", "roster_digest",
            ):
                self.assertTrue(receipt[field])
            self.assertEqual("1" * 40, receipt["source_sha"])
            self.assertEqual(_digest(self.intent["text"]), receipt["payload_digest"])
            validate_ledger(self.ledger)

        def test_same_slot_cannot_resend_a_confirmed_message(self):
            self.publish()
            send = self.publish()
            send.assert_not_called()
            self.assertEqual(176, len(self.ledger["receipts"]))

        def manual_row(self):
            return {
                **self.item, "source": MANUAL_SOURCE, "manual_id": "tg_fixture_row_one", "ct": "tg_fixture_row_one",
                "footer": "— Fixture", "app_name": "Fixture", "storefront_url": self.item["url"],
                "review": {
                    "receipt": "fixture-receipt.md", "reviewed_on": "2026-11-22",
                    "text_sha256": _digest(self.item["text"]),
                },
            }

        def test_hand_written_row_takes_the_slot_with_a_named_reservation_and_receipt(self):
            row = self.manual_row()
            text = make_intent(row, self.context)["text"]
            self.assertIn("ct=tg_fixture_row_one&", text)
            response = {"ok": True, "result": {
                "message_id": 900002, "chat": self.chat, "date": int(self.now.timestamp()), "text": text,
            }}
            with (
                mock.patch.object(module, "choose_manual", return_value=row) as manual,
                mock.patch.object(module, "choose_unpublished") as rotation,
                mock.patch.object(module, "_publish_item", return_value=response) as send,
                mock.patch.object(module, "write_run_evidence"),
            ):
                publish_once([], self.ledger, self.store, self.context, "fixture-token", self.chat, manual=[row])
                # the slot is taken: nothing else, hand-written or automatic, goes out in it
                publish_once([], self.ledger, self.store, self.context, "fixture-token", self.chat, manual=[row])
            manual.assert_called_once()
            rotation.assert_not_called()
            send.assert_called_once()
            self.assertEqual("reserved", self.saves[0]["intents"][self.context["slot"]]["status"])
            intent = self.ledger["intents"][self.context["slot"]]
            self.assertEqual(
                ("confirmed", "tg_fixture_row_one", row["review"]),
                (intent["status"], intent["manual_id"], intent["manual_review"]),
            )
            receipt = self.ledger["receipts"][intent["delivery_id"]]
            self.assertEqual(("tg_fixture_row_one", text), (receipt["manual_id"], intent["text"]))
            validate_ledger(self.ledger)
            # one of the day's MANUAL_DAILY_CAP hand-written slots is used, and the row itself never goes out again
            self.assertIsNone(choose_manual([row], self.pool(), self.ledger, self.now, qa=lambda _item: []))
            self.ledger["intents"].clear()
            self.assertIsNone(choose_manual([row], self.pool(), self.ledger, self.now, qa=lambda _item: []))

        def test_empty_or_failing_hand_written_queue_leaves_the_slot_to_the_rotation(self):
            for queue, outcome in (
                ((), None), ([self.manual_row()], None), ([self.manual_row()], RuntimeError("fixture")),
            ):
                ledger = copy.deepcopy(self.ledger)
                with (
                    mock.patch.object(module, "choose_manual", return_value=None, side_effect=(
                        outcome if isinstance(outcome, Exception) else None
                    )) as manual,
                    mock.patch.object(module, "choose_unpublished", return_value=self.item) as rotation,
                    mock.patch.object(module, "_publish_item", return_value=self.response) as send,
                    mock.patch.object(module, "write_run_evidence"),
                ):
                    publish_once([], ledger, self.store, self.context, "fixture-token", self.chat, manual=queue)
                self.assertEqual(bool(queue), manual.called)
                rotation.assert_called_once()
                send.assert_called_once()
                intent = ledger["intents"][self.context["slot"]]
                self.assertEqual("confirmed", intent["status"])
                self.assertNotIn("manual_id", intent)
                self.assertNotIn("manual_id", ledger["receipts"][intent["delivery_id"]])

        def test_reservation_persistence_failure_prevents_send(self):
            self.store.save.side_effect = RequestError("CAS unavailable")
            with (
                mock.patch.object(module, "choose_unpublished", return_value=self.item),
                mock.patch.object(module, "_publish_item") as send,
            ):
                with self.assertRaises(RequestError):
                    publish_once([], self.ledger, self.store, self.context, "fixture", self.chat)
                send.assert_not_called()
            self.assertEqual(175, len(self.ledger["receipts"]))

        def test_source_drift_after_reservation_is_not_a_send(self):
            self.store.assert_current_source.side_effect = [None, ValueError("source drift")]
            with self.assertRaisesRegex(ValueError, "source drift"):
                self.publish()
            self.assertEqual("not_sent", self.ledger["intents"][self.context["slot"]]["status"])

        def test_slot_boundary_after_preflight_does_not_send_late(self):
            with mock.patch.object(module, "assert_current_slot", side_effect=ValueError("slot drift")):
                with self.assertRaisesRegex(ValueError, "slot drift"):
                    self.publish()
            self.assertEqual("not_sent", self.ledger["intents"][self.context["slot"]]["status"])
            with self.assertRaisesRegex(ValueError, "slot boundary"):
                assert_current_slot({**self.context, "slot": "2026-01-01T01:00:00+00:00"})

        def test_ambiguous_transport_is_one_attempt_and_never_replayed(self):
            with (
                mock.patch.object(module, "choose_unpublished", return_value=self.item),
                mock.patch.object(module, "_publish_item", side_effect=RequestError("response lost")) as send,
                mock.patch.object(module, "write_run_evidence"),
            ):
                with self.assertRaises(RequestError):
                    publish_once([], self.ledger, self.store, self.context, "fixture", self.chat)
                publish_once([], self.ledger, self.store, self.context, "fixture", self.chat)
            self.assertEqual(1, send.call_count)
            self.assertEqual("unknown", self.ledger["intents"][self.context["slot"]]["status"])
            self.assertEqual(175, len(self.ledger["receipts"]))

        def test_definite_rate_limit_consumes_slot_but_not_future_payload(self):
            with (
                mock.patch.object(module, "choose_unpublished", return_value=self.item),
                mock.patch.object(module, "_publish_item", side_effect=HTTPStatusError("Telegram", 429)) as send,
                mock.patch.object(module, "write_run_evidence"),
            ):
                with self.assertRaises(HTTPStatusError):
                    publish_once([], self.ledger, self.store, self.context, "fixture", self.chat)
                publish_once([], self.ledger, self.store, self.context, "fixture", self.chat)
            self.assertEqual(1, send.call_count)
            self.assertEqual("rejected", self.ledger["intents"][self.context["slot"]]["status"])

        def test_ack_commit_failure_keeps_original_reservation_and_response_artifact(self):
            self.store.save.side_effect = [None, RequestError("ack commit unavailable")]
            with (
                mock.patch.object(module, "choose_unpublished", return_value=self.item),
                mock.patch.object(module, "_publish_item", return_value=self.response) as send,
                mock.patch.object(module, "write_run_evidence") as evidence,
            ):
                with self.assertRaises(RequestError):
                    publish_once([], self.ledger, self.store, self.context, "fixture", self.chat)
            self.assertEqual(1, send.call_count)
            self.assertEqual(self.response, evidence.call_args.args[1]["production_response"])
            self.assertEqual("confirmed", self.ledger["intents"][self.context["slot"]]["status"])

        def test_ack_must_match_native_id_chat_text_and_date(self):
            for field, value in (
                ("message_id", True), ("message_id", None),
                ("chat", {"id": "***", "type": "channel"}),
                ("text", "Different payload"), ("date", 1),
            ):
                with self.subTest(field=field, value=value):
                    response = copy.deepcopy(self.response)
                    response["result"][field] = value
                    with self.assertRaises((ValueError, RequestError)):
                        receipt_from_response(self.intent, response, self.chat)
            for response in ([], {"ok": True}, {"ok": False, "result": self.response["result"]}):
                with self.assertRaises(RequestError):
                    receipt_from_response(self.intent, response, self.chat)

        def test_all_telegram_mutations_disable_blind_retries(self):
            with mock.patch.object(module, "request_json", return_value=self.response) as request:
                _send_message("fixture", "fixture", "Fixture")
                self.assertEqual(1, request.call_args.kwargs["attempts"])
                _send_photo("fixture", "fixture", "Fixture", f"{SITE_URL}/social/img/aim990-share.jpg")
                self.assertEqual(1, request.call_args.kwargs["attempts"])
                with (
                    mock.patch.object(Path, "is_file", return_value=True),
                    mock.patch.object(Path, "stat", return_value=mock.Mock(st_size=1)),
                    mock.patch.object(module, "_multipart_photo_body", return_value=b"fixture"),
                ):
                    _send_photo_file("fixture", "fixture", "Fixture", Path("fixture.jpg"))
                self.assertEqual(1, request.call_args.kwargs["attempts"])

        def test_uncertain_5xx_or_429_must_not_fallback_into_a_second_send(self):
            for status in (429, 500, 502, 503, 504):
                with (
                    self.subTest(status=status),
                    mock.patch.object(module, "_send_photo", side_effect=HTTPStatusError("Telegram", status)),
                    mock.patch.object(module, "_send_photo_file") as local,
                    mock.patch.object(module, "_send_message") as text,
                ):
                    with self.assertRaises(HTTPStatusError):
                        _publish_item("fixture", "fixture", "Fixture", {
                            "image_url": f"{SITE_URL}/social/img/aim990-share.jpg",
                        })
                    local.assert_not_called()
                    text.assert_not_called()

        def test_official_get_closes_unknown_without_sending_again(self):
            self.ledger["intents"][self.context["slot"]] = self.intent
            message = {
                "message_id": 900002, "app_ids": [self.intent["app_store_id"]],
                "text": self.intent["text"], "timestamp": self.now.isoformat(),
                "evidence": copy.deepcopy(next(iter(self.messages.values()))["evidence"]),
            }
            with (
                mock.patch.object(module, "read_public_history", return_value={900002: message}),
                mock.patch.object(module, "_publish_item") as send,
            ):
                reconcile_pending(self.ledger, self.store)
                reconcile_pending(self.ledger, self.store)
            send.assert_not_called()
            self.assertEqual(1, self.store.save.call_count)
            receipt = self.ledger["receipts"][_delivery_id(900002)]
            self.assertEqual(self.intent["official_locale"], receipt["official_locale"])
            self.assertEqual("1" * 40, receipt["source_sha"])
            validate_ledger(self.ledger)

        def test_missing_or_ambiguous_readback_does_not_release_reservation(self):
            self.ledger["intents"][self.context["slot"]] = self.intent
            for count in (0, 2):
                messages = {
                    900002 + n: {
                        "message_id": 900002 + n, "app_ids": [self.intent["app_store_id"]],
                        "text": self.intent["text"], "timestamp": self.now.isoformat(),
                    }
                    for n in range(count)
                }
                with mock.patch.object(module, "read_public_history", return_value=messages):
                    reconcile_pending(self.ledger, self.store)
                self.assertEqual("reserved", self.intent["status"])
            self.store.save.assert_not_called()

        def test_unavailable_readback_keeps_unknown_app_blocked_not_the_whole_channel(self):
            self.ledger["intents"][self.context["slot"]] = self.intent
            with mock.patch.object(module, "read_public_history", side_effect=RequestError("offline")):
                reconcile_pending(self.ledger, self.store)
            self.assertEqual("reserved", self.intent["status"])
            self.store.save.assert_not_called()
            item = choose_unpublished(self.pool(), self.ledger, self.now)
            self.assertNotEqual(self.intent["app_store_id"], item["app"])

        def test_native_gaps_use_only_current_region_and_safe_daily_channel_choices(self):
            pool = self.pool()
            for hour in SLOT_HOURS:
                now = self.now.replace(hour=hour)
                channel = f"telegram:{_zone(hour)}"
                other = {
                    str(channel_candidates(pool, name, now)[0]["app"])
                    for name in CHANNEL_ORDER if name != channel
                }
                item = choose_unpublished(pool, self.ledger, now)
                self.assertIn(item["lang"], TZ_LANGS[_zone(hour)])
                self.assertNotIn(item["app"], other)
                gaps = EXACT47_APP_IDS - set(LEGACY_APP_MESSAGES) - other
                if gaps:
                    self.assertIn(item["app"], gaps)

        def test_delayed_runs_keep_authoritative_slot_region_and_channel_plan(self):
            pool = self.pool()
            for hour, zone in ((6, "asia"), (14, "eu_me"), (22, "americas"), (0, "americas")):
                now = self.now.replace(hour=hour, minute=30)
                slot = slot_start(now, SLOT_HOURS).isoformat()
                with mock.patch.object(module, "channel_candidates", wraps=channel_candidates) as selector:
                    item = choose_unpublished(pool, self.ledger, now, slot=slot)
                self.assertIn(item["lang"], TZ_LANGS[zone])
                self.assertEqual(f"telegram:{zone}", selector.call_args.args[1])
            with self.assertRaises(ValueError):
                choose_unpublished(pool, self.ledger, self.now, slot="2026-01-01T01:00:00+00:00")

        def test_reservation_rejects_official_locale_from_another_slot_region(self):
            wrong = next(
                locale for locale in OFFICIAL_SOCIAL_LOCALES
                if locale not in TZ_LANGS[_zone(_timestamp(self.context["slot"]).hour)]
            )
            with self.assertRaisesRegex(ValueError, "authoritative slot"):
                make_intent({**self.item, "lang": wrong}, self.context)
            self.ledger["intents"][self.context["slot"]] = self.intent
            self.intent["official_locale"] = wrong
            with self.assertRaises(ValueError):
                validate_ledger(self.ledger)

        def _launch_list(self, entries):
            import tempfile
            handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
            with handle:
                handle.write(entries if isinstance(entries, str) else json.dumps({"apps": entries}))
            self.addCleanup(os.unlink, handle.name)
            return mock.patch.object(module, "LAUNCH_LIST_PATH", Path(handle.name))

        def _slot_now(self, hour):
            return self.now.replace(hour=hour, minute=5, second=0)

        def _launch_targets(self, now, count):
            pool = self.pool()
            channel = f"telegram:{_zone(now.hour)}"
            other = {
                str(channel_candidates(pool, name, now)[0]["app"])
                for name in CHANNEL_ORDER if name != channel
            }
            with self._launch_list([]):
                plain = choose_unpublished(pool, self.ledger, now)["app"]
            picks = [a for a in sorted(EXACT47_APP_IDS) if a not in other and a != plain][-count:]
            return pool, plain, picks

        def _post(self, app_id, stamp, mid):
            base = next(iter(self.ledger["receipts"].values()))
            self.ledger["receipts"][f"fixture-{mid}"] = {
                **base, "app_store_id": app_id, "timestamp": stamp.isoformat(),
            }

        def _entry(self, app_id, days_ago):
            return {"appId": app_id, "上架": (self.now.date() - _dt.timedelta(days=days_ago)).isoformat()}

        def test_new_listing_app_leads_the_slot_within_28_days(self):
            now = self._slot_now(SLOT_HOURS[0])
            pool, plain, (new_app,) = self._launch_targets(now, 1)
            with self._launch_list([self._entry(new_app, 2)]):
                self.assertEqual(new_app, choose_unpublished(pool, self.ledger, now)["app"])
            with self._launch_list([self._entry(new_app, LAUNCH_PRIORITY_DAYS + 1)]):
                self.assertEqual(plain, choose_unpublished(pool, self.ledger, now)["app"])
            with self._launch_list([self._entry(new_app, -1)]):
                self.assertEqual(plain, choose_unpublished(pool, self.ledger, now)["app"])

        def test_new_listing_apps_take_at_most_half_the_daily_slots(self):
            self.assertEqual(1, LAUNCH_DAILY_SLOTS)
            now = self._slot_now(SLOT_HOURS[0])
            pool, _plain, new_apps = self._launch_targets(now, 2)
            with self._launch_list([self._entry(app, 3) for app in new_apps]):
                picks = []
                for index, hour in enumerate(SLOT_HOURS):
                    at = self._slot_now(hour)
                    item = choose_unpublished(pool, self.ledger, at)
                    picks.append(item["app"])
                    self._post(item["app"], at, index)
            self.assertEqual(LAUNCH_DAILY_SLOTS, len(set(picks) & set(new_apps)), picks)
            self.assertIn(picks[0], new_apps)
            self.assertEqual(len(SLOT_HOURS) - LAUNCH_DAILY_SLOTS, len(set(picks) - set(new_apps)))

        def test_reserved_launch_intent_today_uses_the_share(self):
            now = self._slot_now(SLOT_HOURS[0])
            pool, _plain, new_apps = self._launch_targets(now, 2)
            with self._launch_list([self._entry(app, 3) for app in new_apps]):
                first = choose_unpublished(pool, self.ledger, now)
                self.assertIn(first["app"], new_apps)
                context = {**self.context, "slot": slot_start(now, SLOT_HOURS).isoformat()}
                self.ledger["intents"][context["slot"]] = make_intent(first, context)
                self.ledger["intents"][context["slot"]]["status"] = "unknown"
                later = choose_unpublished(pool, self.ledger, self._slot_now(SLOT_HOURS[1]))
            self.assertNotIn(later["app"], new_apps)

        def test_new_listing_apps_share_fairly_never_posted_first(self):
            now = self._slot_now(SLOT_HOURS[0])
            pool, _plain, (posted, never) = self._launch_targets(now, 2)
            self._post(posted, now - _dt.timedelta(days=1), 900)
            with self._launch_list([self._entry(posted, 5), self._entry(never, 1)]):
                self.assertEqual(never, choose_unpublished(pool, self.ledger, now)["app"])
            self._post(never, now - _dt.timedelta(days=1), 901)
            self._post(posted, now - _dt.timedelta(hours=30), 902)
            with self._launch_list([self._entry(posted, 5), self._entry(never, 1)]):
                self.assertEqual(posted, choose_unpublished(pool, self.ledger, now)["app"])

        def test_broken_or_missing_launch_list_falls_back_to_the_plain_rotation(self):
            now = self._slot_now(SLOT_HOURS[0])
            pool, plain, _picks = self._launch_targets(now, 1)
            for broken in ("{not json", json.dumps({"apps": "x"}), json.dumps({"apps": [{"appId": "1"}]}),
                           json.dumps([1, 2])):
                with self._launch_list(broken):
                    self.assertEqual(plain, choose_unpublished(pool, self.ledger, now)["app"])
                    self.assertEqual({}, launch_apps(now.date()))
            with mock.patch.object(module, "LAUNCH_LIST_PATH", Path("/nonexistent/launch.json")):
                self.assertEqual(plain, choose_unpublished(pool, self.ledger, now)["app"])

        def test_launch_list_matches_app_id_or_roster_key(self):
            today = self.now.date()
            entries = [
                {"key": "meowparty", "名冊key": "foldparty", "appId": "6829184924", "上架": today.isoformat()},
                {"key": "tripbeecute", "上架": today.isoformat()},
            ]
            with self._launch_list(entries):
                launched = launch_apps(today)
            self.assertEqual({"meowparty", "foldparty", "6829184924", "tripbeecute"}, set(launched))
            self.assertTrue(_launch_date({"app": "6826987407", "app_key": "tripbeecute"}, launched))
            self.assertTrue(_launch_date({"app": "6829184924", "app_key": "foldparty"}, launched))
            self.assertIsNone(_launch_date({"app": "6792483140", "app_key": "other"}, launched))

        def test_shipped_launch_list_is_readable(self):
            raw = json.loads(LAUNCH_LIST_PATH.read_text(encoding="utf-8"))
            self.assertIsInstance(raw["apps"], list)
            for entry in raw["apps"]:
                _dt.date.fromisoformat(entry["上架"][:10])

        def test_confirmed_payload_and_unknown_app_are_excluded_even_after_source_change(self):
            pool = self.pool()
            item = choose_unpublished(pool, self.ledger, self.now)
            intent = make_intent(item, self.context)
            self.ledger["intents"][self.context["slot"]] = intent
            next_item = choose_unpublished(pool, self.ledger, self.now)
            self.assertNotEqual(item["app"], next_item["app"])
            intent["status"] = "confirmed"
            receipt = _receipt(intent, 900003, "2026-07-17T01:00:00+00:00",
                               next(iter(self.messages.values()))["evidence"])
            confirm_intent(self.ledger, self.context["slot"], receipt)
            item["source_sha"] = "9" * 40
            selected = choose_unpublished(pool, self.ledger, self.now)
            self.assertNotEqual(_digest(compose_text(item)), _digest(compose_text(selected)))

        def test_cas_load_validates_blob_and_preserves_all_receipts(self):
            raw = _json_bytes(self.ledger)
            sha = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            store = GitHubLedger("fixture")
            store.api = mock.Mock(return_value={
                "sha": sha, "encoding": "base64", "content": base64.b64encode(raw).decode(),
            })
            self.assertEqual(self.ledger, store.load())
            self.assertEqual(sha, store.blob_sha)
            store.api.return_value["sha"] = "f" * 40
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                store.load()

        def test_large_ledger_reads_git_blob_without_truncating_history(self):
            raw = _json_bytes(self.ledger)
            sha = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            store = GitHubLedger("fixture")
            store.api = mock.Mock(side_effect=[
                {"sha": sha, "encoding": "none", "content": ""},
                {"sha": sha, "encoding": "base64", "content": base64.b64encode(raw).decode()},
            ])
            self.assertEqual(self.ledger, store.load())
            self.assertEqual(f"git/blobs/{sha}", store.api.call_args.args[0])

        def test_missing_existing_state_never_reinitializes_history(self):
            store = GitHubLedger("fixture")
            store.api = mock.Mock(side_effect=[
                HTTPStatusError("GitHub", 404), {"object": {"sha": "1" * 40}},
            ])
            with self.assertRaisesRegex(ValueError, "lost its state"):
                store.load()
            store.api.side_effect = [HTTPStatusError("GitHub", 404), HTTPStatusError("GitHub", 404)]
            self.assertIsNone(store.load())

        def test_bootstrap_is_atomic_orphan_data_branch_not_main_mutation(self):
            raw = _json_bytes(self.ledger)
            sha = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            store = GitHubLedger("fixture")
            store.api = mock.Mock(side_effect=[
                {"sha": sha}, {"sha": "b" * 40}, {"sha": "c" * 40},
                {}, {"sha": sha},
            ])
            with mock.patch.object(module, "write_run_evidence"):
                store.save(self.ledger)
            calls = store.api.call_args_list
            self.assertEqual([], calls[2].args[2]["parents"])
            self.assertEqual(f"refs/heads/{LEDGER_BRANCH}", calls[3].args[2]["ref"])
            self.assertEqual(sha, store.blob_sha)

        def test_lost_cas_response_is_get_reconciled_without_repeating_put(self):
            raw = _json_bytes(self.ledger)
            sha = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            store = GitHubLedger("fixture")
            store.blob_sha = "a" * 40
            store.api = mock.Mock(side_effect=[
                RequestError("response lost"), {"sha": sha}, {"sha": sha},
            ])
            with mock.patch.object(module, "write_run_evidence"):
                store.save(self.ledger)
            calls = store.api.call_args_list
            self.assertEqual("PUT", calls[0].args[1])
            self.assertEqual(LEDGER_BRANCH, calls[0].args[2]["branch"])
            self.assertEqual("a" * 40, calls[0].args[2]["sha"])
            self.assertTrue(all(len(call.args) == 1 for call in calls[1:]))

        def test_cas_conflict_cannot_overwrite_a_different_ledger(self):
            store = GitHubLedger("fixture")
            store.blob_sha = "a" * 40
            store.api = mock.Mock(side_effect=[
                HTTPStatusError("GitHub", 409), {"sha": "b" * 40},
            ])
            with mock.patch.object(module, "write_run_evidence"):
                with self.assertRaisesRegex(RequestError, "CAS not confirmed"):
                    store.save(self.ledger)
            self.assertEqual(2, store.api.call_count)
            self.assertEqual("a" * 40, store.blob_sha)

        def test_artifact_snapshot_is_atomic_and_private_inside_project(self):
            directory = Path(".tel-test-work") / f"ledger-fixture-{secrets.token_hex(8)}"
            directory.mkdir(parents=True)
            try:
                with mock.patch.object(module, "RUN_EVIDENCE", directory):
                    write_run_evidence("fixture.json", self.ledger)
                self.assertEqual(self.ledger, json.loads((directory / "fixture.json").read_text()))
                self.assertEqual(0o600, (directory / "fixture.json").stat().st_mode & 0o777)
                self.assertFalse((directory / "fixture.json.writing").exists())
            finally:
                for path in directory.iterdir():
                    path.unlink()
                directory.rmdir()

        def test_source_drift_is_a_named_value_error(self):
            store = GitHubLedger("fixture")
            store.api = mock.Mock(return_value={"object": {"sha": "9" * 40}})
            with self.assertRaisesRegex(SourceDrift, "drifted from current main"):
                store.assert_current_source("1" * 40)
            self.assertTrue(issubclass(SourceDrift, ValueError))
            store.api = mock.Mock(return_value={"object": {"sha": "1" * 40}})
            store.assert_current_source("1" * 40)

        def drift_main(self, drifts, ledger=None):
            """main() with every network edge mocked; returns (exit, GITHUB_OUTPUT text, send mock)."""
            directory = Path(".tel-test-work")
            directory.mkdir(parents=True, exist_ok=True)
            output = directory / f"gh-output-{secrets.token_hex(8)}"
            output.write_text("", encoding="utf-8")
            self.store.assert_current_source.side_effect = drifts
            self.store.load.return_value = ledger
            try:
                with (
                    mock.patch.dict(os.environ, {
                        "TELEGRAM_BOT_TOKEN": "fixture-token", "TELEGRAM_CHAT_ID": "***",
                        "GITHUB_OUTPUT": str(output),
                    }),
                    mock.patch.object(module, "production_context", return_value=self.context),
                    mock.patch.object(module.CR, "paused_notice", return_value=False),
                    mock.patch.object(module, "load_pool", return_value=[]),
                    mock.patch.object(module, "manual_queue", return_value=()),
                    mock.patch.object(module, "GitHubLedger", return_value=self.store),
                    mock.patch.object(module, "read_native_chat", return_value=self.chat),
                    mock.patch.object(module, "reconcile_pending"),
                    mock.patch.object(module, "page_unready_apps", return_value=set()),
                    mock.patch.object(module, "held_apps", return_value=set()),
                    mock.patch.object(module, "choose_unpublished", return_value=self.item),
                    mock.patch.object(module, "_publish_item", return_value=self.response) as send,
                ):
                    code = main([])
                return code, output.read_text(encoding="utf-8"), send
            finally:
                output.unlink()

        def test_drift_at_startup_offers_one_redispatch_and_never_sends(self):
            # 2026-11-26 15:00Z run 45846726364: a hand push landed during the tests.
            code, output, send = self.drift_main([SourceDrift("publisher source drifted")])
            self.assertEqual(1, code)
            self.assertEqual("drift_retry=true\n", output)
            send.assert_not_called()
            self.store.save.assert_not_called()

        def test_drift_before_reservation_offers_one_redispatch(self):
            code, output, send = self.drift_main(
                [None, SourceDrift("publisher source drifted")], ledger=self.ledger,
            )
            self.assertEqual(1, code)
            self.assertEqual("drift_retry=true\n", output)
            send.assert_not_called()
            self.assertNotIn(self.context["slot"], self.ledger["intents"])
            self.store.save.assert_not_called()

        def test_drift_after_reservation_keeps_the_slot_and_offers_nothing(self):
            code, output, send = self.drift_main(
                [None, None, SourceDrift("publisher source drifted")], ledger=self.ledger,
            )
            self.assertEqual(1, code)
            self.assertEqual("", output)
            send.assert_not_called()
            self.assertEqual("not_sent", self.ledger["intents"][self.context["slot"]]["status"])

        def test_other_failures_offer_no_redispatch(self):
            code, output, send = self.drift_main([ValueError("checkout does not match")])
            self.assertEqual(1, code)
            self.assertEqual("", output)
            send.assert_not_called()
            self.assertFalse(offer_drift_retry(SourceDrift("x"), None, None))

        def test_nonproduction_main_cannot_send_even_with_credentials(self):
            with (
                mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "fixture-token", "TELEGRAM_CHAT_ID": "***"}, clear=True),
                mock.patch.object(module, "_publish_item") as send,
            ):
                self.assertEqual(1, main([]))
            send.assert_not_called()

    with (
        mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("self-test forbids network")),
        mock.patch("sys.stdout", new_callable=io.StringIO),
    ):
        result = unittest.TextTestRunner(verbosity=1, buffer=True).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(LedgerTests)
        )
    return 0 if result.wasSuccessful() else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="fixtures/mock only; never publish")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat:
        print("missing TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID", file=sys.stderr)
        return 1
    context = ledger = None
    try:
        context = production_context()
        if CR.paused_notice("telegram"):  # channel rotation holdout week: no Telegram main post, green
            return 0
        pool = load_pool()
        manual = manual_queue(pool)
        store = GitHubLedger(os.environ.get("GITHUB_TOKEN", ""))
        store.assert_current_source(context["source_sha"])
        native_chat = read_native_chat(tok, chat)
        ledger = store.load()
        if ledger is None:
            ledger = bootstrap_ledger(
                read_public_history(LEGACY_IDENTITIES),
                context["source_sha"], store.historical_source,
            )
            store.save(ledger)
        reconcile_pending(ledger, store)
        gaps = sorted(CURRENT_ROSTER_APP_IDS - {
            receipt["app_store_id"] for receipt in ledger["receipts"].values()
        })
        roster_size = len(CURRENT_ROSTER_APP_IDS)
        print(
            f"Telegram native coverage {roster_size - len(gaps)}/{roster_size}; "
            f"gaps={','.join(gaps)}"
        )
        unready = page_unready_apps({
            str(item.get("app") or "") for item in pool
            if item.get("source") == "publisher_intent_catalog"
        })
        if unready:
            print(
                f"Telegram page-ready gate: <{PAGE_READY_MIN_SCREENSHOTS} iPhone "
                f"screenshots, skipped until ready: {','.join(sorted(unready))}"
            )
        held = held_apps()
        if held:
            print(f"::warning::Telegram hold_apps, skipped until the coordinator lifts the hold: {','.join(sorted(held))}")
        unready = frozenset(unready) | frozenset(held)
        publish_once(pool, ledger, store, context, tok, native_chat, unready_apps=unready, manual=manual)
        return 0
    except (
        RequestError, ValueError, KeyError, TypeError, OSError,
        subprocess.CalledProcessError,
    ) as error:
        detail = str(error)
        for secret in (tok, chat, os.environ.get("GITHUB_TOKEN", "")):
            if secret:
                detail = detail.replace(secret, "[redacted]")
        print(f"Telegram post blocked/failed: {detail}", file=sys.stderr)
        try:
            offer_drift_retry(error, context, ledger)
        except OSError:
            print("::warning::could not offer the drift re-dispatch", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
