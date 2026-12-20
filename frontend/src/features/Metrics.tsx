import { useQuery } from "@tanstack/react-query";
import { BarChart, CartesianGrid, XAxis, YAxis, Bar, ResponsiveContainer, Tooltip } from "recharts";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Empty, ErrorState, Skeleton, Status } from "../components/ui";
import { evaluationStatus, type Findings, type Run, type Version } from "../types";
import { ReportReview } from "../components/ReportReview";
import { ClaimCards } from "./Approval";
import { duration } from "./Activity";
import { cost } from "./History";

export function Usage({ run }: { run: Run }) {
  const usage = run.usage;
  const breakdown = Object.entries(usage?.model_breakdown ?? {});
  return <div className="stack">
    <section className="panel"><h2>Session usage</h2><dl className="metric-grid">
      {[
        ["Model calls", usage?.model_calls], ["Search calls", usage?.tool_calls], ["Input tokens", usage?.input_tokens], ["Output tokens", usage?.output_tokens],
        ["Total tokens (observed and reserved)", usage?.tokens], ["Work time", duration(usage?.seconds)], ["Estimated model cost", cost(usage)], ["Search API cost", "Unavailable"],
        ["Successful searches", usage?.tool_successes], ["Failed searches", usage?.tool_failures],
      ].map(([label, value]) => <div className="metric" key={label}><dt>{label}</dt><dd>{typeof value === "number" ? value.toLocaleString() : value ?? "Unavailable"}</dd></div>)}
    </dl></section>
    <section className="panel"><h2>Model usage breakdown</h2>
      {breakdown.length ? <div className="table-wrap" role="region" aria-label="Model usage breakdown" tabIndex={0}><table><thead><tr><th>Agent</th><th>Provider</th><th>Model</th><th>Calls</th><th>Retries</th><th>Failures</th><th>Observed tokens</th><th>Model time</th></tr></thead>
        <tbody>{breakdown.map(([key, item]) => { const [role, provider, ...model] = key.split(":"); return <tr key={key}><td>{role}</td><td>{provider}</td><td>{model.join(":")}</td><td>{item.calls}</td><td>{item.retries}</td><td>{item.failures}</td><td>{item.tokens || "Unavailable"}</td><td>{duration(item.seconds)}</td></tr>; })}</tbody></table></div>
        : <p className="muted">Model-level usage appears after provider calls are recorded.</p>}
    </section>
  </div>;
}
export function Evaluation({ run, onEvidence }: { run: Run; onEvidence: (id: string) => void }) {
  const query = useQuery({ queryKey: ["findings", run.id, run.status], queryFn: () => api<Findings>("/research/" + run.id + "/findings") });
  const reports = useQuery({ queryKey: ["reports", run.id, run.report_count], queryFn: () => api<Version[]>("/research/" + run.id + "/reports"), enabled: !!run.report_available });
  const version = reports.data?.[0];
  const evaluation = version?.evaluation ?? run.evaluation;
  const reviewed = !!version?.evaluation_approved_at;
  if (!evaluation) return <Empty title="Evaluation pending" description="Quality metrics appear after the report evaluation stage." />;
  const threshold = run.limits?.minimum_coverage;
  const ratings = [
    { name: "Relevance", value: evaluation.relevance }, { name: "Completeness", value: evaluation.completeness },
    { name: "Readability", value: evaluation.readability },
  ];
  const numeric = ratings.filter((rating): rating is { name: string; value: number } => rating.value !== undefined);
  return <div className="stack">
    {run.report_available && <section className="panel stack">
      {reports.isPending && <Skeleton label="Loading report approval" />}
      {reports.isError && <ErrorState message={reports.error.message} retry={() => void reports.refetch()} />}
      {version && <><ReportReview key={version.id} runId={run.id} version={version} />
        <p className="muted">Your approval records acceptance of the report. The AI quality results below retain their measured scores and findings.</p>
        <Link to={"/research/" + run.id + "?tab=report&version=" + version.id}>Read or revise this report</Link></>}
    </section>}
    <section className="panel"><div className="spread"><h2>AI report quality</h2><div className="actions"><span className="muted">Review outcome</span><Status value={evaluationStatus(evaluation, version?.evaluation_approved_at)} /></div></div>
      {version && <div className="evaluation-review"><ReportReview key={version.id} runId={run.id} version={version} evaluation /><p className="muted">Evaluation approval acknowledges the findings and recorded quality scores.</p></div>}
      <dl className="metric-grid"><div className="metric"><dt>Verified citation coverage</dt><dd>{Math.round(evaluation.citation_coverage * 100)}%</dd></div>
        <div className="metric"><dt>Claims assessed</dt><dd>{evaluation.claim_count}</dd></div><div className="metric"><dt>Sources assessed</dt><dd>{evaluation.source_count}</dd></div></dl>
      <h3>Quality checks</h3><ul className="quality-list">
        <li><span>Citation coverage threshold</span><div className="actions"><span>{threshold === undefined ? "Unavailable" : (evaluation.citation_coverage >= threshold ? "Passed" : "Below target") + " · " + Math.round(threshold * 100) + "% target"}</span>{reviewed && threshold !== undefined && evaluation.citation_coverage < threshold && <Status value="reviewed" />}</div></li>
        {evaluation.issues.map((issue, index) => <li key={index}><span>{issue}</span><Status value={reviewed ? "reviewed" : "needs_review"} /></li>)}
      </ul>
      <p className="muted">Citation coverage is the share of assessed claims with verified support. Publisher diversity is a heuristic signal.</p>
    </section>
    <section className="panel"><h2>LLM reviewer scores</h2><p className="muted">Rubric scores on a 0–1 scale, recorded by the AI reviewer.</p>
      {numeric.length > 0 && <div className="chart" aria-hidden="true"><ResponsiveContainer width="100%" height={180}><BarChart data={numeric} layout="vertical" margin={{ left: 18, right: 24 }}>
        <CartesianGrid stroke="var(--border)" strokeDasharray="3 4" /><XAxis type="number" domain={[0, 1]} tick={{ fill: "var(--muted)" }} /><YAxis type="category" dataKey="name" width={105} tick={{ fill: "var(--muted)" }} />
        <Tooltip contentStyle={{ background: "var(--panel)", borderColor: "var(--border)" }} /><Bar dataKey="value" fill="var(--accent)" radius={[0, 5, 5, 0]} isAnimationActive={false} />
      </BarChart></ResponsiveContainer></div>}
      <dl className="metric-grid">{ratings.map((item) => <div className="metric" key={item.name}><dt>{item.name}</dt><dd>{item.value?.toFixed(2) ?? "Unavailable"}</dd></div>)}</dl>
      <p className="muted">Standalone scores for faithfulness, hallucination, tool selection and factual correctness are unavailable. See the evidence-backed claim verdicts below.</p>
    </section>
    <section className="panel"><h2>Claim verification</h2>{query.isPending && <Skeleton />}
      {query.isError && <ErrorState message={query.error.message} retry={() => void query.refetch()} />}
      {query.data && (query.data.reviews.length ? <ClaimCards claims={query.data.claims} reviews={query.data.reviews} onEvidence={onEvidence} /> : <p>No claim verdicts were recorded.</p>)}
      {!!query.data?.critique.possible_contradictions?.length && <><h3>Possible contradictions</h3><ul>{query.data.critique.possible_contradictions.map((item) => <li key={item}>{item}</li>)}</ul></>}
    </section>
  </div>;
}
