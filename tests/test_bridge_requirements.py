"""The early stop must cover the requested subject and bridge relation."""

from test_evidence_chains import hit

from deltarag.engine.bridge_requirements import inspect_bridge_requirements


def test_linked_document_has_to_support_the_requested_possessive_relation():
    question = "Wren Fountain was an ornament at whose residence and headquarters?"
    fountain = hit("anchor", "Wren Fountain", "The fountain was an ornament in Great Hill Manor.")
    related = hit("related", "Garden ornament", "A garden ornament can include a fountain.")
    result, _ = inspect_bridge_requirements(question, [fountain, related], [fountain, related])
    assert result and not result.supported
    manor = hit(
        "manor", "Great Hill Manor", "The manor is the residence and headquarters of the mayor."
    )
    result, _ = inspect_bridge_requirements(question, [fountain, manor], [fountain, manor])
    assert result is None


def test_a_related_novel_does_not_replace_the_work_in_an_author_question():
    question = 'Alpine Pass was written by what author who also wrote "River Road"?'
    related = hit("novel", "River Road", "River Road was written by Aaron Jacobs.")
    author = hit("author", "Aaron Jacobs", "Aaron Jacobs was a writer who wrote River Road.")
    result, _ = inspect_bridge_requirements(question, [related, author], [related, author])
    assert result and not result.supported


def test_cast_credit_can_promote_a_named_work_from_below_the_cutoff():
    question = 'The comedy film Sunset stars which actor who appeared in "Salmon Run" and "Wave"?'
    author = hit("cast", "Clara Perry", 'Her credits include "Salmon Run" and "Wave".')
    same_twig = hit("related", "Pearl Evans", 'She also starred in "Salmon Run" and "Wave".')
    film = hit(
        "work", "Sunset (film)", "The film stars Alice P. Wells, Clara Perry and James Tyler."
    )
    result, kept = inspect_bridge_requirements(
        question, [author, same_twig, film], [author, same_twig]
    )
    assert result and result.supported
    assert kept == [film, author]
