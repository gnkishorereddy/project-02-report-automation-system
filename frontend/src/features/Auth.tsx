import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Eye, EyeOff, FlaskConical } from "lucide-react";
import { useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation } from "react-router-dom";
import { z } from "zod";
import { accountKey, api } from "../api";
import { Button, ErrorState, IconButton } from "../components/ui";
import type { Account } from "../types";

const schema = z.object({
  username: z.string().trim().min(3, "Use at least 3 characters.").max(120),
  password: z.string().min(6, "Use at least 6 characters."),
  email: z.string().trim().max(254).pipe(z.union([z.literal(""), z.email("Enter a valid email address.")])).optional(),
});
export function Auth() {
  const location = useLocation();
  const cache = useQueryClient();
  const registering = location.pathname === "/register";
  const [visible, show] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [fields, setFields] = useState<{ username?: string; password?: string; email?: string }>({});
  const password = useRef<HTMLInputElement>(null);
  const visibilityDraft = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (password.current && visibilityDraft.current !== null) {
      password.current.value = visibilityDraft.current;
      visibilityDraft.current = null;
    }
  }, [visible]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setError("");
    setFields({});
    const values = schema.safeParse(Object.fromEntries(new FormData(event.currentTarget)));
    if (!values.success) {
      const errors = z.flattenError(values.error).fieldErrors;
      setFields({ username: errors.username?.[0], password: errors.password?.[0], email: errors.email?.[0] });
      return;
    }
    if (registering && new TextEncoder().encode(values.data.password).length > 72) {
      setFields({ password: "Use at most 72 UTF-8 bytes." }); return;
    }
    setBusy(true);
    try {
      const account = await api<Account>(registering ? "/auth/register" : "/auth/login", {
        method: "POST", body: JSON.stringify(values.data), refreshSession: false,
      });
      cache.setQueryData(accountKey, account);
    } catch (problem) { setError((problem as Error).message); }
    finally { setBusy(false); }
  }
  function togglePassword() {
    const input = password.current;
    if (!input) return;
    visibilityDraft.current = input.value;
    show(!visible);
  }
  return <div className="auth-grid">
    <aside className="auth-identity"><div className="brand"><span className="brand-icon"><FlaskConical size={18} /></span>Research Workbench</div>
      <div><h1>Research that you can trace.</h1><p>Plan the investigation, inspect the evidence, and turn findings into a report.</p></div>
      <div className="auth-chain"><span>Research plan</span><ArrowRight size={15} /><span>Evidence</span><ArrowRight size={15} /><span>Report</span></div>
    </aside>
    <main className="auth-main">
      <div className="auth-card"><h2>{registering ? "Create your account" : "Sign in to Workbench"}</h2>
        <p>{registering ? "Set up your research workspace." : "Open your research workspace."}</p>
        {location.state?.expired && <div className="notice" role="status">Your session expired. Sign in to continue.</div>}
        <form onSubmit={submit} noValidate>
          <label htmlFor="username">Username</label><input id="username" name="username" autoComplete="username"
            aria-invalid={!!fields.username} aria-describedby={fields.username ? "username-error" : undefined} />
          {fields.username && <small id="username-error" role="alert">{fields.username}</small>}
          {registering && <><label htmlFor="email">Email address (optional)</label><input id="email" name="email" type="email" autoComplete="email" maxLength={254} aria-invalid={!!fields.email} aria-describedby={fields.email ? "email-error" : undefined} />
            {fields.email && <small id="email-error" role="alert">{fields.email}</small>}</>}
          <label htmlFor="password">Password</label>
          <div className="password"><input ref={password} id="password" name="password" type={visible ? "text" : "password"} autoComplete={registering ? "new-password" : "current-password"}
              aria-describedby={[registering && "password-help", fields.password && "password-error"].filter(Boolean).join(" ") || undefined} aria-invalid={!!fields.password} />
            <IconButton type="button" label={visible ? "Hide password" : "Show password"} onClick={togglePassword}>{visible ? <EyeOff size={17} /> : <Eye size={17} />}</IconButton></div>
          {registering && <small id="password-help">Use 6 or more characters, up to 72 UTF-8 bytes.</small>}
          {fields.password && <small id="password-error" role="alert">{fields.password}</small>}
          {error && <ErrorState message={error} />}
          <Button type="submit" disabled={busy}>{busy ? "Please wait…" : registering ? "Create account" : "Sign in"}<ArrowRight size={16} /></Button>
        </form>
        <Link to={registering ? "/login" : "/register"} state={location.state}>{registering ? "Already have an account? Sign in" : "Create an account"}</Link>
      </div>
    </main>
  </div>;
}
