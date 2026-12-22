"""甲′：停增網址凍結期間，沒有決策路由的新款可精確豁免部署閘（審核員 12-22 必改 6）。"""

from __future__ import annotations

from contextlib import redirect_stderr
from copy import deepcopy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import test_high_intent_decision_routes as fixtures


routes = fixtures.routes
GEO = fixtures.GEO
STRICT = "needs reviewed native route copy"


class HighIntentFreezeExemptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = routes.release_expectations(routes.load_route_source())

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix=".freeze-exemption-test-", dir=GEO / "tests")
        self.addCleanup(scratch.cleanup)
        self.pages = Path(scratch.name) / "site"
        self.pages.mkdir()
        self.source = Path(scratch.name) / "source"
        self.source.mkdir()
        self.current_source = fixtures.HighIntentRouteInventoryIntegrationTests.copy_current_source(self.source)
        self.inventory = fixtures.write_contracted_guide_inventory(
            self.pages, self.release["app_keys"],
        )
        fixtures.HighIntentRouteInventoryIntegrationTests.write_sitemap_index(self.pages)
        self.flag = Path(scratch.name) / "flag.json"
        self.set_flag(True)
        patch = mock.patch.object(routes.new_url_freeze, "FLAG_PATH", self.flag)
        patch.start()
        self.addCleanup(patch.stop)

    def set_flag(self, frozen):
        self.flag.write_text(json.dumps({"freeze_new_urls": frozen}), encoding="utf-8")

    def add_apps(self, *keys):
        document = json.loads(self.inventory.read_text(encoding="utf-8"))
        for offset, key in enumerate(keys):
            app = deepcopy(document["apps"][0])
            app_id = str(6999999990 + offset)
            app.update({
                "key": key, "name": f"New {key}", "app_store_id": app_id,
                "canonical_app_store_url": f"https://apps.apple.com/app/id{app_id}",
            })
            document["apps"].append(app)
        document["record_count"] = len(document["apps"])
        self.inventory.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=self.pages, check=True, capture_output=True,
        )

    def commit(self):
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")

    def prepare(self, **options):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            result = routes.prepare_pages_deployment(
                self.pages, inventory_path=self.inventory, source_path=routes.SOURCE_PATH,
                provider_token=fixtures.TEST_PROVIDER_TOKEN, source_commit="1" * 40,
                current_source_root=self.current_source, engine_source_revision="2" * 40,
                **options,
            )
        return result, stderr.getvalue()

    def assert_refused(self, pattern=STRICT, **options):
        with self.assertRaisesRegex(ValueError, pattern):
            self.prepare(**options)
        self.assertFalse((self.pages / routes.DEPLOYMENT_RELATIVE).exists())

    def manifest(self):
        return json.loads((self.pages / routes.MANIFEST_RELATIVE).read_text(encoding="utf-8"))

    def test_frozen_new_app_deploys_with_an_honest_degraded_manifest(self):
        self.add_apps("futureapp")
        self.commit()
        for incremental in (False, True):
            with self.subTest(incremental=incremental):
                result, stderr = self.prepare(incremental=incremental)
                self.assertIn("['futureapp']", stderr)
                self.assertIn("exemption", stderr)
                self.assertEqual(self.release["route_count"], result["routes"])
                manifest = self.manifest()
                self.assertEqual(routes.RELEASE_STATE_INVENTORY_GAP, manifest["release_state"])
                self.assertEqual(
                    ["futureapp"], manifest["current_inventory"]["missing_route_app_keys"],
                )
                self.assertEqual(self.release["app_count"], manifest["app_count"])
                self.assertEqual(self.release["route_count"], manifest["route_count"])
                coverage = json.loads((self.pages / routes.COVERAGE_RELATIVE).read_text())
                self.assertTrue(coverage["publication"]["deployment_eligible"])
                self.assertFalse(coverage["quality"]["all_gates_passed"])
                self.assertEqual(["futureapp"], coverage["frozen_route_exempt_app_keys"])
                deployment = json.loads((self.pages / routes.DEPLOYMENT_RELATIVE).read_text())
                self.assertEqual(self.release["app_count"], deployment["app_count"])
        self.assertEqual([], list(self.pages.glob("**/decide/futureapp")))

    def test_daily_materialization_and_deployment_agree_byte_for_byte(self):
        self.add_apps("futureapp")
        self.commit()
        with redirect_stderr(io.StringIO()):
            records, report = routes.build(
                inventory_path=self.inventory, provider_token=fixtures.TEST_PROVIDER_TOKEN,
                allow_new_live_app_gaps=True, output_dir=self.pages,
            )
            routes.write_outputs(records, report, self.pages)
            closure = routes.verify_materialization_closure(
                self.pages, inventory_path=self.inventory, source_path=routes.SOURCE_PATH,
                provider_token=fixtures.TEST_PROVIDER_TOKEN,
            )
            daily = self.manifest()
            # 不帶 expected_manifest＝重算整份再比對（verify_production_closure 的獨立路徑）。
            strict = routes.verify_production_closure(
                self.pages, inventory_path=self.inventory,
                provider_token=fixtures.TEST_PROVIDER_TOKEN,
            )
        self.assertTrue(closure["deployment_eligible"])
        self.assertEqual(self.release["route_count"], strict["routes"])
        result, _ = self.prepare()
        self.assertFalse(result["regenerated_for_source_drift"])
        self.assertEqual(daily, self.manifest())

    def test_head_tracked_decision_page_in_any_locale_is_not_exempt(self):
        self.add_apps("futureapp")
        page = self.pages / "ja" / "decide" / "futureapp" / "old-route.html"
        page.parent.mkdir(parents=True)
        page.write_text("<p>old</p>", encoding="utf-8")
        self.commit()
        page.unlink()  # 工作樹沒有、HEAD 有：資格只看 HEAD
        self.assert_refused()

    def test_untracked_decision_page_does_not_change_eligibility(self):
        self.add_apps("futureapp")
        self.commit()
        page = self.pages / "ja" / "decide" / "futureapp" / "draft.html"
        page.parent.mkdir(parents=True)
        page.write_text("<p>draft</p>", encoding="utf-8")
        self.assertEqual(
            ["futureapp"],
            routes.frozen_route_exempt_keys(self.pages, ["futureapp"], self.release["app_keys"]),
        )

    def test_flag_off_restores_the_strict_gate(self):
        self.add_apps("futureapp")
        self.commit()
        self.set_flag(False)
        self.assert_refused()
        self.assert_refused(incremental=True)

    def test_site_outside_a_git_root_is_not_exempt(self):
        self.add_apps("futureapp")
        self.assert_refused()

    def test_limit_is_two_and_exceeding_it_exempts_nobody(self):
        self.assertEqual(2, routes.FROZEN_ROUTE_EXEMPT_LIMIT)
        self.add_apps("futurea", "futureb")
        self.commit()
        self.prepare()
        self.assertEqual(
            ["futurea", "futureb"],
            self.manifest()["current_inventory"]["missing_route_app_keys"],
        )
        (self.pages / routes.DEPLOYMENT_RELATIVE).unlink()
        self.add_apps("futurec")
        document = json.loads(self.inventory.read_text(encoding="utf-8"))
        document["apps"][-1].update({
            "app_store_id": "6999999980",
            "canonical_app_store_url": "https://apps.apple.com/app/id6999999980",
        })
        self.inventory.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        stderr = io.StringIO()
        with redirect_stderr(stderr), self.assertRaisesRegex(
            ValueError, r"missing=\['futurea', 'futureb', 'futurec'\]",
        ):
            self.prepare()
        self.assertEqual(
            [],
            routes.frozen_route_exempt_keys(
                self.pages, ["futurea", "futureb", "futurec"], self.release["app_keys"],
            ),
        )

    def test_contracted_app_is_never_exempt_and_its_absence_still_fails(self):
        contracted = self.release["app_keys"][0]
        self.commit()
        self.assertEqual(
            [],
            routes.frozen_route_exempt_keys(self.pages, [contracted], self.release["app_keys"]),
        )
        document = json.loads(self.inventory.read_text(encoding="utf-8"))
        document["apps"] = [app for app in document["apps"] if app["key"] != contracted]
        document["record_count"] = len(document["apps"])
        self.inventory.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        self.assert_refused("disappeared from current inventory")

    def test_one_unexempt_gap_blocks_even_when_another_is_exempt(self):
        self.add_apps("futurea", "futureb")
        page = self.pages / "en-US" / "decide" / "futureb" / "route.html"
        page.parent.mkdir(parents=True)
        page.write_text("<p>old</p>", encoding="utf-8")
        self.commit()
        self.assert_refused(r"missing=\['futureb'\]")

    def test_strict_build_without_a_site_root_is_unchanged(self):
        self.add_apps("futureapp")
        self.commit()
        with self.assertRaisesRegex(ValueError, STRICT):
            routes.build(
                inventory_path=self.inventory, provider_token=fixtures.TEST_PROVIDER_TOKEN,
            )

    def test_degraded_manifest_is_rejected_once_the_exemption_is_gone(self):
        self.add_apps("futureapp")
        self.commit()
        self.prepare()
        manifest = self.manifest()
        self.set_flag(False)
        with self.assertRaisesRegex(ValueError, "versioned route source"):
            routes.verify_production_closure(self.pages, expected_manifest=manifest)

    def test_exact_inventory_has_no_exemption_fields(self):
        self.commit()
        self.prepare()
        self.assertEqual(routes.RELEASE_STATE_EXACT, self.manifest()["release_state"])
        self.assertNotIn(
            "frozen_route_exempt_app_keys",
            json.loads((self.pages / routes.COVERAGE_RELATIVE).read_text()),
        )

    def test_freeze_source_and_flag_are_in_the_sync_contract(self):
        self.assertIn(Path("new_url_freeze.py"), routes.SYNC_ENGINE_FILES)
        self.assertIn(Path("data") / "new_url_freeze.json", routes.SYNC_ENGINE_FILES)
        contract = routes.validate_sync_contract()
        self.assertEqual(
            [path.as_posix() for path in routes.SYNC_ENGINE_FILES],
            [entry["engine_relative_path"] for entry in contract["files"]],
        )


if __name__ == "__main__":
    unittest.main()
