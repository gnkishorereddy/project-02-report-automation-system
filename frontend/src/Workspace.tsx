import * as Tabs from "@radix-ui/react-tabs";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Activity as ActivityIcon, BookOpen, ChartNoAxesColumnIncreasing, CircleStop, FileText, PanelRightClose, PanelRightOpen, RotateCcw, Zap } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { post, runKey, runsKey } from "./api";
import { Button, Confirm, ErrorState, IconButton, PageHeading, Skeleton, Status } from "./components/ui";
import { Activity, duration, stageName } from "./features/Activity";
import { Approval } from "./features/Approval";
import { Evidence } from "./features/Evidence";
import { cost, date } from "./features/History";
import { useRunStream } from "./features/stream";
import { usePreferences } from "./stores/preferences";
import { evaluationStatus, modalStatuses, researchTitle, type ApprovalSubmission, type Run } from "./types";
import { ResearchActions } from "./components/ResearchActions";

const Reports = lazy(() => import("./features/Reports").then((module) => ({ default: module.Reports })));
const Evaluation = lazy(() => import("./features/Metrics").then((module) => ({ default: module.Evaluation })));
const Usage = lazy(() => import("./features/Metrics").then((module) => ({ default: module.Usage })));

const tabs = [
  ["activity", "Activity", ActivityIcon], ["sources", "Sources", BookOpen], ["report", "Report", FileText],
  ["evaluation", "Evaluation", ChartNoAxesColumnIncreasing], ["usage", "Usage", Zap],
] as const;
type ResearchAction =
  | { path: "/cancel" | "/retry"; body?: never }
  | { path: "/feedback"; body: ApprovalSubmission }
  | { path: "/revisions"; body: { feedback: string } };

const connectionLabels = {
  live: "Live updates connected",
  reconnecting: "Reconnecting · checking status",
  connecting: "Connecting to updates",
};

export function Workspace() {
  const { runId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const tabValue = params.get("tab");
  const tab = tabs.some(([key]) => key === tabValue) && tabValue ? tabValue : "activity";
  const selected = params.get("evidence") ?? "";
  const { query, active, connection } = useRunStream(runId);
  const cache = useQueryClient();
  const [cancel, setCancel] = useState(false);
  const [reject, setReject] = useState<ApprovalSubmission | null>(null);
  const context = usePreferences((state) => state.context);
  const setContext = usePreferences((state) => state.set);
  const action = useMutation({
    mutationFn: ({ path, body }: ResearchAction) => post<Run>("/research/" + runId + path, body),
    onSuccess: (data, request) => {
      cache.setQueryData(runKey(runId), data); void cache.invalidateQueries({ queryKey: runsKey });
      setCancel(false); setReject(null);
      if (request.path === "/revisions") toast.success("Revision requested");
    }, onError: (error) => toast.error(error.message),
  });
  const run = query.data;
  const evidence = (id: string) => setParams({ tab: "sources", evidence: id });
  if (query.isPending) return <Skeleton label="Loading research session" />;
  if (query.isError && !run) return <ErrorState message={query.error.message} retry={() => void query.refetch()} />;
  if (!run) return <ErrorState message="This research session is unavailable." />;
  const completed = run.status === "completed";
  let displayStage: string;
  if (completed && run.latest_report_approved_at) displayStage = "Report approved";
  else if (completed && run.latest_evaluation_approved_at) displayStage = "Evaluation approved";
  else displayStage = stageName(run.stage);
  return <>
    <PageHeading eyebrow="Research session" title={researchTitle(run)} description={run.title ? run.topic + " · " + displayStage : displayStage}
      actions={<div className="actions">
        <ResearchActions run={run} labeled />
        <IconButton label={context ? "Collapse research context" : "Expand research context"} onClick={() => setContext({ context: !context })}>{context ? <PanelRightClose size={18} /> : <PanelRightOpen size={18} />}</IconButton>
        {modalStatuses.has(run.status) && <Button variant="outline" disabled={action.isPending} onClick={() => setCancel(true)}><CircleStop size={16} />Cancel</Button>}
        {run.status === "failed" && <Button variant="outline" disabled={action.isPending} onClick={() => action.mutate({ path: "/retry" })}><RotateCcw size={16} />Retry</Button>}
      </div>} />
    <div className="actions session-meta"><Status value={run.status} /><span className="tag">{run.mode} research</span><small>Started {date(run.created_at)}</small>
      {active && <small role="status">{connectionLabels[connection]}</small>}
    </div>
    {(run.error || query.error) && <ErrorState message={run.error ?? query.error?.message ?? ""} retry={query.error ? () => void query.refetch() : undefined} />}
    <div className={"session-layout " + (context ? "with-context" : "")}>
      <Tabs.Root value={tab} onValueChange={(value) => setParams({ tab: value })} className="session-main">
        <Tabs.List aria-label="Research session views" className="tabs">{tabs.map(([key, label, Icon]) => <Tabs.Trigger key={key} value={key}><Icon size={16} />{label}</Tabs.Trigger>)}</Tabs.List>
        <Tabs.Content value="activity" className="stack">
          {run.status === "awaiting_feedback" && run.approval && <Approval key={run.approval.stage + JSON.stringify(run.approval)} approval={run.approval}
            limits={run.limits} busy={action.isPending} onEvidence={evidence} submit={(body) => {
              if (body.action === "reject") setReject(body);
              else action.mutate({ path: "/feedback", body });
            }} />}
          <Activity run={run} active={active} />
        </Tabs.Content>
        <Tabs.Content value="sources"><Evidence run={run} selected={selected} /></Tabs.Content>
        <Tabs.Content value="report"><Suspense fallback={<Skeleton />}><Reports key={run.id} run={run} busy={action.isPending && action.variables?.path === "/revisions"} revisionError={action.variables?.path === "/revisions" ? action.error?.message : undefined} onEvidence={evidence} revise={(feedback) => action.mutate({ path: "/revisions", body: { feedback } })} /></Suspense></Tabs.Content>
        <Tabs.Content value="evaluation"><Suspense fallback={<Skeleton />}><Evaluation run={run} onEvidence={evidence} /></Suspense></Tabs.Content>
        <Tabs.Content value="usage"><Suspense fallback={<Skeleton />}><Usage run={run} /></Suspense></Tabs.Content>
      </Tabs.Root>
      {context && <aside className="session-context stack" aria-label="Research context"><section className="panel">
        <h2>Session details</h2>
        <dl className="detail-list">
          <div><dt>Stage</dt><dd>{displayStage}</dd></div><div><dt>Model profile</dt><dd>{run.model_profile ?? "Unavailable"}</dd></div>
          <div><dt>Research round</dt><dd>{run.progress?.iteration ?? "—"}</dd></div><div><dt>Sources recorded</dt><dd>{run.progress?.source_count ?? run.evaluation?.source_count ?? "—"}</dd></div>
          <div><dt>Execution time</dt><dd>{duration(run.usage?.seconds)}</dd></div><div><dt>Estimated model cost</dt><dd>{cost(run.usage)}</dd></div>
          {run.limits && <><div><dt>Token budget</dt><dd>{run.limits.max_tokens.toLocaleString()}</dd></div><div><dt>Search budget</dt><dd>{run.limits.tool_calls}</dd></div></>}
        </dl>
      </section>
      <section className="panel"><h2>Review and evidence</h2>
        {run.report_available && <><p className="muted">Report review · <Status value={run.latest_report_approved_at ? "approved" : "pending_approval"} /></p><p className="muted mt-3">Evaluation review · <Status value={run.latest_evaluation_approved_at ? "approved" : "pending_approval"} /></p></>}
        {run.evaluation && <><p className="muted mt-3">AI quality · <Status value={evaluationStatus(run.evaluation, run.latest_evaluation_approved_at)} /></p><p className="muted mt-3">{Math.round(run.evaluation.citation_coverage * 100)}% verified citation coverage</p></>}
        <Link to={"?tab=sources"}>Inspect evidence</Link>
        {run.report_available && <Link className="context-link" to="?tab=report">Read report</Link>}
      </section></aside>}
    </div>
    <Confirm open={cancel} onOpenChange={setCancel} title="Cancel this research?" description="The worker will stop between provider calls. Recorded activity remains in the session." action="Cancel research" busy={action.isPending} onConfirm={() => action.mutate({ path: "/cancel" })} />
    <Confirm open={!!reject} onOpenChange={() => setReject(null)} title="Reject this research?" description="The session will close and your feedback will be recorded." action="Reject research" busy={action.isPending} onConfirm={() => reject && action.mutate({ path: "/feedback", body: reject })} />
  </>;
}
