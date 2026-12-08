"""Stable source identity and upstream fingerprints for a later import."""

from __future__ import annotations

import base64
import hashlib
import re

from deltarag.connectors.errors import ProviderFailure

_NAME = re.compile(r"[<>:\"|?*\x00-\x1f\x7f]+")


def clean_name(value: str) -> str:
    text = "".join(ch for ch in value if ch >= " " and ch != "\x7f")
    text = _NAME.sub("_", text.replace("\\", "/").split("/")[-1]).strip(" .")
    stem, separator, extension = text.rpartition(".")
    if separator and stem and re.fullmatch(r"[A-Za-z0-9]{1,12}", extension):
        return f"{stem[:107]}.{extension}"
    return (text or "document")[:120]


def upstream_revision(value: str) -> str:
    return "".join(ch for ch in value if ch >= " " and ch != "\x7f")[:200]


def fingerprint(provider: str, revision: str) -> str:
    material = f"{provider}\n{upstream_revision(revision)}".encode()
    return "sha256:" + hashlib.sha256(material).hexdigest()


def source_identity(provider: str, native: str) -> str:
    native = upstream_revision(native).replace(" ", "")
    if not native or "://" in native:
        raise ProviderFailure("validation")
    return f"{provider}:{native}"[:400]


def external_id(scope_type: str, scope_id: str, connector_id: str, source: str) -> str:
    return f"connector:{scope_type}:{scope_id}:{connector_id}:{source}"[:700]


def listed_item(
    *,
    item_id: str,
    name: str,
    kind: str,
    mime_type: str,
    provider: str,
    native: str,
    revision: str,
    downloadable: bool,
) -> dict[str, object]:
    if kind not in {"folder", "file", "page"} or "://" in item_id or len(item_id) > 500:
        raise ProviderFailure("validation")
    return {
        "item_id": item_id,
        "name": clean_name(name),
        "kind": kind,
        "mime_type": (mime_type or "application/octet-stream")[:120],
        "source_identity": source_identity(provider, native),
        "fingerprint": fingerprint(provider, revision or native),
        "upstream_revision": upstream_revision(revision),
        "downloadable": downloadable,
    }


def downloaded(
    *,
    item_id: str,
    filename: str,
    media_type: str,
    data: bytes,
    text: str | None,
    provider: str,
    native: str,
    revision: str,
    truncated: bool = False,
) -> dict[str, object]:
    if text is not None and len(text) > 1_000_000:
        raise ProviderFailure("validation")
    body: dict[str, object] = {
        "item_id": item_id,
        "filename": clean_name(filename),
        "media_type": media_type[:120],
        "byte_length": len(data),
        "truncated": truncated,
        "text": text,
        "source_identity": source_identity(provider, native),
        "fingerprint": fingerprint(provider, revision or native),
        "upstream_revision": upstream_revision(revision),
        "content_fingerprint": "sha256:" + hashlib.sha256(data).hexdigest(),
    }
    if text is None:
        body["content_base64"] = base64.b64encode(data).decode("ascii")
    return body
