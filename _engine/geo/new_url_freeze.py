#!/usr/bin/env python3
"""指南站「停新增網址」守門（審核員 K1 11-23 定案）。

開關＝``geo/data/new_url_freeze.json`` 的 ``freeze_new_urls``（單一旗標；檔案缺漏
時視為開啟，照 K1 定案 fail closed）。開啟時：

* 既有網站上沒有的新頁（站台目錄 ``GEO_PAGES`` 的 git HEAD 沒追蹤的 ``*.html`` 與
  ``sitemap*.xml``）一律移除，不上線；既有頁照常重產、不受影響。
* 網站地圖只保留 HEAD 版網站地圖已有的 ``<loc>``；新增的 ``<url>``／``<sitemap>``
  條目剝除。
* 旗標檔有 ``sitemap_baseline``（固定清單檔名，與旗標同目錄；審核員 01-02 19:3x）時，
  網址改比這份清單、不比 HEAD：清單外又不在例外內的 ``<loc>`` 即使已進 HEAD 也剝除；
  清單內的網址可回到網站地圖、其頁不刪。清單讀不到＝報錯（fail closed）。
* 唯一例外：上架 14 天內新款的 App 頁，只限寫死語系 ``en-US``、``en-GB``、
  ``en-AU``（``<語系>/<key>.html``）。新款判定沿用 ``agent/rank_snapshot.new_apps``
  （指南站沒有 agent/ 時用同規則讀 ``geo/data/launch_blitz_apps.json``）。

被擋的新網址數印一行到 stdout，並累計到 json 計數檔（``GEO_NEW_URL_FREEZE_LOG``，
預設 ``$GEO_REPORTS/new_url_freeze.json``），供 K1 ③ 名額轉移讀。

接線：``gen_link_hubs.py``（所有頁面產生器之後、連結圖與網站地圖封閉之前）與
``gen_sitemap_lastmod.py``（最後一次實體化之後、發布前稽核之前）的 main 開頭各呼叫
一次 ``enforce``，冪等（後備）。

源頭擋（審核員退回 11-23 必改）：``aeo_answers.py``、``aeo_pages.py`` 寫新頁前（目標檔
不存在）呼叫 ``allow_new_page``（＝``allow_new_url``，站台非儲存庫根目錄時同 enforce 不判定），不准就不寫、不進索引頁與網站地圖；``aeo_answers.py``
索引／網站地圖、``add_related_answers.py``、``gen_llms.py``、``gen_hubs.py`` 列頁時只列
``is_listable`` 准的頁（HEAD 已追蹤或 ``allow_new_url`` 准）。推後驗收用
``new_url_freeze_check.py``。
"""
from __future__ import annotations

import gzip
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
FLAG_PATH = HERE / "data" / "new_url_freeze.json"
LAUNCH_LIST = HERE / "data" / "launch_blitz_apps.json"
EXCEPTION_LOCALES = ("en-US", "en-GB", "en-AU")  # K1 寫死，不擴大
NEW_DAYS = 14
TPE = timezone(timedelta(hours=8))
_LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_ENTRY_RE = re.compile(r"\s*<(url|sitemap)>.*?</\1>", re.S)
_SITEMAP_NAME = re.compile(r"(^|/)sitemap[^/]*\.xml$")
BLOCKED_LIST_CAP = 500
# 固定清單的涵蓋範圍（同 reports/geo_measure.sitemap_urls）：根目錄 sitemap*.xml 與 resourcesync/*.xml。
# 子目錄自己的網站地圖（apps/<款>/l/ 等）不在清單口徑內，照舊比 HEAD。
BASELINE_MAPS = re.compile(r"^(sitemap[^/]*|resourcesync/[^/]*)\.xml$")
SITE_URL = "https://open.cait518.cc/ios-app-guide/"


def is_frozen(flag_path: Path = FLAG_PATH) -> bool:
    try:
        document = json.loads(Path(flag_path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Invalid new URL freeze flag: {flag_path}") from error
    return document.get("freeze_new_urls", True) is not False


def fixed_baseline(flag_path: Path = FLAG_PATH) -> tuple[frozenset[str], date] | None:
    """旗標檔指定的固定清單：(完整網址集合, 檔名裡的基線日)。沒指定回 None（沿用 HEAD）。"""
    try:
        name = json.loads(Path(flag_path).read_text(encoding="utf-8")).get("sitemap_baseline")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError) as error:
        raise RuntimeError(f"Invalid new URL freeze flag: {flag_path}") from error
    if not name:
        return None
    try:
        day = datetime.strptime(re.search(r"\d{8}", name).group(0), "%Y%m%d").date()
        with gzip.open(Path(flag_path).parent / name, "rt", encoding="utf-8") as handle:
            urls = frozenset(line.strip() for line in handle if line.strip())
    except (OSError, EOFError, ValueError, AttributeError) as error:
        raise RuntimeError(f"Unreadable sitemap baseline: {name}") from error
    if not urls:
        raise RuntimeError(f"Empty sitemap baseline: {name}")
    return urls, day


def admitted_paths(since: date, launch_list: Path = LAUNCH_LIST) -> set[str]:
    """基線日之後還在例外期內的新款 en-* 頁：期滿後，已在 HEAD 的列不剝除（不准新建）。"""
    try:
        document = json.loads(Path(launch_list).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    out: set[str] = set()
    for app in document.get("apps") or []:
        try:
            launched = date.fromisoformat(str(app.get("上架", ""))[:10])
        except ValueError:
            continue
        if launched + timedelta(days=NEW_DAYS) >= since:
            for key in (app.get("key"), app.get("名冊key")):
                if key:
                    out.update(f"{loc}/{str(key).lower()}.html" for loc in EXCEPTION_LOCALES)
    return out


def url_in_baseline(relative: str, urls: frozenset[str]) -> bool:
    """站台相對路徑（檔案或目錄網址）在不在固定清單；``x/index.html`` 與 ``x/`` 視為同一頁。"""
    if SITE_URL + relative in urls:
        return True
    return relative.rsplit("/", 1)[-1] == "index.html" and (
        SITE_URL + relative[: -len("index.html")] in urls
    )


def today_tpe() -> date:
    return datetime.now(TPE).date()


def new_app_keys(today: date | None = None, launch_list: Path = LAUNCH_LIST) -> set[str]:
    """上架 14 天內（含第 14 天）的款；沿用 agent/rank_snapshot.new_apps。"""
    today = today or today_tpe()
    root = HERE.parent
    if (root / "agent" / "rank_snapshot.py").is_file():
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from agent.rank_snapshot import new_apps  # 既有函式，同一條 14 天規則

        return new_apps(today, Path(launch_list))
    try:
        document = json.loads(Path(launch_list).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    out: set[str] = set()
    for app in document.get("apps") or []:
        try:
            launched = date.fromisoformat(str(app.get("上架", ""))[:10])
        except ValueError:
            continue
        if 0 <= (today - launched).days <= NEW_DAYS:
            for key in (app.get("key"), app.get("名冊key")):
                if key:
                    out.add(str(key).lower())
    return out


def exception_paths(today: date | None = None, launch_list: Path = LAUNCH_LIST) -> set[str]:
    return {
        f"{locale}/{key}.html"
        for key in new_app_keys(today, launch_list)
        for locale in EXCEPTION_LOCALES
    }


def _normalise(path: str) -> str:
    return path.replace(os.sep, "/").lstrip("/")


def allow_new_url(
    path: str,
    today: date | None = None,
    *,
    flag_path: Path = FLAG_PATH,
    launch_list: Path = LAUNCH_LIST,
) -> bool:
    """站台相對路徑或完整網址 ``path`` 若是新網址，可不可以產生。"""
    if not is_frozen(flag_path):
        return True
    relative = _normalise(urlsplit(path).path if "://" in path else path)
    allowed = exception_paths(today, launch_list)
    return relative in allowed or any(relative.endswith("/" + p) for p in allowed)


_LISTING_CACHE: dict[tuple[str, str, str], tuple[bool, frozenset[str] | None, frozenset[str]]] = {}


def reset_listing_cache() -> None:
    """清掉 is_listable 的快取（測試或同一行程換站台時用）。"""
    _LISTING_CACHE.clear()


def _head_tracked(pages: Path) -> frozenset[str] | None:
    """站台目錄（須為儲存庫根目錄）git HEAD 追蹤的檔；不是 git checkout 或不是根目錄回 None。"""
    try:
        toplevel = Path(_git(pages, "rev-parse", "--show-toplevel").strip()).resolve()
        if toplevel != Path(pages).resolve():
            return None
        raw = _git(pages, "ls-tree", "-r", "-z", "--name-only", "HEAD")
    except (OSError, subprocess.CalledProcessError):
        return None
    return frozenset(p for p in raw.split("\0") if p)


def _listing_state(pages: Path, today: date | None, flag_path: Path, launch_list: Path):
    key = (str(Path(pages).resolve()), str(flag_path), str(launch_list))
    state = _LISTING_CACHE.get(key)
    if state is None:
        frozen = is_frozen(flag_path)
        tracked = _head_tracked(Path(pages)) if frozen else None
        allowed = frozenset(exception_paths(today, launch_list)) if frozen else frozenset()
        state = (frozen, tracked, allowed)
        _LISTING_CACHE[key] = state
    return state


def is_listable(
    path,
    pages,
    today: date | None = None,
    *,
    flag_path: Path = FLAG_PATH,
    launch_list: Path = LAUNCH_LIST,
) -> bool:
    """列頁／連結用的共用判斷：``path``（絕對路徑、站台相對路徑或完整網址）可不可以被列出。

    凍結關閉時一律 True。凍結開啟時：站台 git HEAD 已追蹤，或 ``allow_new_url`` 准（14 天
    新款 en-* 例外、分頁結構頁）才 True——避免列到別的產生器當輪新產、之後會被 ``enforce``
    刪掉的頁。站台目錄不是 git checkout 或不是儲存庫根目錄時與 ``enforce`` 一致：不判定、True。
    """
    frozen, tracked, allowed = _listing_state(Path(pages), today, flag_path, launch_list)
    if not frozen or tracked is None:
        return True
    text = os.fspath(path)
    # 與 enforce 同範圍：只判 *.html 與 sitemap*.xml；目錄、資料檔等 enforce 不刪的一律 True。
    tail = (urlsplit(text).path if "://" in text else text).rstrip("/")
    if not (tail.endswith(".html") or _SITEMAP_NAME.search(tail.replace(os.sep, "/"))) or (
        "://" not in text and text.endswith(("/", os.sep))
    ):
        return True
    if "://" in text:
        relative = _normalise(urlsplit(text).path)
        if relative in tracked or relative in allowed or _structural(relative):
            return True
        return any(relative.endswith("/" + p) for p in allowed) or _url_suffix_tracked(
            relative, tracked
        )
    candidate = Path(text)
    if candidate.is_absolute():
        try:
            relative = candidate.resolve().relative_to(Path(pages).resolve()).as_posix()
        except ValueError:
            try:
                relative = candidate.relative_to(Path(pages)).as_posix()
            except ValueError:
                return True  # 站台外的檔不歸本守門管
    else:
        relative = _normalise(text)
    if _skippable(relative):
        return True  # enforce 也不刪（_engine、隱藏目錄）
    return relative in tracked or relative in allowed or _structural(relative)


def freeze_applies(pages, *, flag_path: Path | None = None) -> bool:
    """凍結開啟、且站台目錄是 git 儲存庫根目錄（``enforce`` 會實際生效）時 True。

    給「不新增網址」以外、但會讓網站地圖多出網址的步驟判斷用（例：規模內容閘門解除
    既有頁的 noindex）；判定範圍與 ``enforce`` 一致，暫存站台、測試站台一律 False。
    """
    if not is_frozen(FLAG_PATH if flag_path is None else flag_path):
        return False
    try:
        toplevel = Path(_git(Path(pages), "rev-parse", "--show-toplevel").strip()).resolve()
    except (OSError, subprocess.CalledProcessError):
        return False
    return toplevel == Path(pages).resolve()


def app_page_scope(scope: str):
    """各產生器共用的「該款頁面家族」探針：回傳 ``key -> [re.Pattern]``。

    scope：``hubs``（根與各語系 hubs/<key>.html）、``stories``（根與各語系 stories/<key>.html）、
    ``decision``（apps/<key>/decision/ 底下所有頁）。
    """
    def probe(key: str):
        k = re.escape(key)
        if scope == "hubs":
            return [re.compile(rf"(?:[^/]+/)?hubs/{k}\.html")]
        if scope == "stories":
            return [re.compile(rf"(?:[^/]+/)?stories/{k}\.html")]
        if scope == "decision":
            return [re.compile(rf"apps/{k}/decision/.+")]
        raise ValueError(f"unknown scope: {scope}")
    return probe


def frozen_out_app_keys(
    pages,
    app_keys,
    probe,
    today: date | None = None,
    *,
    flag_path: Path = FLAG_PATH,
    launch_list: Path = LAUNCH_LIST,
) -> set[str]:
    """源頭擋共用判斷：凍結生效時，回「被擋款」＝該款在此產生器範圍內的**所有頁**都不在
    git HEAD 追蹤、也不在 14 天新款例外的款（任一頁已在 HEAD 就放行，不擋、不刪）。

    ``probe(key)`` 回一個站台相對路徑字串／Path、``re.Pattern``（對 HEAD 追蹤清單 fullmatch）或
    它們的可迭代；標準家族用 ``app_page_scope(scope)``。例外清單只比對字串路徑。

    凍結關閉、站台不是 git 儲存庫根目錄（``freeze_applies`` 為假），或 HEAD 追蹤清單讀不到
    （``_head_tracked`` 回 None）時一律回空集合＝全部放行，與 ``allow_new_page`` 的
    tracked is None→放行一致；不可把 None 當成「HEAD 什麼都沒有」而把所有款判成被擋。
    """
    if not freeze_applies(pages, flag_path=flag_path):
        return set()
    tracked = _head_tracked(Path(pages))
    if tracked is None:
        return set()
    allowed = exception_paths(today, launch_list)
    blocked: set[str] = set()
    for key in app_keys:
        candidates = probe(key)
        if isinstance(candidates, (str, os.PathLike, re.Pattern)):
            candidates = [candidates]
        released = False
        for candidate in candidates:
            if isinstance(candidate, re.Pattern):
                released = any(candidate.fullmatch(path) for path in tracked)
            else:
                relative = _normalise(os.fspath(candidate))
                released = relative in tracked or relative in allowed
            if released:
                break
        if not released:
            blocked.add(key)
    return blocked


def head_changed_containing(pages, needle: str) -> frozenset[str]:
    """工作樹相對 HEAD 有改動、且 HEAD 版內容含 ``needle`` 的 ``*.html``（站台相對路徑）。

    整頁重產的步驟（例：Localize from curated dictionaries 重寫語系頁）會把閘門蓋在檔內的
    標記一起洗掉，只看工作樹就不知道 HEAD 原本是閘門 noindex；這裡回 HEAD 原狀。
    站台目錄不是 git 儲存庫根目錄（暫存站台、測試站台）回空集合。
    """
    pages = Path(pages).resolve()
    try:
        toplevel = Path(_git(pages, "rev-parse", "--show-toplevel").strip()).resolve()
        if toplevel != pages:
            return frozenset()
        raw = _git(pages, "diff", "--name-only", "-z", "--no-renames",
                   "--diff-filter=M", "HEAD", "--", "*.html")
    except (OSError, subprocess.CalledProcessError):
        return frozenset()
    changed = [p for p in raw.split("\0") if p and "\n" not in p]
    if not changed:
        return frozenset()
    request = "".join(f"HEAD:{p}\n" for p in changed).encode("utf-8")
    try:
        result = subprocess.run(
            ["git", "cat-file", "--batch"], cwd=pages, input=request,
            capture_output=True, check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return frozenset()
    data, offset, found = result.stdout, 0, set()
    needle_bytes = needle.encode("utf-8")
    for relative in changed:
        end = data.find(b"\n", offset)
        if end < 0:
            break  # 輸出不完整：已解析的照用，其餘視為沒有標記
        header = data[offset:end].split(b" ")
        offset = end + 1
        if len(header) != 3 or header[1] != b"blob":
            continue  # "<name> missing" 之類：HEAD 沒這個 blob
        size = int(header[2])
        if needle_bytes in data[offset:offset + size]:
            found.add(relative)
        offset += size + 1
    return frozenset(found)


def allow_new_page(
    path,
    pages,
    today: date | None = None,
    *,
    flag_path: Path = FLAG_PATH,
    launch_list: Path = LAUNCH_LIST,
) -> bool:
    """產生器源頭擋：站台目錄 ``pages`` 下要新寫的頁 ``path``（站台相對路徑）准不准。

    同 ``allow_new_url``，但站台目錄不是 git checkout 或不是儲存庫根目錄時與 ``enforce``
    一致不判定（True），以免本機或測試的暫存站台被誤擋。
    """
    frozen, tracked, _allowed = _listing_state(Path(pages), today, flag_path, launch_list)
    if not frozen or tracked is None:
        return True
    return allow_new_url(path, today, flag_path=flag_path, launch_list=launch_list)


def _url_suffix_tracked(relative: str, tracked: frozenset[str]) -> bool:
    """完整網址路徑含站台前綴（如 ``ios-app-guide/answers/x.html``）時，逐段去前綴比對。"""
    parts = relative.split("/")
    return any("/".join(parts[i:]) in tracked for i in range(1, len(parts)))


def _git(pages: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=pages, capture_output=True, text=True, check=True
    )
    return result.stdout


# gen_link_hubs 在關口之後才產生、且既有頁已注入連結的分頁結構頁（browse.html、browse-2.html…）：
# 刪了會留死連結（2.7 反方 K1 必改 1），一律保留、另記「結構頁」。
STRUCTURAL_RE = re.compile(r"^browse(-\d+)?\.html$")


def _structural(relative: str) -> bool:
    return bool(STRUCTURAL_RE.match(relative.rsplit("/", 1)[-1]))


def _skippable(relative: str) -> bool:
    parts = relative.split("/")
    return parts[0] == "_engine" or any(part.startswith(".") for part in parts)


def untracked_url_files(pages: Path) -> list[str]:
    """站台目錄裡 HEAD 沒有的新頁與新網站地圖（.gitignore 的不算）。"""
    raw = _git(pages, "status", "--porcelain", "--untracked-files=all", "-z")
    out = []
    for record in raw.split("\0"):
        if not record.startswith("?? "):
            continue
        relative = record[3:]
        if _skippable(relative):
            continue
        if relative.endswith(".html") or _SITEMAP_NAME.search(relative):
            out.append(relative)
    return sorted(out)


def tracked_sitemaps(pages: Path) -> list[str]:
    raw = _git(pages, "ls-files", "-z")
    return sorted(
        p for p in raw.split("\0") if p and _SITEMAP_NAME.search(p) and not _skippable(p)
    )


def baseline_sitemap_locs(pages: Path) -> set[str]:
    locs: set[str] = set()
    for relative in tracked_sitemaps(pages):
        try:
            text = _git(pages, "show", f"HEAD:{relative}")
        except subprocess.CalledProcessError:
            continue
        locs.update(_LOC_RE.findall(text))
    return locs


def strip_new_sitemap_entries(path: Path, baseline: set[str], allowed: set[str]) -> list[str]:
    """``baseline``＝可保留的完整網址。"""
    text = path.read_text(encoding="utf-8")
    stripped: list[str] = []

    def keep(match: re.Match) -> str:
        found = _LOC_RE.search(match.group(0))
        if not found:
            return match.group(0)
        loc = found.group(1)
        if loc in baseline:
            return match.group(0)
        loc_path = urlsplit(loc).path
        if _structural(loc_path) or any(loc_path.endswith("/" + p) for p in allowed):
            return match.group(0)
        stripped.append(loc)
        return ""

    updated = _ENTRY_RE.sub(keep, text)
    if updated != text:
        path.write_text(updated, encoding="utf-8")
    return stripped


def default_log_path() -> Path:
    override = os.environ.get("GEO_NEW_URL_FREEZE_LOG")
    if override:
        return Path(override)
    base = os.environ.get("GEO_REPORTS") or tempfile.gettempdir()
    return Path(base) / "new_url_freeze.json"


def _record(log_path: Path, today: date, stage: str, blocked: list[str],
            stripped: list[str], allowed: set[str]) -> dict:
    try:
        document = json.loads(log_path.read_text(encoding="utf-8"))
        if document.get("date") != today.isoformat():
            document = {}
    except (OSError, ValueError):
        document = {}
    paths = set(document.get("blocked_paths") or []) | set(blocked)
    locs = set(document.get("stripped_sitemap_urls") or []) | set(stripped)
    stages = document.get("stages") or {}
    stages[stage] = {"blocked_new_urls": len(blocked), "stripped_sitemap_urls": len(stripped)}
    document = {
        "date": today.isoformat(),
        "frozen": True,
        "blocked_new_urls": len(paths),
        "stripped_sitemap_url_count": len(locs),
        "blocked_paths": sorted(paths)[:BLOCKED_LIST_CAP],
        "stripped_sitemap_urls": sorted(locs)[:BLOCKED_LIST_CAP],
        "allowed_exceptions": sorted(allowed),
        "stages": stages,
    }
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    except OSError as error:
        print(f"new-url-freeze: 計數檔寫不進 {log_path}: {error}", file=sys.stderr)
    return document


def enforce(
    pages,
    *,
    stage: str = "manual",
    today: date | None = None,
    flag_path: Path = FLAG_PATH,
    launch_list: Path = LAUNCH_LIST,
    log_path: Path | None = None,
) -> dict:
    """移除本輪才產生的新網址、剝除網站地圖新條目；既有頁不動。冪等。"""
    pages = Path(pages)
    if not is_frozen(flag_path):
        return {"frozen": False}
    # git status 給的是相對儲存庫根目錄的路徑；站台目錄不是根目錄就無法正確判定（2.7 反方 K1 必改 2）。
    try:
        toplevel = Path(_git(pages, "rev-parse", "--show-toplevel").strip()).resolve()
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"new-url-freeze[{stage}]: 站台目錄不是 git checkout，略過（{error}）")
        return {"frozen": True, "skipped": True}
    if toplevel != pages.resolve():
        print(f"new-url-freeze[{stage}]: 警告：站台目錄 {pages.resolve()} 不是儲存庫根目錄 {toplevel}，略過")
        return {"frozen": True, "skipped": True}
    today = today or today_tpe()
    try:
        new_files = untracked_url_files(pages)
        baseline = baseline_sitemap_locs(pages)
        sitemaps = tracked_sitemaps(pages)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"new-url-freeze[{stage}]: 站台目錄不是 git checkout，略過（{error}）")
        return {"frozen": True, "skipped": True}
    allowed = exception_paths(today, launch_list)
    fixed = fixed_baseline(flag_path)
    if fixed:
        urls, day = fixed
        admitted = {SITE_URL + p for p in admitted_paths(day, launch_list)}
        # 網站地圖索引列（.xml）不在清單裡，沿用 HEAD。
        listed = urls | {u for u in baseline if u.endswith(".xml") or u in admitted}
    blocked = []
    structural = []
    for relative in new_files:
        if relative in allowed or (fixed and url_in_baseline(relative, fixed[0])):
            continue
        if _structural(relative):
            structural.append(relative)
            continue
        (pages / relative).unlink(missing_ok=True)
        blocked.append(relative)
    stripped: list[str] = []
    for relative in sitemaps:
        path = pages / relative
        if path.is_file():
            keep = listed if fixed and BASELINE_MAPS.match(relative) else baseline
            stripped += strip_new_sitemap_entries(path, keep, allowed)
    document = _record(log_path or default_log_path(), today, stage, blocked, stripped, allowed)
    print(
        f"new-url-freeze[{stage}]: blocked_new_urls={len(blocked)} "
        f"stripped_sitemap_urls={len(stripped)} day_total={document['blocked_new_urls']} "
        f"exceptions={len(allowed)} structural_kept={len(structural)}"
    )
    return {"frozen": True, "blocked": blocked, "stripped": stripped,
            "structural_kept": structural, "document": document}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", default=os.environ.get("GEO_PAGES", str(HERE / "pages")))
    parser.add_argument("--stage", default="manual")
    args = parser.parse_args()
    enforce(args.pages, stage=args.stage)
