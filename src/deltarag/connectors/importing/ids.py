"""Deterministic external ids and sanitized import errors."""

from __future__ import annotations

import hashlib
import re

_REMOTE = re.compile(r"^[^\x00-\x1f\x7f]{1,200}\Z")
ERRORS = {
    "missing": "The remote item is no longer available.",
    "too_large": "The remote file exceeds the import size limit.",
    "unavailable": "The connector could not be read. Retry later.",
    "denied": "Connector access was denied.",
    "invalid": "The remote item could not be imported.",
}


def connector_external_id(collection_id: str, resource_id: str, remote_id: str) -> str:
    material = f"{collection_id}\n{resource_id}\n{remote_id}"
    return "cx." + hashlib.sha256(material.encode()).hexdigest()


def safe_remote_id(value: object) -> str | None:
    if not isinstance(value, str) or "://" in value or "\\" in value:
        return None
    if any(ord(char) < 32 for char in value) or _REMOTE.fullmatch(value) is None:
        return None
    return value


def valid_label(value: str) -> bool:
    if not value or len(value) > 40 or "://" in value or "\\" in value:
        return False
    return not any(ord(char) < 32 for char in value)


def public_error(code: str) -> str:
    return ERRORS.get(code, ERRORS["invalid"])


def record_failure(job: dict, remote_id: str, code: str) -> None:
    job["counts"]["failed"] = int(job["counts"]["failed"]) + 1
    if len(job["failures"]) >= 40:
        return
    shown = safe_remote_id(remote_id) or "item"
    job["failures"].append({"remote_id": shown, "code": code, "error": public_error(code)})


def safe_filename(name: str) -> str:
    base = (name or "").replace("\\", "/").split("/")[-1]
    cleaned = re.sub(r'[<>:"|?*\x00-\x1f\x7f]', "_", base).strip("._ ")
    if not cleaned or "://" in cleaned:
        cleaned = "import.txt"
    suffix = re.search(r"\.[A-Za-z0-9]{1,16}\Z", cleaned)
    if suffix is None:
        return cleaned[:80] + ".txt"
    return cleaned[:suffix.start()][:80] + suffix[0]


def safe_title(filename: str) -> str:
    stem = safe_filename(filename)
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    return (stem or "import")[:120]
