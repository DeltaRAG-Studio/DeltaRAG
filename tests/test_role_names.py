"""Cast resolution stays tied to observed names and explicitly dated credits."""

import pytest
from test_evidence_chains import hit

from deltarag.engine.multihop import BudgetedTwoHopRetriever, HopBudget
from deltarag.engine.role_names import find_cast_credit, parse_role_question
from deltarag.models import SearchResponse


@pytest.mark.parametrize("name", ["Martha Linwood", "Matrha Linwod", "The Lantern"])
def test_resolves_names_and_aliases_in_a_work_with_dated_recasting(name):
    query = f"Who is the wife of the actor who played {name} in Harbor Watch in 1987?"
    role = parse_role_question(query)
    assert role and role.work == "Harbor Watch" and role.year == "1987"
    credit = hit(
        "role",
        "Martha Linwood",
        "Martha Linwood, also known as The Lantern, is a fictional character in Harbor Watch, "
        "played by Elliot Ward in 1987 and then Thomas Palmer from 1993 to 1995.",
    )
    wrong = hit(
        "other",
        "Martha Linwood (Sunset)",
        "Martha Linwood is a fictional character in Sunset, played by Maxwell Green in 1987.",
    )
    binding = find_cast_credit(role, [wrong, credit])
    assert binding and binding.actor == "Elliot Ward" and binding.source == credit


def test_undated_credit_with_two_actors_has_no_unique_binding():
    role = parse_role_question("Who played Perdita Shaw in Harbor Watch?")
    assert role
    credit = hit(
        "role",
        "Perdita Shaw",
        "Perdita Shaw is a fictional character in Harbor Watch, "
        "played by Ellie Frank in 1987 and then Nora Gibbs from 1993 to 1995.",
    )
    assert find_cast_credit(role, [credit]) is None


def test_title_and_opening_name_can_link_through_evidenced_alias():
    role = parse_role_question("Who voiced Iona of Northfield in Amber Lake?")
    assert role
    credit = hit(
        "role",
        "Iona Frost (Amber Lake)",
        "Iona of Northfield, later known as Iona Frost, is an animated character in Amber Lake. "
        "She is voiced by Gillian Wells.",
    )
    binding = find_cast_credit(role, [credit])
    assert binding and binding.actor == "Gillian Wells"


@pytest.mark.parametrize(
    "budget",
    [
        HopBudget(max_bridges=0),
        HopBudget(followup_mode="joint_gap", max_bridges=1, hop1_top_k=20, total_top_k=2),
    ],
)
async def test_dated_role_rewrite_stays_opt_in_and_uses_one_followup(budget):
    query = "Who is the wife of the actor who played Perdyta Shaw in Harbor Watch in 1987?"
    role_hit = hit(
        "role",
        "Perdita Shaw",
        "Perdita Shaw is a fictional character in Harbor Watch, played by Elliot Ward in 1987.",
    )
    actor = hit("actor", "Elliot Ward", "His wife was Alice Cole.")
    calls = []

    async def search(**kwargs):
        calls.append(kwargs["query"])
        distractors = [
            hit(f"other-{i}", f"Harbor Watch {i}", "Harbor Watch fictional character.")
            for i in range(7)
        ]
        hits = (
            [*distractors, role_hit]
            if len(calls) == 1 and budget.max_bridges
            else ([role_hit] if len(calls) == 1 else [actor])
        )
        return SearchResponse(
            collection=kwargs["collection_name"],
            query=calls[-1],
            temporal_mode="latest",
            latency_mode="fast",
            hits=hits,
        )

    outcome = await BudgetedTwoHopRetriever(search).retrieve(
        collections=["papers"], query=query, budget=budget
    )
    if budget.max_bridges == 0:
        assert calls == [query]
    else:
        assert calls == [
            "Harbor Watch fictional character played 1987",
            "Elliot Ward spouse married",
        ]
        assert {result.chunk.chunk_id for result in outcome.hits} == {"role", "actor"}
