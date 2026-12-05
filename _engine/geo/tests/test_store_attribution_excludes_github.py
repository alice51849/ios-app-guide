"""12-05：.github 底下的站內工具頁（如 .github/growth/ig-hub/index.html）不被通用歸因改寫碰到。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

GEO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(GEO), str(GEO.parent / "social")]

import gen_store_attribution as gsa


class ExcludesGithubTest(unittest.TestCase):
    def test_github_dir_skipped_by_iter_html(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for rel in (".github/growth/ig-hub/index.html", "apps/x/index.html", "_engine/geo/y.html"):
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("<html></html>", encoding="utf-8")
            got = sorted(rel for rel, _ in gsa.iter_html(root))
            self.assertEqual(got, ["apps/x/index.html"])


if __name__ == "__main__":
    unittest.main()
