import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { accountKey, api, configKey } from "../api";
import { Button, ErrorState, PageHeading, Skeleton } from "../components/ui";
import { usePreferences } from "../stores/preferences";
import { modes, type Configuration, type Mode } from "../types";

export function Settings({ models = false }: { models?: boolean }) {
  const preferences = usePreferences();
  const [draft, setDraft] = useState(preferences);
  const config = useQuery({ queryKey: configKey, queryFn: () => api<Configuration>("/config") });
  const account = useQuery({ queryKey: accountKey, queryFn: () => api<{ username: string }>("/auth/me") });
  const limits = config.data?.modes[draft.mode];
  const profiles = config.data?.profiles ?? [];
  const defaultProfile = profiles.find((profile) => profile.id === config.data?.default_profile);
  function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const { theme, mode, profile, iterations, tokens, cost, seconds, instructions } = draft;
    preferences.set({ theme, mode, profile, iterations, tokens, cost, seconds, instructions });
    toast.success("Preferences saved");
  }
  const number = (key: "iterations" | "seconds" | "tokens" | "cost", label: string, min: number, max?: number, step = 1) =>
    <label>{label}<input type="number" step={step} min={min} max={max} value={draft[key]}
      onChange={(event) => setDraft({ ...draft, [key]: event.target.value === "" ? "" : event.target.valueAsNumber })} /></label>;
  return <>
    <PageHeading eyebrow="Workspace" title={models ? "Model settings" : "Settings"} description={models ? "Configure default model selection and research budgets for this browser." : "Manage appearance and defaults for new research sessions."} />
    {config.isError && <ErrorState message={config.error.message} retry={() => void config.refetch()} />}
    {config.isPending && <Skeleton />}
    <form className="panel preferences" onSubmit={save}>
      {!models && <section><h2>Profile and appearance</h2><label>Username<input readOnly value={account.data?.username ?? ""} /></label>
        <label>Theme<select value={draft.theme} onChange={(event) => setDraft({ ...draft, theme: event.target.value as typeof draft.theme })}><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></select></label>
      </section>}
      <section><h2>Research defaults</h2><div className="form-grid">
        <label>Research mode<select value={draft.mode} onChange={(event) => setDraft({ ...draft, mode: event.target.value as Mode, iterations: "", seconds: "", tokens: "", cost: "" })}>{modes.map((mode) => <option key={mode} value={mode}>{mode}</option>)}</select></label>
        <label>Model and provider<select value={draft.profile} onChange={(event) => setDraft({ ...draft, profile: event.target.value })}>
          <option value="">Server default{defaultProfile ? ` · ${defaultProfile.provider.toUpperCase()} — ${defaultProfile.model}` : ""}</option>{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.provider.toUpperCase()} — {profile.model}</option>)}</select></label>
        {number("iterations", "Max research rounds", 1, limits?.iterations)}
        {number("seconds", "Time budget (seconds)", 15, limits?.timeout_seconds)}
        {number("tokens", "Token budget", 4000, limits?.max_tokens)}
        {number("cost", "Estimated model budget (USD)", 0.001, limits?.max_cost_usd ?? undefined, 0.001)}
      </div><label>Default research instructions<textarea rows={3} maxLength={2000} value={draft.instructions} onChange={(event) => setDraft({ ...draft, instructions: event.target.value })} /></label></section>
      <div><Button type="submit">Save preferences</Button><p className="muted mt-3">Preferences are saved in this browser. Model credentials are managed by the server operator.</p></div>
    </form>
  </>;
}
