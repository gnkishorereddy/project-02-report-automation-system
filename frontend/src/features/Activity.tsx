import { motion } from "motion/react";
import type { Run } from "../types";
import { Status } from "../components/ui";

export const stageNames: Record<string, string> = {
  planning: "Preparing research", plan_research: "Planning", assign_analysts: "Assigning analysts", plan: "Plan approval",
  plan_approval: "Plan decision recorded", revise_plan: "Refining the plan", supervise: "Coordinating analysts", research_turn: "Research turn",
  publish: "Publishing analyst findings", research_analyst: "Collecting evidence", aggregate: "Aggregating evidence", critique: "Checking coverage",
  fact_check: "Checking facts and citations", findings: "Findings approval", findings_approval: "Findings decision recorded",
  write_report: "Writing report", evaluate: "Evaluating report", revise_report: "Revising report", report_ready: "Report ready",
  needs_review: "Report needs review", rejected: "Research rejected", cancelled: "Research cancelled",
};
export const stageName = (stage: string | null) => stage ? stageNames[stage] ?? stage.replaceAll("_", " ") : "Preparing research";
export const duration = (seconds?: number) => seconds === undefined ? "Unavailable" : seconds >= 60 ? Math.floor(seconds / 60) + "m " + Math.round(seconds % 60) + "s" : Math.round(seconds) + "s";
export function Activity({ run, active }: { run: Run; active: boolean }) {
  const events = run.progress?.events ?? [];
  const analystProgress = run.progress?.analysts ?? [];
  const team = run.approval?.stage === "plan" ? run.approval.analysts : run.progress?.team;
  const iteration = run.progress?.iteration;
  const roundsByRole = new Map<string, typeof analystProgress>();
  for (const round of analystProgress) {
    const rounds = roundsByRole.get(round.role);
    if (rounds) rounds.push(round);
    else roundsByRole.set(round.role, [round]);
  }
  const observedRoles = new Set<string | undefined>();
  for (const event of events) {
    if (event.round === iteration) observedRoles.add(event.analyst);
  }

  return <div className="stack">
    <section className="panel"><div className="spread"><h2>Workflow timeline</h2>{active && <Status value="running" />}</div>
      {active && <div className="indeterminate" role="progressbar" aria-label={stageName(run.stage)}><motion.span animate={{ x: ["-100%", "350%"] }} transition={{ repeat: Infinity, duration: 2 }} /></div>}
      {!events.length && <p className="muted">{run.status === "queued" || run.status === "pending" ? "Waiting for the worker to pick up this job." : "Recorded workflow events will appear here."}</p>}
      <ol className="timeline">{[...events].reverse().map((event, index) => <li key={event.id} className={index === 0 && active ? "current-event" : ""}>
        <div className="spread"><strong>{stageName(event.stage)}{event.analyst ? " · " + event.analyst : ""}</strong><time dateTime={event.at}>{new Date(event.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</time></div>
        {event.round && <small>Round {event.round}{event.sources === undefined || event.sources === null ? "" : " · " + event.sources + " sources"}</small>}
        {event.evidence_batches !== undefined && event.evidence_batches !== null && <small>{event.evidence_batches} evidence {event.evidence_batches === 1 ? "batch" : "batches"} processed</small>}
        {!!event.queries?.length && <details><summary>Search queries ({event.queries.length})</summary><ul>{event.queries.map((query, position) => <li key={position}>{query}</li>)}</ul></details>}
      </li>)}</ol>
    </section>
    {(team?.length || analystProgress.length) ? <section className="panel"><h2>Analyst activity</h2>
      <div className="analyst-grid">{(team ?? analystProgress.map((entry) => ({ role: entry.role, expertise: "", objective: "", questions: [] }))).map((analyst, index) => {
        const rounds = roundsByRole.get(analyst.role) ?? [];
        const last = rounds.at(-1);
        let label = last ? "completed" : "pending";
        if (last?.iteration === iteration) label = "completed";
        else if (active && observedRoles.has(analyst.role)) label = "running";
        return <details className="analyst" key={index}><summary><span>{analyst.role}</span><Status value={label} /></summary>
          {analyst.expertise && <small>{analyst.expertise}</small>}{analyst.objective && <p>{analyst.objective}</p>}
          {!!analyst.questions.length && <ul>{analyst.questions.map((question) => <li key={question}>{question}</li>)}</ul>}
          {rounds.map((round) => <small key={round.iteration}>Round {round.iteration} · {round.sources} sources</small>)}
        </details>;
      })}</div></section> : null}
  </div>;
}
