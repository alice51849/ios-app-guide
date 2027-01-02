#!/usr/bin/env python3
"""standard_site_refresh.py：同 rkey 原地更新、先存還原檔、不佔每日額度、乾跑零寫入。"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import standard_site_attribution as attribution  # noqa: E402
import standard_site_publish as publisher  # noqa: E402
import standard_site_refresh as refresher  # noqa: E402
from test_standard_site import FakeRepoClient, fixture_manifest  # noqa: E402

DID = "did:plc:testpublisher"
ENV = {"BSKY_HANDLE": "h", "BSKY_APP_PASSWORD": "p"}
LATER = datetime(2027, 1, 3, 5, 53, tzinfo=timezone.utc)


class RefreshTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / "state.json"
        self.backup = self.root / "backup.json"
        self.client = FakeRepoClient(DID)
        self.manifest = fixture_manifest({"alpha": 1, "beta": 1, "gamma": 1})
        for day in (1, 2):  # 每天 2 篇，兩天發完 3 篇
            self.daily(self.manifest, datetime(2026, 12, day, tzinfo=timezone.utc))
        self.urls = [d["canonical_url"] for d in self.manifest["documents"]]
        self.changed = self.rewrite(self.manifest, self.urls[:2])
        self.client.puts.clear()

    def daily(self, manifest, now):
        return publisher.run(
            manifest,
            state_path=self.state,
            contract_path=self.root / "contract.json",
            well_known_path=self.root / "well-known",
            publish=True,
            environment=ENV,
            client_factory=lambda *_: self.client,
            expected_did=DID,
            now=now,
        )

    @staticmethod
    def rewrite(manifest, urls):
        """改來源句子並重算內容雜湊，等同產生器重產。"""
        changed = deepcopy(manifest)
        for document in changed["documents"]:
            if document["canonical_url"] in urls:
                document["description"] = "Corrected: " + document["description"]
                document["content_hash"] = attribution.document_content_hash(document)
        publisher.validate_manifest(changed)
        return changed

    def run_refresh(self, urls, *, write=True, **kwargs):
        options = {
            "state_path": self.state,
            "backup_path": self.backup,
            "write": write,
            "environment": ENV,
            "client_factory": lambda *_: self.client,
            "reader_factory": lambda _did: self.client,
            "expected_did": DID,
            "now": LATER,
        }
        options.update(kwargs)
        return refresher.refresh(self.changed, urls, **options)

    def load(self):
        return json.loads(self.state.read_text())

    def test_dry_run_reports_diff_and_writes_nothing(self) -> None:
        before = self.state.read_bytes()
        result = self.run_refresh(self.urls[:1], write=False)
        self.assertEqual("would_change", result["documents"][0]["status"])
        self.assertTrue(any("Corrected:" in x for x in result["documents"][0]["diff"]))
        self.assertEqual([], self.client.puts)
        self.assertEqual(before, self.state.read_bytes())
        self.assertFalse(self.backup.exists())

    def test_dry_run_shows_fields_the_rewrite_would_drop(self) -> None:
        rkey = self.load()["documents"][self.urls[2]]["rkey"]
        record = self.client.records[(publisher.DOCUMENT_COLLECTION, rkey)]
        record["value"]["coverImage"] = "blob"
        result = self.run_refresh(self.urls[2:], write=False)
        self.assertEqual(
            ["coverImage: 'blob' -> None"], result["documents"][0]["diff"]
        )

    def test_failed_readback_is_not_success_and_daily_batch_converges(self) -> None:
        old = self.load()
        put = self.client.put_record

        def put_then_lose_reads(*args, **kwargs):
            reply = put(*args, **kwargs)
            self.client.get_record = lambda *_: None
            return reply

        self.client.put_record = put_then_lose_reads
        result = self.run_refresh(self.urls[:1])
        self.assertEqual("written_unverified", result["documents"][0]["status"])
        self.assertEqual(1, len(result["errors"]))
        self.assertEqual(old, self.load())
        del self.client.get_record, self.client.put_record
        self.client.puts.clear()
        plan = self.daily(self.changed, LATER)
        self.assertNotIn(self.urls[0], plan["selected_urls"])
        self.assertNotIn(self.urls[0], [p[2].get("path") for p in self.client.puts])

    def test_public_reader_cannot_write(self) -> None:
        self.assertFalse(hasattr(refresher.PublicRecordReader, "put_record"))

    def test_updates_in_place_backs_up_first_and_keeps_daily_quota(self) -> None:
        old = self.load()
        online = deepcopy(self.client.records)
        result = self.run_refresh(self.urls[:1])
        self.assertEqual([], result["errors"])
        self.assertEqual(1, result["changed"])
        self.assertEqual(1, len(self.client.puts))
        new = self.load()
        for field in ("daily", "rotation", "publication"):
            self.assertEqual(old[field], new[field])
        url = self.urls[0]
        before, after = old["documents"][url], new["documents"][url]
        for field in ("rkey", "at_uri", "published_at", "app_key"):
            self.assertEqual(before[field], after[field])
        self.assertNotEqual(before["cid"], after["cid"])
        self.assertTrue(after["published"])
        key = (publisher.DOCUMENT_COLLECTION, before["rkey"])
        saved = json.loads(self.backup.read_text())["records"]
        self.assertEqual({url: online[key]}, saved)
        for other in self.urls[1:]:
            self.assertEqual(old["documents"][other], new["documents"][other])

    def test_refreshed_documents_do_not_requeue_in_the_daily_batch(self) -> None:
        self.run_refresh(self.urls[:2])
        self.client.puts.clear()
        plan = self.daily(self.changed, LATER)
        self.assertEqual([], plan["selected_urls"])
        self.assertEqual([], self.client.puts)

    def test_second_run_is_idempotent(self) -> None:
        self.run_refresh(self.urls[:1])
        self.client.puts.clear()
        again = self.run_refresh(self.urls[:1], backup_path=self.root / "b2.json")
        self.assertEqual(0, again["changed"])
        self.assertEqual("unchanged", again["documents"][0]["status"])
        self.assertEqual([], self.client.puts)
        self.assertFalse((self.root / "b2.json").exists())

    def test_never_creates_missing_unpublished_or_unlisted_documents(self) -> None:
        state = self.load()
        rkey = state["documents"][self.urls[0]]["rkey"]
        del self.client.records[(publisher.DOCUMENT_COLLECTION, rkey)]
        entry = state["documents"][self.urls[1]]
        state["documents"][self.urls[1]] = {
            "rkey": entry["rkey"], "app_key": entry["app_key"],
        }
        publisher.atomic_write_json(self.state, state)
        result = self.run_refresh([*self.urls[:2], "https://example.com/other"])
        self.assertEqual(3, len(result["errors"]))
        self.assertEqual([], self.client.puts)
        self.assertEqual(state, self.load())

    def test_record_of_another_page_is_not_overwritten(self) -> None:
        rkey = self.load()["documents"][self.urls[0]]["rkey"]
        record = self.client.records[(publisher.DOCUMENT_COLLECTION, rkey)]
        record["value"]["path"] = "/somewhere-else"
        result = self.run_refresh(self.urls[:1])
        self.assertIn("not this document", result["errors"][0]["error"])
        self.assertEqual([], self.client.puts)

    def test_one_failed_write_is_reported_and_the_rest_continue(self) -> None:
        old = self.load()
        self.client.fail_next_document = True
        result = self.run_refresh(self.urls[:2])
        self.assertEqual([self.urls[0]], [e["canonical_url"] for e in result["errors"]])
        self.assertEqual(1, result["changed"])
        new = self.load()
        self.assertEqual(old["documents"][self.urls[0]], new["documents"][self.urls[0]])
        self.assertIn(self.urls[0], json.loads(self.backup.read_text())["records"])
        # 沒寫成功的那篇會在同日每日批次照舊插隊補上。
        self.assertEqual([self.urls[0]], self.daily(self.changed, LATER)["selected_urls"])

    def test_wrong_account_and_existing_backup_fail_closed(self) -> None:
        other = FakeRepoClient("did:plc:someoneelse")
        with self.assertRaises(publisher.ConfigurationError):
            self.run_refresh(self.urls[:1], client_factory=lambda *_: other)
        self.backup.write_text("{}")
        with self.assertRaises(publisher.ConfigurationError):
            self.run_refresh(self.urls[:1])
        with self.assertRaises(publisher.ConfigurationError):
            self.run_refresh(self.urls[:1], backup_path=None)
        self.assertEqual([], other.puts + self.client.puts)

    def test_empty_list_is_a_no_op_without_login(self) -> None:
        def no_login(*_):
            raise AssertionError("must not authenticate")

        self.assertEqual(0, self.run_refresh([], client_factory=no_login)["changed"])

    def test_refresh_list_schema(self) -> None:
        path = self.root / "urls.json"
        path.write_text(json.dumps({"version": 1, "urls": self.urls}))
        self.assertEqual(self.urls, refresher.load_refresh_list(path))
        for bad in (
            [],
            {"version": 2, "urls": []},
            {"version": 1, "urls": [self.urls[0]] * 2},
            {"version": 1, "urls": ["http://x"]},
        ):
            path.write_text(json.dumps(bad))
            with self.assertRaises(publisher.ConfigurationError):
                refresher.load_refresh_list(path)


if __name__ == "__main__":
    unittest.main()
