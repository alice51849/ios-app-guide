#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""市場可用性單一權威:哪些 locale 根本沒有可驗證的可購買 App Store 頁面。

## 為什麼需要這一份

`app_store_storefronts.REQUIRED_LOCALE_STOREFRONTS` 的註解寫得很對:

    Routing is separate from availability/price evidence. A missing lookup may
    not silently move Bangladesh readers to India or a countryless URL.

意圖正確 —— 不可以把孟加拉讀者悄悄送去別的市場。問題出在它挑的目的地:
`bn-BD` 被對應到 `bd`,而 **Apple 在孟加拉沒有 Apple Media Services**。
結果 `/bd/` 連結會 301 到 **`/us/`**,正是那段註解想避免的事,而且更糟——
使用者看到的是美國商店的幣值與可用性。

## 一手證據(2026-09-12 實測,全部可重跑)

1. **Apple 官方可用性頁**(`https://support.apple.com/en-us/118205`):
   以 `<h3>` 列出 **174 個**國家/地區,**沒有 Bangladesh**。
   同區域的 India、Pakistan、Nepal、Sri Lanka、Bhutan、Myanmar 全部在列;
   B 開頭依序是 Bahamas、Bahrain、Barbados、Belarus…,Bangladesh 該在
   Bahrain 與 Barbados 之間卻不存在。
2. **iTunes lookup,47 個 live app id,`country=BD`**:HTTP 200,`resultCount=0/47`;
   同一批在 `IN`、`US` 都是 47/47。
3. **第三方廣泛可得 App**(WhatsApp / Gmail / Messenger)`country=BD`:0/3;`IN`:3/3。
   → 不是「我們的 App 沒在 BD 上架」,是整個目錄都取不到。
4. **iTunes search `term=whatsapp&country=BD`**:`resultCount=0`;`IN`:3。
5. **無效代碼對照**:`country=XX` 回 **HTTP 400**,而 `BD` 回 **HTTP 200**。
   → `BD` 在語法上被接受,語意上沒有目錄;不是「lookup 不支援這個參數」。
6. **Web storefront**:`https://apps.apple.com/bd/` → 301 → `https://apps.apple.com/us/iphone/today`;
   `https://apps.apple.com/bd/app/id…` → 301 → `https://apps.apple.com/us/app/…`。
   對照 `https://apps.apple.com/in/` → 301 → `/in/iphone/today`(留在原市場)。

## 三種狀態必須分開,不可混為一談

- `MARKET_NOT_IN_APPLE_MEDIA_SERVICES` —— Apple 官方清單沒有這個國家/地區。
- `MARKET_APP_NOT_SOLD` —— 國家在清單上,但這支 App 沒在那裡販售。
- `LOOKUP_UNSUPPORTED` —— 端點不接受該參數(例如回 400)。
`bn-BD` 屬第一種:證據 1 與 6 指向國家層級不存在,證據 3 排除了 App 層級解釋,
證據 5 排除了參數層級解釋。

## 決策

`bn-BD` 一律 `MARKET_UNAVAILABLE_OR_UNVERIFIED`,**App Store URL 為 None**。

硬性禁止(寫死在程式與測試裡):
- **不得**導向 US;**不得**導向 India;**不得**硬編任何替代國家。
- **不得**使用 countryless URL:它從本地實測也是 301 到 `/us/`,而且那是依請求端
  IP 的地理導流 —— 我們沒有任何 Apple 一手文件能證明孟加拉使用者點下去會到正確的
  地方。證據不足就是 `UNVERIFIED`,不是「應該沒問題」。
- **不得**刪內容:47 支 App 的 bn-BD 頁面、全部 50 個 locale 的覆蓋都照留。
  受影響的只有 CTA 連結、價格 facts 與發佈分母。

## Consumer 契約

- Publisher、API、alternatives、decision、visuals 與其他 loader 的 null URL
  必須伴隨 `market_availability` 的精確 state/reason/evidence；缺欄、假原因、
  非布林旗標及其他 locale 的 null 均拒絕。
- 不可用缺少 URL 推斷「沒有 App」：保留 47 支內容與完整 50 locale，
  分發格為 N/A、publishable=false、facts_allowed=false、outbox_count=0。
- `localized_app_store_url` 等低階路由解析不是市場可用性證據；
  發佈 consumer 必須先驗此契約，不能自行補 US、IN 或無國別 URL。
- 原生 App Store 商業控制與 facts 關閉；網站工具、內容導覽、MCP／Skill
  安裝等非 App Store 功能保留。最後由 gen_market_availability 與歸因
  audit 封住舊頁殘留，不能用清理程序代替 loader 的 fail-closed 驗證。
"""
from __future__ import annotations

from typing import Final
import html
import json

MARKET_UNAVAILABLE_OR_UNVERIFIED: Final = "MARKET_UNAVAILABLE_OR_UNVERIFIED"
MARKET_AVAILABLE: Final = "MARKET_AVAILABLE"

REASON_NOT_IN_APPLE_MEDIA_SERVICES: Final = "MARKET_NOT_IN_APPLE_MEDIA_SERVICES"
REASON_APP_NOT_SOLD: Final = "MARKET_APP_NOT_SOLD"
REASON_LOOKUP_UNSUPPORTED: Final = "LOOKUP_UNSUPPORTED"

#: locale -> (state, reason, 證據摘要)。只放**有一手證據**的項目。
UNAVAILABLE_MARKETS: Final[dict[str, dict[str, str]]] = {
    "bn-BD": {
        "state": MARKET_UNAVAILABLE_OR_UNVERIFIED,
        "reason": REASON_NOT_IN_APPLE_MEDIA_SERVICES,
        "country": "BD",
        "observed_at": "2026-09-12",
        "evidence": (
            "Apple 官方可用性頁 support.apple.com/en-us/118205 的 174 個國家/地區"
            "沒有 Bangladesh(India/Pakistan/Nepal/Sri Lanka/Bhutan/Myanmar 皆在列);"
            "iTunes lookup country=BD 對 47 個 live id 回 HTTP 200 / resultCount=0,"
            "對 WhatsApp/Gmail/Messenger 同樣 0;search country=BD resultCount=0;"
            "無效代碼 XX 回 HTTP 400 而 BD 回 200,排除參數不支援;"
            "apps.apple.com/bd/ 與 /bd/app/id… 皆 301 到 /us/。"
        ),
    },
}

UNAVAILABLE_APP_MARKETS: Final = {
    "zh-Hans": frozenset({
        "6775773117",
    }),
}
#: 2026-09-12 共同查詢(當時查無 6778748533 與另外三款)。6778748533 已於 2026-12-13、
#: 6787193643 已於 2026-12-21、6778269699 與 6776958488 已於 2026-12-25 依
#: APP_MARKET_LOOKUP_RECHECKS 移出名單;這筆是當時不可售的一手紀錄,也是復原舊隔離痕跡時
#: 逐字比對的依據,原樣保留(值一改,尚未復原的 market_availability 紀錄就全部失配)。
APP_MARKET_LOOKUP_EVIDENCE: Final = {
    "source_url": (
        "https://itunes.apple.com/lookup?"
        "id=6791658210,6778748533,6778269699,6776958488,6787193643"
        "&country=cn&entity=software"
    ),
    "observed_at": "2026-09-12",
    "country": "CN",
    "lookup_app_results": 0,
    "lookup_control_app_id": "6791658210",
    "lookup_control_results": 1,
    "response_sha256": "2ce68ecb1c48c973a91f0308994315ac779c5a76d8c97d281eb20e7e97a035db",
}
#: 之後才觀察到的例外各自保留自己的一手證據；舊四款的證據不改，避免既有頁面 churn。
APP_MARKET_LOOKUP_EVIDENCE_BY_APP: Final = {
    # Lumi注音星球 Pro:2026-11-11 同批查詢(含舊四款與控制商品)只回控制商品 1 筆。
    "6775773117": {
        "source_url": (
            "https://itunes.apple.com/lookup?"
            "id=6791658210,6778748533,6778269699,6776958488,6787193643,6775773117"
            "&country=cn&entity=software"
        ),
        "observed_at": "2026-11-11",
        "country": "CN",
        "lookup_app_results": 0,
        "lookup_control_app_id": "6791658210",
        "lookup_control_results": 1,
        "response_sha256": "b7b0e4b47a45c55db79c96a129e9f4b38b99b1214afde2078f894f4c41a9fb3f",
    },
}
#: 名單異動的複查紀錄(只記錄、不寫進已發佈頁面)。每筆都是同一網址連查 3 次。
#: 停損:6778748533 之後若 country=cn 連續 12 小時查無(查核列在 reports/yi30/
#: critical_calendar.md,統籌四輪連續 4 輪每輪連查 3 次皆 0),套用 GE 的
#: reports/geo_cn_lumiletters_1213/rollback_ge.patch 與 rollback_guide.patch(名單、
#: 同步契約、復原步驟、測試釘值一起還原;只改名單會讓同步契約與測試變紅),並在同一個
#: 指南站提交裡跑 `python3 _engine/geo/gen_market_availability.py --pages .`(不加
#: --reinstate),否則 Telegram/Threads 的 load_pool 會因殘留紀錄失敗。
#: 復原:REMOVED_NOW_SOLD 列(要有 locale、storefront、連查 ≥3 次全查得到)由
#: reinstated_app_markets() 交給 gen_market_availability.py --reinstate(geo-daily
#: Materialize 第一步)把舊隔離痕跡改回可售;名單裡的格不會被復原。
APP_MARKET_LOOKUP_RECHECKS: Final = (
    {
        # Lumi Letters Lite:2026-12-12 06:53 起快照查得到;移出名單。
        "app_store_id": "6778748533",
        "decision": "REMOVED_NOW_SOLD",
        "source_url": "https://itunes.apple.com/lookup?id=6778748533&country=cn",
        "observed_at": "2026-12-13",
        "country": "CN",
        "lookup_results": (1, 1, 1),
        "response_sha256": "d26d123ba29d86b2e86b340fccfad859e72eebe7307143449f460327a50501b4",
        "locale": "zh-Hans",
        "storefront": "cn",
        "storefront_redirect": (
            "https://apps.apple.com/cn/app/lumi-letters-lite-abc-kids/id6778748533"
        ),
        "rollback": "country=cn 連續 12 小時查無就套用回退補丁（rollback_ge.patch＋rollback_guide.patch），同一提交跑 gen_market_availability.py --pages .",
    },
    {
        # Trip Planet:2026-12-19 1.0.11 版起 country=cn 查得到(cn 頁 301 到在售頁);移出名單。
        # 12-13 那筆 STILL_NOT_SOLD 是當時的一手紀錄,原樣保留。
        "app_store_id": "6787193643",
        "decision": "REMOVED_NOW_SOLD",
        "source_url": "https://itunes.apple.com/lookup?id=6787193643&country=cn",
        "observed_at": "2026-12-21",
        "country": "CN",
        "lookup_results": (1, 1, 1),
        "response_sha256": "89ace6d6a18d678dbccd567604cd672ee6eb284ce52fbb16a255109d6c8bb988",
        "locale": "zh-Hans",
        "storefront": "cn",
        "storefront_redirect": (
            "https://apps.apple.com/cn/app/trip-planet-%E4%BA%B2%E5%AD%90%E6%97%85%E8%A1%8C%E6%B8%B8%E6%88%8F/id6787193643"
        ),
        "rollback": "country=cn 連續 12 小時查無就回退：指南站純 git revert 本次提交（不再跑 gen_market_availability.py --pages .，不帶 --path 會連帶改到其他款頁面）；GE 只還原 geo/ 的 market_availability.py、同步契約與測試釘值（不 revert 整個提交，以免刪掉 reports/ 查詢證據）。",
    },
    {
        # Lumi 數學星球:2026-12-21 05:48Z 仍查無,2026-12-25 連查 3 次都查得到(cn 頁 301 到在售頁);移出名單。
        # 12-13 那筆 STILL_NOT_SOLD 是當時的一手紀錄,原樣保留。
        "app_store_id": "6778269699",
        "decision": "REMOVED_NOW_SOLD",
        "source_url": "https://itunes.apple.com/lookup?id=6778269699&country=cn",
        "observed_at": "2026-12-25",
        "country": "CN",
        "lookup_results": (1, 1, 1),
        "response_sha256": "b8a6b5cf9036f63d3342e7b776808e28d7a4f56945c3e08003eafaa70f922576",
        "locale": "zh-Hans",
        "storefront": "cn",
        "storefront_redirect": (
            "https://apps.apple.com/cn/app/lumi-math-planet-explorer/id6778269699"
        ),
        "rollback": "country=cn 連續 12 小時查無就回退：指南站純 git revert 本次提交（不再跑 gen_market_availability.py --pages .，不帶 --path 會連帶改到其他款頁面）；GE 只還原 geo/ 的 market_availability.py、同步契約與測試釘值（不 revert 整個提交，以免刪掉 reports/ 查詢證據）。兩款同一次移出：只有一款再查無時不 revert，把該款加回 UNAVAILABLE_APP_MARKETS，同步契約與測試一起改，指南站跑 gen_market_availability.py --pages . 並用 --path 限定該款頁面；revert 撞到之後的自動產頁提交時，產出檔取主線版再照這個單款做法重跑。",
    },
    {
        # Lumi 數學星球 Pro:2026-12-21 05:48Z 仍查無,2026-12-25 連查 3 次都查得到(cn 頁 301 到在售頁);移出名單。
        # 12-13 那筆 STILL_NOT_SOLD 是當時的一手紀錄,原樣保留。
        "app_store_id": "6776958488",
        "decision": "REMOVED_NOW_SOLD",
        "source_url": "https://itunes.apple.com/lookup?id=6776958488&country=cn",
        "observed_at": "2026-12-25",
        "country": "CN",
        "lookup_results": (1, 1, 1),
        "response_sha256": "c1a172915e939a213d1f8d3b186ff4bf21a4a7d936a80386ed38a6f22913f9d6",
        "locale": "zh-Hans",
        "storefront": "cn",
        "storefront_redirect": (
            "https://apps.apple.com/cn/app/lumi-%E6%95%B0%E5%AD%A6%E6%98%9F%E7%90%83-%E5%84%BF%E7%AB%A5%E6%95%B0%E5%AD%97/id6776958488"
        ),
        "rollback": "country=cn 連續 12 小時查無就回退：指南站純 git revert 本次提交（不再跑 gen_market_availability.py --pages .，不帶 --path 會連帶改到其他款頁面）；GE 只還原 geo/ 的 market_availability.py、同步契約與測試釘值（不 revert 整個提交，以免刪掉 reports/ 查詢證據）。兩款同一次移出：只有一款再查無時不 revert，把該款加回 UNAVAILABLE_APP_MARKETS，同步契約與測試一起改，指南站跑 gen_market_availability.py --pages . 並用 --path 限定該款頁面；revert 撞到之後的自動產頁提交時，產出檔取主線版再照這個單款做法重跑。",
    },
    *(
        {
            # 12-13 當天四款都仍被擋;之後只剩 6775773117(Lumi 注音星球 Pro)在名單裡,
            # 由它當測試裡的「中國不可售」範例。
            "app_store_id": app_id,
            "decision": "STILL_NOT_SOLD",
            "source_url": f"https://itunes.apple.com/lookup?id={app_id}&country=cn",
            "observed_at": "2026-12-13",
            "country": "CN",
            "lookup_results": (0, 0, 0),
            "response_sha256": (
                "7f5ce663b726607eae2fde2a6dc438052ac0d1681e636de7cc3377c0bb77e047"
            ),
        }
        for app_id in ("6778269699", "6776958488", "6787193643", "6775773117")
    ),
)


def reinstated_app_markets() -> dict[str, frozenset[str]]:
    """移出名單且有複查證據的 locale × App(只有這些格的舊隔離痕跡可以復原)。

    條件全部要成立:複查紀錄 decision=REMOVED_NOW_SOLD、連查至少 3 次且每次都查得到、
    記錄了 locale 與 storefront,而且現在不在不可售名單裡。依停損加回名單後
    ``is_unavailable`` 為真,這裡自動不再回傳,頁面照舊由 enforce_html 隔離。
    """
    result: dict[str, set[str]] = {}
    for row in APP_MARKET_LOOKUP_RECHECKS:
        results = tuple(row.get("lookup_results", ()))
        locale, app_id = row.get("locale"), str(row.get("app_store_id", ""))
        if (
            row.get("decision") != "REMOVED_NOW_SOLD"
            or len(results) < 3
            or not all(isinstance(count, int) and count > 0 for count in results)
            or not isinstance(locale, str)
            or locale in UNAVAILABLE_MARKETS
            or not row.get("storefront")
            or not app_id.isdigit()
            or is_unavailable(locale, app_id)
        ):
            continue
        result.setdefault(locale, set()).add(app_id)
    return {locale: frozenset(ids) for locale, ids in result.items()}


def reinstated_storefront(locale: str, app_id) -> str | None:
    """復原格該用的商店區碼;不是復原格就回 ``None``。"""
    if str(app_id) not in reinstated_app_markets().get(locale, frozenset()):
        return None
    for row in APP_MARKET_LOOKUP_RECHECKS:
        if row.get("locale") == locale and str(row.get("app_store_id")) == str(app_id):
            return str(row["storefront"])
    return None


def withdrawn_app_record(app_id) -> dict[str, object]:
    """App 還在名單時 ``record_fields`` 會寫進頁面的那筆 market_availability(逐字相同)。"""
    return {
        "state": MARKET_UNAVAILABLE_OR_UNVERIFIED,
        "reason": REASON_APP_NOT_SOLD,
        "evidence": app_market_evidence(app_id),
        "value": "N/A",
        "content_retained": True,
        "publishable": False,
        "facts_allowed": False,
        "outbox_count": 0,
    }


def app_market_evidence(app_id) -> dict[str, object]:
    """App 層級例外的證據;未另列者沿用 2026-09-12 的共同查詢。"""
    base = APP_MARKET_LOOKUP_EVIDENCE_BY_APP.get(str(app_id), APP_MARKET_LOOKUP_EVIDENCE)
    return {**base, "app_store_id": str(app_id)}

#: 這些形式永遠不得用來代替缺少的市場連結。
FORBIDDEN_SUBSTITUTIONS: Final = ("us", "in", "countryless")


class MarketUnavailable(ValueError):
    """試圖為沒有可驗證市場的 locale 產生 App Store 連結。"""


def market_state(locale: str, app_id: str | None = None) -> str:
    return MARKET_UNAVAILABLE_OR_UNVERIFIED if is_unavailable(locale, app_id) else MARKET_AVAILABLE


def is_unavailable(locale: str, app_id: str | None = None) -> bool:
    return isinstance(locale, str) and (
        locale in UNAVAILABLE_MARKETS
        or str(app_id) in UNAVAILABLE_APP_MARKETS.get(locale, ())
    )


def unavailable_reason(locale: str, app_id: str | None = None) -> str | None:
    entry = UNAVAILABLE_MARKETS.get(locale)
    if entry:
        return entry["reason"]
    return REASON_APP_NOT_SOLD if is_unavailable(locale, app_id) else None


def market_evidence(locale: str) -> dict[str, str] | None:
    entry = UNAVAILABLE_MARKETS.get(locale)
    return dict(entry) if entry else None


def canonical_app_store_url_for(app_id: str, locale: str, storefront: str | None) -> str | None:
    """該 locale 的公開 canonical App Store URL;沒有可驗證市場就回 ``None``。

    ``storefront`` 由呼叫端從權威對照表傳入(``None`` 代表沒有宣告)。
    回傳 ``None`` **不是**錯誤,而是唯一誠實的答案:這個市場沒有可購買的頁面可指。
    呼叫端必須把它渲染成不可點的 ``MARKET_UNAVAILABLE_OR_UNVERIFIED`` 狀態,
    **不得**改用 US、India 或 countryless 連結補位。
    """
    if is_unavailable(locale, app_id):
        return None
    if not storefront:
        return None
    return f"https://apps.apple.com/{storefront}/app/id{app_id}"


def cta_for(app_id: str, locale: str, storefront: str | None) -> dict[str, object]:
    """發佈端該用的 CTA 決策。``url`` 為 ``None`` 時不可渲染任何連結。"""
    url = canonical_app_store_url_for(app_id, locale, storefront)
    if url is None:
        return {
            "app_id": app_id,
            "locale": locale,
            "url": None,
            "state": MARKET_UNAVAILABLE_OR_UNVERIFIED,
            "reason": unavailable_reason(locale, app_id) or REASON_LOOKUP_UNSUPPORTED,
            "renderable_link": False,
        }
    return {
        "app_id": app_id,
        "locale": locale,
        "url": url,
        "state": MARKET_AVAILABLE,
        "reason": None,
        "renderable_link": True,
    }


def distribution_cell(app_id: str, locale: str, storefront: str | None) -> dict[str, object]:
    """locale × app 的分發格子。內容照留,只有可發佈性被標記。"""
    decision = cta_for(app_id, locale, storefront)
    blocked = decision["url"] is None
    return {
        "app_id": app_id,
        "locale": locale,
        "content_retained": True,          # 內容永遠保留,不因市場問題刪頁
        "publishable": not blocked,
        "value": "N/A" if blocked else "OK",
        "blocked_reason": decision["reason"] if blocked else None,
        "facts_allowed": not blocked,      # 沒有可驗證市場就不得顯示價格 facts
    }


def publishable_locales(locales) -> list[str]:
    """發佈分母只算有可驗證市場的 locale;其餘照樣保有內容。"""
    return [locale for locale in locales if not is_unavailable(locale)]


def record_fields(locale: str, app_id: str | None = None) -> dict[str, object]:
    if not is_unavailable(locale, app_id):
        return {}
    if locale not in UNAVAILABLE_MARKETS:
        return {"market_availability": withdrawn_app_record(app_id)}
    evidence = market_evidence(locale)
    return {
        "market_availability": {
            "state": MARKET_UNAVAILABLE_OR_UNVERIFIED,
            "reason": unavailable_reason(locale),
            "evidence": {
                "source_url": "https://support.apple.com/en-us/118205",
                "observed_at": evidence["observed_at"],
                "country": evidence["country"],
                "apple_media_services_markets": 174,
                "country_listed": False,
                "lookup_app_results": 0,
                "lookup_control_results": 0,
                "redirect_market": "US",
            },
            "value": "N/A",
            "content_retained": True,
            "publishable": False,
            "facts_allowed": False,
            "outbox_count": 0,
        }
    }


def validate_record(record, *, url_fields=("canonical_app_store_url", "app_store_url")) -> bool:
    """Null is a verified market decision, never a missing-field fallback."""
    locale = record.get("locale")
    app_id = record.get("app_store_id", record.get("app_id"))
    if is_unavailable(locale, app_id):
        actual = json.dumps(record.get("market_availability"), sort_keys=True)
        expected = json.dumps(record_fields(locale, app_id)["market_availability"], sort_keys=True)
        if actual != expected:
            raise ValueError(f"Missing or invalid market state/reason/evidence: {locale}")
        if any(field not in record or record[field] is not None for field in url_fields):
            raise ValueError(f"Unavailable market must have null App Store URLs: {locale}")
        return False
    if record.get("market_availability"):
        raise ValueError(f"Unverified market exception: {locale}")
    if any(not isinstance(record.get(field), str) or not record[field].strip() for field in url_fields):
        raise ValueError(f"Available market requires App Store URLs: {locale}")
    return True


#: App 層級不可售(MARKET_APP_NOT_SOLD)時頁面上的說明文字;復原時用來辨認逐字相同的舊說明。
APP_NOT_SOLD_NOTES: Final = {
    "zh-Hans": (
        "Apple 中国大陆商店的公开查询未返回此 App，暂时无法确认可下载状态。"
        "这里保留产品介绍，不提供跨区下载链接。"
    ),
}


def note(locale: str, name: str | None = None, app_id: str | None = None) -> str:
    if not is_unavailable(locale, app_id):
        raise ValueError(f"Market is available: {locale}")
    if locale in APP_NOT_SOLD_NOTES:
        return APP_NOT_SOLD_NOTES[locale]
    subject = f"{name}-এর" if name else "অ্যাপের"
    return (
        f"Apple App Store এখনো বাংলাদেশে চালু হয়নি, তাই এখান থেকে {subject} "
        "সরাসরি ডাউনলোড লিঙ্ক দেওয়া সম্ভব নয়। "
        "অ্যাপটির সব তথ্য নিচে বাংলায় দেওয়া আছে।"
    )


def note_html(locale: str, name: str | None = None, app_id: str | None = None) -> str:
    evidence = record_fields(locale, app_id)["market_availability"]["evidence"]
    return (
        f'<p class="market-availability" data-market-state="{market_state(locale, app_id)}" '
        f'data-market-reason="{unavailable_reason(locale, app_id)}" '
        f'data-market-evidence="{html.escape(evidence["source_url"], quote=True)}">'
        f"{html.escape(note(locale, name, app_id))}</p>"
    )


def locale_from_path(path) -> str | None:
    parts = str(path).replace("\\", "/").split("/")
    for part in parts:
        for locale in {*UNAVAILABLE_MARKETS, *UNAVAILABLE_APP_MARKETS}:
            if part == locale or part.startswith(locale + "."):
                return locale
    return None


def add_schema_contract(schema, *, url_fields=("canonical_app_store_url", "app_store_url")):
    """Keep the available-market schema strict while describing nullable cells."""
    properties = schema["properties"]
    properties["market_availability"] = {
        "enum": [
            *[record_fields(locale)["market_availability"] for locale in UNAVAILABLE_MARKETS],
            *[
                record_fields(locale, app_id)["market_availability"]
                for locale, app_ids in UNAVAILABLE_APP_MARKETS.items()
                for app_id in sorted(app_ids)
            ],
        ]
    }
    unavailable_conditions = [{
        "properties": {"locale": {"enum": list(UNAVAILABLE_MARKETS)}},
        "required": ["locale"],
    }]
    if "app_store_id" in properties:
        unavailable_conditions.extend({
            "properties": {
                "locale": {"const": locale},
                "app_store_id": {"enum": sorted(app_ids)},
            },
            "required": ["locale", "app_store_id"],
        } for locale, app_ids in UNAVAILABLE_APP_MARKETS.items())
    for field in url_fields:
        previous = properties[field]
        properties[field] = {"anyOf": [previous, {"type": "null"}]}
    schema.setdefault("allOf", []).append({
        "if": {"anyOf": unavailable_conditions},
        "then": {
            "required": ["market_availability", *url_fields],
            "properties": {field: {"type": "null"} for field in url_fields},
        },
        "else": {
            "not": {"required": ["market_availability"]},
            "properties": {field: {"type": "string", "minLength": 1} for field in url_fields},
        },
    })
    return schema
