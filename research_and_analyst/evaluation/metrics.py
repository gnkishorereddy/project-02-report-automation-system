"""Calculate reference-based retrieval scores and evaluator agreement."""

from collections.abc import Sequence


def retrieval_scores(
    expected: set[str], ranked: Sequence[str], k: int
) -> dict[str, float]:
    """Calculate precision, recall and reciprocal rank for a deduplicated result list."""
    if k < 1 or not expected:
        raise ValueError("Use a positive cutoff and a nonempty reference set")
    top = list(dict.fromkeys(ranked))[:k]
    matches = expected.intersection(top)
    first_rank = next(
        (
            position
            for position, identifier in enumerate(top, start=1)
            if identifier in expected
        ),
        None,
    )
    return {
        "precision_at_k": len(matches) / k,
        "recall_at_k": len(matches) / len(expected),
        "mrr_at_k": 1 / first_rank if first_rank else 0.0,
        "context_precision": len(matches) / len(top) if top else 0.0,
        "context_recall": len(matches) / len(expected),
    }


def evaluator_agreement(human: Sequence[str], evaluator: Sequence[str]) -> float:
    """Return the fraction of paired human and evaluator verdicts that agree."""
    if len(human) != len(evaluator) or not human:
        raise ValueError("Provide paired ratings for one or more reviewed examples")
    return sum(
        actual == expected for actual, expected in zip(evaluator, human, strict=True)
    ) / len(human)
