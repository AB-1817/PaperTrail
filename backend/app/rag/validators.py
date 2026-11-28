"""The two layers a citation must pass (PAPERTRAIL.md 8.4).

Layer 1 checks that the citation points at a real, retrieved passage and that the quoted
words are in it. Layer 2 asks a natural-language-inference model whether the passage
entails the claim. Both fail closed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.access import VISIBLE_DOCUMENT_SQL
from app.embeddings.models import NLIModel
from app.rag.claims import Citation, split_sentences
from app.rag.evidence import Evidence

MIN_QUOTE_WORDS = 4
FUZZY_THRESHOLD = 0.9
ENTAILMENT_THRESHOLD = 0.5
_PREMISE_WORDS = 220


def normalize_passage(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).lower()
    # Words hyphenated across lines are joined again.
    folded = re.sub(r"(\w)-\s+(\w)", r"\1\2", folded)
    return " ".join(re.findall(r"\w+", folded))


def find_quote(quote: str, passage: str) -> int | None:
    """Word position of the quote in the passage (exact or near match), or None."""
    wanted = normalize_passage(quote).split()
    words = normalize_passage(passage).split()
    if len(wanted) < MIN_QUOTE_WORDS or len(words) < MIN_QUOTE_WORDS:
        return None
    size = len(wanted)
    target = " ".join(wanted)
    for start in range(len(words) - size + 1):
        if words[start : start + size] == wanted:
            return start
    matcher = SequenceMatcher(autojunk=False)
    matcher.set_seq2(target)
    best_ratio, best_start = 0.0, None
    for start in range(len(words) - size + 2):
        for length in (size - 1, size, size + 1):
            matcher.set_seq1(" ".join(words[start : start + length]))
            # The cheap upper bounds skip windows that cannot beat the best so far.
            floor = max(best_ratio, FUZZY_THRESHOLD)
            if matcher.real_quick_ratio() >= floor and matcher.quick_ratio() >= floor:
                ratio = matcher.ratio()
                if ratio > best_ratio and ratio >= FUZZY_THRESHOLD:
                    best_ratio, best_start = ratio, start
    return best_start


@dataclass(frozen=True)
class SourceRecord:
    """What the database says about a cited id now."""

    paper_exists: bool
    text: str
    page_number: int | None


@dataclass(frozen=True)
class StructuralResult:
    chunk_id_exists: bool  # the cited chunk (or abstract) is in the database
    paper_id_exists: bool
    chunk_in_retrieved_set: bool
    passage_matches_chunk: bool
    page_offset_valid: bool

    @property
    def structural_valid(self) -> bool:
        return all(asdict(self).values())

    def as_dict(self) -> dict[str, bool]:
        return {**asdict(self), "structural_valid": self.structural_valid}


async def load_source_records(
    db: AsyncSession, ids: list[str], user_id: str
) -> dict[str, SourceRecord]:
    uuids = [i for i in ids if _is_uuid(i)]
    if not uuids:
        return {}
    rows = await db.execute(
        text(
            f"""
            SELECT c.id AS id, p.id IS NOT NULL AS paper_exists, c.text AS body,
                   c.page_number AS page_number
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            LEFT JOIN papers p ON p.id = c.paper_id
            WHERE c.id = ANY(CAST(:ids AS uuid[])) AND {VISIBLE_DOCUMENT_SQL}
            UNION ALL
            SELECT p.id, true, p.abstract, NULL
            FROM papers p
            WHERE p.id = ANY(CAST(:ids AS uuid[])) AND p.abstract IS NOT NULL
            """  # noqa: S608
        ),
        {"ids": uuids, "user_id": user_id},
    )
    return {str(r.id): SourceRecord(r.paper_exists, r.body, r.page_number) for r in rows}


def _is_uuid(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value))


def check_structure(
    citation: Citation,
    retrieved: dict[str, Evidence],
    records: dict[str, SourceRecord],
) -> StructuralResult:
    record = records.get(citation.evidence_id)
    evidence = retrieved.get(citation.evidence_id)
    return StructuralResult(
        chunk_id_exists=record is not None,
        paper_id_exists=record is not None and record.paper_exists,
        chunk_in_retrieved_set=evidence is not None,
        passage_matches_chunk=(
            record is not None
            and citation.quote is not None
            and find_quote(citation.quote, record.text) is not None
        ),
        # The page the reader will be shown must still be the stored one.
        page_offset_valid=(
            record is not None
            and evidence is not None
            and record.page_number == evidence.page_number
        ),
    )


@dataclass(frozen=True)
class SemanticResult:
    entailment_score: float
    contradiction_score: float
    supports: bool
    contradicts: bool
    insufficient: bool
    semantic_valid: bool
    validation_method: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def premise_window(passage: str, quote: str | None) -> str:
    """The part of the passage around the quote, small enough for the model."""
    words = passage.split()
    if len(words) <= _PREMISE_WORDS:
        return passage
    position = (find_quote(quote, passage) if quote else None) or 0
    length = len(quote.split()) if quote else 0
    start = max(0, min(position + length // 2 - _PREMISE_WORDS // 2, len(words) - _PREMISE_WORDS))
    return " ".join(words[start : start + _PREMISE_WORDS])


def quoted_sentences(passage: str, quote: str | None) -> str | None:
    """The sentence or sentences of the passage that hold the quoted words."""
    position = find_quote(quote, passage) if quote else None
    if quote is None or position is None:
        return None
    end = position + len(normalize_passage(quote).split())
    chosen, start = [], 0
    for sentence in split_sentences(passage):
        stop = start + len(normalize_passage(sentence).split())
        if start < end and stop > position:
            chosen.append(sentence)
        start = stop
    return " ".join(chosen) or None


def _judge(model: NLIModel, premise: str, claim: str) -> tuple[dict[str, float], bool, bool]:
    scores = model.scores(premise, claim)
    best = max(scores, key=lambda label: scores[label])
    supports = best == "entailment" and scores["entailment"] >= ENTAILMENT_THRESHOLD
    return scores, supports, best == "contradiction"


def check_meaning(model: NLIModel, claim: str, passage: str, quote: str | None) -> SemanticResult:
    """Does the passage support the claim?

    The quoted sentences are asked first, and the passage around them only if they leave
    the question open. The model was trained on short premises and misses support inside a
    long one, even for a sentence copied from it.
    """
    window = premise_window(passage, quote)
    focused = quoted_sentences(passage, quote)
    premises = [window]
    if focused and focused.split() != window.split():
        premises.insert(0, premise_window(focused, quote))
    for premise in premises:
        scores, supports, contradicts = _judge(model, premise, claim)
        if supports or contradicts:
            break
    return SemanticResult(
        entailment_score=round(scores["entailment"], 4),
        contradiction_score=round(scores["contradiction"], 4),
        supports=supports,
        contradicts=contradicts,
        insufficient=not supports and not contradicts,
        semantic_valid=supports,
        validation_method=f"nli:{model.model_id}",
    )
