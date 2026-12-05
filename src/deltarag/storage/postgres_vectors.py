from __future__ import annotations

from typing import Any

# The existing pgvector columns and HNSW indexes use vector(1024).
POSTGRES_VECTOR_DIMENSIONS = 1024


def vector_literal(vector: list[float] | None) -> str | None:
    if vector is None:
        return None
    if len(vector) > POSTGRES_VECTOR_DIMENSIONS:
        raise ValueError(
            f"PostgreSQL supports at most {POSTGRES_VECTOR_DIMENSIONS} embedding dimensions"
        )
    # Zero padding preserves cosine similarity and keeps existing indexes usable.
    components = [f"{component:.7g}" for component in vector]
    components.extend(["0"] * (POSTGRES_VECTOR_DIMENSIONS - len(vector)))
    return "[" + ",".join(components) + "]"


def parse_vector(value: Any, dimensions: int) -> list[float] | None:
    if value is None:
        return None
    components = value.strip("[]").split(",") if isinstance(value, str) else list(value)
    return [float(component) for component in components[:dimensions] if component != ""]
