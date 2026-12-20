import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ChevronDown, Layers3, SlidersHorizontal, Telescope, Zap } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { z } from "zod";
import { api, configKey, post, projectKey, runKey, runsKey } from "../api";
import { Button, ErrorState, PageHeading, Status } from "../components/ui";
import { usePreferences } from "../stores/preferences";
import { modes, researchTitle, type Configuration, type Mode, type Project, type Run } from "../types";

export const prompts = [
  "Compare congestion pricing outcomes in major cities",
  "How are cities adapting their infrastructure to extreme heat?",
  "Compare retrieval strategies for enterprise knowledge bases",
];
const modeDetails = {
  quick: { icon: Zap, title: "Quick", detail: "A focused evidence scan" },
  standard: { icon: Layers3, title: "Standard", detail: "Cross-check multiple sources" },
  deep: { icon: Telescope, title: "Deep", detail: "Iterate and review findings" },
};
const schema = z.object({
  topic: z.string().trim().min(1, "Enter a research question.").max(300),
  instructions: z.string().max(2000), mode: z.enum(["quick", "standard", "deep"]),
  model_profile: z.string(), project_id: z.string(),
  analysts: z.string(), iterations: z.string(), timeout_seconds: z.string(), max_tokens: z.string(), max_cost_usd: z.string(), source_preferences: z.string().max(500),
});
type Draft = z.infer<typeof schema>;
const numeric = ["analysts", "iterations", "timeout_seconds", "max_tokens", "max_cost_usd"] as const;
export const optionalNumber = (value: string) => value === "" ? undefined : Number(value);

export function Composer() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const cache = useQueryClient();
  const preferences = usePreferences();
  const [advanced, showAdvanced] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newProject, setNewProject] = useState("");
  const config = useQuery({ queryKey: configKey, queryFn: () => api<Configuration>("/config") });
  const projects = useQuery({ queryKey: projectKey, queryFn: () => api<Project[]>("/projects?limit=100") });
  const recent = useQuery({ queryKey: [...runsKey, "recent"], queryFn: () => api<Run[]>("/research?limit=5") });
  const form = useForm<Draft>({ resolver: zodResolver(schema), defaultValues: {
    topic: params.get("topic")?.slice(0, 300) ?? "", instructions: preferences.instructions, mode: preferences.mode, model_profile: preferences.profile,
    project_id: params.get("project") ?? "", analysts: "", iterations: String(preferences.iterations), timeout_seconds: String(preferences.seconds),
    max_tokens: String(preferences.tokens), max_cost_usd: String(preferences.cost), source_preferences: "",
  } });
  const selected = form.watch("mode");
  const limits = config.data?.modes[selected];
  const rounds = optionalNumber(form.watch("iterations")) ?? limits?.iterations;
  const profiles = config.data?.profiles ?? [];
  const defaultProfile = profiles.find((profile) => profile.id === config.data?.default_profile);
  const selectedProfile = profiles.find((profile) => profile.id === form.watch("model_profile")) ?? defaultProfile;
  const costSupported = selectedProfile?.cost_budget_supported !== false;
  const invalidCostBudget = !costSupported && form.watch("max_cost_usd") !== "";
  const create = useMutation({ mutationFn: (draft: Draft) => {
    const numericOptions = Object.fromEntries(numeric.map((key) => [key, optionalNumber(draft[key])]));
    return post<Run>("/research", { topic: draft.topic, instructions: draft.instructions, mode: draft.mode,
      model_profile: draft.model_profile || null, project_id: draft.project_id || null, source_preferences: draft.source_preferences, ...numericOptions });
  }, onSuccess: (run) => { cache.setQueryData(runKey(run.id), run); void cache.invalidateQueries({ queryKey: runsKey }); navigate("/research/" + run.id); } });
  const addProject = useMutation({ mutationFn: () => post<Project>("/projects", { name: newProject }),
    onSuccess: (project) => { cache.setQueryData<Project[]>(projectKey, (current) => [...(current ?? []), project]); form.setValue("project_id", project.id);
      setCreating(false); setNewProject(""); toast.success("Project created"); },
    onError: (error) => toast.error(error.message) });

  return <>
    <PageHeading eyebrow="Research studio" title="Start a research session" description="Set the question and depth. Review the proposed plan before the analysts start." />
    <div className="composer-layout">
      <div>
        <form className="panel composer" onSubmit={form.handleSubmit((data) => { if (!invalidCostBudget) create.mutate(data); })}>
          <label htmlFor="topic">Research question</label>
          <textarea id="topic" rows={4} placeholder="What would you like to investigate?" maxLength={300} aria-invalid={!!form.formState.errors.topic} {...form.register("topic")} />
          {form.formState.errors.topic && <small role="alert">{form.formState.errors.topic.message}</small>}
          <fieldset><legend>Research depth</legend>
            <div className="mode-grid">{modes.map((mode: Mode) => { const { icon: Icon, title, detail } = modeDetails[mode]; return <label className={"mode-card " + (selected === mode ? "selected" : "")} key={mode}>
              <input type="radio" value={mode} {...form.register("mode")} /><Icon size={17} /><span><strong>{title}</strong><small>{detail}</small></span>
            </label>; })}</div>
          </fieldset>
          <label>Model and provider<select {...form.register("model_profile")} disabled={config.isPending || config.isError}>
            <option value="">Server default{defaultProfile ? ` · ${defaultProfile.provider.toUpperCase()} — ${defaultProfile.model}` : ""}</option>
            {profiles.map((profile) => <option value={profile.id} key={profile.id}>{profile.provider.toUpperCase()} — {profile.model}</option>)}
          </select></label>
          {selectedProfile?.request_token_limit && <small className="muted">Automatic batches up to {selectedProfile.request_token_limit.toLocaleString()} request tokens · {selectedProfile.max_output_tokens?.toLocaleString()} output tokens reserved{selectedProfile.tokens_per_minute ? ` · ${selectedProfile.tokens_per_minute.toLocaleString()} tokens/min` : ""}{selectedProfile.requests_per_minute ? ` · ${selectedProfile.requests_per_minute} requests/min` : ""}</small>}
          {config.isError && <ErrorState message={config.error.message} retry={() => void config.refetch()} />}
          {invalidCostBudget && <div className="notice"><div className="stack"><span>The selected model has no configured pricing. Clear the optional cost budget and saved default to continue.</span><div><Button variant="outline" onClick={() => { form.setValue("max_cost_usd", ""); preferences.set({ cost: "" }); }}>Clear cost budget</Button></div></div></div>}
          <button type="button" className="settings-disclosure" aria-expanded={advanced} aria-controls="advanced" onClick={() => showAdvanced(!advanced)}><SlidersHorizontal size={16} /> Advanced configuration <ChevronDown size={16} /></button>
          {advanced && <div id="advanced" className="advanced">
            <label>Additional instructions<textarea rows={3} {...form.register("instructions")} /></label>
            <div className="form-grid">
              <label>Analysts<input type="number" min="1" max="6" placeholder={String(limits?.analysts ?? "")} {...form.register("analysts")} /></label>
              <label>Max research rounds<input type="number" min="1" max={limits?.iterations ?? 4} placeholder={String(limits?.iterations ?? "")} {...form.register("iterations")} /></label>
              <label>Time budget (seconds)<input type="number" min="15" max={limits?.timeout_seconds ?? 3600} placeholder={String(limits?.timeout_seconds ?? "")} {...form.register("timeout_seconds")} /></label>
              <label>Token budget<input type="number" min="4000" max={limits?.max_tokens ?? 500000} placeholder={String(limits?.max_tokens ?? "")} {...form.register("max_tokens")} /></label>
              <label>Estimated model budget (USD, optional)<input type="number" step="0.001" min="0.001" max={limits?.max_cost_usd ?? undefined} readOnly={!costSupported} placeholder={costSupported ? "No cost limit" : "Pricing unavailable"} {...form.register("max_cost_usd")} />{!costSupported && <small>Cost budgets require configured model pricing.</small>}</label>
              <label>Project<select {...form.register("project_id")}><option value="">Independent research</option>{projects.data?.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}</select></label>
            </div>
            <label>Preferred sources<input maxLength={500} placeholder="Primary studies, official datasets, date ranges" {...form.register("source_preferences")} /></label>
            <small>Attach reference documents while reviewing the plan.</small>
          </div>}
          {create.error && <ErrorState message={create.error.message} />}
          <div className="composer-footer"><span>{limits ? <>{rounds} research {rounds === 1 ? "round" : "rounds"} max · {limits.tool_calls} search calls max</> : "Mode limits load from your workspace"}</span>
            <Button type="submit" disabled={create.isPending || config.isPending || config.isError || invalidCostBudget}>{create.isPending ? "Starting…" : "Start research"}<ArrowRight size={16} /></Button></div>
        </form>
        <section className="suggestions"><h2>Suggested questions</h2><div>{prompts.map((prompt) => <Button variant="outline" key={prompt} onClick={() => { form.setValue("topic", prompt, { shouldValidate: true }); form.setFocus("topic"); }}>{prompt}<ArrowRight size={14} /></Button>)}</div></section>
      </div>
      <aside className="composer-aside"><section className="panel"><div className="spread"><h2>Recent sessions</h2><Link to="/history">View all</Link></div>
        {recent.isSuccess && !recent.data.length && <p>Research sessions will appear here once you start one.</p>}
        {recent.data?.map((run) => <Link className="recent-row" key={run.id} to={"/research/" + run.id}><span>{researchTitle(run)}</span><Status value={run.status} /></Link>)}
      </section>
      <section className="panel"><div className="spread"><h2>Projects</h2><Button variant="ghost" onClick={() => setCreating(!creating)}>New project</Button></div>
        {creating && <form className="inline-form" onSubmit={(event) => { event.preventDefault(); if (newProject.trim()) addProject.mutate(); }}><label>Project name<input required maxLength={150} value={newProject} onChange={(event) => setNewProject(event.target.value)} /></label><Button type="submit" disabled={addProject.isPending}>Create project</Button></form>}
        {projects.data?.map((project) => <Link className="recent-row" key={project.id} to={"/history?project=" + project.id}>{project.name}<ArrowRight size={15} /></Link>)}
        {projects.isSuccess && !projects.data.length && !creating && <p>Group related research sessions in a project.</p>}
      </section></aside>
    </div>
  </>;
}
