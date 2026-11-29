from __future__ import annotations

import pytest

from app.rag.claims import INSUFFICIENT_PHRASE, Citation, split_claims


def test_a_citation_carries_its_quote() -> None:
    claims = split_claims(
        'Attention replaces recurrence [CITATION:c-1 | "relies solely on attention"].'
    )

    assert [c.text for c in claims] == ["Attention replaces recurrence."]
    assert claims[0].citations == [Citation("c-1", "relies solely on attention")]


def test_a_loosely_written_marker_is_still_a_citation() -> None:
    claims = split_claims('The result holds [ CITAtion: c-1 | "the result holds"].')

    assert [c.text for c in claims] == ["The result holds."]
    assert claims[0].citations == [Citation("c-1", "the result holds")]


def test_a_citation_ends_a_sentence_that_has_no_full_stop() -> None:
    claims = split_claims(
        'The first method works [CITATION:a | "x y"] The second one fails [CITATION:b] '
        "and nobody knows why [CITATION:c] The third is untested"
    )

    assert [(c.text, [x.evidence_id for x in c.citations]) for c in claims] == [
        ("The first method works", ["a"]),
        ("The second one fails and nobody knows why", ["b", "c"]),
        ("The third is untested", []),
    ]


def test_a_marker_after_the_full_stop_belongs_to_that_sentence() -> None:
    claims = split_claims(
        'The first result holds. [CITATION:a | "x y"] The second result holds [CITATION:b].'
    )

    assert [(c.text, [x.evidence_id for x in c.citations]) for c in claims] == [
        ("The first result holds.", ["a"]),
        ("The second result holds.", ["b"]),
    ]


def test_sentences_without_a_citation_are_claims_too() -> None:
    claims = split_claims("It works well [CITATION:a]. It is also the fastest method.")

    assert [len(c.citations) for c in claims] == [1, 0]


def test_several_citations_on_one_sentence() -> None:
    claims = split_claims('Both agree [CITATION:a | "q one"][CITATION:b | “q two”].')

    assert claims[0].citations == [Citation("a", "q one"), Citation("b", "q two")]


def test_quotes_may_contain_punctuation_and_brackets() -> None:
    claims = split_claims('Scores rose [CITATION:a | "rose by 3.5 points. See [2]"].')

    assert len(claims) == 1
    assert claims[0].citations[0].quote == "rose by 3.5 points. See [2]"


def test_abbreviations_and_decimals_do_not_split_a_sentence() -> None:
    claims = split_claims("Smith et al. report 3.5 percent, e.g. on Fig. 2 data [CITATION:a].")

    assert len(claims) == 1
    assert claims[0].text.startswith("Smith et al. report 3.5 percent, e.g. on Fig. 2")


def test_lists_headings_and_questions() -> None:
    answer = (
        "## Findings\n"
        "The studies report:\n"
        "- Training is faster [CITATION:a]\n"
        "2. Memory use is lower\n"
        "What remains open?\n"
    )

    claims = split_claims(answer)

    assert [(c.text, len(c.citations)) for c in claims] == [
        ("Training is faster", 1),
        ("Memory use is lower", 0),
    ]


def test_a_marker_on_its_own_line_joins_the_previous_claim() -> None:
    claims = split_claims("The method converges quickly.\n[CITATION:a]")

    assert [len(c.citations) for c in claims] == [1]


@pytest.mark.parametrize("answer", ["", INSUFFICIENT_PHRASE, "Sure."])
def test_statements_of_no_evidence_are_not_claims(answer: str) -> None:
    assert split_claims(answer) == []
