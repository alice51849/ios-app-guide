#!/usr/bin/env python3
"""每款 App 已證實的購買類型（買斷／一次解鎖／訂閱／免費／不知道）。

為什麼要有這支：指南站各種版型會依登錄檔的 ``purchase_model`` 寫
「Pay once」「No subscription」「一次買斷」「終生」「買い切り」這類價格字樣。
登錄檔是人填的；這些字樣必須有證據才能寫，否則就是不實價格字樣。

正本資料是 ``geo/data/verified_purchase_types.json``（已提交，指南站鏡像
``_engine/geo/data`` 也讀得到）。它由本機才有的三份資料重建：

1. ``support_network/monetization_cache.json``：App Store Connect 唯讀 GET
   （inAppPurchasesV2 的 inAppPurchaseType＋state、subscriptionGroups）。
   有核准的 NON_CONSUMABLE 而且沒有任何訂閱群組 → 一次解鎖。
2. ``shorts/store_prices.json``：商店售價；沒有內購、售價大於 0 → 付費下載。
3. ``data/<key>_full.json`` 的 en-US 商店描述：快照裡沒有的款，只有在商店
   文案自己寫明一次購買（one-time／one-off／lifetime／buy … once）而且沒有
   訂閱字樣時才算一次解鎖。

其餘一律「unknown」，各產生器對 unknown 與 subscription 的款不寫任何買斷字樣。

Play 側（審核員 11-29 18:xx 題一②；2.7 反方 11-29 必改）：本機用 Play API 唯讀
（``monetization.onetimeproducts.list``、``monetization.subscriptions.list``）讀回寫成
``reports/play/play_purchase_readback.json``（``ops/play_purchase_readback.py`` 產生），再跑
``--merge-play``：只在現有 json 各款加 ``play_type``／``play_evidence`` 與
``sources.play_readback_fetched``，不重算 iOS 類型、其他位元組一律不動。判定見 ``play_classify``：
有任何訂閱（含停用）＝subscription（即使另有一次性商品也不寫買斷）；沒訂閱且有 ACTIVE 的
buyOption、代號像解鎖（pro／premium／unlock／full／lifetime）＝one_time_unlock；其餘（0／0、
只有草稿／停用／租用、只有像小費點數的代號）＝unknown。讀回檔壞掉、鍵名對不上名冊、45 款
one_time_unlock 少一款沒有 play_type＝直接報錯、不寫檔。

**已知缺陷：不要跑 ``--build``**。現有 json 有手寫逐字證據，不是 build() 產的；用現有倉儲資料跑
``--build``，61 款中 16 款會變（捷運 paid_upfront→free、gbago paid_upfront→unknown、14 款證據被換），
會把正本洗壞。Play 欄只用 ``--merge-play``。

    python3 geo/purchase_types.py --merge-play  # 套 Play 讀回（只在 00_GrowthEngine）
    python3 geo/purchase_types.py --build   # 已知缺陷，見上；不要跑
    python3 geo/purchase_types.py           # 列出各類型款數
"""

from __future__ import annotations

import argparse
import json
import re
import time
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data" / "verified_purchase_types.json"
PLAY_READBACK = ROOT / "reports" / "play" / "play_purchase_readback.json"

ONE_TIME_UNLOCK = "one_time_unlock"
PAID_UPFRONT = "paid_upfront"
SUBSCRIPTION = "subscription"
FREE = "free"
UNKNOWN = "unknown"
TYPES = {ONE_TIME_UNLOCK, PAID_UPFRONT, SUBSCRIPTION, FREE, UNKNOWN}

# 版型裡會出現的買斷／無訂閱字樣（各語系）。非證實買斷款的頁面不得出現。
PURCHASE_CLAIM_RE = re.compile(
    r"pay once|paid once|one[- ]time (?:purchase|unlock|payment)|one-off purchase"
    r"|no subscription|without (?:a )?subscription|lifetime (?:pro|unlock|purchase)"
    r"|一次買斷|一次买断|買斷|买断|終生|终生|一次付費|一次付费|\u6c38\u4e45\u89e3\u9396|\u6c38\u4e45\u89e3\u9501"  # 偵測樣式：用 \u 逸出，避免被當成對外文案（見 tests/test_no_ownership_claims.py）
    r"|免訂閱|無訂閱|无订阅|不用訂閱|買い切り|サブスクなし|サブスク不要"
    r"|평생|일회성|구독\s?없",
    re.IGNORECASE,
)

_STORE_ONE_TIME = re.compile(
    r"one-time|one-off|lifetime|non-consumable|single purchase|pay once"
    r"|buy [\w ]{1,20} once|never a subscription|one purchase includes|no in-app purchases",
    re.IGNORECASE,
)
_STORE_SUBSCRIPTION_OFFER = re.compile(
    r"auto-renew|per month|per year|/month|/year|monthly subscription"
    r"|yearly subscription|annual subscription|weekly subscription"
    r"|subscription (?:plan|price|renews)",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def load() -> dict[str, dict[str, str]]:
    try:
        payload = json.loads(DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    apps = payload.get("apps") if isinstance(payload, dict) else None
    return apps if isinstance(apps, dict) else {}


def purchase_type(key: str) -> str:
    value = (load().get(key) or {}).get("type", UNKNOWN)
    return value if value in TYPES else UNKNOWN


def one_time_verified(key: str) -> bool:
    """有證據是一次購買（一次解鎖內購或付費下載）才回 True。"""
    return purchase_type(key) in {ONE_TIME_UNLOCK, PAID_UPFRONT}


def no_subscription_verified(key: str) -> bool:
    return purchase_type(key) in {ONE_TIME_UNLOCK, PAID_UPFRONT, FREE}


# 商店 en-US 描述自己寫明「沒有訂閱」的說法。一次解鎖（免費下載＋App 內購買）款
# 只有商店原文這樣寫，對外頁面才可以寫 no subscription（MoneyTag 等商店沒寫）。
_STORE_NO_SUBSCRIPTION = re.compile(
    r"\bno (?:in-app purchases, )?subscriptions?\b|without (?:a |any )?subscriptions?"
    r"|never a subscription|not a subscription|subscription-free"
    r"|no recurring (?:subscription|fees?|charges?|payments?)",
    re.IGNORECASE,
)


def store_states_no_subscription(key: str) -> bool:
    """商店 en-US 描述有寫明沒有訂閱才回 True（讀 data/<key>_full.json）。"""
    return bool(_STORE_NO_SUBSCRIPTION.search(_store_description(key)))


def is_purchase_claim(text: str) -> bool:
    return bool(PURCHASE_CLAIM_RE.search(str(text or "")))


def _store_description(key: str) -> str:
    path = ROOT / "data" / f"{key}_full.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    loc = data.get("en-US") if isinstance(data, dict) else None
    return str((loc or {}).get("description") or "")


def _en_price(prices: dict, key: str):
    entry = (prices.get(key) or {}).get("en") or {}
    return entry.get("price")


def classify(key: str, cache: dict, prices: dict, fetched: str) -> dict[str, str]:
    entry = cache.get(key)
    price = _en_price(prices, key)
    if isinstance(entry, dict):
        if entry.get("subscription"):
            return {"type": SUBSCRIPTION, "evidence": f"ASC 有訂閱群組或非一次性內購（{fetched}）"}
        if entry.get("unlock_iap"):
            products = ",".join(entry.get("products") or [])
            return {
                "type": ONE_TIME_UNLOCK,
                "evidence": f"ASC 核准 NON_CONSUMABLE（{products}）、0 個訂閱群組（{fetched}）",
            }
        if not entry.get("products"):
            if isinstance(price, (int, float)) and price > 0:
                return {"type": PAID_UPFRONT, "evidence": f"ASC 0 內購＋商店售價 USD {price}（{fetched}）"}
            if price == 0:
                return {"type": FREE, "evidence": f"ASC 0 內購＋商店免費（{fetched}）"}
        return {"type": UNKNOWN, "evidence": "ASC 快照內購資料無法判定"}
    desc = _store_description(key)
    if desc and _STORE_ONE_TIME.search(desc) and not _STORE_SUBSCRIPTION_OFFER.search(desc):
        if isinstance(price, (int, float)) and price > 0:
            return {"type": PAID_UPFRONT, "evidence": f"商店售價 USD {price}＋en-US 商店描述寫明一次購買"}
        return {"type": ONE_TIME_UNLOCK, "evidence": "en-US 商店描述寫明一次購買解鎖、無訂閱字樣"}
    return {"type": UNKNOWN, "evidence": "沒有 ASC 快照，商店描述也沒寫明一次購買"}


# Play 一次性商品代號像「解鎖」的字樣；只有這種才算一次解鎖。小費、點數等消耗型沒有欄位可分，
# 代號不含這些字樣的一律 unknown（寧可不寫買斷）。
_PLAY_UNLOCK_ID = re.compile(r"(?<![a-z])(?:pro|full)(?![a-z])|premium|unlock|lifetime", re.IGNORECASE)


def _require_list(entry: dict, field: str) -> list:
    value = entry.get(field)
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise ValueError(f"讀回欄位 {field} 不是物件陣列")
    return value


def play_classify(entry: dict) -> dict[str, str]:
    """Play API 唯讀讀回一款 → play_type／play_evidence。

    讀回格式照 API 原樣（精簡欄位）：``oneTimeProducts[]``（``productId``、``purchaseOptions[]``
    各有 ``state`` 與 ``buyOption`` 或 ``rentOption``）、``subscriptions[]``（``productId``、
    ``basePlans[]`` 各有 ``state``）。``no_play_package: true``＝名冊沒有 Play 套件。
    規則：任何訂閱（含停用；封存的 API 預設不回）＝subscription；否則只數 state=ACTIVE 且有 buyOption 的商品，
    其中有代號像解鎖的＝one_time_unlock；其餘一律 unknown（Play 付費下載款讀回也是 0／0）。
    結構不對直接 ValueError（不吞）。
    """
    if not isinstance(entry, dict):
        raise ValueError("讀回款不是物件")
    fetched = entry.get("fetched")
    if not isinstance(fetched, str) or not fetched:
        raise ValueError("讀回款缺 fetched")
    if entry.get("no_play_package") is True:
        return {"play_type": UNKNOWN, "play_evidence": f"名冊沒有 Play 套件，未讀（{fetched}）"}
    products = _require_list(entry, "oneTimeProducts")
    subs = _require_list(entry, "subscriptions")
    if subs:
        ids = ",".join(str(s.get("productId", "?")) for s in subs)
        return {"play_type": SUBSCRIPTION, "play_evidence": f"Play API 有訂閱（{ids}）（{fetched}）"}
    active_buy = []
    for product in products:
        options = _require_list(product, "purchaseOptions")
        if any(o.get("state") == "ACTIVE" and isinstance(o.get("buyOption"), dict) for o in options):
            active_buy.append(str(product.get("productId", "")))
    unlock = [pid for pid in active_buy if pid and _PLAY_UNLOCK_ID.search(pid)]
    if unlock:
        return {
            "play_type": ONE_TIME_UNLOCK,
            "play_evidence": f"Play API 有效買斷商品（{','.join(unlock)}）、0 個訂閱（{fetched}）",
        }
    if active_buy:
        return {
            "play_type": UNKNOWN,
            "play_evidence": f"Play API 有效買斷商品代號不像解鎖（{','.join(active_buy)}）、0 個訂閱（{fetched}）",
        }
    return {
        "play_type": UNKNOWN,
        "play_evidence": f"Play API 0 個有效買斷商品、0 個訂閱，付費下載與否未讀（{fetched}）",
    }


def _dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def read_readback(path: Path = PLAY_READBACK) -> dict:
    """讀 Play 讀回檔；不存在或不是合法 JSON 直接報錯（不回空字典）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"找不到 Play 讀回檔 {path}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Play 讀回檔不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("apps"), dict):
        raise ValueError("Play 讀回檔缺 apps 物件")
    if not isinstance(payload.get("fetched"), str) or not payload["fetched"]:
        raise ValueError("Play 讀回檔缺 fetched")
    return payload


def merge_play(current_text: str, readback: dict) -> str:
    """把 Play 讀回套進現有 json 文字；只加／換 play_type、play_evidence、sources.play_readback_fetched。"""
    current = json.loads(current_text)
    if _dump(current) != current_text:
        raise ValueError("現有 verified_purchase_types.json 不是標準格式（indent=1、sort_keys），重寫會動到其他位元組，停")
    apps = current.get("apps")
    if not isinstance(apps, dict):
        raise ValueError("現有 json 缺 apps")
    rb_apps = readback.get("apps") or {}
    unknown_keys = sorted(set(rb_apps) - set(apps))
    if unknown_keys:
        raise ValueError(f"讀回鍵名對不上名冊（套件名或 revenue_os 鍵？）：{','.join(unknown_keys)}")
    for key in sorted(rb_apps):
        try:
            apps[key].update(play_classify(rb_apps[key]))
        except ValueError as exc:
            raise ValueError(f"{key}：{exc}") from exc
    missing = sorted(k for k, v in apps.items() if v.get("type") == ONE_TIME_UNLOCK and "play_type" not in v)
    if missing:
        raise ValueError(f"one_time_unlock 款沒有 play_type（共 {len(missing)} 款）：{','.join(missing)}")
    current.setdefault("sources", {})["play_readback_fetched"] = readback["fetched"]
    return _dump(current)


def _keep_play(apps: dict, previous: dict) -> None:
    for key, value in apps.items():
        old = (previous or {}).get(key) or {}
        for field in ("play_type", "play_evidence"):
            if field in old:
                value[field] = old[field]


def build() -> dict:
    import sys

    sys.path.insert(0, str(ROOT / "social"))
    from videogen.registry import APPSTORE  # noqa: E402

    monet = json.loads((ROOT / "support_network" / "monetization_cache.json").read_text(encoding="utf-8"))
    prices = json.loads((ROOT / "shorts" / "store_prices.json").read_text(encoding="utf-8")).get("prices", {})
    fetched = time.strftime("%Y-%m-%d", time.gmtime(float(monet.get("fetched_at") or 0)))
    cache = monet.get("apps") or {}
    apps = {key: classify(key, cache, prices, fetched) for key in sorted(APPSTORE)}
    previous = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {}
    _keep_play(apps, previous.get("apps") or {})
    return {
        "_doc": "由 geo/purchase_types.py --build 產生；只有 one_time_unlock／paid_upfront 可寫買斷字樣",
        "sources": {
            "monetization_cache_fetched": fetched,
            "store_prices_fetched": json.loads(
                (ROOT / "shorts" / "store_prices.json").read_text(encoding="utf-8")
            ).get("fetched", ""),
            "play_readback_fetched": (previous.get("sources") or {}).get("play_readback_fetched", ""),
        },
        "apps": apps,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true", help="已知缺陷：會洗掉手寫證據，不要跑")
    parser.add_argument("--merge-play", action="store_true", help="只把 Play 讀回套成 play_type／play_evidence")
    parser.add_argument("--readback", type=Path, default=PLAY_READBACK)
    args = parser.parse_args()
    if args.merge_play:
        try:
            text = merge_play(DATA.read_text(encoding="utf-8"), read_readback(args.readback))
        except ValueError as exc:
            raise SystemExit(f"停：{exc}（未寫檔）")
        DATA.write_text(text, encoding="utf-8")
        load.cache_clear()
    elif args.build:
        payload = build()
        DATA.write_text(_dump(payload), encoding="utf-8")
        load.cache_clear()
    counts: dict[str, int] = {}
    play: dict[str, int] = {}
    for value in load().values():
        counts[value.get("type", UNKNOWN)] = counts.get(value.get("type", UNKNOWN), 0) + 1
        if "play_type" in value:
            play[value["play_type"]] = play.get(value["play_type"], 0) + 1
    print(json.dumps({"ios": counts, "play": play} if play else counts, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
