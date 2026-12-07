"""Load the LivingDocBench registry and check frozen local bytes without network access."""

from __future__ import annotations

from datetime import datetime
from hashlib import file_digest, sha256
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

import pymupdf
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, model_validator

BENCHMARKS = Path(__file__).resolve().parent
CATALOG = BENCHMARKS / "fixtures/livingdocbench-v1-catalog.json"
DATASETS = BENCHMARKS / "datasets"
Status = Literal["verified_local", "catalog_candidate"]
Positive = Annotated[int, Field(gt=0)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class RegistryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class License(RegistryModel):
    identifier: str
    evidence_url: AnyHttpUrl
    redistribution: Literal["attributed_source_material", "source_link_only", "review_required"]
    review: str


class Revision(RegistryModel):
    version: Positive
    source_url: AnyHttpUrl
    license: License


class FrozenRevision(Revision):
    path: str
    pages: Positive
    sha256: Digest
    valid_from: datetime
    known_from: datetime
    time_basis: str

    @model_validator(mode="after")
    def validate_snapshot(self) -> FrozenRevision:
        path = PurePosixPath(self.path)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in self.path
            or path.suffix != ".pdf"
            or path.as_posix() != self.path
        ):
            raise ValueError("Expected a normalized relative PDF path")
        if self.valid_from.utcoffset() is None or self.known_from.utcoffset() is None:
            raise ValueError("Both revision timestamps must carry an offset")
        return self


class CandidateRevision(Revision):
    revision: str
    metadata: dict[str, str | int]


class Document(RegistryModel):
    doc_id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]*$")]
    title: str
    domain: Literal[
        "engineering_standards",
        "financial_restatements",
        "research_revisions",
        "regulation_and_sop",
    ]
    tier: Literal[1, 2]
    versions: Annotated[list[Revision], Field(min_length=2)]

    @model_validator(mode="after")
    def validate_version_order(self) -> Document:
        numbers = [version.version for version in self.versions]
        if numbers != sorted(set(numbers)):
            raise ValueError(f"{self.doc_id}: versions must be unique and increasing")
        return self


class FrozenDocument(Document):
    status: Literal["verified_local"]
    versions: Annotated[list[FrozenRevision], Field(min_length=2)]


class CandidateDocument(Document):
    status: Literal["catalog_candidate"]
    versions: Annotated[list[CandidateRevision], Field(min_length=2)]


CatalogDocument = Annotated[FrozenDocument | CandidateDocument, Field(discriminator="status")]


class Catalog(RegistryModel):
    schema_version: Literal[1]
    benchmark: Literal["LivingDocBench v1"]
    documents: Annotated[list[CatalogDocument], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_unique_entries(self) -> Catalog:
        doc_ids = [doc.doc_id for doc in self.documents]
        if len(doc_ids) != len(set(doc_ids)):
            raise ValueError("Duplicate document ID")
        paths = [
            revision.path
            for doc in self.documents
            if isinstance(doc, FrozenDocument)
            for revision in doc.versions
        ]
        if len(paths) != len(set(paths)):
            raise ValueError("Duplicate local version path")
        return self


def load_catalog(path: Path = CATALOG) -> Catalog:
    return Catalog.model_validate_json(path.read_bytes())


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, sha256).hexdigest()


def verify_revision(root: Path, revision: FrozenRevision) -> str | None:
    path = (root / revision.path).resolve()
    if not path.is_relative_to(root):
        return "path_outside_dataset_root"
    if not path.is_file():
        return "missing_file"
    try:
        if digest(path) != revision.sha256:
            return "sha256_mismatch"
        with pymupdf.open(path) as pdf:
            if not pdf.is_pdf or pdf.page_count != revision.pages:
                return "pdf_page_count_mismatch"
    except (OSError, RuntimeError):
        return "invalid_pdf_or_unreadable"
    return None


def verify_local(catalog: Catalog, datasets: Path = DATASETS) -> dict:
    root = datasets.resolve()
    checked: list[dict] = []
    candidates = []
    for document in catalog.documents:
        if isinstance(document, CandidateDocument):
            candidates.append(document.doc_id)
            continue
        for revision in document.versions:
            error = verify_revision(root, revision)
            checked.append(
                {
                    "doc_id": document.doc_id,
                    "version": revision.version,
                    "path": revision.path,
                    "pages": revision.pages,
                    "sha256": revision.sha256,
                    "passed": error is None,
                    "error": error,
                }
            )
    passed = sum(record["passed"] for record in checked)
    return {
        "verified_pairs": sum(
            all(row["passed"] for row in checked if row["doc_id"] == doc.doc_id)
            for doc in catalog.documents
            if isinstance(doc, FrozenDocument)
        ),
        "checked_files": len(checked),
        "passed_files": passed,
        "failed_files": len(checked) - passed,
        "physical_pages": sum(row["pages"] for row in checked if row["passed"]),
        "ok": bool(checked) and passed == len(checked),
        "files": checked,
        "catalog_candidates": candidates,
    }
