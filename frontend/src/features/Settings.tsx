import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { accountKey, api, configKey } from "../api";
import { Button, ErrorState, PageHeading, Skeleton } from "../components/ui";
import { usePreferences } from "../stores/preferences";
import { modes, type Account, type Configuration, type Mode } from "../types";

function ProfileSettings({ account }: { account: Account }) {
  const cache = useQueryClient();
  const [email, setEmail] = useState(account.email ?? "");
  const [error, setError] = useState("");
  const update = useMutation({
    mutationFn: (action: { email: string } | { photo: File } | { remove: true }) => {
      if ("email" in action) return api<Account>("/auth/me", { method: "PATCH", body: JSON.stringify({ email: action.email }) });
      if ("remove" in action) return api<Account>("/auth/me/photo", { method: "DELETE" });
      const body = new FormData();
      body.append("photo", action.photo);
      return api<Account>("/auth/me/photo", { method: "PUT", body });
    },
    onSuccess: (data, action) => {
      cache.setQueryData(accountKey, data);
      if ("email" in action) setEmail(data.email ?? "");
      toast.success("Profile updated");
    },
    onError: (problem) => setError(problem.message),
  });
  return <section className="panel preferences profile-settings">
    <h2>Profile</h2>
    <div className="profile-photo-row">
      <div className="avatar profile-avatar">{account.photo ? <img src={account.photo} alt="Profile photo" /> : account.username.slice(0, 2).toUpperCase()}</div>
      <div className="stack"><label>Profile photo<input type="file" accept="image/jpeg,image/png,image/webp" disabled={update.isPending} onChange={(event) => {
        const file = event.target.files?.[0];
        event.target.value = "";
        if (!file) return;
        setError("");
        if (file.size > 5 * 1024 * 1024) { setError("Profile photo must be 5 MB or smaller."); return; }
        update.mutate({ photo: file });
      }} /></label>
        <small>JPEG, PNG or WebP, up to 5 MB.</small>
        {account.photo && <div><Button variant="outline" disabled={update.isPending} onClick={() => { setError(""); update.mutate({ remove: true }); }}>Remove photo</Button></div>}
      </div>
    </div>
    <form className="stack" onSubmit={(event) => { event.preventDefault(); setError(""); update.mutate({ email: email.trim() }); }}>
      <label>Username<input readOnly value={account.username} /></label>
      <label>Email address (optional)<input type="email" maxLength={254} autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} disabled={update.isPending} /></label>
      <div><Button type="submit" disabled={update.isPending || email.trim() === (account.email ?? "")}>Save profile</Button></div>
    </form>
    {update.isPending && <p role="status">Updating profile…</p>}
    {error && <ErrorState message={error} />}
  </section>;
}

export function Settings({ models = false }: { models?: boolean }) {
  const preferences = usePreferences();
  const [draft, setDraft] = useState(preferences);
  const config = useQuery({ queryKey: configKey, queryFn: () => api<Configuration>("/config") });
  const account = useQuery({ queryKey: accountKey, queryFn: () => api<Account>("/auth/me") });
  const limits = config.data?.modes[draft.mode];
  const profiles = config.data?.profiles ?? [];
  const defaultProfile = profiles.find((profile) => profile.id === config.data?.default_profile);
  const selectedProfile = profiles.find((profile) => profile.id === draft.profile) ?? defaultProfile;
  const costSupported = selectedProfile?.cost_budget_supported !== false;
  const invalidCostBudget = !costSupported && draft.cost !== "";
  function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (invalidCostBudget) return;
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
    {!models && account.data && <ProfileSettings key={account.data.username} account={account.data} />}
    <form className="panel preferences" onSubmit={save}>
      {!models && <section><h2>Appearance</h2>
        <label>Theme<select value={draft.theme} onChange={(event) => setDraft({ ...draft, theme: event.target.value as typeof draft.theme })}><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></select></label>
      </section>}
      <section><h2>Research defaults</h2><div className="form-grid">
        <label>Research mode<select value={draft.mode} onChange={(event) => setDraft({ ...draft, mode: event.target.value as Mode, iterations: "", seconds: "", tokens: "", cost: "" })}>{modes.map((mode) => <option key={mode} value={mode}>{mode}</option>)}</select></label>
        <label>Model and provider<select value={draft.profile} onChange={(event) => setDraft({ ...draft, profile: event.target.value })}>
          <option value="">Server default{defaultProfile ? ` · ${defaultProfile.provider.toUpperCase()} — ${defaultProfile.model}` : ""}</option>{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.provider.toUpperCase()} — {profile.model}</option>)}</select></label>
        {number("iterations", "Max research rounds", 1, limits?.iterations)}
        {number("seconds", "Time budget (seconds)", 15, limits?.timeout_seconds)}
        {number("tokens", "Token budget", 4000, limits?.max_tokens)}
        {costSupported ? number("cost", "Estimated model budget (USD, optional)", 0.001, limits?.max_cost_usd ?? undefined, 0.001)
          : <label>Estimated model budget (USD, optional)<input type="number" readOnly value={draft.cost} placeholder="Pricing unavailable" /><small>Cost budgets require configured model pricing.</small>{invalidCostBudget && <Button variant="outline" onClick={() => setDraft({ ...draft, cost: "" })}>Clear cost budget</Button>}</label>}
      </div><label>Default research instructions<textarea rows={3} maxLength={2000} value={draft.instructions} onChange={(event) => setDraft({ ...draft, instructions: event.target.value })} /></label></section>
      <div><Button type="submit" disabled={invalidCostBudget}>Save preferences</Button><p className="muted mt-3">Preferences are saved in this browser. Model credentials are managed by the server operator.</p></div>
    </form>
  </>;
}
