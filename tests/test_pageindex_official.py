import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from pageindex_official import (
    citations,
    page_hit,
    section_for_page,
    section_hit,
    unique_pages,
    usage_charge,
)


def test_cite_tags_keep_document_and_page_order():
    text = 'See <cite doc="fips203-final.pdf" page="5"/> and <cite doc="fips203-final.pdf" page="9"/>.'
    found = citations(text)
    assert found == [
        {"doc": "fips203-final.pdf", "page": 5},
        {"doc": "fips203-final.pdf", "page": 9},
    ]
    assert unique_pages(found, "fips203-final.pdf") == [5, 9]
    assert page_hit(found, "fips203-final.pdf", [9])
    assert not page_hit(found, "other.pdf", [5])


def test_section_hit_uses_the_deepest_node_that_contains_the_page():
    tree = {
        "title": "Front matter",
        "start_index": 1,
        "end_index": 10,
        "nodes": [{
            "title": "Administrative information",
            "start_index": 4,
            "end_index": 6,
            "nodes": [],
        }],
    }
    assert section_for_page(tree, 5) == "Administrative information"
    cites = [{"doc": "fips.pdf", "page": 5}]
    assert section_hit(cites, "fips.pdf", tree, "Administrative information")
    assert not section_hit(cites, "fips.pdf", tree, "Security definitions")


def test_usage_charge_counts_agent_turns_when_they_are_listed():
    assert usage_charge({"prompt_tokens": 10, "completion_tokens": 4}) == (10, 4, 1)
    assert usage_charge({
        "prompt_tokens": 30,
        "completion_tokens": 6,
        "request_usage_entries": [{}, {}],
    }) == (30, 6, 2)
    assert usage_charge(None) == (0, 0, 0)


def test_runner_does_not_embed_a_secret():
    source = Path("benchmarks/run_pageindex_official.py").read_text()
    assert "rc-" not in source
    assert "developer.amd.com" not in source
