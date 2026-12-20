import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useState } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { accountKey, api, ApiError } from "./api";
import { Shell } from "./components/Shell";
import { ErrorState, Skeleton } from "./components/ui";
import { usePreferences } from "./stores/preferences";
import type { Account } from "./types";
const Auth = lazy(() => import("./features/Auth").then((module) => ({ default: module.Auth })));
const Composer = lazy(() => import("./features/Composer").then((module) => ({ default: module.Composer })));
const History = lazy(() => import("./features/History").then((module) => ({ default: module.History })));
const Overview = lazy(() => import("./features/History").then((module) => ({ default: module.Overview })));
const Settings = lazy(() => import("./features/Settings").then((module) => ({ default: module.Settings })));
const Workspace = lazy(() => import("./Workspace").then((module) => ({ default: module.Workspace })));

export function App() {
  const theme = usePreferences((state) => state.theme);
  const location = useLocation();
  const [expired, setExpired] = useState(false);
  const cache = useQueryClient();
  useEffect(() => {
    const preference = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => document.documentElement.dataset.theme = theme === "system" ? (preference.matches ? "dark" : "light") : theme;
    apply(); preference.addEventListener("change", apply);
    return () => preference.removeEventListener("change", apply);
  }, [theme]);
  useEffect(() => {
    const expire = () => { setExpired(true); cache.clear(); cache.setQueryData(accountKey, null); };
    window.addEventListener("workbench:expired", expire);
    return () => window.removeEventListener("workbench:expired", expire);
  }, [cache]);
  const account = useQuery({ queryKey: accountKey, queryFn: async () => {
    try { return await api<Account>("/auth/me"); }
    catch (error) { if (error instanceof ApiError && error.status === 401) return null; throw error; }
  }, staleTime: 60000 });
  useEffect(() => { if (account.data) setExpired(false); }, [account.data]);
  if (account.isPending) return <main className="workspace"><Skeleton label="Opening workspace" /></main>;
  if (account.isError) return <main className="workspace"><ErrorState message={account.error.message} retry={() => void account.refetch()} /></main>;
  if (!account.data) return <Suspense fallback={<main className="workspace"><Skeleton /></main>}><Routes>
    <Route path="/login" element={<Auth key="login" />} /><Route path="/register" element={<Auth key="register" />} />
    <Route path="*" element={<Navigate to="/login" replace state={{ from: location.pathname + location.search, expired }} />} />
  </Routes></Suspense>;
  if (["/login", "/register"].includes(location.pathname)) {
    const from: unknown = location.state?.from;
    const target = typeof from === "string" && from.startsWith("/") && !from.startsWith("//") && !from.includes("\\") ? from : "/";
    return <Navigate to={target} replace />;
  }
  return <Routes><Route element={<Suspense fallback={<main className="workspace"><Skeleton /></main>}><Shell account={account.data} /></Suspense>}>
    <Route index element={<Overview />} /><Route path="/new" element={<Composer />} />
    <Route path="/history" element={<History key="history" collection="all" />} /><Route path="/reports" element={<History key="reports" collection="reports" />} />
    <Route path="/sources" element={<History key="sources" collection="sources" />} /><Route path="/evaluations" element={<History key="evaluations" collection="evaluations" />} />
    <Route path="/usage" element={<History key="usage" collection="usage" />} /><Route path="/settings" element={<Settings />} />
    <Route path="/settings/models" element={<Settings models />} /><Route path="/research/:runId" element={<Workspace />} />
    <Route path="*" element={<Navigate to="/" replace />} />
  </Route></Routes>;
}
