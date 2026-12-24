"""Execute durable research jobs, restore graph checkpoints and persist workflow results."""

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot
from langsmith import tracing_context
from sqlalchemy import select

from research_and_analyst.database.models import (
    EvidenceRecord,
    ReportVersion,
    ResearchJob,
    ResearchRun,
)
from research_and_analyst.logger import GLOBAL_LOGGER
from research_and_analyst.observability.trace import ResearchTrace
from research_and_analyst.reporting.storage import ReportStorage
from research_and_analyst.research.tools import WebSearch
from research_and_analyst.schemas.research import Limits, Mode
from research_and_analyst.utils.model_loader import (
    ModelGateway,
    ModelLoader,
    ModelRateLimitError,
)
from research_and_analyst.workflows.deep_research import build_research_graph
from research_and_analyst.workflows.limits import Budget, ResearchLimitError, get_limits
from research_and_analyst.workflows.state import ResearchContext, ResearchState


def lock_run(db, run_id: str):
    """Load the research session inside the current database transaction."""
    return db.get(ResearchRun, run_id, with_for_update=True)


def checkpoint_interrupt(snapshot):
    """Extract a pending human approval from a graph checkpoint."""
    return next(
        (item.value for task in snapshot.tasks for item in task.interrupts), None
    )


def snapshot_evidence(db, run_id: str, state: dict[str, Any]):
    """Persist source records and passages collected by the workflow."""
    grouped = defaultdict(list)
    for passage in state.get("passages", []):
        grouped[passage["source_id"]].append(passage)
    sources = state.get("sources", [])
    if not sources:
        return
    existing = {
        record.source_id: record
        for record in db.scalars(
            select(EvidenceRecord).where(EvidenceRecord.run_id == run_id)
        )
    }
    for source in sources:
        source_id = source["id"]
        record = existing.get(source_id)
        if record is None:
            record = EvidenceRecord(
                run_id=run_id,
                source_id=source_id,
                source=source,
                passages=grouped[source_id],
            )
            db.add(record)
            existing[source_id] = record
            continue
        record.source = record.source | source
        record.passages = grouped.get(source_id, record.passages)


def status_for(pause: dict | None, result: dict):
    """Translate the graph result or interrupt into a research status and stage."""
    if pause:
        return "awaiting_feedback", pause["stage"]
    if result.get("rejected"):
        return "cancelled", "rejected"
    if result.get("final_report"):
        return "completed", "needs_review" if result["evaluation"][
            "needs_review"
        ] else "report_ready"
    return "failed", "incomplete"


def execute_locked(
    sessions, checkpointer, settings, job_id: str, *, model=None, search=None
):
    """Execute a pending job from its checkpoint and persist success, pause or failure."""
    with sessions.begin() as db:
        job = db.get(ResearchJob, job_id)
        if not job or job.status in {"done", "failed", "cancelled"}:
            return
        run = lock_run(db, job.run_id)
        db.refresh(job, with_for_update=True)
        if run.status == "cancelled":
            job.status = "cancelled"
            return
        if job.attempts > settings.job_retries:
            job.status = "failed"
            run.status, run.error = "failed", "Research retry limit reached."
            return
        job.attempts += 1
        job.status, job.updated_at = "running", datetime.now(UTC)
        run.status, run.error = "running", None
        run_id, action, payload = run.id, job.action, job.payload
        mode = Mode(run.mode)
        profile = run.model_profile
        initial_input: ResearchState = {
            "topic": run.topic,
            "mode": mode.value,
            "instructions": run.instructions,
        }
        previous_usage = run.usage or {}
        limits = (
            Limits.model_validate(run.limits)
            if run.limits
            else get_limits(settings, mode)
        )
        supplied = [
            source
            for source in db.scalars(
                select(EvidenceRecord.source).where(EvidenceRecord.run_id == run_id)
            )
            if "user_provided_content" in source.get("credibility_indicators", [])
        ]

    def cancelled():
        with sessions() as db:
            return (
                db.scalar(select(ResearchRun.status).where(ResearchRun.id == run_id))
                == "cancelled"
            )

    context = None
    trace = ResearchTrace(settings, run_id, job_id, mode.value)
    try:
        graph = build_research_graph(checkpointer)
        config: RunnableConfig = {
            "configurable": {"thread_id": run_id},
            "recursion_limit": limits.graph_steps,
            "max_concurrency": settings.research_concurrency,
        }
        snapshot = graph.get_state(config)
        if search is None:
            search = WebSearch(settings)
        context = ResearchContext(
            model
            or ModelGateway(
                ModelLoader(
                    settings.model_copy(update={"llm_provider": profile})
                    if profile
                    else settings
                )
            ),
            search,
            Budget(
                limits,
                dict(previous_usage or snapshot.values.get("usage", {})),
                cancelled,
            ),
            supplied_sources=supplied,
            submitted=set(snapshot.values.get("queried", [])),
        )
        command, snapshot = _prepare_checkpoint(
            graph,
            config,
            snapshot,
            job_id,
            action,
            payload,
            initial_input,
        )

        if command is not None or (
            snapshot.next and not checkpoint_interrupt(snapshot)
        ):
            with tracing_context(enabled=False):
                stream = graph.stream(
                    command,
                    config,
                    context=context,
                    stream_mode="updates",
                    subgraphs=True,
                    durability="sync",
                )
                record_progress(stream, sessions, run_id, job_id, context, trace)

        snapshot = graph.get_state(config)
        status = save_research_result(
            sessions, settings, run_id, job_id, snapshot, context, trace
        )
        if status is None:
            return
        trace.finish(status)
    except Exception as exc:  # noqa: BLE001 - keep durable state after a task failure
        status = save_research_failure(sessions, settings, run_id, job_id, exc, context)
        trace.finish(status)


def _prepare_checkpoint(
    graph: CompiledStateGraph,
    config: RunnableConfig,
    snapshot: StateSnapshot,
    job_id: str,
    action: str,
    payload: dict,
    initial_input: ResearchState,
) -> tuple[ResearchState | Command | None, StateSnapshot]:
    """Return graph input or apply an unprocessed revision to the checkpoint."""
    if action == "start":
        return (None if snapshot.values else initial_input), snapshot
    if action not in {"resume", "revise"} or snapshot.values.get("last_decision_id") == job_id:
        return None, snapshot
    if action == "resume":
        if not checkpoint_interrupt(snapshot):
            raise ValueError("The research session is not awaiting a decision")
        return Command(resume=payload | {"decision_id": job_id}), snapshot
    graph.update_state(
        config,
        {
            "revision_feedback": payload.get("feedback", ""),
            "last_decision_id": job_id,
        },
        as_node="revise_report",
    )
    return None, graph.get_state(config)


def save_research_result(sessions, settings, run_id, job_id, snapshot, context, trace):
    """Persist the completed or paused workflow and save a new report when needed."""
    result = snapshot.values
    pause = checkpoint_interrupt(snapshot)
    status, stage = status_for(pause, result)
    with sessions.begin() as db:
        run = lock_run(db, run_id)
        job = db.get(ResearchJob, job_id)
        if run.status == "cancelled":
            job.status = "cancelled"
            return None
        run.status, run.stage, run.approval = status, stage, pause
        run.usage, run.evaluation = (
            context.budget.snapshot(),
            result.get("evaluation"),
        )
        if "reviews" in result:
            run.findings = {
                "claims": result["claims"],
                "reviews": result["reviews"],
                "critique": result["critique"],
            }
        if trace.root:
            run.usage = run.usage | {"trace_id": str(trace.root.id)}
        snapshot_evidence(db, run_id, result)
        if status == "completed" and db.get(ReportVersion, job_id) is None:
            ReportStorage(settings.report_dir).save(job_id, result["final_report"])
            run.report_count += 1
            db.add(
                ReportVersion(
                    id=job_id,
                    run_id=run_id,
                    version=run.report_count,
                    evaluation=result["evaluation"],
                )
            )
        job.status, job.updated_at = "done", datetime.now(UTC)
    return status


def save_research_failure(sessions, settings, run_id, job_id, exc, context):
    """Record cancellation, retry eligibility or a terminal research error."""
    provider_status = getattr(exc, "status_code", None)
    credential_error = provider_status in {401, 403} or type(exc).__name__ in {
        "AuthenticationError",
        "PermissionDeniedError",
        "Unauthenticated",
        "PermissionDenied",
    }
    GLOBAL_LOGGER.error(
        "Research job failed",
        run_id=run_id,
        job_id=job_id,
        error_type=type(exc).__name__,
    )
    with sessions.begin() as db:
        run = lock_run(db, run_id)
        job = db.get(ResearchJob, job_id)
        if context:
            run.usage = context.budget.snapshot()
        if run.status != "cancelled":
            can_retry = (
                not isinstance(exc, (ResearchLimitError, ValueError))
                and not credential_error
                and job.attempts <= settings.job_retries
            )
            if can_retry:
                error = "A research operation failed. A retry is scheduled."
            elif credential_error:
                error = (
                    "LLM provider rejected the request (authentication or access denied). "
                    "Check the API key and model permissions in .env, then restart the server and retry."
                )
            elif isinstance(exc, (ResearchLimitError, ModelRateLimitError)):
                error = str(exc)
            else:
                error = "Research could not finish. Check provider configuration and try again."
            run.status = "pending" if can_retry else "failed"
            run.error = error
        status = run.status
        job.status = status
        job.updated_at = datetime.now(UTC)
    return status


def _stage_progress(previous_progress, job_id, namespace, stage, delta):
    """Build the activity payload for an update from the main graph or an analyst."""
    progress = dict(previous_progress or {})
    now = datetime.now(UTC).isoformat()
    trail = progress.get("events", [])
    activity = delta.get("activity", {})
    event = {
        "id": f"{job_id}:{len(trail)}:{now}",
        "stage": stage,
        "at": now,
        "round": progress.get("iteration"),
        "analyst": activity.get("role"),
        "queries": activity.get("queries", []),
        "sources": activity.get("sources"),
        "evidence_batches": activity.get("evidence_batches"),
    }
    progress["events"] = (trail + [event])[-200:]
    if namespace:
        return progress

    if "analysts" in delta:
        progress["team"] = [
            dict(item, id=f"analyst-{index}")
            for index, item in enumerate(delta["analysts"])
        ]
    if "batches" in delta:
        entries = {
            (p["role"], p["iteration"]): p
            for p in progress.get("analysts", [])
        }
        for batch in delta["batches"]:
            entries[(batch["analyst"], batch["iteration"])] = {
                "role": batch["analyst"],
                "iteration": batch["iteration"],
                "status": "finished",
                "sources": len(batch["sources"]),
                "source_ids": [source["id"] for source in batch["sources"]],
            }
        progress["analysts"] = list(entries.values())
    if stage == "supervise":
        progress["iteration"] = delta.get("iteration", 1)
        progress["analysts"] = progress.get("analysts", [])
    return progress


def record_progress(
    stream,
    sessions,
    run_id: str,
    job_id: str,
    context: ResearchContext,
    trace: ResearchTrace,
):
    """Persist live workflow activity and resource usage for the frontend."""
    for namespace, updates in stream:
        if "__interrupt__" in updates:
            continue
        context.budget.check()
        for stage, delta in updates.items():
            if not isinstance(delta, dict):
                continue
            trace.stage(stage, namespace)
            with sessions.begin() as db:
                run = lock_run(db, run_id)
                if run.status == "cancelled":
                    raise ResearchLimitError("Research cancelled")
                run.stage = stage
                progress = _stage_progress(run.progress, job_id, namespace, stage, delta)
                if namespace and "branch_sources" in delta:
                    snapshot_evidence(
                        db,
                        run_id,
                        {
                            "sources": delta["branch_sources"],
                            "passages": delta["branch_passages"],
                        },
                    )
                elif not namespace and "sources" in delta:
                    snapshot_evidence(db, run_id, delta)
                    progress["source_count"] = len(delta["sources"])
                run.progress, run.usage = progress, context.budget.snapshot()
                db.get(ResearchJob, job_id).updated_at = datetime.now(UTC)
