from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

PartitionTable = Literal["chunks_active", "chunks_staged", "chunks_history"]


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def intersect_valid(
    vf_old: datetime,
    vt_old: datetime | None,
    vf_new: datetime,
    vt_new: datetime | None,
) -> tuple[datetime, datetime | None] | None:
    """Return non-empty intersection [lo, hi) of two half-open valid intervals, or None if disjoint."""
    vf_o = ensure_utc(vf_old)
    vt_o = ensure_utc(vt_old) if vt_old is not None else None
    vf_n = ensure_utc(vf_new)
    vt_n = ensure_utc(vt_new) if vt_new is not None else None

    lo = max(vf_o, vf_n)
    if vt_o is None:
        hi = vt_n
    elif vt_n is None:
        hi = vt_o
    else:
        hi = min(vt_o, vt_n)

    if hi is not None and lo >= hi:
        return None
    return lo, hi


def subtract_valid(
    vf_old: datetime,
    vt_old: datetime | None,
    vf_new: datetime,
    vt_new: datetime | None,
) -> list[tuple[datetime, datetime | None]] | None:
    """Compute exact `old - intersection(old, new)`.

    Returns:
    - `None` if `old` and `new` are disjoint (caller MUST NOT close/modify `old`).
    - Otherwise a list of 0, 1, or 2 non-empty residual intervals `[vf, vt)` to emit under the new Tx.
    """
    inter = intersect_valid(vf_old, vt_old, vf_new, vt_new)
    if inter is None:
        return None
    lo, hi = inter
    vf_o = ensure_utc(vf_old)
    vt_o = ensure_utc(vt_old) if vt_old is not None else None

    residuals: list[tuple[datetime, datetime | None]] = []
    if vf_o < lo:
        residuals.append((vf_o, lo))
    if hi is not None and (vt_o is None or hi < vt_o):
        residuals.append((hi, vt_o))
    return residuals


def partition_for_valid(
    vf: datetime,
    vt: datetime | None,
    now: datetime,
) -> PartitionTable:
    """Route a current-truth (`tx_to = INF`) fact to active, staged, or history by `now`."""
    vf_u = ensure_utc(vf)
    vt_u = ensure_utc(vt) if vt is not None else None
    now_u = ensure_utc(now)

    if vf_u <= now_u and (vt_u is None or vt_u > now_u):
        return "chunks_active"
    if vf_u > now_u:
        return "chunks_staged"
    return "chunks_history"
