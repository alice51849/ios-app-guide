#!/usr/bin/env python3
"""原地更新「核可清單」裡已發的 Standard.site 長文：同一個 rkey、不佔每日額度、不建新篇。

預設乾跑：不登入、不寫 PDS、不寫狀態，只讀公開紀錄、印逐篇差異。
``--publish`` 才會寫：驗帳號 DID → 逐篇先把線上現行紀錄存進還原檔 → putRecord（帶 swapRecord）
→ 讀回比對 → 回寫狀態。不動 daily／rotation，不碰清單外的篇。
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import difflib
import json
import os
from pathlib import Path
import sys
from typing import Callable, Mapping, Sequence
from urllib.parse import urlencode
import urllib.error
import urllib.request

import standard_site_publish as publish


REFRESH_LIST_VERSION = 1
PLC_DIRECTORY = "https://plc.directory"
PUBLIC_TIMEOUT = 20


def _public_json(url: str) -> object:
    request = urllib.request.Request(
        url, headers={"User-Agent": "standard-site-refresh", "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=PUBLIC_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


class PublicRecordReader:
    """不需登入的公開讀取；沒有 put_record，乾跑拿不到寫入能力。"""

    def __init__(
        self,
        did: str,
        *,
        fetch: Callable[[str], object] = _public_json,
    ) -> None:
        self.did = did
        self._fetch = fetch
        profile = publish.read_with_retry(lambda: fetch(f"{PLC_DIRECTORY}/{did}"))
        services = profile.get("service") if isinstance(profile, Mapping) else None
        endpoints = [
            str(service.get("serviceEndpoint") or "")
            for service in services or []
            if isinstance(service, Mapping)
            and service.get("type") == "AtprotoPersonalDataServer"
        ]
        if len(endpoints) != 1 or not endpoints[0].startswith("https://"):
            raise publish.PublishError("DID document has no usable PDS endpoint")
        self._pds = endpoints[0].rstrip("/")

    def get_record(self, collection: str, rkey: str) -> dict[str, object] | None:
        query = urlencode({"repo": self.did, "collection": collection, "rkey": rkey})
        url = f"{self._pds}/xrpc/com.atproto.repo.getRecord?{query}"

        def fetch() -> object:
            try:
                return self._fetch(url)
            except urllib.error.HTTPError as error:
                if error.code == 400 and b"RecordNotFound" in error.read():
                    return None
                raise

        result = publish.read_with_retry(fetch)
        return (
            None
            if result is None
            else publish._validate_remote(result, collection, rkey)
        )


def load_refresh_list(path: Path) -> list[str]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise publish.ConfigurationError(f"Cannot read refresh list: {path}") from error
    urls = payload.get("urls") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != REFRESH_LIST_VERSION
        or not isinstance(urls, list)
        or any(
            not isinstance(url, str) or not url.startswith("https://") for url in urls
        )
        or len(urls) != len(set(urls))
    ):
        raise publish.ConfigurationError(
            "Refresh list must be {version: 1, urls: [unique https URLs]}"
        )
    return urls


def _diff(current: Mapping[str, object], desired: Mapping[str, object]) -> list[str]:
    lines: list[str] = []
    for field in ("title", "description", "textContent"):
        before = str(current.get(field) or "").splitlines()
        after = str(desired.get(field) or "").splitlines()
        lines.extend(
            difflib.unified_diff(
                before, after, f"online/{field}", f"new/{field}", lineterm="", n=0
            )
        )
    before_content = current.get("content")
    if before_content is None:
        lines.append("content: missing online, will be added")
    elif before_content != desired.get("content"):
        lines.append("content: changed")
    if list(current.get("tags") or []) != list(desired.get("tags") or []):
        lines.append(f"tags: {current.get('tags')} -> {desired.get('tags')}")
    shown = {"title", "description", "textContent", "content", "tags", "updatedAt"}
    for key in sorted((set(current) | set(desired)) - shown):
        if current.get(key) != desired.get(key):
            lines.append(f"{key}: {current.get(key)!r} -> {desired.get(key)!r}")
    return lines


def _approved_target(
    url: str,
    documents: Mapping[str, Mapping[str, object]],
    state: Mapping[str, object],
) -> tuple[Mapping[str, object], Mapping[str, object]]:
    document = documents.get(url)
    if document is None:
        raise publish.PublishError("URL is not in the current manifest")
    entry = state["documents"].get(url)
    if not isinstance(entry, Mapping) or not entry.get("rkey") or not entry.get(
        "published_at"
    ):
        raise publish.PublishError("URL has never been published; refresh never creates")
    if entry.get("app_key") != document["app_key"]:
        raise publish.PublishError("URL belongs to a different app in state")
    return document, entry


def _current_record(
    client: object,
    document: Mapping[str, object],
    entry: Mapping[str, object],
    *,
    site_uri: str,
    did: str,
) -> dict[str, object]:
    """讀線上現行紀錄並確認就是這一篇；不存在或對不上就停，不新建、不覆蓋別篇。"""
    rkey = str(entry["rkey"])
    remote = client.get_record(publish.DOCUMENT_COLLECTION, rkey)
    if remote is None:
        raise publish.PublishError("Published record is missing online")
    remote = publish._validate_remote(remote, publish.DOCUMENT_COLLECTION, rkey)
    if remote["uri"] != publish.document_at_uri(did, rkey):
        raise publish.PublishError("Online record belongs to another repository")
    value = remote["value"]
    if (
        value.get("$type") != publish.DOCUMENT_COLLECTION
        or value.get("site") != site_uri
        or value.get("path") != document["path"]
    ):
        raise publish.PublishError("Online record is not this document")
    publish.parse_timestamp(value.get("publishedAt"))
    return remote


def refresh(
    manifest: Mapping[str, object],
    urls: Sequence[str],
    *,
    state_path: Path,
    backup_path: Path | None = None,
    write: bool = False,
    daily_limit: int = publish.DEFAULT_DAILY_LIMIT,
    environment: Mapping[str, str] | None = None,
    client_factory: Callable[[str, str], object] = publish.existing_client_factory,
    reader_factory: Callable[[str], object] = PublicRecordReader,
    expected_did: str = publish.EXPECTED_PUBLISHER_DID,
    now: datetime | None = None,
) -> dict[str, object]:
    publish.validate_manifest(manifest)
    state_path = Path(state_path)
    timestamp = publish.utc_timestamp(now or datetime.now(timezone.utc))
    result: dict[str, object] = {
        "mode": "publish" if write else "dry-run",
        "checked_at": timestamp,
        "documents": [],
        "changed": 0,
        "errors": [],
    }
    if not urls:
        return result
    if write and backup_path is None:
        raise publish.ConfigurationError("--publish requires --backup")

    def process(state: dict[str, object], client: object) -> None:
        publication = state["publication"]
        rkey = str(publication.get("rkey") or "")
        site_uri = publish.publication_at_uri(expected_did, rkey)
        if (
            publication.get("did") != expected_did
            or publication.get("at_uri") != site_uri
            or publication.get("published") is not True
        ):
            raise publish.StateError("Publication is not confirmed in durable state")
        documents = publish._document_map(manifest)
        backup: dict[str, object] = {"saved_at": timestamp, "records": {}}
        for url in urls:
            try:
                document, entry = _approved_target(url, documents, state)
                before = _current_record(
                    client, document, entry, site_uri=site_uri, did=expected_did
                )
                current = dict(before["value"])
                desired = publish.document_record(
                    document,
                    site_uri,
                    {**entry, "published_at": current["publishedAt"]},
                )
                same = publish._document_semantics(
                    current
                ) == publish._document_semantics(desired)
                row = {
                    "canonical_url": url,
                    "uri": before["uri"],
                    "old_cid": before["cid"],
                    "status": "unchanged" if same else "would_change",
                    "diff": [] if same else _diff(current, desired),
                }
                result["documents"].append(row)
                if not write:
                    continue
                after, record = before, current
                if not same:
                    # 還原檔先落地才准寫；已有別次的還原檔不覆蓋。
                    backup["records"][url] = before
                    publish.write_report_json(Path(backup_path), backup)
                    record = {**desired, "updatedAt": timestamp}
                    client.put_record(
                        publish.DOCUMENT_COLLECTION,
                        str(entry["rkey"]),
                        record,
                        swap_record=str(before["cid"]),
                    )
                    row["status"] = "written_unverified"
                    after = _current_record(
                        client, document, entry, site_uri=site_uri, did=expected_did
                    )
                    if dict(after["value"]) != record:
                        raise publish.PublishError("Readback differs from the new record")
                working = deepcopy(state)
                publish._mark_document(
                    working, document, after, record, verified_at=timestamp
                )
                publish._finalize_pending_backlogs(
                    working, manifest, limit=daily_limit, updated_at=timestamp
                )
                publish.validate_state(working)
                publish.atomic_write_json(state_path, working)
                state.clear()
                state.update(working)
                row["status"] = "unchanged" if same else "refreshed"
                row["new_cid"] = after["cid"]
                result["changed"] += int(not same)
            except Exception as error:  # 一篇出錯不擋其他篇；絕不標成功。
                result["errors"].append(
                    {"canonical_url": url, "error": f"{type(error).__name__}: {error}"}
                )

    if not write:
        process(publish.load_state(state_path), reader_factory(expected_did))
        return result

    if Path(backup_path).exists():
        raise publish.ConfigurationError("Backup file already exists; refusing to overwrite")
    handle, password = publish.credentials(environment or os.environ)
    with publish.publisher_lock(state_path):
        state = publish.load_state(state_path)
        client = client_factory(handle, password)
        if str(getattr(client, "did", "")) != expected_did:
            raise publish.ConfigurationError(
                "Bluesky credentials resolved to an unexpected DID"
            )
        process(state, client)
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--urls", type=Path, required=True, help="核可清單 JSON")
    parser.add_argument("--backup", type=Path, help="還原檔（--publish 必填，不可已存在）")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--daily-limit", type=int, default=publish.DEFAULT_DAILY_LIMIT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--dry-run", action="store_true", help="預設")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    paths = [
        path.resolve()
        for path in (args.manifest, args.state, args.urls, args.backup, args.report)
        if path is not None
    ]
    if len(paths) != len(set(paths)):
        raise publish.ConfigurationError("Input, state, backup and report must differ")
    result = refresh(
        publish.load_manifest(args.manifest),
        load_refresh_list(args.urls),
        state_path=args.state,
        backup_path=args.backup,
        write=args.publish,
        daily_limit=args.daily_limit,
    )
    if args.report is not None:
        publish.write_report_json(args.report, result)
    for row in result["documents"]:
        print(f"{row['status']}: {row['canonical_url']}")
        if result["mode"] == "dry-run":
            print("\n".join(row["diff"]))
    for error in result["errors"]:
        print(f"error: {error['canonical_url']}: {error['error']}", file=sys.stderr)
    print(
        f"Standard.site refresh {result['mode']}: {len(result['documents'])} checked, "
        f"{result['changed']} changed, {len(result['errors'])} error(s)"
    )
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
