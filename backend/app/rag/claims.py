"""Split a generated answer into claims and their citations.

Every factual sentence is a claim. A sentence without a citation is an uncited claim
and counts against the grounded fraction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

INSUFFICIENT_PHRASE = (
    "The provided literature does not contain sufficient evidence to answer this question."
)

# [CITATION:id] or [CITATION:id | "words copied from the passage"]. A model has written the
# word as "[ CITAtion:", so its case and the space before it do not matter.
_MARKER = re.compile(
    r"\[\s*(?i:CITATION)\s*:\s*(?P<id>[A-Za-z0-9_\-]+)\s*"
    r"(?:\|\s*[\"“](?P<quote>.*?)[\"”]\s*)?\]"
)
_PLACEHOLDER = re.compile("\x00(\\d+)\x00")
_ENDS_BEFORE_MARKERS = re.compile("([.!?])((?:[ \t]*\x00\\d+\x00)+)")
# A sentence ends at its punctuation, or after its citation when the next word is capitalized:
# a model has left out the full stops, which made a whole section read as one claim.
_SENTENCE_BREAK = re.compile('(?<=[.!?])[ \t]+(?=[A-Z0-9"“(\\[\x00])|(?<=\x00)[ \t]+(?=[A-Z])')
_ABBREVIATIONS = re.compile(r"\b(e\.g|i\.e|et al|vs|cf|Fig|Eq|Sec|approx|resp)\.", re.IGNORECASE)
_LIST_PREFIX = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_DOT = "\x01"


@dataclass(frozen=True)
class Citation:
    evidence_id: str
    quote: str | None = None


@dataclass
class Claim:
    text: str
    citations: list[Citation] = field(default_factory=list)


def _is_statement(text: str, has_citation: bool) -> bool:
    if has_citation:
        return True
    if len(text.split()) < 3 or text.endswith(("?", ":")):
        return False
    return text.rstrip(".") != INSUFFICIENT_PHRASE.rstrip(".")


def split_sentences(passage: str) -> list[str]:
    """The sentences of a source passage, split like those of an answer."""
    held = _ABBREVIATIONS.sub(lambda m: m[0].replace(".", _DOT), " ".join(passage.split()))
    return [s.replace(_DOT, ".") for s in _SENTENCE_BREAK.split(held) if s]


def split_claims(answer: str) -> list[Claim]:
    citations: list[Citation] = []

    def hold(match: re.Match[str]) -> str:
        citations.append(Citation(match["id"], match["quote"]))
        return f"\x00{len(citations) - 1}\x00"

    held = _MARKER.sub(hold, answer)
    claims: list[Claim] = []
    for line in held.splitlines():
        line = _LIST_PREFIX.sub("", line).strip()
        if not line or line.startswith("#"):
            continue
        # "Text. [C]" cites the sentence that just ended.
        line = _ENDS_BEFORE_MARKERS.sub(lambda m: f"{m[2]}{m[1]}", line)
        line = _ABBREVIATIONS.sub(lambda m: m[0].replace(".", _DOT), line)
        for sentence in _SENTENCE_BREAK.split(line):
            found = [citations[int(n)] for n in _PLACEHOLDER.findall(sentence)]
            text = _PLACEHOLDER.sub("", sentence).replace(_DOT, ".").replace("**", "")
            text = re.sub(r"\s+([.,;:!?])", r"\1", " ".join(text.split()))
            if not re.search(r"\w", text):
                if found and claims:
                    claims[-1].citations.extend(found)
                continue
            if _is_statement(text, bool(found)):
                claims.append(Claim(text, found))
    return claims
