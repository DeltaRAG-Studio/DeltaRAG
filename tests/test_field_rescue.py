from datetime import UTC, datetime

from deltarag.engine.field_rescue import form_field_lexical_bonus
from deltarag.models import BBox, ChunkRecord


def _chunk(content, label=None):
    return ChunkRecord(
        chunk_id=content,
        collection_id="forms",
        lineage_id="tax",
        anchor_id=content,
        version=1,
        modality="text",
        exact_hash=content,
        text_content=content,
        valid_from=datetime(2026, 1, 1, tzinfo=UTC),
        bbox=BBox(l=0.5, t=0.6, r=0.8, b=0.62, form_line=label),
    )


def test_lexical_form_bonus_needs_a_compact_located_field_and_a_decisive_phrase():
    field = _chunk("12 Closing month of accounting year", "12")
    other = _chunk("The date business started")
    query = "When does the accounting year end?"
    assert form_field_lexical_bonus(query, [(field, 14.2), (other, 9.1)]) == 0.25
    assert form_field_lexical_bonus(query, [(field, 10.0), (other, 9.1)]) == 0
    assert form_field_lexical_bonus(query, [(other, 14.2), (field, 9.1)]) == 0
    assert form_field_lexical_bonus("Does the year matter?", [(field, 14.2), (other, 9.1)]) == 0
