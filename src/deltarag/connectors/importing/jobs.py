"""Create import jobs and advance their durable walk."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from deltarag.connectors.importing.authz import background_gate, resolve_job_connector
from deltarag.connectors.importing.catalog import ConnectorDenied, ConnectorReadError
from deltarag.connectors.importing.ids import public_error, record_failure
from deltarag.connectors.importing.staging import resume_inflight, settle_ingest, stage_file
from deltarag.connectors.importing.store import (
    add_index,
    create_watch,
    get_record,
    job_key,
    put_job,
    update_watch,
    watch_key,
)
from deltarag.connectors.importing.walk import seed_selections, take_slice

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
_STOPS = {"workspace_closed", "account_inactive", "collection_denied", "connector_denied"}


def _counts() -> dict[str, int]:
    return {"discovered": 0, "queued": 0, "unchanged": 0, "failed": 0, "skipped_budget": 0}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def new_job(
    base: dict[str, Any], selections: list[dict[str, Any]], *, trigger: str, watch_id: str | None,
) -> dict[str, Any]:
    queue, seen, discovered = seed_selections(selections)
    counts = _counts()
    counts["discovered"] = discovered
    now = _now()
    return {
        "tenant_id": base["tenant_id"], "collection_id": base["collection_id"],
        "collection_name": base["collection_name"], "resource_id": base["resource_id"],
        "scope_type": base.get("scope_type", ""),
        "provider_id": base["provider_id"], "issuer_label": base["issuer_label"],
        "initiator_user_id": base["initiator_user_id"], "api_key_id": base.get("api_key_id") or "",
        "job_id": "cij_" + uuid4().hex, "trigger": trigger, "watch_id": watch_id, "status": "queued",
        "queue": queue, "seen": seen, "counts": counts, "failures": [], "staged": {}, "inflight": {},
        "ingest_job_ids": [], "known_revisions": dict(base.get("known_revisions") or {}),
        "attempts": 0, "error": "", "created_at": now, "updated_at": now,
    }


def _finalize(job: dict[str, Any], *, forced: bool) -> None:
    if forced:
        job["counts"]["skipped_budget"] += sum(1 for item in job["queue"] if item["kind"] == "file")
    failed, queued, unchanged = (job["counts"][key] for key in ("failed", "queued", "unchanged"))
    job["status"] = "partial" if failed and (queued or unchanged) else "failed" if failed else "completed"
    job["queue"] = []


async def _note_watch(svc: Any, job: dict[str, Any]) -> None:
    watch_id = job.get("watch_id")
    if not watch_id or job["status"] in {"queued", "running"}:
        return
    revisions = dict(job["known_revisions"])

    def mutate(current: dict[str, Any]) -> dict[str, Any]:
        current["revisions"] = {**dict(current.get("revisions") or {}), **revisions}
        current["poll_job_id"] = ""
        if current.get("status") == "paused":
            return current
        if job["status"] == "stopped":
            current["status"] = "stopped"
            current["last_error"] = str(job.get("error") or "stopped")
            return current
        if job["trigger"] != "watch":
            return current
        retrying = job["status"] == "failed" and int(job["attempts"]) >= MAX_ATTEMPTS
        current["retry"] = int(current.get("retry") or 0) + 1 if retrying else 0
        current["last_error"] = public_error("unavailable") if retrying else ""
        delay = int(current["poll_interval_seconds"])
        if retrying:
            delay = min(6 * 3600, delay * (2 ** min(int(current["retry"]), 4)))
        current["next_poll_at"] = (datetime.now(UTC) + timedelta(seconds=delay)).isoformat()
        return current

    await update_watch(svc.storage, str(watch_id), mutate)


async def step_job(svc: Any, job_id: str) -> bool:
    job = await get_record(svc.storage, job_key(job_id))
    if job is None or job.get("status") not in {"queued", "running"}:
        return False
    job["status"] = "running"
    reason = await background_gate(svc, job)
    if reason:
        job["status"], job["error"] = "stopped", reason
    elif int(job["attempts"]) >= MAX_ATTEMPTS:
        if await settle_ingest(svc, job):
            _finalize(job, forced=True)
    else:
        connector = await resolve_job_connector(svc, job)
        if connector is None:
            job["status"], job["error"] = "stopped", "connector_denied"
        else:
            await _advance(svc, job, connector)
    await put_job(svc.storage, job)
    await _note_watch(svc, job)
    if job["status"] not in {"queued", "running"}:
        logger.info("connector import %s %s", job["job_id"], job["status"])
    return True


async def _advance(svc: Any, job: dict[str, Any], connector: Any) -> None:
    await resume_inflight(svc, job)
    try:
        files = await take_slice(connector.reader, job)
    except ConnectorDenied:
        job["status"], job["error"] = "stopped", "connector_denied"
        return
    except ConnectorReadError:
        job["attempts"] += 1
        if int(job["attempts"]) == 1:
            record_failure(job, "item", "unavailable")
        return
    for index, item in enumerate(files):
        signal = await stage_file(svc, job, item, connector=connector)
        if signal in _STOPS or (signal == "unavailable" and int(job["attempts"]) >= MAX_ATTEMPTS):
            job["queue"][0:0] = files[index + 1 :]
            break
    if job["status"] == "stopped":
        return
    forced = int(job["attempts"]) >= MAX_ATTEMPTS
    if (forced or not job["queue"]) and await settle_ingest(svc, job):
        _finalize(job, forced=forced)


async def step_watch(svc: Any, watch_id: str) -> bool:
    watch = await get_record(svc.storage, watch_key(watch_id))
    if watch is None or watch.get("removed") or watch.get("status") != "active":
        return False
    if watch.get("poll_job_id"):
        return False
    if str(watch.get("next_poll_at") or "") > _now():
        return False
    reason = await background_gate(svc, watch)
    if reason:
        detail = reason or "connector_denied"
        await update_watch(svc.storage, watch_id, lambda current: {**current, "status": "stopped", "last_error": detail})
        return True
    base = {**watch, "known_revisions": dict(watch.get("revisions") or {})}
    job = new_job(base, list(watch["selections"]), trigger="watch", watch_id=watch_id)
    await put_job(svc.storage, job)
    await add_index(svc.storage, "jobs", str(job["job_id"]))

    def attach(current: dict[str, Any]) -> dict[str, Any]:
        if current.get("status") != "active":
            return current
        current["poll_job_id"] = job["job_id"]
        return current

    await update_watch(svc.storage, watch_id, attach)
    return True


async def create_import(
    svc: Any, caller: dict[str, Any], collection: Any, connector: Any, selections: list[dict[str, Any]],
    *, watch: bool, interval: int,
) -> dict[str, Any]:
    base = {
        "tenant_id": caller["tenant_id"], "collection_id": collection.collection_id,
        "collection_name": collection.name, "resource_id": connector.resource_id,
        "scope_type": connector.scope_type,
        "provider_id": connector.provider_id, "issuer_label": connector.issuer_label,
        "initiator_user_id": caller["user_id"], "api_key_id": caller.get("api_key_id") or "",
    }
    watch_id = None
    if watch:
        watch_id = "ciw_" + uuid4().hex
        now = datetime.now(UTC)
        record = {
            **base, "watch_id": watch_id, "status": "active", "selections": selections, "revisions": {},
            "poll_interval_seconds": interval, "poll_job_id": "", "retry": 0, "last_error": "",
            "removed": False, "next_poll_at": (now + timedelta(seconds=interval)).isoformat(),
            "created_at": now.isoformat(),
        }
        await create_watch(svc.storage, record)
        await add_index(svc.storage, "watches", watch_id)
    job = new_job(base, selections, trigger="manual", watch_id=watch_id)
    await put_job(svc.storage, job)
    await add_index(svc.storage, "jobs", str(job["job_id"]))
    return job
