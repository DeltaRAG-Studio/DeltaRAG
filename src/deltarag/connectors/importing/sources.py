"""Attach provider-owned source labels to document lineages."""

from __future__ import annotations

from deltarag.connectors.importing.ids import valid_label
from deltarag.connectors.importing.store import load_source_index
from deltarag.models import DocLineage, DocumentSource


async def attach_document_sources(storage, docs: list[DocLineage]) -> list[DocLineage]:
    indexes: dict[str, dict] = {}
    attached: list[DocLineage] = []
    for doc in docs:
        if doc.collection_id not in indexes:
            indexes[doc.collection_id] = await load_source_index(storage, doc.collection_id)
        meta = indexes[doc.collection_id].get(doc.external_id)
        provider_id = str(meta.get("provider_id") or "") if isinstance(meta, dict) else ""
        label = str(meta.get("issuer_label") or "") if isinstance(meta, dict) else ""
        if not provider_id or not valid_label(label):
            attached.append(doc)
            continue
        source = DocumentSource(provider_id=provider_id, issuer_label=label)
        attached.append(doc.model_copy(update={"source": source}))
    return attached
