"""Scoring rules for the LightRAG LivingDocBench run.

LightRAG keeps a single graph. After the official delete of version 1, a
bitemporal point-in-time question and a cross-version diff have no operator
to call. Those rows stay unscored. An anti-ghost row is a ghost when the
version-1 anchor, which the frozen fixture proves is absent from version 2,
shows up in the answer or in the retrieved context.
"""

from __future__ import annotations

NOT_APPLICABLE = {
    "bitemporal_pit": (
        "single current graph; no valid_time x tx_time query without an application-side clock"
    ),
    "cross_version_diff": (
        "official delete leaves only the replacement document; no cross-version diff operator"
    ),
}


def normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def contains_anchor(haystack: str, anchor: str) -> bool:
    needle = normalize(anchor)
    return bool(needle) and needle in normalize(haystack)


def phase_delta(before: dict, after: dict, wall_seconds: float) -> dict:
    return {
        "calls": int(after["call_count"]) - int(before["call_count"]),
        "prompt_tokens": int(after["prompt_tokens"]) - int(before["prompt_tokens"]),
        "completion_tokens": int(after["completion_tokens"]) - int(before["completion_tokens"]),
        "cny": round(float(after["cny"]) - float(before["cny"]), 6),
        "wall_seconds": round(wall_seconds, 3),
    }


def verified_pairs(catalog: dict) -> list[dict]:
    rows = []
    for doc in catalog["documents"]:
        if doc.get("status") != "verified_local":
            continue
        versions = doc.get("versions") or []
        if len(versions) != 2 or any("path" not in rev or "sha256" not in rev for rev in versions):
            continue
        rows.append(doc)
    return rows
