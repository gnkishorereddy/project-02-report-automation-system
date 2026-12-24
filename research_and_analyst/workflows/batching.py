"""Split ordered research payloads into batches that fit model request limits."""

from collections.abc import Callable
from typing import TypeVar

from research_and_analyst.workflows.limits import ResearchLimitError

T = TypeVar("T")


def token_batches(
    items: list[T], fits: Callable[[list[T]], bool], *, maximum: int | None = None
) -> list[list[T]]:
    """Keep ordered items in batches that fit the complete model request."""
    batch: list[T] = []
    batches: list[list[T]] = []
    for item in items:
        if maximum is None or len(batch) + 1 <= maximum:
            candidate = [*batch, item]
            if fits(candidate):
                batch = candidate
                continue
        if batch:
            batches.append(batch)
        batch = [item]
        if not fits(batch):
            raise ResearchLimitError(
                "A single research item exceeds the model request token limit"
            )
    if batch:
        batches.append(batch)
    return batches
