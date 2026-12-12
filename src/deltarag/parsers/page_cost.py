"""Choose a PDF parse path after fingerprinting, before expensive layout work."""

from contextvars import ContextVar

# Incremental and full layout parsing share the content-addressed embedding cache.
cost_policy: ContextVar[tuple[float, float, float] | None] = ContextVar("page_cost", default=None)


def page_decision(total, mapping, costs):
    parse, lookup, move = costs
    moved = sum(a != b for a, b in mapping.items())
    full = total * parse
    incremental = (total - len(mapping)) * parse + total * lookup + moved * move
    return {
        "strategy": "incremental" if incremental < full else "full_parse",
        "estimated_incremental_ms": round(incremental, 3),
        "estimated_full_ms": round(full, 3),
        "matched": len(mapping),
        "moved": moved,
    }
