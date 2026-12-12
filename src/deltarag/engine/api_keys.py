"""Scoped API keys for calling DeltaRAG tools over HTTP.

Keys are shown once, stored as SHA-256 digests, and bound to one workspace. A key is
the machine equivalent of a member session: it can only read what its workspace owns,
and every scope has to be granted explicitly.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from deltarag.auth import has_permission

KEY_PREFIX = "dr_"

# scope -> human description. Keep this list small and stable: it is the public contract
# for /settings/api and for third-party clients.
API_SCOPES: dict[str, str] = {
    "search:read": "Run retrieval (hybrid search) against the workspace knowledge bases.",
    "docs:read": "List documents, export OKF bundles and compare revisions.",
    "tree:read": "Browse outlines, version trees and snapshots.",
    "time_travel:read": "Run bi-temporal queries at a past business time.",
    "ingest:write": "Create revisions by ingesting text, uploading files or importing OKF bundles.",
    "docs:delete": "Archive documents while retaining version history.",
    "docs:purge": "Permanently delete documents and their history.",
    "web:fetch": "Fetch public URLs with the configured provider.",
    "benchmark:run": "Start retrieval benchmark runs and read their results.",
    "usage:read": "Read token usage aggregates for the workspace.",
}

SCOPE_PERMISSIONS = {
    "search:read": "docs:read",
    "docs:read": "docs:read",
    "tree:read": "docs:read",
    "time_travel:read": "docs:read",
    "usage:read": "docs:read",
    "benchmark:run": "docs:write",
    "ingest:write": "docs:write",
    "docs:delete": "docs:write",
    "docs:purge": "settings:write",
    "web:fetch": "chat:use",
}

ALL_SCOPES = frozenset(API_SCOPES)
WILDCARD_SCOPE = "*"
LEGACY_WILDCARD_SCOPES = frozenset({
    "search:read", "docs:read", "tree:read", "time_travel:read", "ingest:write",
    "docs:delete", "docs:purge", "web:fetch", "benchmark:run", "usage:read",
})


def document_delete_scope(*, hard_delete: bool) -> str:
    return "docs:purge" if hard_delete else "docs:delete"


def generate_key() -> tuple[str, str, str]:
    """Return (plaintext, sha256 digest, display prefix)."""
    plaintext = f"{KEY_PREFIX}{secrets.token_hex(24)}"
    return plaintext, hash_key(plaintext), display_prefix(plaintext)


def hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.strip().encode("utf-8")).hexdigest()


def display_prefix(plaintext: str) -> str:
    # Enough to recognise a key in a list, never enough to reconstruct it.
    return plaintext[:11]


def looks_like_api_key(token: str) -> bool:
    return token.startswith(KEY_PREFIX) and len(token) >= len(KEY_PREFIX) + 16


def normalise_scopes(scopes: list[str]) -> list[str]:
    cleaned = {s.strip() for s in scopes if s and s.strip()}
    if WILDCARD_SCOPE in cleaned:
        return [WILDCARD_SCOPE]
    unknown = cleaned - ALL_SCOPES
    if unknown:
        raise ValueError(f"Unknown scope(s): {', '.join(sorted(unknown))}")
    if not cleaned:
        raise ValueError("At least one scope is required.")
    return sorted(cleaned)


def key_can(key: dict[str, Any], scope: str) -> bool:
    scopes = set(key.get("scopes") or [])
    return scope in scopes or (WILDCARD_SCOPE in scopes and scope in LEGACY_WILDCARD_SCOPES)


def account_allows_scope(user: dict[str, Any], scope: str) -> bool:
    permission = SCOPE_PERMISSIONS.get(scope)
    if permission is None:
        return False
    role = user["role"]
    return has_permission(role, permission) and has_permission(user.get("effective_role") or role, permission)


def public_key_view(key: dict[str, Any]) -> dict[str, Any]:
    return {
        "key_id": key["key_id"],
        "name": key["name"],
        "prefix": key["prefix"],
        "scopes": list(key.get("scopes") or []),
        "created_by": key.get("created_by") or "",
        "created_at": key.get("created_at"),
        "last_used_at": key.get("last_used_at"),
        "revoked": bool(key.get("revoked_at")),
    }
