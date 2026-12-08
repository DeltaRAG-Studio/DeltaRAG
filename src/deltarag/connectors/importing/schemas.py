"""HTTP bodies for connector import jobs and watchers."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ImportStatus = Literal["queued", "running", "completed", "partial", "failed", "stopped"]
WatchStatus = Literal["active", "paused", "stopped"]


class ImportSelection(BaseModel):
    remote_id: str = Field(min_length=1, max_length=200)
    kind: Literal["file", "folder"]


class ImportCreateRequest(BaseModel):
    resource_id: str = Field(min_length=1, max_length=80)
    scope_type: Literal["platform", "workspace", "personal"] | None = None
    selections: list[ImportSelection] = Field(min_length=1, max_length=50)
    acknowledge_reader_access: bool = False
    watch: bool = False
    poll_interval_seconds: int = Field(default=300, ge=30, le=86_400)


class ImportSummary(BaseModel):
    discovered: int = 0
    queued: int = 0
    unchanged: int = 0
    failed: int = 0
    skipped_budget: int = 0


class ImportFailure(BaseModel):
    remote_id: str
    code: str
    error: str


class ImportJobResponse(BaseModel):
    job_id: str
    status: ImportStatus
    trigger: Literal["manual", "watch"]
    collection: str
    resource_id: str
    provider_id: str
    issuer_label: str
    watch_id: str | None = None
    summary: ImportSummary
    failures: list[ImportFailure]
    ingest_job_ids: list[str]


class ImportJobList(BaseModel):
    jobs: list[ImportJobResponse]


class WatchResponse(BaseModel):
    watch_id: str
    status: WatchStatus
    resource_id: str
    provider_id: str
    issuer_label: str
    poll_interval_seconds: int
    last_error: str = ""
    job_id: str | None = None


class WatchList(BaseModel):
    watchers: list[WatchResponse]


class WatchActionRequest(BaseModel):
    action: Literal["pause", "resume"]


def job_response(job: dict[str, Any], collection: str) -> ImportJobResponse:
    counts = job.get("counts") or {}
    failures = [ImportFailure.model_validate(item) for item in job.get("failures") or []]
    return ImportJobResponse(
        job_id=str(job["job_id"]),
        status=job["status"],
        trigger=job.get("trigger") or "manual",
        collection=collection,
        resource_id=str(job["resource_id"]),
        provider_id=str(job["provider_id"]),
        issuer_label=str(job["issuer_label"]),
        watch_id=job.get("watch_id") or None,
        summary=ImportSummary(
            discovered=int(counts.get("discovered") or 0),
            queued=int(counts.get("queued") or 0),
            unchanged=int(counts.get("unchanged") or 0),
            failed=int(counts.get("failed") or 0),
            skipped_budget=int(counts.get("skipped_budget") or 0),
        ),
        failures=failures,
        ingest_job_ids=[str(item) for item in job.get("ingest_job_ids") or []][-50:],
    )


def watch_response(watch: dict[str, Any]) -> WatchResponse:
    status = watch.get("status") or "active"
    if status not in {"active", "paused", "stopped"}:
        status = "stopped"
    return WatchResponse(
        watch_id=str(watch["watch_id"]),
        status=status,
        resource_id=str(watch["resource_id"]),
        provider_id=str(watch["provider_id"]),
        issuer_label=str(watch["issuer_label"]),
        poll_interval_seconds=int(watch["poll_interval_seconds"]),
        last_error=str(watch.get("last_error") or ""),
        job_id=watch.get("poll_job_id") or None,
    )
