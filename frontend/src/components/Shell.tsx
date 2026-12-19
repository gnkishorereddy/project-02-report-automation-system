import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { Activity, Archive, ChevronRight, FileText, FlaskConical, LayoutGrid, LibraryBig, LogOut, Moon, PanelLeftClose, PanelLeftOpen, Plus, Settings2, SlidersHorizontal, Sun, Zap } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { Suspense, useEffect, useState } from "react";
import { accountKey, api, post, runsKey } from "../api";
import { usePreferences } from "../stores/preferences";
import type { Run } from "../types";
import { Button, IconButton, Skeleton } from "./ui";

const nav = [
  { path: "/", label: "Overview", icon: LayoutGrid },
  { path: "/history", label: "Research history", icon: Archive },
  { path: "/reports", label: "Reports", icon: FileText },
  { path: "/sources", label: "Sources", icon: LibraryBig },
  { path: "/evaluations", label: "Evaluations", icon: Activity },
  { path: "/usage", label: "Usage and cost", icon: Zap },
  { path: "/settings/models", label: "Model settings", icon: SlidersHorizontal },
  { path: "/settings", label: "Settings", icon: Settings2 },
];
export function Shell({ username }: { username: string }) {
  const cache = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const { sidebar, theme, set } = usePreferences();
  const [mobile, setMobile] = useState(() => window.matchMedia("(max-width: 759px)").matches);
  const [mobileOpen, setMobileOpen] = useState(false);
  useEffect(() => {
    const size = window.matchMedia("(max-width: 759px)");
    const update = () => { setMobile(size.matches); setMobileOpen(false); };
    size.addEventListener("change", update);
    return () => size.removeEventListener("change", update);
  }, []);
  const expanded = mobile ? mobileOpen : sidebar;
  const closeOnMobile = () => { if (mobile) setMobileOpen(false); };
  const recent = useQuery({ queryKey: [...runsKey, "recent"], queryFn: () => api<Run[]>("/research?limit=5") });
  const title = nav.find((item) => item.path === location.pathname)?.label ?? (location.pathname.startsWith("/research/") ? "Research session" : "New research");
  const dark = theme === "dark" || (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  async function logout() {
    try {
      await post("/auth/logout");
      cache.clear();
      cache.setQueryData(accountKey, null);
      navigate("/login", { replace: true });
    } catch (problem) { toast.error((problem as Error).message); }
  }
  const userMenu = <Dropdown.Root><Dropdown.Trigger asChild><button className="avatar" aria-label="Account menu">{username.slice(0, 2).toUpperCase()}</button></Dropdown.Trigger>
    <Dropdown.Portal><Dropdown.Content className="dropdown" align="end" sideOffset={9}><Dropdown.Label>{username}</Dropdown.Label>
      <Dropdown.Item asChild><Link to="/settings"><Settings2 size={15} />Settings</Link></Dropdown.Item>
      <Dropdown.Item onSelect={() => void logout()}><LogOut size={15} />Sign out</Dropdown.Item>
    </Dropdown.Content></Dropdown.Portal></Dropdown.Root>;
  return <div className={"shell " + (expanded ? "sidebar-open" : "sidebar-closed")} onKeyDown={(event) => { if (event.key === "Escape") setMobileOpen(false); }}>
    <a className="skip-link" href="#workspace">Skip to workspace</a>
    {mobileOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={closeOnMobile} />}
    <aside className="sidebar" aria-label="Workspace navigation">
      <Link className="brand" to="/" onClick={closeOnMobile}><span className="brand-icon"><FlaskConical size={17} /></span><span>Research <strong>Workbench</strong></span></Link>
      <Button asChild className="new-button"><Link to="/new" onClick={closeOnMobile}><Plus size={18} /><span>New research</span></Link></Button>
      <nav aria-label="Workspace" className="nav-list">{nav.map(({ path, label, icon: Icon }) => <NavLink end key={path} to={path} title={label}
        onClick={closeOnMobile}><Icon size={17} /><span>{label}</span></NavLink>)}</nav>
      <section className="recent-nav"><h2>Recent research</h2>{recent.data?.map((run) => <NavLink to={"/research/" + run.id} key={run.id} title={run.topic} onClick={closeOnMobile}>{run.topic}</NavLink>)}
        {recent.isSuccess && !recent.data.length && <p>No sessions yet</p>}</section>
      <div className="side-account">{userMenu}<span>{username}</span></div>
    </aside>
    <div className="body">
      <header className="topbar"><div className="actions"><IconButton label={expanded ? "Collapse navigation" : "Expand navigation"} aria-expanded={expanded} onClick={() => mobile ? setMobileOpen(!mobileOpen) : set({ sidebar: !sidebar })}>{expanded ? <PanelLeftClose size={19} /> : <PanelLeftOpen size={19} />}</IconButton>
        <nav aria-label="Breadcrumb" className="breadcrumbs"><Link to="/">Workspace</Link><ChevronRight size={14} /><span aria-current="page">{title}</span></nav></div>
        <div className="actions"><IconButton label={dark ? "Switch to light theme" : "Switch to dark theme"} onClick={() => set({ theme: dark ? "light" : "dark" })}>{dark ? <Sun size={18} /> : <Moon size={18} />}</IconButton>
          <IconButton label="Open settings" onClick={() => navigate("/settings")}><Settings2 size={18} /></IconButton>{userMenu}</div>
      </header>
      <main id="workspace" tabIndex={-1} className="workspace"><Suspense fallback={<Skeleton />}><Outlet /></Suspense></main>
    </div>
  </div>;
}
