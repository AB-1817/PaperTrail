from __future__ import annotations

from app.evaluation.citation_probe import measure, probes

LAYERS = "The model uses 12 layers of attention in total."
TRADE = "Merchants traded spices along long coastal routes for centuries."
ABSTRACTS = [f"{LAYERS} Too short.", TRADE]


class ExactNLI:
    """Supports a claim only if the premise holds it word for word."""

    model_id = "exact"

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        found = hypothesis in premise
        return {
            "entailment": 0.9 if found else 0.05,
            "neutral": 0.05 if found else 0.9,
            "contradiction": 0.05,
        }


def test_claims_are_made_from_the_abstracts_and_repeat_exactly() -> None:
    cases = list(probes(ABSTRACTS))

    assert [(c.kind, c.claim) for c in cases] == [
        ("copied", LAYERS),
        ("unrelated", TRADE),
        ("altered", LAYERS.replace("12", "43")),
        ("copied", TRADE),
        ("unrelated", LAYERS),
    ]
    assert cases == list(probes(ABSTRACTS))


def test_support_is_counted_per_kind_for_both_rules() -> None:
    counts = measure(ExactNLI(), probes(ABSTRACTS))

    assert counts == {"copied": (2, 2, 2), "unrelated": (2, 0, 0), "altered": (1, 0, 0)}
