import { Check, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Button, IconButton, Status } from "../components/ui";
import type { Analyst, Approval as ApprovalType, ApprovalSubmission, Claim, Limits, Plan, Review } from "../types";

const emptyAnalyst: Analyst = { role: "", expertise: "", objective: "", questions: [""] };
export function ClaimCards({ claims, reviews, onEvidence }: { claims: Claim[]; reviews: Review[]; onEvidence: (id: string) => void }) {
  const statement = new Map(claims.map((claim) => [claim.id, claim.statement]));
  return <div className="claim-list">{reviews.map((review) => <article key={review.claim_id}>
    <Status value={review.status} /><p>{statement.get(review.claim_id)}</p><small>{review.explanation}</small>
    <div className="actions">
      {review.supporting_ids.map((id) => <Button key={"s-" + id} variant="outline" onClick={() => onEvidence(id)}>Supports · {id}</Button>)}
      {review.conflicting_ids.map((id) => <Button key={"c-" + id} variant="outline" onClick={() => onEvidence(id)}>Conflicts · {id}</Button>)}
    </div>
  </article>)}</div>;
}
export function Approval({ approval, busy, limits, submit, onEvidence }: {
  approval: ApprovalType; busy: boolean; limits: Limits | null;
  submit: (body: ApprovalSubmission) => void; onEvidence: (id: string) => void;
}) {
  const [plan, setPlan] = useState<Plan | null>(approval.stage === "plan" ? approval.plan : null);
  const [analysts, setAnalysts] = useState<Analyst[]>(approval.stage === "plan" ? approval.analysts : []);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");
  const update = (index: number, values: Partial<Analyst>) => setAnalysts((current) => current.map((analyst, position) => position === index ? { ...analyst, ...values } : analyst));
  function approve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    const normalizedAnalysts = analysts.map(({ role, expertise, objective, questions }) => ({
      role,
      expertise,
      objective,
      questions: questions.map((question) => question.trim()).filter(Boolean),
    }));
    if (plan && (
      !normalizedAnalysts.length || normalizedAnalysts.some((analyst) =>
        !analyst.role.trim() || !analyst.expertise.trim() ||
        !analyst.objective.trim() || !analyst.questions.length)
    )) {
      setError("Each analyst needs a role, expertise, an objective, and at least one research question.");
      return;
    }

    const body: { plan?: Plan | null; analysts?: Analyst[] } = {};
    if (approval.stage === "plan") {
      if (JSON.stringify(plan) !== JSON.stringify(approval.plan)) body.plan = plan;
      if (JSON.stringify(analysts) !== JSON.stringify(approval.analysts)) {
        body.analysts = normalizedAnalysts;
      }
    }
    submit({ ...body, action: "approve", feedback });
  }
  return <section className="panel approval-panel">
    <div className="spread"><h2>{plan ? "Review the research plan" : "Review intermediate findings"}</h2><Status value="awaiting_feedback" /></div>
    <form onSubmit={approve}>
      {plan && <>
        <label>Research objective<input value={plan.objective} required maxLength={300} onChange={(event) => setPlan({ ...plan, objective: event.target.value })} /></label>
        <label>Scope<textarea value={plan.scope} required maxLength={1400} rows={3} onChange={(event) => setPlan({ ...plan, scope: event.target.value })} /></label>
        <label>Proposed sources<textarea value={plan.preferred_sources.join("\n")} rows={2} onChange={(event) => setPlan({ ...plan, preferred_sources: event.target.value.split("\n").slice(0, 8) })} onBlur={() => setPlan((current) => current && ({ ...current, preferred_sources: current.preferred_sources.map((source) => source.trim()).filter(Boolean) }))} /></label>
        {limits && <div className="notice">Methodology uses up to {limits.analysts} analysts, {limits.iterations} rounds, and {limits.interview_turns} interview turns per analyst.</div>}
        <fieldset className="stack"><legend>Research questions</legend>{plan.questions.map((item, index) => <div className="form-grid" key={index}>
          <label>Question {index + 1}<input value={item.question} required maxLength={300} onChange={(event) => setPlan({ ...plan, questions: plan.questions.map((value, position) => position === index ? { ...value, question: event.target.value } : value) })} /></label>
          <label>Rationale<input value={item.rationale} required maxLength={300} onChange={(event) => setPlan({ ...plan, questions: plan.questions.map((value, position) => position === index ? { ...value, rationale: event.target.value } : value) })} /></label>
        </div>)}</fieldset>
        <fieldset className="stack"><legend>Analysts</legend>
          <div className="analyst-grid">{analysts.map((analyst, index) => <details key={index} className="analyst">
            <summary>{analyst.role || "New analyst"}</summary>
            <label>Role<input value={analyst.role} maxLength={300} onChange={(event) => update(index, { role: event.target.value })} /></label>
            <label>Expertise<input value={analyst.expertise} maxLength={300} onChange={(event) => update(index, { expertise: event.target.value })} /></label>
            <label>Assigned objective<textarea value={analyst.objective} maxLength={300} rows={2} onChange={(event) => update(index, { objective: event.target.value })} /></label>
            <label>Assigned questions<textarea value={analyst.questions.join("\n")} rows={2} onChange={(event) => update(index, { questions: event.target.value.split("\n").slice(0, 5) })} /></label>
            <IconButton label={"Remove analyst " + (analyst.role || index + 1)} disabled={analysts.length <= 1} onClick={() => setAnalysts(analysts.filter((_, position) => position !== index))}><Trash2 size={16} /></IconButton>
          </details>)}</div>
          <div><Button variant="outline" disabled={analysts.length >= (limits?.analysts ?? 6)} onClick={() => setAnalysts([...analysts, emptyAnalyst])}><Plus size={16} />Add analyst</Button></div>
        </fieldset>
      </>}
      {approval.stage === "findings" && <>
        {approval.reviews.length ? <ClaimCards claims={approval.claims} reviews={approval.reviews} onEvidence={onEvidence} /> : <p>The current evidence produced no claims for verification.</p>}
        {!!approval.open_questions.length && <details><summary>Open research questions</summary><ul>{approval.open_questions.map((question) => <li key={question}>{question}</li>)}</ul></details>}
      </>}
      <label>Feedback<textarea value={feedback} maxLength={2000} rows={3} onChange={(event) => setFeedback(event.target.value)} /></label>
      {error && <span role="alert">{error}</span>}
      <div className="actions">
        <Button type="submit" disabled={busy}><Check size={16} />{plan ? "Approve plan" : "Continue to report"}</Button>
        <Button variant="outline" disabled={busy} onClick={() => submit({ action: plan ? "regenerate" : "research", feedback })}>
          <RefreshCw size={16} />{plan ? "Regenerate plan" : "Request more research"}</Button>
        <Button variant="ghost" disabled={busy} onClick={() => submit({ action: "reject", feedback })}>Reject research</Button>
      </div>
    </form>
  </section>;
}
