from __future__ import annotations

from dataclasses import replace

import pytest

from app.rag.claims import Citation
from app.rag.evidence import Evidence
from app.rag.validators import (
    SourceRecord,
    check_meaning,
    check_structure,
    find_quote,
    premise_window,
)

PASSAGE = (
    "The proposed encoder relies solely on attention mechanisms, dispensing with "
    "recurrence and convolutions entirely."
)
QUOTE = "relies solely on attention mechanisms"
EVIDENCE = Evidence("c1", "full_text", "p1", "Title", PASSAGE, page_number=3)
RECORD = SourceRecord(paper_exists=True, text=PASSAGE, page_number=3)
CITATION = Citation("c1", QUOTE)


def structure(
    citation: Citation = CITATION,
    retrieved: dict[str, Evidence] | None = None,
    records: dict[str, SourceRecord] | None = None,
) -> dict[str, bool]:
    return check_structure(
        citation,
        {"c1": EVIDENCE} if retrieved is None else retrieved,
        {"c1": RECORD} if records is None else records,
    ).as_dict()


def failed(result: dict[str, bool]) -> set[str]:
    return {name for name, ok in result.items() if not ok}


def test_a_correct_citation_passes_every_check() -> None:
    assert failed(structure()) == set()


def test_the_cited_chunk_must_exist() -> None:
    assert "chunk_id_exists" in failed(structure(records={}))


def test_the_paper_must_exist() -> None:
    result = structure(records={"c1": replace(RECORD, paper_exists=False)})

    assert failed(result) == {"paper_id_exists", "structural_valid"}


def test_the_chunk_must_have_been_retrieved() -> None:
    result = structure(retrieved={})

    assert "chunk_in_retrieved_set" in failed(result)
    assert result["chunk_id_exists"]


@pytest.mark.parametrize(
    "quote",
    [None, "attention", "completely different words that are absent", "relies heavily"],
)
def test_the_quoted_words_must_be_in_the_chunk(quote: str | None) -> None:
    result = structure(Citation("c1", quote))

    assert failed(result) == {"passage_matches_chunk", "structural_valid"}


def test_the_page_must_match_the_stored_page() -> None:
    result = structure(records={"c1": replace(RECORD, page_number=4)})

    assert failed(result) == {"page_offset_valid", "structural_valid"}


@pytest.mark.parametrize(
    "quote",
    [
        "Relies SOLELY on attention mechanisms,",
        "relies solely on atention mechanisms dispensing with recurrence",  # one typo
    ],
)
def test_near_matches_of_the_quote_are_accepted(quote: str) -> None:
    assert find_quote(quote, PASSAGE) == 3


def test_words_hyphenated_across_lines_still_match() -> None:
    assert find_quote("uses a recurrent neural network", "It uses a recur-\nrent neural network.")


class FixedNLI:
    model_id = "fixed"

    def __init__(self, entailment: float, neutral: float, contradiction: float) -> None:
        self.result = {
            "entailment": entailment,
            "neutral": neutral,
            "contradiction": contradiction,
        }

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        return self.result


@pytest.mark.parametrize(
    ("scores", "supports", "contradicts", "insufficient"),
    [
        ((0.9, 0.05, 0.05), True, False, False),
        ((0.05, 0.05, 0.9), False, True, False),
        ((0.05, 0.9, 0.05), False, False, True),
        ((0.45, 0.35, 0.2), False, False, True),  # entailment ahead, but unsure
    ],
)
def test_semantic_verdicts(
    scores: tuple[float, float, float], supports: bool, contradicts: bool, insufficient: bool
) -> None:
    result = check_meaning(FixedNLI(*scores), "claim", PASSAGE, QUOTE)

    assert (result.supports, result.contradicts, result.insufficient) == (
        supports,
        contradicts,
        insufficient,
    )
    assert result.semantic_valid is supports
    assert result.validation_method == "nli:fixed"


def test_a_long_passage_is_cut_around_the_quote() -> None:
    long = " ".join(f"w{i}" for i in range(1000))

    window = premise_window(long, "w700 w701 w702 w703")

    assert len(window.split()) == 220 and "w700 w701 w702 w703" in window
