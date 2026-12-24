import { useQuery } from "@tanstack/react-query";
import { ExternalLink, FileUp, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";
import { Button, Empty, ErrorState, Skeleton, Status } from "../components/ui";
import type { Findings, Run, Source } from "../types";
import { date } from "./History";

export async function getSources(id: string, signal?: AbortSignal) {
  const sources: Source[] = [];
  while (true) {
    const page = await api<Source[]>("/research/" + id + "/sources?limit=100&offset=" + sources.length, { signal });
    sources.push(...page);
    if (page.length < 100) return sources;
  }
}
export function Evidence({ run, selected }: { run: Run; selected: string }) {
  const sources = useQuery({ queryKey: ["sources", run.id, run.progress?.source_count], queryFn: ({ signal }) => getSources(run.id, signal) });
  const findings = useQuery({ queryKey: ["findings", run.id, run.status], queryFn: () => api<Findings>("/research/" + run.id + "/findings") });
  const [search, setSearch] = useState("");
  const [type, setType] = useState("");
  const [group, setGroup] = useState(false);
  const [expanded, setExpanded] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const all = sources.data ?? [];
  const target = all.find(({ source, passages }) => source.id === selected || passages.some((item) => item.id === selected));
  useEffect(() => {
    if (!target) return;
    setExpanded((current) => current.includes(target.source.id) ? current : [...current, target.source.id]);
    const frame = requestAnimationFrame(() => document.getElementById("evidence-" + selected)?.scrollIntoView({ block: "center" }));
    return () => cancelAnimationFrame(frame);
  }, [selected, target]);
  const query = search.toLowerCase();
  const filtered = all.filter(({ source, passages }) => {
    if (source.id === target?.source.id) return true;
    if (type && source.source_type !== type) return false;
    const matches = (value?: string | null) => value?.toLowerCase().includes(query);
    return [source.title, source.publisher, source.author].some(matches) ||
      passages.some((passage) => matches(passage.text));
  });
  const reviewsByClaim = new Map<string, { status: string; evidence: Set<string> }>();
  for (const review of findings.data?.reviews ?? []) {
    let current = reviewsByClaim.get(review.claim_id);
    if (!current) {
      current = { status: review.status, evidence: new Set() };
      reviewsByClaim.set(review.claim_id, current);
    }
    for (const id of review.supporting_ids) current.evidence.add(id);
    for (const id of review.conflicting_ids) current.evidence.add(id);
  }
  const groups = new Map<string, Source[]>();
  for (const entry of filtered) {
    const key = group ? entry.source.publisher : "";
    const entries = groups.get(key);
    if (entries) entries.push(entry);
    else groups.set(key, [entry]);
  }
  return <div className="stack">
    <section className="panel"><div className="spread"><h2>Evidence explorer</h2>{sources.isSuccess && <span className="muted">{all.length} sources</span>}</div>
      <div className="filter-row"><label className="search-box"><Search size={16} /><input aria-label="Search sources" placeholder="Search source, publisher, or passage" value={search} onChange={(event) => setSearch(event.target.value)} /></label>
        <select aria-label="Source type" value={type} onChange={(event) => setType(event.target.value)}><option value="">All types</option>{[...new Set(all.map((item) => item.source.source_type))].map((value) => <option value={value} key={value}>{value}</option>)}</select>
        <label className="check"><input type="checkbox" checked={group} onChange={(event) => setGroup(event.target.checked)} />Group by publisher</label></div>
    </section>
    {run.status === "awaiting_feedback" && run.approval?.stage === "plan" && <details className="panel"><summary><FileUp size={17} /> Attach a source document</summary>
      <form className="stack mt-4" onSubmit={async (event) => {
        event.preventDefault(); const form = event.currentTarget; setUploading(true); setError("");
        try { await api("/research/" + run.id + "/sources/upload", { method: "POST", body: new FormData(form) }); form.reset(); void sources.refetch(); }
        catch (problem) { setError((problem as Error).message); } finally { setUploading(false); }
      }}><label>Document<input type="file" name="document" required /></label>
        <div className="form-grid"><label>Format<select name="file_type"><option value="pdf">PDF</option><option value="text">Plain text</option><option value="markdown">Markdown</option><option value="html">HTML</option><option value="json">JSON</option></select></label>
          <label>Public reference URL<input name="source_url" required type="url" maxLength={2048} /></label></div>
        {error && <ErrorState message={error} />}<div><Button type="submit" disabled={uploading}>{uploading ? "Uploading…" : "Add document"}</Button></div>
      </form></details>}
    {sources.isPending && <Skeleton />}
    {sources.isError && <ErrorState message={sources.error.message} retry={() => void sources.refetch()} />}
    {sources.isSuccess && !filtered.length && <Empty title={all.length ? "No matching sources" : "No evidence collected yet"}
      description={all.length ? "Try a different query or source type." : "Sources appear after retrieval or when you attach a document during plan review."} />}
    {[...groups.entries()].map(([publisher, items]) => <section className="stack" key={publisher}>
      {publisher && <h3>{publisher}</h3>}
      {items.map(({ source, passages }) => {
        const analystNames = [...new Set(run.progress?.analysts?.filter((analyst) => analyst.source_ids?.includes(source.id)).map((analyst) => analyst.role))];
        return <details className={"panel source-card" + (target?.source.id === source.id ? " highlighted" : "")} id={"evidence-" + source.id} key={source.id}
          open={expanded.includes(source.id)} onToggle={(event) => {
            const opened = event.currentTarget.open;
            setExpanded((current) => opened ? (current.includes(source.id) ? current : [...current, source.id]) : current.filter((id) => id !== source.id));
          }}>
          <summary><span><strong>{source.title}</strong><small>{source.publisher} · {source.source_type} · {passages.length} passages</small></span></summary>
          <div className="source-data"><a href={source.url} target="_blank" rel="noopener noreferrer"><ExternalLink size={14} />Original source</a>
            <small>{source.author ?? "Author unavailable"} · {source.published_at ? "Published " + date(source.published_at) : "Publication date unavailable"} · Retrieved {new Date(source.retrieved_at).toLocaleString()}</small>
            {analystNames.length > 0 && <small>Analysts · {analystNames.join(", ")}</small>}
            {!!source.credibility_indicators?.length && <div className="actions">{source.credibility_indicators.map((indicator) => <span className="tag" key={indicator}>{indicator.replaceAll("_", " ")}</span>)}</div>}
            {passages.map((passage) => {
              const related = findings.data?.claims.filter((claim) =>
                claim.evidence_ids.includes(passage.id) ||
                reviewsByClaim.get(claim.id)?.evidence.has(passage.id)) ?? [];
              return <blockquote className={selected === passage.id ? "highlighted" : ""} id={"evidence-" + passage.id} key={passage.id}>
                <small>{passage.id}</small><p>{passage.text}</p>
                {related.map((claim) => <div className="related-claim" key={claim.id}><Status value={reviewsByClaim.get(claim.id)?.status ?? "verification unavailable"} />{claim.statement}</div>)}
              </blockquote>;
            })}
          </div>
        </details>;
      })}
    </section>)}
    {selected && sources.isSuccess && !target && <div className="notice">The referenced evidence is unavailable in this session.</div>}
  </div>;
}
