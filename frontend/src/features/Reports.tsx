import * as Dialog from "@radix-ui/react-dialog";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownToLine, Copy, Maximize2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { toast } from "sonner";
import { api, runKey, runsKey } from "../api";
import { Busy, Button, Confirm, Empty, ErrorState, IconButton, Skeleton, Status } from "../components/ui";
import { ReportReview } from "../components/ReportReview";
import { activeStatuses, evaluationStatus, type Run, type Version } from "../types";
import { stageName } from "./Activity";
import { getSources } from "./Evidence";
import { remarkCitations, reportIndex } from "./reportMarkdown";

function Reader({ indexed, prefix, onCitation }: {
  indexed: ReturnType<typeof reportIndex>;
  prefix: string;
  onCitation: (url: string) => void;
}) {
  return <article className="document">
    <ReactMarkdown skipHtml remarkPlugins={[remarkGfm, remarkCitations(indexed.references)]}
      components={{
        h1: ({ node, ...props }) => <h2 id={prefix + "-" + node?.position?.start.line} {...props} />,
        h2: ({ node, ...props }) => <h3 id={prefix + "-" + node?.position?.start.line} {...props} />,
        h3: ({ node, ...props }) => <h4 id={prefix + "-" + node?.position?.start.line} {...props} />,
        h4: ({ node, ...props }) => <h5 id={prefix + "-" + node?.position?.start.line} {...props} />,
        a: ({ href, children }) => {
          const number = href?.startsWith("#citation-") ? href.slice(10) : undefined;
          const url = number ? indexed.references.get(number) : undefined;
          return url ? <button className="citation" aria-label={"Inspect citation " + number} onClick={() => onCitation(url)}>{children}</button>
            : <a href={href} target={href?.startsWith("http") ? "_blank" : undefined} rel="noopener noreferrer">{children}</a>;
        },
        img: ({ alt }) => <span>{alt}</span>,
        table: ({ node: _node, ...props }) => <div className="table-wrap" role="region" tabIndex={0} aria-label="Report table"><table {...props} /></div>,
      }}>{indexed.markdown}</ReactMarkdown>
  </article>;
}
export function Reports({ run, busy, revisionError, revise, onEvidence }: {
  run: Run; busy: boolean; revisionError?: string; revise: (feedback: string) => void; onEvidence: (id: string) => void;
}) {
  const base = "/research/" + run.id;
  const cache = useQueryClient();
  const [params, setParams] = useSearchParams();
  const list = useQuery({ queryKey: ["reports", run.id, run.report_count], queryFn: () => api<Version[]>(base + "/reports"), placeholderData: keepPreviousData });
  const sources = useQuery({ queryKey: ["sources", run.id, run.progress?.source_count], queryFn: ({ signal }) => getSources(run.id, signal) });
  const selected = params.get("version") ?? "";
  function setSelected(id: string) {
    setParams((current) => {
      const next = new URLSearchParams(current);
      if (id) next.set("version", id);
      else next.delete("version");
      return next;
    }, { replace: true });
  }
  const [compare, setCompare] = useState("");
  const [full, setFull] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [feedback, setFeedback] = useState("");
  const lastCount = useRef(run.report_count);
  const versions = list.data ?? [];
  const version = versions.find((item) => item.id === selected) ?? versions[0];
  const priorVersion = version && versions.find((item) => item.version < version.version);
  const revising = busy || (run.report_count > 0 && activeStatuses.has(run.status));
  useEffect(() => {
    if (run.report_count > lastCount.current && lastCount.current > 0) {
      setSelected(""); setCompare(""); setFeedback("");
      toast.success(`Revision complete. Version ${run.report_count} is available.`);
    }
    lastCount.current = run.report_count;
  }, [run.report_count]);
  const getReport = (id: string) => api<string>(base + "/reports/" + id + "/md?inline=true");
  const text = useQuery({ queryKey: ["markdown", run.id, version?.id], queryFn: () => getReport(version!.id), enabled: !!version });
  const previous = useQuery({ queryKey: ["markdown", run.id, compare], queryFn: () => getReport(compare), enabled: !!compare && compare !== version?.id });
  const remove = useMutation({ mutationFn: () => api(base + "/reports/" + version?.id, { method: "DELETE" }),
    onSuccess: () => { setRemoving(false); setSelected(""); setCompare(""); void list.refetch(); void cache.invalidateQueries({ queryKey: runsKey }); void cache.invalidateQueries({ queryKey: runKey(run.id) }); toast.success("Report version removed"); },
    onError: (error) => toast.error(error.message) });
  const indexed = useMemo(() => reportIndex(text.data ?? ""), [text.data]);
  const previousIndexed = useMemo(() => reportIndex(previous.data ?? ""), [previous.data]);
  function inspect(url: string) {
    const match = sources.data?.find(({ source }) => source.url === url);
    if (match) { setFull(false); onEvidence(match.source.id); }
    else toast.info("The original reference is listed in the report. Its stored evidence is unavailable.");
  }
  if (list.isPending) return <Skeleton />;
  if (list.isError) return <ErrorState message={list.error.message} retry={() => void list.refetch()} />;
  if (!version) return <Empty title="No report available" description="A report version will appear when generation completes." />;
  return <div className="stack">
    {(run.status === "completed" || revising || run.status === "failed") && <section className="panel stack">
      <div className="spread"><h2>Revise report</h2>{revising && <Status value={run.status === "completed" ? "pending" : run.status} />}</div>
      {revising && <div className="notice revision-status" role="status"><div className="stack"><Busy label={busy ? "Submitting revision…" : run.status === "pending" || run.status === "queued" ? "Revision queued" : `Revision in progress · ${stageName(run.stage)}`} /><p>Generating the next report version from the existing evidence. You can continue reading the previous version.</p><div className="indeterminate" aria-hidden="true"><span className="revision-progress" /></div></div></div>}
      {run.status === "failed" && <ErrorState message="The latest revision failed. Your previous report is still available. Use Retry at the top of the session." />}
      {revisionError && <ErrorState message={revisionError} />}
      {run.status !== "failed" && <form className="stack" onSubmit={(event) => { event.preventDefault(); if (!revising && feedback.trim()) revise(feedback.trim()); }}>
        <label>Revision instructions<textarea rows={3} value={feedback} onChange={(event) => setFeedback(event.target.value)} maxLength={300} required disabled={revising} /></label>
        <p className="muted">Request a different structure or emphasis using the verified evidence. For updated facts or additional sources, start follow-up research.</p>
        <div className="actions"><Button type="submit" disabled={revising || !feedback.trim()}>{revising ? "Revision in progress…" : "Request revision"}</Button>
          <Button variant="outline" asChild><Link to={"/new?" + new URLSearchParams({ topic: run.topic, ...(run.project_id ? { project: run.project_id } : {}) })}>Start follow-up research</Link></Button></div>
      </form>}
    </section>}
    <section className="panel report-controls">
      <div className="spread"><h2>Report versions</h2><Status value={version.approved_at ? "approved" : "pending_approval"} /></div>
      <div className="filter-row">
        <label>Version<select value={version.id} onChange={(event) => { setSelected(event.target.value); if (compare === event.target.value) setCompare(""); }}>{versions.map((item) => <option key={item.id} value={item.id}>Version {item.version}</option>)}</select></label>
        {versions.length > 1 && <label>Compare with<select value={compare} onChange={(event) => setCompare(event.target.value)}><option value="">Single report</option>{versions.filter((item) => item.id !== version.id).map((item) => <option key={item.id} value={item.id}>Version {item.version}</option>)}</select></label>}
      </div>
      {version.revision_instructions && <div className="notice"><div><strong>Requested instructions for Version {version.version}</strong><p>{version.revision_instructions}</p></div></div>}
      <ReportReview key={version.id} runId={run.id} version={version} disabled={!version.approved_at && !text.data} />
      <p className="muted">AI evaluation · <Status value={evaluationStatus(version.evaluation, version.evaluation_approved_at)} /> · {Math.round(version.evaluation.citation_coverage * 100)}% verified citation coverage</p>
      <div className="actions">{["md", "pdf", "docx"].map((extension) => <Button variant="outline" asChild key={extension}><a href={"/api/v1" + base + "/reports/" + version.id + "/" + extension}><ArrowDownToLine size={15} />{extension.toUpperCase()}</a></Button>)}
        {priorVersion && <Button variant="outline" onClick={() => setCompare(priorVersion.id)}>Compare with previous version</Button>}
        <IconButton label="Copy report Markdown" disabled={!text.data} onClick={() => void navigator.clipboard.writeText(text.data ?? "").then(() => toast.success("Report copied")).catch(() => toast.error("Clipboard unavailable"))}><Copy size={17} /></IconButton>
        <IconButton label="Full-screen reading" disabled={!text.data} onClick={() => setFull(true)}><Maximize2 size={17} /></IconButton>
        <Button variant="ghost" onClick={() => setRemoving(true)}>Remove version</Button>
      </div>
    </section>
    {text.isError && <ErrorState message={text.error.message} retry={() => void text.refetch()} />}
    {text.isPending && <Skeleton />}
    {compare && text.data && previous.data && <div className="notice" role="status">{text.data === previous.data ? "The two report versions have identical text." : "The report text differs between these versions."}</div>}
    {text.data && <div className={compare ? "comparison" : "document-layout"}>
      {!compare && <nav className="panel report-toc" aria-label="Report table of contents"><h2>Contents</h2>{indexed.headings.filter((item) => item.level <= 3).map((item) => <a href={"#report-" + item.line} key={item.line} onClick={(event) => { event.preventDefault(); document.getElementById("report-" + item.line)?.scrollIntoView(); }}>{item.title}</a>)}</nav>}
      <div className="panel">{compare && <p className="eyebrow">Version {version.version}</p>}<Reader indexed={indexed} prefix="report" onCitation={inspect} /></div>
      {compare && <div className="panel"><p className="eyebrow">Version {versions.find((item) => item.id === compare)?.version}</p>
        {previous.isPending && <Skeleton />}{previous.error && <ErrorState message={previous.error.message} />}{previous.data && <Reader indexed={previousIndexed} prefix="comparison" onCitation={inspect} />}</div>}
    </div>}
    <Dialog.Root open={full} onOpenChange={setFull}><Dialog.Portal><Dialog.Overlay className="overlay" /><Dialog.Content className="dialog reader-dialog">
      <div className="spread"><Dialog.Title>Report · Version {version.version}</Dialog.Title><Dialog.Close asChild><Button variant="ghost" className="icon-button" aria-label="Close reader"><X size={19} /></Button></Dialog.Close></div>
      <Dialog.Description className="sr-only">Expanded reading view for this report version.</Dialog.Description>
      {text.data && <Reader indexed={indexed} prefix="fullscreen" onCitation={inspect} />}
    </Dialog.Content></Dialog.Portal></Dialog.Root>
    <Confirm open={removing} onOpenChange={setRemoving} title="Remove report version?" description="The generated files for this version will be deleted." action="Remove version" busy={remove.isPending} onConfirm={() => remove.mutate()} />
  </div>;
}
