"""Optional deterministic DeepEval adapter for labeled retrieval benchmarks."""

import json
import os

from research_and_analyst.evaluation.metrics import retrieval_scores


def evaluate_reference(item: dict, ranked: list[str], cutoff: int) -> float:
    """Use a deterministic DeepEval metric for a labeled evidence case."""
    os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "true")
    from deepeval.metrics import BaseMetric
    from deepeval.test_case import LLMTestCase

    class EvidenceRecall(BaseMetric):
        threshold = 1.0

        def measure(self, test_case, *args, **kwargs):
            expected = set(json.loads(test_case.expected_output))
            actual = json.loads(test_case.actual_output)["ranked"]
            self.score = (
                retrieval_scores(expected, actual, cutoff)["recall_at_k"]
                if expected
                else float(not actual)
            )
            self.success = self.score >= self.threshold
            self.reason = "Comparison to labeled evidence IDs."
            return self.score

        async def a_measure(self, test_case, *args, **kwargs):
            return self.measure(test_case)

        def is_successful(self):
            return self.success

    case = LLMTestCase(
        input=item["question"],
        actual_output=json.dumps({"ranked": ranked}),
        expected_output=json.dumps(item["expected"]),
    )
    return EvidenceRecall().measure(case)
