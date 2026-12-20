import * as Dialog from "@radix-ui/react-dialog";
import { Slot } from "@radix-ui/react-slot";
import * as Tooltip from "@radix-ui/react-tooltip";
import { clsx } from "clsx";
import { AlertCircle, LoaderCircle, X } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";
import { twMerge } from "tailwind-merge";

export const cn = (...args: Parameters<typeof clsx>) => twMerge(clsx(...args));
export function Button({ className, variant = "primary", asChild, type = "button", ...props }: ComponentProps<"button"> & { variant?: "primary" | "outline" | "ghost" | "danger"; asChild?: boolean }) {
  const Component = asChild ? Slot : "button";
  return <Component className={cn("button", "button-" + variant, className)} type={asChild ? undefined : type} {...props} />;
}
export function IconButton({ label, children, ...props }: ComponentProps<"button"> & { label: string }) {
  return <Tooltip.Root><Tooltip.Trigger asChild><Button variant="ghost" aria-label={label} className="icon-button" {...props}>{children}</Button></Tooltip.Trigger>
    <Tooltip.Portal><Tooltip.Content className="tooltip" sideOffset={7}>{label}</Tooltip.Content></Tooltip.Portal></Tooltip.Root>;
}
export function Status({ value }: { value: string }) {
  const captions: Record<string, string> = { awaiting_feedback: "Awaiting approval", pending_approval: "Awaiting approval", approved: "Approved", approved_with_findings: "Approved with findings", reviewed: "Reviewed", needs_review: "Needs review", report_ready: "Report ready" };
  return <span className={cn("status", "status-" + value)}><i />{captions[value] ?? value.replaceAll("_", " ")}</span>;
}
export function ErrorState({ message, retry }: { message: string; retry?: () => void }) {
  return <div className="notice error" role="alert"><AlertCircle size={17} /><span>{message}</span>{retry && <Button variant="outline" onClick={retry}>Retry</Button>}</div>;
}
export function Empty({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return <section className="empty panel"><h2>{title}</h2><p>{description}</p>{action}</section>;
}
export function Skeleton({ label = "Loading" }: { label?: string }) {
  return <div className="skeleton-stack" role="status" aria-label={label}><span /><span /><span /></div>;
}
export function Busy({ label }: { label: string }) {
  return <span className="inline-flex items-center gap-2" role="status"><LoaderCircle size={16} className="spinner" />{label}</span>;
}
export function Confirm({ open, onOpenChange, title, description, action, busy, onConfirm }: {
  open: boolean; onOpenChange: (value: boolean) => void; title: string; description: string; action: string; busy?: boolean; onConfirm: () => void;
}) {
  return <Dialog.Root open={open} onOpenChange={(value) => !busy && onOpenChange(value)}>
    <Dialog.Portal><Dialog.Overlay className="overlay" /><Dialog.Content className="dialog">
      <div className="spread"><Dialog.Title>{title}</Dialog.Title><Dialog.Close asChild><Button variant="ghost" className="icon-button" aria-label="Close dialog"><X size={17} /></Button></Dialog.Close></div>
      <Dialog.Description>{description}</Dialog.Description>
      <div className="actions justify-end"><Dialog.Close asChild><Button variant="outline" disabled={busy}>Cancel</Button></Dialog.Close>
        <Button variant="danger" disabled={busy} onClick={onConfirm}>{busy ? "Working…" : action}</Button></div>
    </Dialog.Content></Dialog.Portal>
  </Dialog.Root>;
}
export function PageHeading({ eyebrow, title, description, actions }: { eyebrow?: string; title: string; description?: string; actions?: ReactNode }) {
  return <header className="page-heading"><div>{eyebrow && <p className="eyebrow">{eyebrow}</p>}<h1>{title}</h1>{description && <p>{description}</p>}</div>{actions}</header>;
}
