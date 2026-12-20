import * as Dialog from "@radix-ui/react-dialog";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ArrowUpRight, FileText, History as HistoryIcon, Plus, Search, Telescope } from "lucide-react";
import { lazy, Suspense, useDeferredValue, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api, projectKey, runsKey } from "../api";
import { Button, Empty, ErrorState, PageHeading, Skeleton, Status } from "../components/ui";
import { evaluationStatus, modes, researchTitle, type Project, type Run, type Usage, type Version } from "../types";
import { ResearchActions } from "../components/ResearchActions";
import { prompts } from "./Composer";

export const date = (value: string) => Number.isFinite(Date.parse(value)) ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(value)) : "Unavailable";
export const cost = (usage: Usage | null) => (usage?.cost_usd === undefined || usage.unpriced_calls ? "Unavailable" : "$" + usage.cost_usd.toFixed(4));

export function Overview() {
  const query = useQuery({ queryKey: [...runsKey, "overview"], queryFn: () => api<Run[]>("/research?limit=6") });
  return <>
    <PageHeading eyebrow="Research studio" title="Overview" description="Pick up a research session or start a new investigation."
      actions={<Button asChild><Link to="/new"><Plus size={17} />New research</Link></Button>} />
    <div className="overview-grid">
      <section className="panel overview-composer"><span className="section-icon"><Telescope size={22} /></span><h2>What would you like to investigate?</h2>
        <div className="suggestions"><div>{prompts.map((prompt) => <Link key={prompt} to={"/new?topic=" + encodeURIComponent(prompt)}>{prompt}<ArrowUpRight size={15} /></Link>)}</div></div>
      </section>
      <section className="panel overview-links"><h2>Research library</h2>
        <Link to="/history"><HistoryIcon size={18} /><span>Research history</span><ArrowRight size={16} /></Link>
        <Link to="/reports"><FileText size={18} /><span>Reports</span><ArrowRight size={16} /></Link>
        <Link to="/sources"><Search size={18} /><span>Sources and evidence</span><ArrowRight size={16} /></Link>
      </section>
    </div>
    <div className="spread section-heading"><h2>Recent research</h2><Link to="/history">View history</Link></div>
    {query.isPending && <Skeleton />}
    {query.isError && <ErrorState message={query.error.message} retry={() => void query.refetch()} />}
    {query.isSuccess && (query.data.length ? <div className="panel compact-list">{query.data.map((run) => <Link to={"/research/" + run.id} key={run.id}><FileText size={17} /><span>{researchTitle(run)}<small>{run.mode} · {date(run.created_at)}</small></span><Status value={run.status} /><ArrowRight size={15} /></Link>)}</div> :
      <Empty title="No research sessions yet" description="Your sessions and reports will appear here." action={<Button asChild variant="outline"><Link to="/new">Start research</Link></Button>} />)}
  </>;
}

const collectionInfo = {
  all: ["Research history", "Find, reopen, and manage your research sessions.", "activity"],
  reports: ["Reports", "Open generated reports, browse versions, or download the latest copy.", "report"],
  sources: ["Research sources", "Find sessions with retrieved evidence and uploaded documents.", "sources"],
  evaluations: ["AI evaluations", "Inspect quality gates, report scores, and claim verification by session.", "evaluation"],
  usage: ["Usage and cost", "Compare recorded model, token, and tool usage by research session.", "usage"],
} as const;
const size = 12;

const Evidence = lazy(() => import("./Evidence").then((module) => ({ default: module.Evidence })));
const Evaluation = lazy(() => import("./Metrics").then((module) => ({ default: module.Evaluation })));
const UsageDetails = lazy(() => import("./Metrics").then((module) => ({ default: module.Usage })));

type Collection = keyof typeof collectionInfo;

function ReportDownloads({ run, approvedOnly }: { run: Run; approvedOnly: boolean }) {
  const base = "/research/" + run.id + "/reports";
  const versions = useQuery({ queryKey: ["reports", run.id, run.report_count], queryFn: () => api<Version[]>(base) });
  const visible = versions.data?.filter((version) => !approvedOnly || !!version.approved_at);
  return <section className="panel stack"><h3>Report versions and downloads</h3>
    {versions.isPending && <Skeleton />}
    {versions.isError && <ErrorState message={versions.error.message} retry={() => void versions.refetch()} />}
    {visible?.map((version) => <div className="spread" key={version.id}><div><Link to={"/research/" + run.id + "?tab=report&version=" + version.id}><strong>Version {version.version}</strong></Link><small>{date(version.created_at)}</small><Status value={version.approved_at ? "approved" : "pending_approval"} /></div>
      <div className="actions">{["md", "pdf", "docx"].map((extension) => <Button key={extension} asChild variant="outline"><a href={"/api/v1" + base + "/" + version.id + "/" + extension}>{extension.toUpperCase()}</a></Button>)}</div></div>)}
    {visible?.length === 0 && <p>No report versions available.</p>}
    <Link to={"/research/" + run.id + "?tab=report" + (approvedOnly && run.latest_approved_report_id ? "&version=" + run.latest_approved_report_id : "")}>Read report, compare versions or request a revision</Link>
  </section>;
}

const number = (value?: number) => value?.toLocaleString() ?? "Unavailable";
const percent = (value?: number) => value === undefined ? "Unavailable" : `${Math.round(value * 100)}%`;

function CollectionCards({ rows, collection, approvedOnly }: { rows: Run[]; collection: Exclude<Collection, "all">; approvedOnly: boolean }) {
  const [selected, setSelected] = useState("");
  const navigate = useNavigate();
  const tab = collectionInfo[collection][2];
  const actionLabel = { reports: "Show report versions", sources: "Explore sources", evaluations: "Inspect evaluation", usage: "View usage breakdown" }[collection];
  return <div className="stack">{rows.map((run) => {
    const open = selected === run.id;
    const destination = "/research/" + run.id + "?tab=" + tab + (approvedOnly && run.latest_approved_report_id ? "&version=" + run.latest_approved_report_id : "");
    const metrics = collection === "reports" ? [["Report versions", number(run.report_count)], ["Approved versions", number(run.approved_report_count ?? 0)], ["Citation coverage", percent(run.evaluation?.citation_coverage)], ["Updated", date(run.updated_at ?? run.created_at)]]
      : collection === "sources" ? [["Recorded sources", number(run.progress?.source_count ?? run.evaluation?.source_count)], ["Research mode", run.mode], ["Updated", date(run.updated_at ?? run.created_at)]]
      : collection === "evaluations" ? [["Citation coverage", percent(run.evaluation?.citation_coverage)], ["Claims assessed", number(run.evaluation?.claim_count)], ["Relevance", run.evaluation?.relevance?.toFixed(2) ?? "Unavailable"], ["Completeness", run.evaluation?.completeness?.toFixed(2) ?? "Unavailable"], ["Readability", run.evaluation?.readability?.toFixed(2) ?? "Unavailable"]]
      : [["Model profile", run.model_profile ?? "Unavailable"], ["Total tokens", number(run.usage?.tokens)], ["Model calls", number(run.usage?.model_calls)], ["Search calls", number(run.usage?.tool_calls)], ["Estimated model cost", cost(run.usage)]];
    return <section className="panel stack" key={run.id}>
      <div className="spread"><div><h2><Link to={destination}>{researchTitle(run)}</Link></h2><small>{date(run.created_at)}</small></div>
        {collection === "evaluations" && run.evaluation ? <div className="actions"><span>AI quality</span><Status value={evaluationStatus(run.evaluation, run.latest_evaluation_approved_at)} />{run.report_available && <><span>Evaluation review</span><Status value={run.latest_evaluation_approved_at ? "approved" : "pending_approval"} /></>}</div>
          : <Status value={collection === "reports" ? (approvedOnly || run.latest_report_approved_at ? "approved" : "pending_approval") : run.status} />}</div>
      <dl className="metric-grid">{metrics.map(([label, value]) => <div className="metric" key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      <div className="actions"><Button variant="outline" aria-expanded={open} onClick={() => setSelected(open ? "" : run.id)}>{open ? "Hide details" : actionLabel}</Button>
        <Link to={destination}>{collection === "reports" ? "Open report" : "Open session"}</Link></div>
      {open && <Suspense fallback={<Skeleton />}>
        {collection === "reports" && <ReportDownloads run={run} approvedOnly={approvedOnly} />}
        {collection === "sources" && <Evidence run={run} selected="" />}
        {collection === "evaluations" && <Evaluation run={run} onEvidence={(id) => navigate("/research/" + run.id + "?tab=sources&evidence=" + encodeURIComponent(id))} />}
        {collection === "usage" && <UsageDetails run={run} />}
      </Suspense>}
    </section>;
  })}</div>;
}

export function History({ collection }: { collection: keyof typeof collectionInfo }) {
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState("");
  const [mode, setMode] = useState("");
  const [status, setStatus] = useState("");
  const [reportApproval, setReportApproval] = useState("all");
  const [sort, setSort] = useState("recent");
  const [page, setPage] = useState(0);
  const [renaming, setRenaming] = useState(false);
  const [newName, setNewName] = useState("");
  const cache = useQueryClient();
  const project = params.get("project") ?? "";
  const projects = useQuery({ queryKey: projectKey, queryFn: () => api<Project[]>("/projects?limit=100") });
  const deferred = useDeferredValue(search.trim());
  const query = useQuery({ queryKey: [...runsKey, collection, deferred, mode, status, sort, page, project, reportApproval],
    queryFn: ({ signal }) => api<Run[]>("/research?" + new URLSearchParams({
      collection: collection === "usage" ? "all" : collection, search: deferred, status, sort, limit: String(size + 1), offset: String(page * size),
      ...(mode ? { mode } : {}), ...(project ? { project_id: project } : {}),
      ...(collection === "reports" ? { report_approval: reportApproval } : {}),
    }), { signal }), placeholderData: collection === "reports" ? undefined : keepPreviousData });
  const rename = useMutation({ mutationFn: () => api<Project>("/projects/" + project, { method: "PATCH", body: JSON.stringify({ name: newName }) }),
    onSuccess: () => { setRenaming(false); void cache.invalidateQueries({ queryKey: projectKey }); toast.success("Project renamed"); },
    onError: (error) => toast.error(error.message) });
  const [title, description, tab] = collectionInfo[collection];
  const rows = (query.data ?? []).slice(0, size);
  return <>
    <PageHeading eyebrow="Research library" title={title} description={description} actions={<Button asChild><Link to="/new"><Plus size={17} />New research</Link></Button>} />
    {collection === "reports" && <div className="actions report-approval-filter" aria-label="Report approval filter">{[["all", "All reports"], ["approved", "Approved reports"], ["pending", "Latest awaiting approval"]].map(([value, label]) => <Button key={value} variant={reportApproval === value ? "primary" : "outline"} aria-pressed={reportApproval === value} onClick={() => { setReportApproval(value); setPage(0); }}>{label}</Button>)}</div>}
    <section className="history-controls panel" aria-label="Filter research">
      <label><Search size={16} /><input aria-label="Search research" value={search} placeholder="Search by research title" onChange={(event) => { setSearch(event.target.value); setPage(0); }} /></label>
      <select aria-label="Research mode" value={mode} onChange={(event) => { setMode(event.target.value); setPage(0); }}><option value="">All modes</option>{modes.map((item) => <option key={item}>{item}</option>)}</select>
      <select aria-label="Research status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(0); }}><option value="">All statuses</option>
        {["pending", "queued", "running", "awaiting_feedback", "completed", "failed", "cancelled"].map((item) => <option value={item} key={item}>{item.replaceAll("_", " ")}</option>)}</select>
      <select aria-label="Sort research" value={sort} onChange={(event) => { setSort(event.target.value); setPage(0); }}><option value="recent">Newest</option><option value="oldest">Oldest</option><option value="updated">Recently updated</option></select>
      <select aria-label="Filter by project" value={project} onChange={(event) => { setParams(event.target.value ? { project: event.target.value } : {}); setPage(0); }}>
        <option value="">All projects</option>{projects.data?.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}</select>
      {project && <Button variant="outline" onClick={() => { setNewName(projects.data?.find((item) => item.id === project)?.name ?? ""); setRenaming(true); }}>Rename project</Button>}
    </section>
    {query.isPending && <Skeleton />}
    {query.isError && <ErrorState message={query.error.message} retry={() => void query.refetch()} />}
    {query.isSuccess && !rows.length && <Empty title={"No " + (collection === "all" ? "matching sessions" : title.toLowerCase())} description="Try changing your filters or start a new research session." />}
    {!!rows.length && <div className="stack">{collection === "all" ? <div className="panel table-panel"><div className="table-wrap" tabIndex={0} role="region" aria-label={title}>
      <table><thead><tr><th>Research</th><th>Status</th><th>Model profile</th><th>Sources</th><th>Quality</th><th>Report</th><th>Estimated cost</th><th>Updated</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{rows.map((run) => <tr key={run.id}><td><Link to={"/research/" + run.id + "?tab=" + tab}>{researchTitle(run)}</Link><small>{run.mode} · {date(run.created_at)}</small></td>
          <td><Status value={run.status} /></td><td>{run.model_profile ?? "Unavailable"}</td><td>{run.progress?.source_count ?? run.evaluation?.source_count ?? "—"}</td>
          <td>{run.evaluation ? <Status value={evaluationStatus(run.evaluation, run.latest_evaluation_approved_at)} /> : "—"}</td>
          <td>{run.report_available ? <Link to={"/research/" + run.id + "?tab=report"}>{run.latest_report_approved_at ? "Approved" : "Awaiting approval"}</Link> : "—"}</td><td>{cost(run.usage)}</td><td>{date(run.updated_at ?? run.created_at)}</td>
          <td><ResearchActions run={run} tab={tab} /></td></tr>)}</tbody></table></div></div> : <CollectionCards key={collection + reportApproval} rows={rows} collection={collection} approvedOnly={collection === "reports" && reportApproval === "approved"} />}
      <div className="panel pagination"><span>Page {page + 1}</span><div className="actions">
        <Button variant="outline" disabled={page === 0 || query.isFetching} onClick={() => setPage(page - 1)}>Previous</Button>
        <Button variant="outline" disabled={(query.data?.length ?? 0) <= size || query.isFetching} onClick={() => setPage(page + 1)}>Next</Button>
      </div></div></div>}
    <Dialog.Root open={renaming} onOpenChange={setRenaming}><Dialog.Portal><Dialog.Overlay className="overlay" /><Dialog.Content className="dialog"><Dialog.Title>Rename project</Dialog.Title>
      <Dialog.Description>Research sessions stay in the same project.</Dialog.Description>
      <form onSubmit={(event) => { event.preventDefault(); rename.mutate(); }}><label>Project name<input value={newName} onChange={(event) => setNewName(event.target.value)} required maxLength={150} /></label><Button type="submit" disabled={rename.isPending}>Save name</Button></form>
    </Dialog.Content></Dialog.Portal></Dialog.Root>
  </>;
}
