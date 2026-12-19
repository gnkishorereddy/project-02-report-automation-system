import * as Dialog from "@radix-ui/react-dialog";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownToLine, ArrowRight, ArrowUpRight, FileText, History as HistoryIcon, MoreHorizontal, Plus, Search, Telescope, X } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api, projectKey, runsKey } from "../api";
import { Button, Confirm, Empty, ErrorState, IconButton, PageHeading, Skeleton, Status } from "../components/ui";
import { modes, type Project, type Run, type Usage, type Version } from "../types";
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
    {query.isSuccess && (query.data.length ? <div className="panel compact-list">{query.data.map((run) => <Link to={"/research/" + run.id} key={run.id}><FileText size={17} /><span>{run.topic}<small>{run.mode} · {date(run.created_at)}</small></span><Status value={run.status} /><ArrowRight size={15} /></Link>)}</div> :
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

export function History({ collection }: { collection: keyof typeof collectionInfo }) {
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState("");
  const [mode, setMode] = useState("");
  const [status, setStatus] = useState("");
  const [sort, setSort] = useState("recent");
  const [page, setPage] = useState(0);
  const [removing, setRemoving] = useState<Run | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [newName, setNewName] = useState("");
  const cache = useQueryClient();
  const project = params.get("project") ?? "";
  const projects = useQuery({ queryKey: projectKey, queryFn: () => api<Project[]>("/projects?limit=100") });
  const deferred = useDeferredValue(search.trim());
  const query = useQuery({ queryKey: [...runsKey, collection, deferred, mode, status, sort, page, project],
    queryFn: ({ signal }) => api<Run[]>("/research?" + new URLSearchParams({
      collection: collection === "usage" ? "all" : collection, search: deferred, status, sort, limit: String(size + 1), offset: String(page * size),
      ...(mode ? { mode } : {}), ...(project ? { project_id: project } : {}),
    }), { signal }), placeholderData: keepPreviousData });
  const removal = useMutation({ mutationFn: (id: string) => api("/research/" + id, { method: "DELETE" }),
    onSuccess: () => { setRemoving(null); void cache.invalidateQueries({ queryKey: runsKey }); toast.success("Session removed"); },
    onError: (error) => toast.error(error.message) });
  const rename = useMutation({ mutationFn: () => api<Project>("/projects/" + project, { method: "PATCH", body: JSON.stringify({ name: newName }) }),
    onSuccess: () => { setRenaming(false); void cache.invalidateQueries({ queryKey: projectKey }); toast.success("Project renamed"); },
    onError: (error) => toast.error(error.message) });
  const [title, description, tab] = collectionInfo[collection];
  const rows = (query.data ?? []).slice(0, size);
  async function download(run: Run) {
    try {
      const versions = await api<Version[]>("/research/" + run.id + "/reports");
      if (!versions.length) { toast.info("This session has no downloadable report."); return; }
      window.location.assign("/api/v1/research/" + run.id + "/reports/" + versions[0].id + "/pdf");
    } catch (error) { toast.error((error as Error).message); }
  }
  return <>
    <PageHeading eyebrow="Research library" title={title} description={description} actions={<Button asChild><Link to="/new"><Plus size={17} />New research</Link></Button>} />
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
    {!!rows.length && <div className="panel table-panel"><div className="table-wrap" tabIndex={0} role="region" aria-label={title}>
      <table><thead><tr><th>Research</th><th>Status</th><th>Model profile</th><th>Sources</th><th>Quality</th><th>Report</th><th>Estimated cost</th><th>Updated</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{rows.map((run) => <tr key={run.id}><td><Link to={"/research/" + run.id + "?tab=" + tab}>{run.topic}</Link><small>{run.mode} · {date(run.created_at)}</small></td>
          <td><Status value={run.status} /></td><td>{run.model_profile ?? "Unavailable"}</td><td>{run.progress?.source_count ?? run.evaluation?.source_count ?? "—"}</td>
          <td>{run.evaluation ? <Status value={run.evaluation.needs_review ? "needs_review" : "report_ready"} /> : "—"}</td>
          <td>{run.report_available ? <Link to={"/research/" + run.id + "?tab=report"}>Available</Link> : "—"}</td><td>{cost(run.usage)}</td><td>{date(run.updated_at ?? run.created_at)}</td>
          <td><Dropdown.Root><Dropdown.Trigger asChild><IconButton label={"Actions for " + run.topic}><MoreHorizontal size={17} /></IconButton></Dropdown.Trigger>
            <Dropdown.Portal><Dropdown.Content className="dropdown" align="end" sideOffset={4}>
              <Dropdown.Item asChild><Link to={"/research/" + run.id + "?tab=" + tab}><ArrowRight size={15} />Open session</Link></Dropdown.Item>
              {run.report_available && <Dropdown.Item onSelect={() => void download(run)}><ArrowDownToLine size={15} />Download latest PDF</Dropdown.Item>}
              {["completed", "failed", "cancelled"].includes(run.status) && <Dropdown.Item onSelect={() => setRemoving(run)}><X size={15} />Remove from history</Dropdown.Item>}
            </Dropdown.Content></Dropdown.Portal>
          </Dropdown.Root></td></tr>)}</tbody></table></div>
      <div className="pagination"><span>Page {page + 1}</span><div className="actions">
        <Button variant="outline" disabled={page === 0 || query.isFetching} onClick={() => setPage(page - 1)}>Previous</Button>
        <Button variant="outline" disabled={(query.data?.length ?? 0) <= size || query.isFetching} onClick={() => setPage(page + 1)}>Next</Button>
      </div></div></div>}
    <Confirm open={!!removing} onOpenChange={() => setRemoving(null)} title="Remove research session?" description="This hides the session, reports, and evidence from your workspace. Stored data follows the server retention policy." action="Remove session" busy={removal.isPending} onConfirm={() => removing && removal.mutate(removing.id)} />
    <Dialog.Root open={renaming} onOpenChange={setRenaming}><Dialog.Portal><Dialog.Overlay className="overlay" /><Dialog.Content className="dialog"><Dialog.Title>Rename project</Dialog.Title>
      <Dialog.Description>Research sessions stay in the same project.</Dialog.Description>
      <form onSubmit={(event) => { event.preventDefault(); rename.mutate(); }}><label>Project name<input value={newName} onChange={(event) => setNewName(event.target.value)} required maxLength={150} /></label><Button type="submit" disabled={rename.isPending}>Save name</Button></form>
    </Dialog.Content></Dialog.Portal></Dialog.Root>
  </>;
}
