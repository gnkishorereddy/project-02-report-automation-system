import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, runKey, runsKey } from "../api";
import type { Run, Version } from "../types";
import { Button, Status } from "./ui";

export function ReportReview({ runId, version, disabled = false, evaluation = false }: { runId: string; version: Version; disabled?: boolean; evaluation?: boolean }) {
  const cache = useQueryClient();
  const approvedAt = evaluation ? version.evaluation_approved_at : version.approved_at;
  const endpoint = evaluation ? "evaluation-approval" : "approval";
  const subject = evaluation ? "Evaluation" : "Report";
  const approval = useMutation({
    mutationFn: (approved: boolean) => api<Run>(`/research/${runId}/reports/${version.id}/${endpoint}`, { method: approved ? "PUT" : "DELETE" }),
    onSuccess: async (updated, approved) => {
      cache.setQueryData(runKey(runId), updated);
      await Promise.all([cache.invalidateQueries({ queryKey: ["reports", runId] }), cache.invalidateQueries({ queryKey: runsKey })]);
      toast.success(approved ? subject + " approved" : subject + " reopened for approval");
    },
    onError: (error) => toast.error(error.message),
  });
  return <div className="spread">
    <div>
      <div className="actions"><strong>{evaluation ? "Evaluation review" : "Human review"} · Version {version.version}</strong><Status value={approvedAt ? "approved" : "pending_approval"} /></div>
      <p className="muted">{approvedAt ? "Approved on " + new Date(approvedAt).toLocaleString() : evaluation ? "Approve the evaluation after reviewing its findings and quality metrics." : "Approve this version when you are satisfied with the report."}</p>
    </div>
    <Button variant={approvedAt ? "outline" : "primary"} disabled={approval.isPending || disabled} onClick={() => approval.mutate(!approvedAt)}>{approval.isPending ? "Saving…" : approvedAt ? (evaluation ? "Reopen evaluation" : "Reopen review") : (evaluation ? "Approve evaluation" : "Approve report")}</Button>
  </div>;
}
