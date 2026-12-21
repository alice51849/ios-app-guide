#!/usr/bin/env python3
"""落地前機械閘門（counter35 必改 2）：指南站 HEAD 的決策頁若有「部分語系」款就回 1。

決策頁家族（app_install_decision_routes）仍逐款擋，部分語系在 HEAD 的款會被產整個語系矩陣、
再被 enforce 刪新頁，下游 --check-materialization-closure 與 feeds 可能報缺。
用法：python3 check_decision_partial.py <指南站儲存庫根目錄>（指南站內路徑 _engine/geo/check_decision_partial.py）
落地閘門只跑上面不帶旗標版；--require-app 款（可重複）僅供「解凍後驗收新款」用——凍結下產生器整款跳過決策頁全不在 HEAD 的款，
帶旗標會變成凍結期永久假紅（審核員 12-21 03:0x 改裁）。
基準＝official_locales.OFFICIAL_LOCALES（產生器產的完整矩陣）；HEAD 有決策頁的款語系集合不等於基準＝部分語系，
--require-app 指定的款（可重複，例 keymochi）HEAD 必須有且滿矩陣，缺＝部分語系；任一款部分＝rc=1，本包不推。
HEAD 沒有任何決策頁（傳錯目錄、路徑樣式不符）＝rc=2 未查證。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import new_url_freeze  # noqa: E402
from official_locales import OFFICIAL_LOCALES  # noqa: E402

_PAGE = re.compile(r"apps/([^/]+)/decision/l/([^/]+)/index\.html")


def decision_locales_in_head(pages) -> dict[str, set[str]] | None:
    tracked = new_url_freeze._head_tracked(Path(pages))
    if tracked is None:
        return None
    out: dict[str, set[str]] = {}
    for path in tracked:
        m = _PAGE.fullmatch(path)
        if m:
            out.setdefault(m.group(1), set()).add(m.group(2))
    return out


def partial_apps(by_app, required=(), baseline=OFFICIAL_LOCALES) -> dict[str, set[str]]:
    """回「缺語系」款＝{款: 缺的語系}；基準＝完整官方語系；required 的款不在 HEAD＝缺全部。空字典＝無部分語系款。"""
    base = set(baseline)
    apps = dict(by_app)
    for key in required:
        apps.setdefault(key, set())
    return {k: base - v for k, v in sorted(apps.items()) if base - v}


def main(argv: list[str]) -> int:
    args = list(argv[1:])
    required: list[str] = []
    while "--require-app" in args:
        i = args.index("--require-app")
        if i + 1 >= len(args):
            print("--require-app 缺款名", file=sys.stderr)
            return 2
        required.append(args[i + 1])
        del args[i:i + 2]
    pages = args[0] if args else os.environ.get("GEO_PAGES", os.path.join(HERE, "pages"))
    by_app = decision_locales_in_head(pages)
    if by_app is None:
        print("無法讀 HEAD 追蹤清單（不是 git 根目錄）＝未查證，不推", file=sys.stderr)
        return 2
    if not by_app:
        print("HEAD 沒有任何決策頁（目錄錯或路徑樣式不符）＝未查證，不推", file=sys.stderr)
        return 2
    for key, locales in sorted(by_app.items()):
        print(f"{key}\t{len(locales)}")
    bad = partial_apps(by_app, required)
    for key, missing in bad.items():
        print(f"PARTIAL\t{key}\t缺 {len(missing)} 語系：{','.join(sorted(missing))}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
