"""Versioned document attributes and the snapshot filter applied before recall."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_KEYWORD_OPS = frozenset({"eq", "in"})
_DATE_OPS = frozenset({"gte", "lt"})
_OPS = _KEYWORD_OPS | _DATE_OPS


class KeepMetadata:
    """Omit the metadata argument and copy the previous version's attributes."""


KEEP_METADATA = KeepMetadata()


def _key(value: object) -> str:
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise ValueError(
            "Metadata field names must start with a letter and use at most 64 letters, digits, or underscores."
        )
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError(f"Metadata field {field} must be a non-empty string of at most 200 characters.")
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"Metadata field {field} cannot contain control characters.")
    return value.strip()


def _calendar_date(value: str, field: str) -> str:
    text = _text(value, field)
    if not _DATE.fullmatch(text):
        raise ValueError(f"Metadata field {field} expects a YYYY-MM-DD date.")
    year, month, day = (int(part) for part in text.split("-"))
    try:
        date(year, month, day)
    except ValueError as exc:
        raise ValueError(f"Metadata field {field} expects a real calendar date.") from exc
    return text


def normalize_attributes(raw: dict) -> list[tuple[str, str, str]]:
    """Return ``(key, value, kind)`` rows. A calendar date is stored as ``date``."""
    if not isinstance(raw, dict):
        raise ValueError("metadata must be an object.")  # noqa: TRY004
    if len(raw) > 32:
        raise ValueError("metadata accepts at most 32 fields.")
    rows: list[tuple[str, str, str]] = []
    for key, value in raw.items():
        name = _key(key)
        text = _text(value, name)
        kind = "keyword"
        if _DATE.fullmatch(text):
            try:
                _calendar_date(text, name)
            except ValueError:
                kind = "keyword"
            else:
                kind = "date"
        rows.append((name, text, kind))
    return rows


@dataclass(frozen=True)
class FieldConstraint:
    key: str
    equals: str | None = None
    members: tuple[str, ...] | None = None
    start: str | None = None
    end: str | None = None


@dataclass(frozen=True)
class MetadataFilter:
    fields: tuple[FieldConstraint, ...]


def parse_filter(raw: dict | None) -> MetadataFilter | None:
    """Validate a search filter. An empty object means no filter."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("metadata_filter must be an object.")  # noqa: TRY004
    if not raw:
        return None
    if len(raw) > 16:
        raise ValueError("metadata_filter accepts at most 16 fields.")
    fields: list[FieldConstraint] = []
    for key, spec in raw.items():
        name = _key(key)
        if not isinstance(spec, dict) or not spec:
            raise ValueError(f"metadata_filter field {name} needs an operator.")
        unknown = set(spec) - _OPS
        if unknown:
            raise ValueError(f"Unsupported metadata operator: {min(unknown)}.")
        if (set(spec) & _KEYWORD_OPS) and (set(spec) & _DATE_OPS):
            raise ValueError(f"Metadata field {name} mixes keyword and date operators.")
        equals = members = start = end = None
        if "eq" in spec:
            equals = _text(spec["eq"], name)
        if "in" in spec:
            values = spec["in"]
            if not isinstance(values, list) or not values or len(values) > 32:
                raise ValueError(f"Metadata field {name} expects 1 to 32 values for in.")
            members = tuple(_text(item, name) for item in values)
        if "gte" in spec:
            start = _calendar_date(spec["gte"], name)
        if "lt" in spec:
            end = _calendar_date(spec["lt"], name)
        if start is not None and end is not None and start >= end:
            raise ValueError(f"Metadata field {name} has an empty date interval.")
        fields.append(FieldConstraint(name, equals, members, start, end))
    return MetadataFilter(tuple(fields))


def exists_clause(filt: MetadataFilter, alias: str, placeholder: str) -> tuple[str, list[str]]:
    """SQL that keeps only chunks whose own version carries every constraint."""
    clauses: list[str] = []
    params: list[str] = []
    for field in filt.fields:
        checks = [f"a.attr_key = {placeholder}"]
        params.append(field.key)
        if field.equals is not None:
            checks.append(f"a.value_text = {placeholder}")
            params.append(field.equals)
        if field.members is not None:
            marks = ", ".join([placeholder] * len(field.members))
            checks.append(f"a.value_text IN ({marks})")
            params.extend(field.members)
        if field.start is not None or field.end is not None:
            checks.append("a.value_kind = 'date'")
            if field.start is not None:
                checks.append(f"a.value_text >= {placeholder}")
                params.append(field.start)
            if field.end is not None:
                checks.append(f"a.value_text < {placeholder}")
                params.append(field.end)
        clauses.append(
            "AND EXISTS ("
            "SELECT 1 FROM doc_version_attributes a "
            "JOIN doc_versions v ON v.version_id = a.version_id "
            f"WHERE v.lineage_id = {alias}.lineage_id AND v.version = {alias}.version "
            f"AND {' AND '.join(checks)})"
        )
    return "\n".join(clauses), params
