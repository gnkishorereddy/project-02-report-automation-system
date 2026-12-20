"""Record optional research workflow metadata in LangSmith."""

from uuid import UUID

from langsmith import Client, RunTree

from research_and_analyst.logger import GLOBAL_LOGGER
from research_and_analyst.prompt_lib.deep_research import PROMPT_VERSION


class ResearchTrace:
    """Track the lifecycle and stage metadata of a research job."""
    def __init__(self, settings, run_id: str, job_id: str, mode: str):
        self.root = None
        if settings.langsmith_metadata_tracing and settings.langsmith_api_key:
            try:
                client = Client(
                    api_key=settings.langsmith_api_key.get_secret_value(),
                    timeout_ms=2500,
                    auto_batch_tracing=False,
                )
                root = RunTree(
                    id=UUID(job_id),
                    name="research_job",
                    project_name=settings.langsmith_project,
                    ls_client=client,
                    inputs={},
                    extra={
                        "metadata": {
                            "research_id": run_id,
                            "mode": mode,
                            "prompt_version": PROMPT_VERSION,
                        }
                    },
                )
                root.post()
                self.root = root
            except Exception as exc:  # noqa: BLE001 - telemetry must stay optional
                GLOBAL_LOGGER.warning(
                    "Research trace unavailable", error_type=type(exc).__name__
                )

    def stage(self, name: str, namespace: tuple[str, ...]):
        """Record a completed workflow stage without sending research content."""
        if self.root is not None:
            try:
                stage = self.root.create_child(
                    name,
                    inputs={},
                    extra={"metadata": {"subgraph_depth": len(namespace)}},
                )
                stage.end(outputs={})
                stage.post()
            except Exception as exc:  # noqa: BLE001 - telemetry must stay optional
                GLOBAL_LOGGER.warning(
                    "Research trace event unavailable", error_type=type(exc).__name__
                )

    def finish(self, status: str):
        """Mark the research trace as finished with its final status."""
        if self.root is not None:
            try:
                self.root.end(outputs={"status": status})
                self.root.patch()
            except Exception as exc:  # noqa: BLE001 - telemetry must stay optional
                GLOBAL_LOGGER.warning(
                    "Research trace completion unavailable",
                    error_type=type(exc).__name__,
                )
