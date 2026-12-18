#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""根首頁整份重寫時，下游注入器管理的標記必須活下來。

背景（2026-12-18 實測）：指南站 ae421c2（12-16 新款 catch-up 鏡像）用
`build_pages_i18n.py --missing-apps` 物化逐語系頁，build_root_index() 從模板
整份重寫根首頁；之後沒有再跑 gen_feed／gen_linkset／sync_standard_site／
result_image_index 就推上去，根首頁的 site.standard.publication、linkset、
Atom／RSS／JSON Feed 與 result-image-links 全部消失，standard_site.yml 的
探索驗證連續判紅。這裡守：
1. 重寫後受管理的 head 連結與結果圖區塊原樣保留、落點與注入器一致；
2. 各注入器對保留後的輸出冪等（不會每輪互相翻）；
3. 一般 hreflang alternate 與非受管理連結不被誤帶。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
GEO = os.path.dirname(HERE)
sys.path.insert(0, GEO)

import build_pages_i18n  # noqa: E402
import gen_feed  # noqa: E402
import gen_linkset  # noqa: E402
import sync_standard_site  # noqa: E402

SITE = "https://open.cait518.cc/ios-app-guide"
PUBLICATION = (
    '<link rel="site.standard.publication" '
    'href="at://did:plc:kboucnzkxzmqmatvhes4xlt4/site.standard.publication/3mrocqbkyt6mg">'
)
LINKSET = (
    '<link rel="linkset" type="application/linkset+json" '
    f'href="{SITE}/linkset.json">'
)
RESULT_BLOCK = (
    "<!-- result-image-links:start -->\n"
    '<nav aria-label="Published app images"><ul><li>'
    f'<a href="{SITE}/en-US/results/" lang="en-US">Published note and slide examples</a>'
    "</li></ul></nav>\n"
    "<!-- result-image-links:end -->\n"
)
HUB_NAV = "\n<!--iag-link-hub-nav-->\n<nav><ul></ul></nav>\n<!--/iag-link-hub-nav-->\n"


def template_head():
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">\n"
        f'<link rel="canonical" href="{SITE}/index.html">\n'
        f'<link rel="alternate" hreflang="en-US" href="{SITE}/en-US/index.html">\n'
        f'<link rel="alternate" hreflang="x-default" href="{SITE}/index.html">\n'
    )


def fresh_root():
    return template_head() + "</head><body><main>\n  <h1>new</h1>\n</main></body></html>\n"


def published_root():
    return (
        template_head()
        + PUBLICATION + "\n"
        + LINKSET + "\n"
        + gen_feed.feed_discovery_links() + "\n"
        + "</head><body><main>\n  <h1>old</h1>\n</main>"
        + HUB_NAV
        + RESULT_BLOCK
        + "</body></html>\n"
    )


class RootManagedMarkupTests(unittest.TestCase):
    def rewrite(self, old):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "index.html")
            Path(dest).write_text(old, encoding="utf-8")
            out = build_pages_i18n.carry_over_link_hub_blocks(dest, fresh_root())
            return build_pages_i18n.carry_over_root_managed_markup(dest, out)

    def test_full_rewrite_keeps_discovery_feeds_linkset_and_result_block(self):
        out = self.rewrite(published_root())
        for marker in (
            PUBLICATION,
            LINKSET,
            "application/atom+xml",
            "application/rss+xml",
            "application/feed+json",
            "<!-- result-image-links:start -->",
        ):
            self.assertEqual(out.count(marker), 1, marker)
        expected = published_root().replace("<h1>old</h1>", "<h1>new</h1>")
        self.assertEqual(out, expected)

    def test_injectors_are_idempotent_on_the_carried_output(self):
        out = self.rewrite(published_root())
        self.assertEqual(gen_feed.render_feed_discovery(out), out)
        self.assertEqual(
            sync_standard_site.render_html(
                out,
                publication_link_tag=PUBLICATION,
                document_link_tag=None,
                label="index.html",
            ),
            out,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.html"
            path.write_text(out, encoding="utf-8")
            gen_linkset.ensure_discovery(path, SITE)
            self.assertEqual(path.read_text(encoding="utf-8"), out)

    def test_rewriting_twice_is_stable(self):
        once = self.rewrite(published_root())
        self.assertEqual(self.rewrite(once), once)

    def test_hreflang_and_unmanaged_links_are_not_carried(self):
        old = published_root().replace(
            "</head>",
            '<link rel="alternate" hreflang="ja" href="https://x/ja/">\n'
            '<link rel="stylesheet" href="https://x/a.css">\n</head>',
        )
        old = old.replace(
            "</head>",
            '<link rel="alternate" type="application/rss+xml" href="https://old.example/rss.xml">\n</head>',
        )
        out = self.rewrite(old)
        self.assertNotIn("old.example", out)
        self.assertNotIn('hreflang="ja"', out)
        self.assertNotIn("a.css", out)

    def test_missing_or_plain_old_page_returns_fresh_untouched(self):
        fresh = fresh_root()
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "nope.html")
            self.assertEqual(
                build_pages_i18n.carry_over_root_managed_markup(missing, fresh), fresh
            )
            plain = os.path.join(tmp, "plain.html")
            Path(plain).write_text(fresh_root(), encoding="utf-8")
            self.assertEqual(
                build_pages_i18n.carry_over_root_managed_markup(plain, fresh), fresh
            )

    def test_build_root_index_wires_the_carry_over(self):
        source = Path(build_pages_i18n.__file__).read_text(encoding="utf-8")
        body = source[source.index("def build_root_index("):]
        body = body[: body.index("\ndef ", 1)]
        self.assertIn("carry_over_root_managed_markup(dest, idx)", body)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
