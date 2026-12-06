"""Citation and time-travel checks for pinned public PDF revisions."""

from stage0_checks import MICROSECOND, check, occurrence, search
from stage0_corpus import PUBLIC_RELOCATED, PUBLIC_REMOVED

from deltarag.engine.service import DeltaRAGService
from deltarag.models import DiffReceipt


async def public_temporal_checks(
    service: DeltaRAGService, draft: DiffReceipt, final: DiffReceipt
) -> list[dict]:
    results = []
    viewpoints = (
        ("latest final", None, None, final.version, 5),
        ("valid time before final", final.valid_from - MICROSECOND, None, draft.version, 6),
        ("valid time at final", final.valid_from, None, final.version, 5),
        ("transaction time before final", final.valid_from, draft.committed_at, draft.version, 6),
    )
    for label, valid, recorded, version, page in viewpoints:
        hits = await search(service, PUBLIC_RELOCATED, valid=valid, recorded=recorded)
        results.append(
            occurrence(f"{label}: relocated source citation", hits, PUBLIC_RELOCATED, page=page)
        )
        # Check every returned hit, including candidates that do not carry the gold marker.
        observed = sorted({hit.chunk.version for hit in hits})
        results.append(
            check(f"{label}: isolated version", observed == [version], versions=observed)
        )
    historical = await search(service, PUBLIC_REMOVED, valid=draft.valid_from)
    results.append(occurrence("history: retained draft notice", historical, PUBLIC_REMOVED, page=1))
    latest = await search(service, PUBLIC_REMOVED)
    results.append(
        check(
            "latest: draft notice absent",
            all(
                hit.chunk.version == final.version and PUBLIC_REMOVED not in hit.chunk.text_content
                for hit in latest
            ),
        )
    )
    return results
