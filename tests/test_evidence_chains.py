"""Opt-in evidence pairing and gap queries keep the search snapshot and budget."""

from datetime import UTC, datetime

from deltarag.engine.evidence_chains import has_supported_pair, rank_pooled_evidence
from deltarag.engine.multihop import BudgetedTwoHopRetriever, HopBudget
from deltarag.engine.structured_evidence import inspect_structured_evidence
from deltarag.models import ChunkRecord, SearchHit, SearchResponse


def hit(key: str, title: str, text: str) -> SearchHit:
    return SearchHit(
        chunk=ChunkRecord(
            chunk_id=key,
            collection_id="papers",
            lineage_id=key,
            anchor_id=key,
            version=1,
            modality="text",
            exact_hash=key,
            doc_title=title,
            text_content=text,
            valid_from=datetime(2026, 1, 1, tzinfo=UTC),
        ),
        final_score=1,
        rrf_score=1,
        context_envelope="",
    )


def test_joint_pair_promotes_linked_evidence_and_preserves_the_leading_hit():
    a = hit("a", "British Computing", "Charles Babbage designed an early computer.")
    filler = hit("filler", "Modern Computing", "A modern computer software guide.")
    b = hit("b", "Charles Babbage", "Charles Babbage studied mathematics at Cambridge.")
    query = "Who designed the early computer and where did he study mathematics?"
    ordinary = rank_pooled_evidence(query, [a, filler, b], [filler], 2, joint=False)
    joint = rank_pooled_evidence(query, [a, filler, b], [filler], 2, joint=True)
    assert [row.chunk.chunk_id for row in ordinary] == ["a", "filler"]
    assert [row.chunk.chunk_id for row in joint] == ["a", "b"]


async def test_gap_query_searches_for_the_uncovered_entity_on_the_same_snapshot():
    leading = hit("1", "Charles Babbage", "Charles Babbage was born in London.")
    second = hit("2", "Ada Lovelace", "Ada Lovelace was born in London.")
    question = "Were Charles Babbage and Ada Lovelace born in the same city?"
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        return SearchResponse(
            collection=kwargs["collection_name"],
            query=kwargs["query"],
            temporal_mode=kwargs["temporal_mode"],
            latency_mode=kwargs["latency_mode"],
            hits=[leading] if len(calls) == 1 else [second, leading],
        )

    result = await BudgetedTwoHopRetriever(search).retrieve(
        collections=["papers"],
        query=question,
        lineage_ids=["authorized"],
        budget=HopBudget(
            hop1_top_k=20,
            hop2_top_k=20,
            max_bridges=1,
            total_top_k=6,
            followup_mode="gap",
            merge_mode="joint",
        ),
    )
    assert result.bridges == ["Ada Lovelace"]
    assert len(calls) == result.stats.retrieval_calls == 2
    assert all(call["top_k"] == 20 and not call["structural_hop"] for call in calls)
    assert calls[0]["lineage_ids"] == calls[1]["lineage_ids"] == ["authorized"]
    assert calls[0]["frozen_now"] == calls[1]["frozen_now"]
    assert calls[1]["query"] != question and "Ada Lovelace" in calls[1]["query"]
    assert result.hits[1].expanded_from_chunk_id == "1"


async def test_gap_query_can_stop_when_the_first_wave_contains_no_bridge():
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        return SearchResponse(
            collection=kwargs["collection_name"],
            query=kwargs["query"],
            temporal_mode=kwargs["temporal_mode"],
            latency_mode=kwargs["latency_mode"],
        )

    result = await BudgetedTwoHopRetriever(search).retrieve(
        collections=["papers"],
        query="What happened there?",
        budget=HopBudget(followup_mode="gap", merge_mode="pooled"),
    )
    assert result.stats.retrieval_calls == len(calls) == 1


async def test_joint_gap_stops_only_when_both_named_passages_cover_the_relation():
    question = "Were Charles Babbage and Ada Lovelace born in the same city?"
    charles = hit("1", "Charles Babbage", "Charles Babbage was born in the city of London.")
    ada = hit("2", "Ada Lovelace", "Ada Lovelace was born in the city of London.")
    unrelated = hit("3", "Ada Lovelace", "Ada Lovelace was educated in the city of London.")
    calls = []

    for second, expected in ((ada, "supported_pair"), (unrelated, "no_query")):
        calls.clear()

        async def search(current=second, **kwargs):
            calls.append(kwargs)
            return SearchResponse(
                collection=kwargs["collection_name"],
                query=kwargs["query"],
                temporal_mode=kwargs["temporal_mode"],
                latency_mode=kwargs["latency_mode"],
                hits=[charles, current],
            )

        result = await BudgetedTwoHopRetriever(search).retrieve(
            collections=["papers"],
            query=question,
            budget=HopBudget(
                followup_mode="joint_gap", stop_on_supported_pair=True, evidence_gate="calibrated"
            ),
        )
        assert result.followup_reason == expected
        assert result.stats.retrieval_calls == len(calls) == 1
        assert result.hits[1] == second


async def test_joint_gap_searches_when_a_named_source_has_not_been_retrieved():
    question = "Were Charles Babbage and Ada Lovelace born in the same city?"
    charles = hit("1", "Charles Babbage", "Charles Babbage was born in the city of London.")
    ada = hit("2", "Ada Lovelace", "Ada Lovelace was born in the city of London.")
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        return SearchResponse(
            collection=kwargs["collection_name"],
            query=kwargs["query"],
            temporal_mode=kwargs["temporal_mode"],
            latency_mode=kwargs["latency_mode"],
            hits=[charles] if len(calls) == 1 else [ada],
        )

    result = await BudgetedTwoHopRetriever(search).retrieve(
        collections=["papers"],
        query=question,
        budget=HopBudget(followup_mode="joint_gap", stop_on_supported_pair=True),
    )
    assert result.followup_reason == "searched"
    assert result.bridges == ["Ada Lovelace"]
    assert result.stats.retrieval_calls == len(calls) == 2
    assert calls[0]["frozen_now"] == calls[1]["frozen_now"]
    assert result.hits[1].expanded_from_chunk_id == "1"


def test_gate_requires_a_forward_link_and_new_evidence_about_the_requested_relation():
    question = "In Harbor Supper, the character invited for dinner is voiced by whom?"
    episode = hit("e", "Harbor Supper", "The host invited Rowan Hale for dinner.")
    bystander = hit(
        "b", "Owen Lane", "Owen Lane is voiced by Alex Cole and appears in Harbor Supper."
    )
    linked = hit("l", "Rowan Hale", "Rowan Hale is voiced by Darcy Vale in the series.")
    assert not has_supported_pair(question, [episode, bystander])
    assert has_supported_pair(question, [episode, linked])


def test_gate_can_ground_two_named_sources_beyond_the_first_three_slots():
    question = "Were Clara Morgan and George Vale born in the same country?"
    fillers = [hit(str(i), f"Source {i}", "The subject taught mathematics.") for i in range(3)]
    clara = hit("c", "Clara Morgan", "Clara Morgan was born in London, England.")
    george = hit("g", "George Vale", "George Vale's birthplace was Oxford, England.")
    assert has_supported_pair(question, [*fillers, clara, george])


def test_gate_keeps_explicit_numeric_qualifiers():
    question = "Did Clara Morgan and George Vale both compete in 1982?"
    clara = hit("c", "Clara Morgan", "Clara Morgan did compete in 1978.")
    george = hit("g", "George Vale", "George Vale did compete in 1978.")
    assert not has_supported_pair(question, [clara, george])


def test_gate_requires_a_passage_for_each_explicit_alternative():
    question = "Which American singer has a mezzo-soprano vocal range, Tim Armstrong or Tori Amos?"
    tori = hit(
        "tori",
        "Tori Amos",
        "Tori Amos is an American musician, whose single is called Winter Song.",
    )
    sidetrack = hit(
        "song",
        "Winter Song",
        "Winter Song is a single by American singer Tori Amos, a mezzo-soprano.",
    )
    tim = hit("tim", "Tim Armstrong", "Tim Armstrong is an American singer and guitarist.")
    assert not has_supported_pair(question, [tori, sidetrack])
    assert has_supported_pair(question, [tori, tim])


def test_quoted_objects_need_separate_evidence_and_the_missing_object_guides_search():
    question = 'Who wrote the lyrics for both "Glass Harbor" and the song "Evening Light"?'
    lead = hit("1", "Nora Lang", "Nora Lang wrote lyrics for Glass Harbor and Evening Light.")
    spurious = hit("2", "Old Station", "This album included Evening Light as a bonus track.")
    missing = inspect_structured_evidence(question, [lead, spurious])
    assert missing and not missing.supported and missing.clue == "Evening Light"
    corroboration = hit("3", "Evening Light", "Nora Lang wrote the lyrics for Evening Light.")
    found = inspect_structured_evidence(question, [lead, corroboration])
    assert found and found.supported


def test_cast_binding_follows_the_scoped_work_and_checks_the_actors_requested_attribute():
    question = "What is the birthday of the actor who played The Shadow in Moonlight Signal?"
    work = hit("work", "Moonlight Signal", "Jordan Parker returned as The Shadow.")
    different_work = hit("other", "Theater Legend", "The Shadow was portrayed by Jamie Benson.")
    character = hit("role", "The Shadow", "The Shadow first appeared in October 1978.")
    elsewhere = inspect_structured_evidence(question, [work, character, different_work])
    assert elsewhere and not elsewhere.supported
    assert elsewhere.clue == "Jordan Parker" and elsewhere.source_id == "work"
    assert elsewhere.query == "Jordan Parker birthday date of birth born"
    bio = hit("actor", "Jordan Parker", "Jordan Parker (born April 3, 1972) is an actor.")
    found = inspect_structured_evidence(question, [work, character, different_work, bio])
    assert found and found.supported


def test_voice_credit_with_a_single_word_role_is_supported():
    question = "What is the birthplace of the actor who voiced Willow in River Legends?"
    work = hit("work", "River Legends", "Willow was voiced by Darcy Vale.")
    bio = hit("actor", "Darcy Vale", "Darcy Vale was born in Bristol.")
    found = inspect_structured_evidence(question, [work, bio])
    assert found and found.supported


async def test_joint_gap_queries_the_bound_actor_for_the_requested_attribute():
    question = "What is the birthday of the actor who played The Shadow in Moonlight Signal?"
    work = hit("work", "Moonlight Signal", "Jordan Parker returned as The Shadow.")
    character = hit(
        "role", "The Shadow", "The Shadow first appeared in the comics in October 1978."
    )
    actor = hit("actor", "Jordan Parker", "Jordan Parker (born April 3, 1972) is an actor.")
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        return SearchResponse(
            collection=kwargs["collection_name"],
            query=kwargs["query"],
            temporal_mode=kwargs["temporal_mode"],
            latency_mode=kwargs["latency_mode"],
            hits=[work, character] if len(calls) == 1 else [actor],
        )

    result = await BudgetedTwoHopRetriever(search).retrieve(
        collections=["papers"],
        query=question,
        budget=HopBudget(followup_mode="joint_gap", stop_on_supported_pair=True),
    )
    assert len(calls) == result.stats.retrieval_calls == 2
    assert calls[1]["query"] == "Jordan Parker birthday date of birth born"
    assert calls[0]["frozen_now"] == calls[1]["frozen_now"]
    assert result.bridges == ["Jordan Parker"]
    found = next(item for item in result.hits if item.chunk.chunk_id == "actor")
    assert found.expanded_from_chunk_id == "work"
