"""Validation for a user-supplied retrieval dataset."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

DocumentId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Relevance = Annotated[int, Field(ge=0, le=3, strict=True)]


class BenchmarkDocument(BaseModel):
    external_id: DocumentId
    title: str = Field(default="", max_length=500)
    content: str = Field(min_length=1, max_length=50_000)


class BenchmarkQuery(BaseModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    qrels: dict[DocumentId, Relevance] = Field(min_length=1, max_length=200)


class CustomBenchmarkDataset(BaseModel):
    documents: list[BenchmarkDocument] = Field(min_length=1, max_length=200)
    queries: list[BenchmarkQuery] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_relevance(self) -> CustomBenchmarkDataset:
        ids = {doc.external_id for doc in self.documents}
        if len(ids) != len(self.documents):
            raise ValueError("Document IDs must be unique.")
        if any(not doc.content.strip() for doc in self.documents):
            raise ValueError("Documents must have non-blank content.")
        if sum(len(doc.content) for doc in self.documents) > 1_000_000:
            raise ValueError("The corpus exceeds 1,000,000 text characters.")
        for query in self.queries:
            if query.qrels.keys() - ids or not any(query.qrels.values()):
                raise ValueError("Each query needs a relevant document and may only reference corpus IDs.")
        return self
