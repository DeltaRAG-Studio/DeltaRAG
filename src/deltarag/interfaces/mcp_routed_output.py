"""Compact routed evidence for MCP clients."""

from deltarag.engine.search_evidence import retrieval_health_payload, score_kind
from deltarag.models import RoutedSearchResponse, SearchHealth


def routed_tool_payload(collection: str, response: RoutedSearchResponse) -> dict:
    search = response.search
    health = {"result_status": response.drilldown_status}
    results = []
    if search is not None:
        health = retrieval_health_payload(SearchHealth(
            result_status=search.result_status,
            vector_readiness=search.vector_readiness,
            channels=search.channels,
            degradations=search.degradations,
            counts=search.chunk_counts,
        ))
        results = [
            {
                "collection": collection,
                "lineage_id": hit.chunk.lineage_id,
                "external_id": hit.chunk.external_id,
                "doc_title": hit.chunk.doc_title,
                "version": hit.chunk.version,
                "section_path": hit.chunk.section_path,
                "page_num": hit.chunk.page_num,
                "modality": hit.chunk.modality,
                "blob_uri": hit.chunk.blob_uri,
                "score": hit.final_score,
                "score_kind": score_kind(hit, search.fusion_mode),
                "tree_prior_score": hit.tree_prior_score,
                "cross_refs": [edge.model_dump(mode="json") for edge in hit.cross_refs],
                "context_envelope": hit.context_envelope,
            }
            for hit in search.hits
        ]
    return {
        "collection": collection,
        "routing": response.model_dump(mode="json", exclude={"search", "drilldown"}),
        "retrieval_health": health,
        "results": results,
        "drilldown": [
            {
                **section.model_dump(mode="json", exclude={"toc_nodes", "chunks"}),
                "toc_nodes": [
                    node.model_dump(mode="json", exclude={"children"}) for node in section.toc_nodes
                ],
                "chunk_count": len(section.chunks),
                "chunks": [
                    {
                        "chunk_id": chunk.chunk_id,
                        "page_num": chunk.page_num,
                        "section_path": chunk.section_path,
                        "modality": chunk.modality,
                        "blob_uri": chunk.blob_uri,
                        "excerpt": chunk.text_content[:600],
                    }
                    for chunk in section.chunks[:3]
                ],
            }
            for section in response.drilldown
        ],
    }
