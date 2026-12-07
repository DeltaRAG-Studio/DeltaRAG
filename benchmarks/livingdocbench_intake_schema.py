"""Strict candidate provenance and byte observations for LivingDocBench."""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from livingdocbench_registry import Catalog, RegistryModel, load_catalog
from pydantic import AnyHttpUrl, Field, ValidationError, model_validator

Positive = Annotated[int, Field(gt=0)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Anchor = Annotated[str, Field(min_length=4)]
Clock = Literal[
    "effective",
    "notice_updated",
    "publication_statement",
    "content_as_of",
    "approval",
]
Precision = Literal["month", "day"]
Contrast = Literal[
    "effective_vs_notice_updated",
    "publication_statement_vs_content_as_of",
    "publication_statement_vs_approval",
    "none",
]
SameSource = Literal["same_pdf_page", "same_pdf"]
TRACKED_ROLES = {
    "stated_publication": "stated_publication_precision",
    "content_updates_as_of": "content_updates_as_of_precision",
    "editorial_approval": "editorial_approval_precision",
}
FORBIDDEN_METADATA = {"sha256", "path", "valid_from", "known_from", "pages"}
_PDF_DATE = re.compile(r"D:(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(Z|[+-]\d{2}'\d{2}')")
_MONTH = re.compile(r"\d{4}-\d{2}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_LOCATOR = re.compile(r"physical_page:\d+")


class HumanReview(RegistryModel):
    admitted: Literal[False]
    qualification: Literal["insufficient_for_blind_review"]
    reasons: Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1)]


class StatedTime(RegistryModel):
    role: str = Field(min_length=1)
    clock: Clock
    precision: Precision
    stated: str
    locator: str
    anchor: Anchor
    note: str = ""

    @model_validator(mode="after")
    def check_stated_precision(self) -> StatedTime:
        pattern = _MONTH if self.precision == "month" else _DAY
        if pattern.fullmatch(self.stated) is None or _LOCATOR.fullmatch(self.locator) is None:
            raise ValueError("Stated time precision or locator does not match the source text")
        return self


class TimeGroup(RegistryModel):
    group_id: str = Field(min_length=1)
    doc_id: str
    version: Positive
    same_source: SameSource
    contrast: Contrast
    points: Annotated[list[StatedTime], Field(min_length=1)]

    @model_validator(mode="after")
    def check_contrast(self) -> TimeGroup:
        clocks = [point.clock for point in self.points]
        locators = {point.locator for point in self.points}
        stated = {point.stated for point in self.points}
        if self.contrast == "none":
            return self
        expected = {
            "effective_vs_notice_updated": {"effective", "notice_updated"},
            "publication_statement_vs_content_as_of": {"publication_statement", "content_as_of"},
            "publication_statement_vs_approval": {"publication_statement", "approval"},
        }[self.contrast]
        if set(clocks) != expected or any(clocks.count(clock) != 1 for clock in expected):
            raise ValueError(f"{self.group_id}: contrast clocks must occur once")
        if len(stated) < 2:
            raise ValueError(f"{self.group_id}: contrasted times must stay distinct")
        same_page = self.contrast != "publication_statement_vs_approval"
        if same_page and (self.same_source != "same_pdf_page" or len(locators) != 1):
            raise ValueError(f"{self.group_id}: this contrast must share one PDF page")
        if self.contrast == "publication_statement_vs_approval" and self.same_source != "same_pdf":
            raise ValueError(f"{self.group_id}: approval contrast must stay on one PDF")
        return self


class TextCheck(RegistryModel):
    doc_id: str
    version: Positive
    physical_page: Positive
    anchor: Anchor


class IntakeEvidence(RegistryModel):
    schema_version: Literal[1]
    kind: Literal["stated_time_evidence"]
    formal_truth: Literal[False]
    blind_review_admission: Literal[False]
    human_review: HumanReview
    groups: Annotated[list[TimeGroup], Field(min_length=1)]
    text_checks: list[TextCheck]

    @model_validator(mode="after")
    def unique_groups(self) -> IntakeEvidence:
        names = [group.group_id for group in self.groups]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate time group")
        return self


class FetchTarget(RegistryModel):
    doc_id: str
    version: Positive
    source_url: AnyHttpUrl
    file_url: AnyHttpUrl
    file_url_status: Literal["conventional_unconfirmed"]
    filename: str = Field(pattern=r"^[A-Za-z0-9._-]+$")


class ObservedFile(RegistryModel):
    doc_id: str
    version: Positive
    path: str
    pages: Positive
    sha256: Digest
    pdf_creation_date: str | None = None
    pdf_mod_date: str | None = None

    @model_validator(mode="after")
    def check_path_and_dates(self) -> ObservedFile:
        relative_pdf(self.path)
        stamps = (self.pdf_creation_date, self.pdf_mod_date)
        if (stamps[0] is None) != (stamps[1] is None):
            raise ValueError("PDF info dates must be recorded together")
        for stamp in stamps:
            if stamp is not None:
                parse_pdf_date(stamp)
        return self


class ByteObservation(RegistryModel):
    schema_version: Literal[1]
    kind: Literal["local_byte_observation"]
    formal_truth: Literal[False]
    files: Annotated[list[ObservedFile], Field(min_length=1)]
    official_fetch: Annotated[list[FetchTarget], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_files(self) -> ByteObservation:
        keys = [(row.doc_id, row.version) for row in self.files]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate observed file")
        paths = [row.path for row in self.files]
        if len(paths) != len(set(paths)):
            raise ValueError("Duplicate observed path")
        return self


def relative_pdf(path: str) -> str:
    pure = PurePosixPath(path)
    if (
        pure.is_absolute()
        or ".." in pure.parts
        or "\\" in path
        or pure.suffix != ".pdf"
        or pure.as_posix() != path
    ):
        raise ValueError("Expected a normalized relative PDF path")
    return path


def parse_pdf_date(raw: str) -> str:
    match = _PDF_DATE.fullmatch(raw)
    if match is None:
        raise ValueError(f"Unrecognized PDF date: {raw}")
    year, month, day, hour, minute, second, zone = match.groups()
    stamp = f"{year}-{month}-{day}T{hour}:{minute}:{second}"
    if zone == "Z":
        return f"{stamp}Z"
    return f"{stamp}{zone[0]}{zone[1:3]}:{zone[4:6]}"


def load_evidence(path: Path) -> IntakeEvidence:
    try:
        return IntakeEvidence.model_validate_json(path.read_bytes())
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc


def load_observation(path: Path) -> ByteObservation:
    try:
        return ByteObservation.model_validate_json(path.read_bytes())
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc


def load_intake_catalog(path: Path) -> Catalog:
    catalog = load_catalog(path)
    for document in catalog.documents:
        if document.status != "catalog_candidate":
            raise ValueError(f"{document.doc_id} is not a catalog_candidate")
        for revision in document.versions:
            forbidden = FORBIDDEN_METADATA.intersection(revision.metadata)
            if forbidden:
                raise ValueError(f"{document.doc_id} metadata cannot store {sorted(forbidden)}")
    return catalog


def formal_doc_ids(formal_catalog: Path, exp5_fixture: Path) -> set[str]:
    catalog = load_catalog(formal_catalog)
    ids = {document.doc_id for document in catalog.documents}
    fixture = json.loads(exp5_fixture.read_bytes())
    ids.update(document["doc_id"] for document in fixture["documents"])
    for query in fixture["queries"]:
        ids.add(query["gold_doc_id"])
        target = query.get("target_doc_id")
        if target:
            ids.add(target)
    return ids


def assert_not_formal_truth(catalog: Catalog, formal_ids: set[str]) -> None:
    overlap = sorted(
        document.doc_id for document in catalog.documents if document.doc_id in formal_ids
    )
    if overlap:
        raise ValueError("Intake documents collide with formal truth: " + ", ".join(overlap))


def bind_evidence(catalog: Catalog, evidence: IntakeEvidence) -> None:
    revisions = {
        (document.doc_id, revision.version): revision
        for document in catalog.documents
        for revision in document.versions
    }
    seen = {(group.doc_id, group.version) for group in evidence.groups}
    if seen != set(revisions):
        raise ValueError("Intake versions and stated-time groups do not match")
    for group in evidence.groups:
        revision = revisions.get((group.doc_id, group.version))
        if revision is None:
            raise ValueError(f"{group.group_id} is outside the intake catalog")
        for point in group.points:
            precision_key = TRACKED_ROLES.get(point.role)
            if precision_key is None:
                continue
            if revision.metadata.get(point.role) != point.stated:
                raise ValueError(f"{group.group_id}: {point.role} disagrees with catalog metadata")
            if revision.metadata.get(precision_key) != point.precision:
                raise ValueError(
                    f"{group.group_id}: {point.role} precision disagrees with metadata"
                )
    for check in evidence.text_checks:
        if (check.doc_id, check.version) not in revisions:
            raise ValueError(f"Text check is outside the intake catalog: {check.doc_id}")


def assert_observation_covers(catalog: Catalog, observation: ByteObservation) -> None:
    expected = {
        (document.doc_id, revision.version)
        for document in catalog.documents
        for revision in document.versions
    }
    found = {(row.doc_id, row.version) for row in observation.files}
    if found != expected:
        raise ValueError("Observation files must match the intake catalog versions")
    fetch_keys = [(item.doc_id, item.version) for item in observation.official_fetch]
    if len(fetch_keys) != len(set(fetch_keys)):
        raise ValueError("Duplicate fetch target")
    fetches = set(fetch_keys)
    if fetches != expected:
        raise ValueError("Each intake version needs one conventional fetch target")
