"""決策頁部分語系閘門（counter35 必改 2）。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GEO = Path(__file__).resolve().parents[1]
if str(GEO) not in sys.path:
    sys.path.insert(0, str(GEO))

import check_decision_partial as cdp  # noqa: E402
import new_url_freeze  # noqa: E402


def _repo(files):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    for rel in files:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x", encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "-A"],
                ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i"]):
        subprocess.run(["git", *cmd], cwd=root, check=True, capture_output=True)
    new_url_freeze.reset_listing_cache()
    return tmp, root


def page(key, loc):
    return f"apps/{key}/decision/l/{loc}/index.html"


FULL = tuple(cdp.OFFICIAL_LOCALES)


def full(key):
    return [page(key, l) for l in FULL]


def run(root, *extra):
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc = cdp.main(["x", str(root), *extra])
    return rc, out.getvalue()


class DecisionPartialTest(unittest.TestCase):
    def test_complete_matrix_passes(self):
        tmp, root = _repo(full("a") + full("b") + full("keymochi"))
        with tmp:
            self.assertEqual(run(root, "--require-app", "keymochi")[0], 0)

    def test_partial_locale_app_fails(self):
        tmp, root = _repo(full("a") + full("b")[1:])
        with tmp:
            rc, out = run(root)
            self.assertEqual(rc, 1)
            self.assertIn(f"PARTIAL\tb\t缺 1 語系：{FULL[0]}", out)

    def test_all_apps_missing_same_locale_fails(self):
        tmp, root = _repo(full("a")[1:] + full("b")[1:])
        with tmp:
            rc, out = run(root)
            self.assertEqual(rc, 1)
            self.assertIn("PARTIAL\ta", out)
            self.assertIn("PARTIAL\tb", out)

    def test_required_app_absent_from_head_fails(self):
        tmp, root = _repo(full("a"))
        with tmp:
            rc, out = run(root, "--require-app", "keymochi")
            self.assertEqual(rc, 1)
            self.assertIn(f"PARTIAL\tkeymochi\t缺 {len(FULL)} 語系", out)

    def test_no_decision_pages_in_head_is_unverified(self):
        tmp, root = _repo(["README.md"])
        with tmp:
            self.assertEqual(run(root)[0], 2)

    def test_subdir_or_missing_path_is_unverified(self):
        tmp, root = _repo(full("a"))
        with tmp:
            self.assertEqual(run(root / "apps")[0], 2)
            self.assertEqual(run(root / "nope")[0], 2)

    def test_worktree_only_page_counts_missing(self):
        tmp, root = _repo(full("a")[1:])
        with tmp:
            p = root / full("a")[0]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x", encoding="utf-8")  # 未提交＝HEAD 沒有
            rc, out = run(root)
            self.assertEqual(rc, 1)
            self.assertIn(f"PARTIAL\ta\t缺 1 語系：{FULL[0]}", out)

    def test_not_git_root_is_unverified(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run(d)[0], 2)


if __name__ == "__main__":
    unittest.main()
