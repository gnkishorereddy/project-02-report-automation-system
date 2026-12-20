import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { Activity, Archive, ChevronRight, FileText, FlaskConical, LayoutGrid, LibraryBig, LogOut, Moon, PanelLeftClose, PanelLeftOpen, Plus, Settings2, SlidersHorizontal, Sun, UserPlus, Zap } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { Suspense, useEffect, useState, type CSSProperties } from "react";
import { accountKey, api, post, runsKey } from "../api";
import { usePreferences } from "../stores/preferences";
import { researchTitle, type Account, type Run } from "../types";
import { Button, IconButton, Skeleton } from "./ui";
import { ResearchActions } from "./ResearchActions";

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
export function Shell({ account }: { account: Account }) {
  const { username, photo } = account;
  const cache = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const { sidebar, sidebarWidth, theme, set } = usePreferences();
  const [mobile, setMobile] = useState(() => window.matchMedia("(max-width: 759px)").matches);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  useEffect(() => {
    const size = window.matchMedia("(max-width: 759px)");
    const update = () => { setMobile(size.matches); setMobileOpen(false); };
    size.addEventListener("change", update);
    return () => size.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    if (!mobileOpen) return;
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setMobileOpen(false); };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [mobileOpen]);
  const expanded = mobile ? mobileOpen : sidebar;
  const toggleSidebar = () => mobile ? setMobileOpen(!mobileOpen) : set({ sidebar: !sidebar });
  const resize = (width: number) => set({ sidebarWidth: Math.max(190, Math.min(420, width)) });
  const closeOnMobile = () => { if (mobile) setMobileOpen(false); };
  const recent = useQuery({ queryKey: [...runsKey, "recent"], queryFn: () => api<Run[]>("/research?limit=5") });
  const title = nav.find((item) => item.path === location.pathname)?.label ?? (location.pathname.startsWith("/research/") ? "Research session" : "New research");
  const dark = theme === "dark" || (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  async function logout(destination: "/login" | "/register" = "/login") {
    if (signingOut) return;
    setSigningOut(true);
    try {
      await post("/auth/logout");
      cache.clear();
      cache.setQueryData(accountKey, null);
      navigate(destination, { replace: true });
    } catch (problem) { toast.error((problem as Error).message); }
    finally { setSigningOut(false); }
  }
  const userMenu = <Dropdown.Root><Dropdown.Trigger asChild><button className="avatar" aria-label="Account menu">{photo ? <img src={photo} alt="" /> : username.slice(0, 2).toUpperCase()}</button></Dropdown.Trigger>
    <Dropdown.Portal><Dropdown.Content className="dropdown" align="end" sideOffset={9}><Dropdown.Label>{username}</Dropdown.Label>
      <Dropdown.Item asChild><Link to="/settings"><Settings2 size={15} />Profile settings</Link></Dropdown.Item>
      <Dropdown.Item disabled={signingOut} onSelect={() => void logout("/register")}><UserPlus size={15} />Create another account</Dropdown.Item>
      <Dropdown.Item onSelect={() => void logout()}><LogOut size={15} />Sign out</Dropdown.Item>
    </Dropdown.Content></Dropdown.Portal></Dropdown.Root>;
  return <div className={"shell " + (expanded ? "sidebar-open" : "sidebar-closed")} style={{ "--sidebar-width": `${sidebarWidth}px` } as CSSProperties}>
    <a className="skip-link" href="#workspace">Skip to workspace</a>
    {mobileOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={closeOnMobile} />}
    <aside id="workspace-sidebar" className="sidebar" aria-label="Workspace navigation">
      <div className="sidebar-brand-row"><Link className="brand" to="/" onClick={closeOnMobile}><span className="brand-icon"><FlaskConical size={17} /></span><span>Research <strong>Workbench</strong></span></Link>
        <IconButton label="Hide sidebar" onClick={toggleSidebar}><PanelLeftClose size={19} /></IconButton></div>
      <Button asChild className="new-button"><Link to="/new" onClick={closeOnMobile}><Plus size={18} /><span>New research</span></Link></Button>
      <nav aria-label="Workspace" className="nav-list">{nav.map(({ path, label, icon: Icon }) => <NavLink end key={path} to={path} title={label}
        onClick={closeOnMobile}><Icon size={17} /><span>{label}</span></NavLink>)}</nav>
      <section className="recent-nav"><h2>Recent research</h2>{recent.data?.map((run) => <div className="recent-nav-row" key={run.id}><NavLink to={"/research/" + run.id} title={researchTitle(run)} onClick={closeOnMobile}>{researchTitle(run)}</NavLink><ResearchActions run={run} /></div>)}
        {recent.isSuccess && !recent.data.length && <p>No sessions yet</p>}</section>
      <div className="side-account">{userMenu}<span>{username}</span></div>
    </aside>
    {!mobile && expanded && <div className="sidebar-resize" role="separator" aria-label="Resize sidebar" aria-orientation="vertical" aria-valuemin={190} aria-valuemax={420} aria-valuenow={sidebarWidth} tabIndex={0}
      onPointerDown={(event) => { event.preventDefault(); event.currentTarget.setPointerCapture(event.pointerId); }}
      onPointerMove={(event) => { if (event.currentTarget.hasPointerCapture(event.pointerId)) resize(event.clientX); }}
      onDoubleClick={() => resize(232)}
      onKeyDown={(event) => {
        if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
          event.preventDefault();
          resize(event.key === "Home" ? 190 : event.key === "End" ? 420 : sidebarWidth + (event.key === "ArrowLeft" ? -12 : 12));
        }
      }} />}
    <div className="body">
      <header className="topbar"><div className="actions">{!expanded && <IconButton label="Expand navigation" aria-controls="workspace-sidebar" aria-expanded={false} onClick={toggleSidebar}><PanelLeftOpen size={19} /></IconButton>}
        <nav aria-label="Breadcrumb" className="breadcrumbs"><Link to="/">Workspace</Link><ChevronRight size={14} /><span aria-current="page">{title}</span></nav></div>
        <div className="actions"><IconButton label={dark ? "Switch to light theme" : "Switch to dark theme"} onClick={() => set({ theme: dark ? "light" : "dark" })}>{dark ? <Sun size={18} /> : <Moon size={18} />}</IconButton>
          <IconButton label="Open settings" onClick={() => navigate("/settings")}><Settings2 size={18} /></IconButton>{userMenu}
          <Button variant="outline" className="sign-out-button" aria-label="Sign out" disabled={signingOut} onClick={() => void logout()}><LogOut size={16} /><span>Sign out</span></Button></div>
      </header>
      <main id="workspace" tabIndex={-1} className="workspace"><Suspense fallback={<Skeleton />}><Outlet /></Suspense></main>
    </div>
  </div>;
}
