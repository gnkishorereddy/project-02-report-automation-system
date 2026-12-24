export type Mode = "quick" | "standard" | "deep";
export type Account = { username: string; email?: string | null; photo?: string | null };
export type Status = "pending" | "queued" | "running" | "awaiting_feedback" | "completed" | "failed" | "cancelled";
export type Analyst = { id?: string; role: string; expertise: string; objective: string; questions: string[] };
export type Question = { question: string; rationale: string };
export type Plan = { objective: string; scope: string; questions: Question[]; preferred_sources: string[] };
export type Claim = { id: string; statement: string; evidence_ids: string[] };
export type Review = { claim_id: string; status: string; explanation: string; supporting_ids: string[]; conflicting_ids: string[] };
export type Approval =
  | { stage: "plan"; plan: Plan; analysts: Analyst[] }
  | { stage: "findings"; reviews: Review[]; claims: Claim[]; open_questions: string[] };
export type ApprovalSubmission =
  | { action: "approve"; feedback: string; plan?: Plan | null; analysts?: Analyst[] }
  | { action: "reject" | "research" | "regenerate"; feedback: string };
export type Evaluation = {
  citation_coverage: number; claim_count: number; source_count: number; issues: string[]; needs_review: boolean;
  relevance?: number; completeness?: number; readability?: number; type?: string;
};
export const evaluationStatus = (evaluation: Evaluation, approvedAt?: string | null) =>
  approvedAt ? (evaluation.needs_review ? "approved_with_findings" : "approved") : (evaluation.needs_review ? "needs_review" : "report_ready");
export type Usage = {
  tokens?: number; input_tokens?: number; output_tokens?: number; seconds?: number; tool_calls?: number; tool_successes?: number; tool_failures?: number;
  model_calls?: number; cost_usd?: number; unpriced_calls?: number;
  model_breakdown?: Record<string, { calls: number; retries: number; failures: number; seconds: number; tokens: number }>;
};
export type Limits = { analysts: number; iterations: number; timeout_seconds: number; max_tokens: number; max_cost_usd?: number | null;
  tool_calls: number; interview_turns: number; require_approval: boolean; review_findings: boolean; minimum_coverage: number };
export type Activity = { id: string; stage: string; at: string; round?: number; analyst?: string; queries?: string[]; sources?: number; evidence_batches?: number };
export type Run = {
  id: string; topic: string; title?: string | null; mode: Mode; status: Status; stage: string | null; error: string | null; approval: Approval | null;
  progress: { iteration?: number; source_count?: number; events?: Activity[]; team?: Analyst[];
    analysts?: { role: string; status: string; sources: number; iteration: number; source_ids?: string[] }[] } | null;
  evaluation: Evaluation | null; usage: Usage | null; project_id: string | null; created_at: string; updated_at: string;
  limits: Limits | null; model_profile: string | null; report_count: number; report_available?: boolean | null;
  latest_report_approved_at?: string | null; latest_evaluation_approved_at?: string | null; approved_report_count?: number; latest_approved_report_id?: string | null;
};
export const researchTitle = (run: Run) => run.title ?? run.topic;
export type Version = { id: string; version: number; evaluation: Evaluation; created_at: string; revision_instructions?: string | null; approved_at?: string | null; evaluation_approved_at?: string | null };
export type Source = {
  source: { id: string; url: string; title: string; publisher: string; retrieved_at: string; published_at: string | null; author: string | null; source_type: string; credibility_indicators?: string[] };
  passages: { id: string; text: string }[];
};
export type Findings = { claims: Claim[]; reviews: Review[]; critique: { missing_questions?: string[]; possible_contradictions?: string[] } };
export type Configuration = { default_profile: string; profiles: { id: string; provider: string; model: string; context_window?: number; max_output_tokens?: number; request_token_limit?: number; tokens_per_minute?: number | null; requests_per_minute?: number | null; cost_budget_supported?: boolean }[]; modes: Record<Mode, Limits> };
export type Project = { id: string; name: string };
export const activeStatuses = new Set<Status>(["pending", "queued", "running"]);
export const modalStatuses = new Set<Status>([...activeStatuses, "awaiting_feedback"]);
export const modes: Mode[] = ["quick", "standard", "deep"];
