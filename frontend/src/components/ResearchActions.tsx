import * as Dialog from "@radix-ui/react-dialog";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowDownToLine, ArrowRight, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api, runKey, runsKey } from "../api";
import { modalStatuses, researchTitle, type Run, type Version } from "../types";
import { Button, Confirm, IconButton } from "./ui";

export function ResearchActions({ run, tab, labeled = false }: { run: Run; tab?: string; labeled?: boolean }) {
  const cache = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const [renaming, setRenaming] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [draft, setDraft] = useState("");
  const title = researchTitle(run);
  const path = "/research/" + run.id;
  const rename = useMutation({
    mutationFn: () => api<Run>(path, { method: "PATCH", body: JSON.stringify({ title: draft.trim() }) }),
    onSuccess: (updated) => {
      cache.setQueryData(runKey(run.id), updated);
      void cache.invalidateQueries({ queryKey: runsKey });
      setRenaming(false);
      toast.success("Research renamed");
    },
    onError: (error) => toast.error(error.message),
  });
  const removal = useMutation({
    mutationFn: () => api(path, { method: "DELETE" }),
    onSuccess: () => {
      setRemoving(false);
      if (location.pathname === path) navigate("/history", { replace: true });
      cache.removeQueries({ queryKey: runKey(run.id) });
      void cache.invalidateQueries({ queryKey: runsKey });
      toast.success("Research removed");
    },
    onError: (error) => toast.error(error.message),
  });

  async function download() {
    try {
      const versions = await api<Version[]>(path + "/reports");
      if (!versions.length) { toast.info("This session has no downloadable report."); return; }
      window.location.assign("/api/v1" + path + "/reports/" + versions[0].id + "/pdf");
    } catch (error) { toast.error((error as Error).message); }
  }

  return <>
    <Dropdown.Root><Dropdown.Trigger asChild>{labeled
      ? <Button variant="outline"><MoreHorizontal size={17} />Manage research</Button>
      : <IconButton label={"Actions for " + title}><MoreHorizontal size={17} /></IconButton>}</Dropdown.Trigger>
      <Dropdown.Portal><Dropdown.Content className="dropdown" align="end" sideOffset={4}>
        {tab && <Dropdown.Item asChild><Link to={path + "?tab=" + tab}><ArrowRight size={15} />Open session</Link></Dropdown.Item>}
        <Dropdown.Item onSelect={() => { setDraft(title); setRenaming(true); }}><Pencil size={15} />Rename research</Dropdown.Item>
        {tab && run.report_available && <Dropdown.Item onSelect={() => void download()}><ArrowDownToLine size={15} />Download latest PDF</Dropdown.Item>}
        <Dropdown.Item disabled={modalStatuses.has(run.status)} onSelect={() => setRemoving(true)}><Trash2 size={15} />{modalStatuses.has(run.status) ? "Remove (cancel first)" : "Remove research"}</Dropdown.Item>
      </Dropdown.Content></Dropdown.Portal>
    </Dropdown.Root>
    <Dialog.Root open={renaming} onOpenChange={(open) => !rename.isPending && setRenaming(open)}>
      <Dialog.Portal><Dialog.Overlay className="overlay" /><Dialog.Content className="dialog">
        <Dialog.Title>Rename research</Dialog.Title>
        <Dialog.Description>Change the session title while keeping the original research question and reports.</Dialog.Description>
        <form className="stack" onSubmit={(event) => { event.preventDefault(); if (draft.trim()) rename.mutate(); }}>
          <label>Research title<input autoFocus value={draft} onChange={(event) => setDraft(event.target.value)} maxLength={300} required /></label>
          <div className="actions justify-end"><Dialog.Close asChild><Button variant="outline" disabled={rename.isPending}>Cancel</Button></Dialog.Close>
            <Button type="submit" disabled={rename.isPending || !draft.trim()}>Save title</Button></div>
        </form>
      </Dialog.Content></Dialog.Portal>
    </Dialog.Root>
    <Confirm open={removing} onOpenChange={setRemoving} title="Remove research session?" description="This hides the session, reports, and evidence from your workspace. Stored data follows the server retention policy." action="Remove session" busy={removal.isPending} onConfirm={() => removal.mutate()} />
  </>;
}
