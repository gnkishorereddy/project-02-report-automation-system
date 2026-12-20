"""Run offline retrieval benchmarks against labeled evidence fixtures."""

import argparse
import json
from pathlib import Path

from research_and_analyst.evaluation.deepeval_adapter import evaluate_reference
from research_and_analyst.evaluation.metrics import retrieval_scores
from research_and_analyst.research.evidence import clean_text, select_passages


def rank_case(case: dict, cutoff: int) -> list[str]:
    """Rank a benchmark case's evidence passages using the runtime retrieval logic."""
    sources = [
        {"id": item["id"], "text": text}
        for item in case["evidence"]
        if (text := clean_text(item["text"], 1400))
    ]
    passages = select_passages(sources, case["question"], maximum=cutoff)
    return list(dict.fromkeys(p["source_id"] for p in passages))


def main():
    """Load benchmark cases, calculate metrics and enforce the recall threshold."""
    parser = argparse.ArgumentParser(
        description="Evaluate reference-based retrieval cases."
    )
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--cutoff", type=int, default=3)
    parser.add_argument("--minimum-recall", type=float, default=0.85)
    parser.add_argument(
        "--deepeval",
        action="store_true",
        help="Run the offline DeepEval metric for the same cases",
    )
    args = parser.parse_args()
    if args.cutoff < 1:
        parser.error("--cutoff must be positive")
    cases = json.loads(args.dataset.read_text(encoding="utf-8"))
    scores = []
    for item in cases:
        ranked = rank_case(item, args.cutoff)
        expected = set(item["expected"])
        metrics = (
            retrieval_scores(expected, ranked, args.cutoff)
            if expected
            else {"abstained": not ranked}
        )
        if args.deepeval:
            metrics["deepeval_evidence_recall"] = evaluate_reference(
                item, ranked, args.cutoff
            )
        scores.append({"id": item["id"], **metrics})
    reference_scores = [item["recall_at_k"] for item in scores if "recall_at_k" in item]
    if not reference_scores:
        raise SystemExit("Dataset contains no reference-based cases")
    recall = sum(reference_scores) / len(reference_scores)
    print(
        json.dumps(
            {"type": "reference_based", "cases": scores, "mean_recall": recall},
            indent=2,
        )
    )
    raise SystemExit(
        int(
            recall < args.minimum_recall
            or any(item.get("abstained") is False for item in scores)
        )
    )


if __name__ == "__main__":
    main()
