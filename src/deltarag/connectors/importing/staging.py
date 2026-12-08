"""Read one remote file and hand it to the existing ingest worker."""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from deltarag.connectors.importing.authz import background_gate
from deltarag.connectors.importing.catalog import (
    ConnectorDenied,
    ConnectorItemMissing,
    ConnectorReadError,
    ConnectorTooLarge,
)
from deltarag.connectors.importing.ids import (
    connector_external_id,
    record_failure,
    safe_filename,
    safe_title,
)
from deltarag.connectors.importing.store import put_job, remember_source
from deltarag.storage.tenant_context import tenant_scope

logger = logging.getLogger(__name__)
MAX_FILE_BYTES = 20 * 1024 * 1024


def _write_temp(content: bytes, filename: str) -> Path:
    descriptor, name = tempfile.mkstemp(prefix="cx_", suffix=Path(safe_filename(filename)).suffix)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
    except OSError:
        Path(name).unlink(missing_ok=True)
        raise
    return Path(name)


def _remember(
    job: dict[str, Any], external_id: str, remote_id: str, revision: str,
    ingest_id: str, *, count: bool,
) -> None:
    job["staged"][external_id] = revision
    job["inflight"].pop(external_id, None)
    job.setdefault("pending_ingest", {})[ingest_id] = {"remote_id": remote_id, "revision": revision}
    if count:
        job["counts"]["queued"] += 1


async def _adopt(svc: Any, job: dict[str, Any], external_id: str) -> str | None:
    with tenant_scope(str(job["tenant_id"])):
        collection = await svc.storage.get_collection_by_id(str(job["collection_id"]))
        if collection is None:
            return None
        rows = await svc.list_ingest_jobs(collection.name, limit=200)
    mark = job.get("inflight", {}).get(external_id, {}).get("started_at") or job["created_at"]
    started_at = datetime.fromisoformat(mark)
    match = next((
        row for row in rows if row.external_id == external_id and row.status != "FAILED"
        and row.enqueued_at >= started_at
    ), None)
    if match is None:
        return None
    if match.job_id not in job["ingest_job_ids"]:
        job["ingest_job_ids"].append(match.job_id)
        job["counts"]["queued"] += 1
    return match.job_id


async def settle_ingest(svc: Any, job: dict[str, Any]) -> bool:
    pending = job.get("pending_ingest") or {}
    with tenant_scope(job["tenant_id"]):
        for ingest_id, item in list(pending.items()):
            row = await svc.storage.get_ingest_job(job["collection_id"], ingest_id)
            if row is not None and row.status in {"QUEUED", "PARSING"}:
                continue
            if row is not None and row.status in {"COMMITTED", "READY"}:
                job["known_revisions"][item["remote_id"]] = item["revision"]
            else:
                record_failure(job, item["remote_id"], "invalid")
            pending.pop(ingest_id)
    return not pending


async def _enqueue(
    svc: Any, job: dict[str, Any], connector: Any, remote_id: str, external_id: str,
    revision: str, payload: Any,
) -> str:
    too_large = len(payload.content) > MAX_FILE_BYTES
    if too_large or not payload.content or "://" in (payload.filename or ""):
        record_failure(job, remote_id, "too_large" if too_large else "invalid")
        job["inflight"].pop(external_id, None)
        return ""
    path = _write_temp(payload.content, payload.filename or remote_id)
    try:
        reason = await background_gate(svc, job)
        if reason:
            job["status"], job["error"] = "stopped", reason
            job["inflight"].pop(external_id, None)
            return reason
        job["inflight"][external_id]["revision"] = revision
        job["inflight"][external_id]["started_at"] = datetime.now(UTC).isoformat()
        await put_job(svc.storage, job)
        with tenant_scope(str(job["tenant_id"])):
            collection = await svc.storage.get_collection_by_id(str(job["collection_id"]))
            if collection is None or collection.tenant_id != job["tenant_id"]:
                job["status"], job["error"] = "stopped", "collection_denied"
                return "collection_denied"
            ingested = await svc.enqueue_file_ingest(
                collection_name=collection.name, external_id=external_id, file_path=path,
                source_filename=safe_filename(payload.filename or "import.txt"),
                title=safe_title(payload.filename or "import.txt"), async_embed=True,
                initiator_user_id=str(job["initiator_user_id"]),
            )
    except Exception:
        logger.warning("connector enqueue failed")
        job["attempts"] += 1
        record_failure(job, remote_id, "unavailable")
        job["inflight"].pop(external_id, None)
        return "unavailable"
    finally:
        path.unlink(missing_ok=True)
    _remember(job, external_id, remote_id, revision, ingested.job_id, count=True)
    if ingested.job_id not in job["ingest_job_ids"]:
        job["ingest_job_ids"].append(ingested.job_id)
    await remember_source(
        svc.storage, str(job["collection_id"]), external_id, connector.provider_id, connector.issuer_label,
    )
    return ""


async def stage_file(svc: Any, job: dict[str, Any], item: dict[str, Any], *, connector: Any) -> str:
    remote_id = str(item["remote_id"])
    if connector is None or connector.issuer_label != job["issuer_label"]:
        record_failure(job, remote_id, "denied")
        return ""
    reason = await background_gate(svc, job)
    if reason:
        job["status"], job["error"] = "stopped", reason
        return reason
    revision = str(item.get("revision") or "")
    try:
        if not revision:
            node = await connector.reader.stat(remote_id)
            if node is None:
                record_failure(job, remote_id, "missing")
                return ""
            revision = node.revision or revision
            item = {**item, "name": node.name or item.get("name") or ""}
    except ConnectorDenied:
        job["status"], job["error"] = "stopped", "connector_denied"
        return "connector_denied"
    except ConnectorReadError as exc:
        if exc.code == "unavailable":
            job["attempts"] += 1
        record_failure(job, remote_id, exc.code)
        return "unavailable" if exc.code == "unavailable" else ""
    if revision and job["known_revisions"].get(remote_id) == revision:
        job["counts"]["unchanged"] += 1
        return ""
    external_id = connector_external_id(str(job["collection_id"]), connector.resource_id, remote_id)
    if job["staged"].get(external_id) == revision:
        job["counts"]["unchanged"] += 1
        return ""
    pending = job["inflight"].get(external_id)
    pending_revision = pending.get("revision") if isinstance(pending, dict) else pending
    if pending_revision == revision and (adopted := await _adopt(svc, job, external_id)):
        _remember(job, external_id, remote_id, revision, adopted, count=False)
        return ""
    job["inflight"][external_id] = {"revision": revision, "remote_id": remote_id, "name": item.get("name") or ""}
    await put_job(svc.storage, job)
    try:
        payload = await connector.reader.read_file(remote_id, max_bytes=MAX_FILE_BYTES)
    except ConnectorDenied:
        job["status"], job["error"] = "stopped", "connector_denied"
        job["inflight"].pop(external_id, None)
        return "connector_denied"
    except ConnectorReadError as exc:
        job["inflight"].pop(external_id, None)
        if not isinstance(exc, (ConnectorItemMissing, ConnectorTooLarge)):
            job["attempts"] += 1
        record_failure(job, remote_id, exc.code)
        return "unavailable" if exc.code == "unavailable" else ""
    except Exception:
        logger.warning("connector read failed")
        job["inflight"].pop(external_id, None)
        job["attempts"] += 1
        record_failure(job, remote_id, "unavailable")
        return "unavailable"
    final_revision = payload.revision or revision or "sha256:" + hashlib.sha256(payload.content).hexdigest()
    if job["known_revisions"].get(remote_id) == final_revision:
        job["counts"]["unchanged"] += 1
        job["inflight"].pop(external_id, None)
        return ""
    return await _enqueue(svc, job, connector, remote_id, external_id, final_revision, payload)


async def resume_inflight(svc: Any, job: dict[str, Any]) -> str:
    """Finish or requeue files whose bytes were copied but not recorded."""
    inflight = job.get("inflight") if isinstance(job.get("inflight"), dict) else {}
    for external_id, pending in list(inflight.items()):
        if not isinstance(pending, dict):
            job["inflight"].pop(external_id, None)
            continue
        if adopted := await _adopt(svc, job, external_id):
            _remember(job, external_id, str(pending["remote_id"]), str(pending["revision"]), adopted, count=False)
            continue
        job["inflight"].pop(external_id, None)
        job["queue"].insert(0, {
            "remote_id": pending["remote_id"], "kind": "file", "depth": 0,
            "revision": pending["revision"], "name": pending.get("name") or "", "size_bytes": 0,
        })
    return ""
