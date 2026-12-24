import pytest

from research_and_analyst.evaluation.metrics import (
    evaluator_agreement,
    retrieval_scores,
)
from research_and_analyst.research.parsers import MAX_BYTES, parse_document


def test_metrics_deduplicate_and_compare_reviewed_labels():
    metrics = retrieval_scores({"e1", "e2"}, ["other", "e1", "e1", "e2"], 3)
    assert metrics["recall_at_k"] == 1
    assert metrics["mrr_at_k"] == 0.5
    assert (
        evaluator_agreement(
            ["supported", "insufficient"], ["supported", "contradicted"]
        )
        == 0.5
    )


def test_parser_discards_boilerplate_extracts_metadata_and_bounds_size():
    text, metadata = parse_document(
        b"<html><title>Study</title><nav>Navigation</nav><main><p>Sample body.</p></main></html>",
        "html",
    )
    assert text == "Sample body."
    assert metadata == {"title": "Study"}
    with pytest.raises(ValueError, match="limit"):
        parse_document(b"x" * (MAX_BYTES + 1), "text")
