"""How often the checking model supports claims whose right answer is known.

    python -m app.evaluation.citation_probe ../e2e/fixtures/papers.json

Claims are made from real abstracts, each cited against its own abstract:

    copied     a sentence of the abstract                      should be supported
    unrelated  a sentence of another paper                     should not be
    altered    a sentence with its first number changed        should not be

Each is judged with the whole passage as premise and by the rule the application uses
(`check_meaning`: the quoted sentences first). Copied sentences are the easiest case; this
does not measure reworded claims.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from app.embeddings.models import NLIModel, get_model_provider
from app.rag.claims import split_sentences
from app.rag.validators import check_meaning, premise_window

MIN_SENTENCE_WORDS = 8
QUOTE_WORDS = 10
_NUMBER = re.compile(r"(?<![\w.])\d+(?![\w])")


@dataclass(frozen=True)
class Probe:
    kind: str
    claim: str
    passage: str
    quote: str


def probes(abstracts: list[str], seed: int = 0) -> Iterator[Probe]:
    """The claims for these abstracts. The same input always gives the same claims."""
    sentences = [
        [s for s in split_sentences(text) if len(s.split()) >= MIN_SENTENCE_WORDS]
        for text in abstracts
    ]
    chooser = random.Random(seed)  # noqa: S311 (repeatable sampling, not security)
    for number, (passage, own) in enumerate(zip(abstracts, sentences, strict=True)):
        others = [s for n, found in enumerate(sentences) if n != number for s in found]
        for sentence in own:
            quote = " ".join(sentence.split()[:QUOTE_WORDS])
            yield Probe("copied", sentence, passage, quote)
            if others:
                yield Probe("unrelated", chooser.choice(others), passage, quote)
            if found := _NUMBER.search(sentence):
                changed = str(int(found[0]) * 3 + 7)
                altered = sentence[: found.start()] + changed + sentence[found.end() :]
                yield Probe("altered", altered, passage, quote)


def measure(model: NLIModel, cases: Iterator[Probe]) -> dict[str, tuple[int, int, int]]:
    """Per kind: claims, supported with the passage alone, supported by the application."""
    counts: dict[str, tuple[int, int, int]] = {}
    for case in cases:
        # Without a quote there are no quoted sentences: the passage alone is judged.
        alone = check_meaning(model, case.claim, premise_window(case.passage, case.quote), None)
        used = check_meaning(model, case.claim, case.passage, case.quote)
        total, passage_only, applied = counts.get(case.kind, (0, 0, 0))
        counts[case.kind] = (total + 1, passage_only + alone.supports, applied + used.supports)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("papers", type=Path, help='JSON file: {"papers": [{"abstract": ...}]}')
    arguments = parser.parse_args()
    papers = json.loads(arguments.papers.read_text(encoding="utf-8"))["papers"]
    abstracts = [p["abstract"] for p in papers if p.get("abstract")]
    model = get_model_provider().nli()
    counts = measure(model, probes(abstracts))

    lines = [
        f"model {model.model_id}; {len(abstracts)} abstracts",
        f"{'claims':10} {'count':>5} {'passage only':>16} {'quoted sentences first':>24}",
    ]
    for kind, (total, passage_only, applied) in counts.items():
        lines.append(
            f"{kind:10} {total:5} {passage_only:7} ({passage_only / total:6.1%}) "
            f"{applied:15} ({applied / total:6.1%})"
        )
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
