"""Bounded, resumable folder walk. Unchanged revisions do not use the item budget."""

from __future__ import annotations

from typing import Any

from deltarag.connectors.importing.catalog import ConnectorPage, ConnectorReadError
from deltarag.connectors.importing.ids import record_failure, safe_remote_id

MAX_DEPTH = 6
MAX_ITEMS = 200
PAGE_SIZE = 100


def seed_selections(selections: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str], int]:
    queue: list[dict[str, Any]] = []
    seen: list[str] = []
    discovered = 0
    for item in selections:
        remote_id = str(item["remote_id"])
        if remote_id in seen:
            continue
        seen.append(remote_id)
        if item["kind"] == "file":
            discovered += 1
        queue.append({
            "remote_id": remote_id, "kind": item["kind"], "depth": 0,
            "revision": "", "name": "", "size_bytes": 0,
        })
    return queue, seen, discovered


async def take_slice(reader: Any, job: dict[str, Any]) -> list[dict[str, Any]]:
    """Advance a couple of pages and return files ready to stage."""
    files: list[dict[str, Any]] = []
    pages = 0
    queue: list[dict[str, Any]] = job["queue"]
    seen = set(job["seen"])
    known: dict[str, str] = job["known_revisions"]
    counts = job["counts"]
    while queue and pages < 2 and len(files) < 8:
        head = queue[0]
        if head["kind"] == "file":
            files.append(queue.pop(0))
            continue
        if files:
            break
        if int(head["depth"]) >= MAX_DEPTH:
            queue.pop(0)
            counts["skipped_budget"] += 1
            continue
        page = await reader.list_children(head["remote_id"], head.get("cursor") or None, limit=PAGE_SIZE)
        if not isinstance(page, ConnectorPage):
            raise ConnectorReadError("page")
        pages += 1
        items = list(page.items)
        if len(items) > PAGE_SIZE and not page.next_cursor:
            raise ConnectorReadError("page")
        for node in items[:PAGE_SIZE]:
            remote_id = safe_remote_id(node.remote_id)
            if remote_id is None:
                record_failure(job, "item", "invalid")
                continue
            if remote_id in seen:
                continue
            seen.add(remote_id)
            if node.kind == "folder":
                if int(head["depth"]) + 1 >= MAX_DEPTH:
                    counts["skipped_budget"] += 1
                    continue
                queue.append({
                    "remote_id": remote_id, "kind": "folder", "depth": int(head["depth"]) + 1,
                    "revision": "", "name": node.name, "size_bytes": 0,
                })
                if not node.import_self:
                    continue
            revision = node.revision or ""
            if revision and known.get(remote_id) == revision:
                counts["unchanged"] += 1
                continue
            if int(counts["discovered"]) >= MAX_ITEMS:
                counts["skipped_budget"] += 1
                continue
            counts["discovered"] += 1
            if node.size_bytes > 20 * 1024 * 1024:
                record_failure(job, remote_id, "too_large")
                continue
            queue.append({
                "remote_id": remote_id, "kind": "file", "depth": int(head["depth"]) + 1,
                "revision": revision, "name": node.name, "size_bytes": node.size_bytes,
            })
        if page.next_cursor:
            head["cursor"] = page.next_cursor
        else:
            queue.pop(0)
    job["seen"] = list(seen)
    return files
