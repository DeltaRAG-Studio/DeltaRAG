"""CAS-backed import jobs, watchers, source labels, and the worker claim."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from typing import Any

INDEX_KEY = "connector-import:index"
CLAIM_KEY = "connector-import:claim"
LEASE_SECONDS = 20


class _Keep:
    pass


KEEP = _Keep()


def job_key(job_id: str) -> str:
    return f"connector-import:job:{job_id}"


def watch_key(watch_id: str) -> str:
    return f"connector-import:watch:{watch_id}"


def source_key(collection_id: str) -> str:
    return f"connector-import:sources:{collection_id}"


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def cas_update(storage: Any, key: str, mutate: Any, *, attempts: int = 8) -> Any:
    for _ in range(attempts):
        row = await storage.get_setting(key)
        current = copy.deepcopy(row[0]) if row else None
        expected = row[1] if row else None
        updated = mutate(current)
        if updated is KEEP:
            return current
        if await storage.compare_and_put_setting(key, updated, expected):
            return updated
    raise RuntimeError("Connector import state changed concurrently.")


def _index(current: Any) -> dict[str, list[str]]:
    data = current if isinstance(current, dict) else {}
    return {
        "jobs": [str(item) for item in data.get("jobs") or []],
        "watches": [str(item) for item in data.get("watches") or []],
    }


async def load_index(storage: Any) -> dict[str, list[str]]:
    row = await storage.get_setting(INDEX_KEY)
    return _index(row[0] if row else None)


async def add_index(storage: Any, field: str, item_id: str) -> None:
    def mutate(current: Any) -> dict[str, list[str]]:
        data = _index(current)
        if item_id not in data[field]:
            data[field].append(item_id)
            data[field] = data[field][-200:]
        return data

    await cas_update(storage, INDEX_KEY, mutate)


async def remove_index(storage: Any, field: str, item_id: str) -> None:
    def mutate(current: Any) -> dict[str, list[str]]:
        data = _index(current)
        data[field] = [item for item in data[field] if item != item_id]
        return data

    await cas_update(storage, INDEX_KEY, mutate)


async def try_claim(storage: Any, holder: str) -> bool:
    now = _now()

    def mutate(current: Any) -> Any:
        owner = (current or {}).get("holder") if isinstance(current, dict) else ""
        until = _parse(current.get("until")) if isinstance(current, dict) else None
        if owner and owner != holder and until and until > now:
            return KEEP
        return {"holder": holder, "until": (now + timedelta(seconds=LEASE_SECONDS)).isoformat()}

    try:
        updated = await cas_update(storage, CLAIM_KEY, mutate)
    except RuntimeError:
        return False
    return isinstance(updated, dict) and updated.get("holder") == holder


async def renew_claim(storage: Any, holder: str) -> bool:
    now = _now()

    def mutate(current: Any) -> Any:
        if not isinstance(current, dict) or current.get("holder") != holder:
            return KEEP
        return {"holder": holder, "until": (now + timedelta(seconds=LEASE_SECONDS)).isoformat()}

    updated = await cas_update(storage, CLAIM_KEY, mutate)
    return isinstance(updated, dict) and updated.get("holder") == holder


async def release_claim(storage: Any, holder: str) -> None:
    def mutate(current: Any) -> Any:
        if not isinstance(current, dict) or current.get("holder") != holder:
            return KEEP
        return {"holder": "", "until": _now().isoformat()}

    await cas_update(storage, CLAIM_KEY, mutate)


async def get_record(storage: Any, key: str) -> dict[str, Any] | None:
    row = await storage.get_setting(key)
    if not row or not isinstance(row[0], dict):
        return None
    return row[0]


async def put_job(storage: Any, job: dict[str, Any]) -> None:
    job["updated_at"] = _now().isoformat()
    await storage.put_setting(job_key(str(job["job_id"])), job)


async def create_watch(storage: Any, watch: dict[str, Any]) -> None:
    watch["updated_at"] = _now().isoformat()

    def mutate(current: Any) -> Any:
        if current is not None:
            return KEEP
        return watch

    await cas_update(storage, watch_key(str(watch["watch_id"])), mutate)


async def update_watch(storage: Any, watch_id: str, mutate: Any) -> dict[str, Any] | None:
    def apply(current: Any) -> Any:
        if not isinstance(current, dict) or current.get("removed"):
            return KEEP
        updated = mutate(copy.deepcopy(current))
        if updated is KEEP:
            return KEEP
        updated["updated_at"] = _now().isoformat()
        return updated

    result = await cas_update(storage, watch_key(watch_id), apply)
    if not isinstance(result, dict) or result.get("removed"):
        return None
    return result


async def remember_source(
    storage: Any, collection_id: str, external_id: str, provider_id: str, issuer_label: str,
) -> None:
    def mutate(current: Any) -> dict[str, Any]:
        data = current if isinstance(current, dict) else {}
        items = dict(data.get("items") or {})
        items[external_id] = {"provider_id": provider_id, "issuer_label": issuer_label}
        return {"items": items}

    await cas_update(storage, source_key(collection_id), mutate)


async def load_source_index(storage: Any, collection_id: str) -> dict[str, Any]:
    row = await storage.get_setting(source_key(collection_id))
    items = row[0].get("items") if row and isinstance(row[0], dict) else {}
    return items if isinstance(items, dict) else {}
