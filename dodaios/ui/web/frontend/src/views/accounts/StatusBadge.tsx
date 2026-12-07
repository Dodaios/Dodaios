import { AlertTriangle, CheckCircle2, Clock, HelpCircle, ShieldAlert, XCircle } from "lucide-react";
import type { ServiceStatus } from "@/lib/accountsApi";
import { cn } from "@/lib/utils";

const STATUS_STYLE: Record<ServiceStatus, string> = {
  not_connected: "border-border bg-secondary/60 text-muted-foreground",
  waiting_for_sign_in: "border-amber-500/40 bg-amber-500/10 text-amber-400",
  connected_awaiting_verification: "border-sky-500/40 bg-sky-500/10 text-sky-400",
  verified: "border-emerald-500/40 bg-emerald-500/10 text-emerald-400",
  expired: "border-orange-500/40 bg-orange-500/10 text-orange-400",
  failed: "border-destructive/40 bg-destructive/10 text-destructive",
  unsupported: "border-border/60 bg-muted/40 text-muted-foreground",
};

export function AccountStatusBadge({
  status,
  label,
  mismatch,
}: {
  status: ServiceStatus;
  label: string;
  mismatch?: boolean;
}) {
  const Icon =
    status === "verified"
      ? CheckCircle2
      : status === "waiting_for_sign_in" || status === "connected_awaiting_verification"
        ? Clock
        : status === "expired"
          ? AlertTriangle
          : status === "failed"
            ? ShieldAlert
            : status === "unsupported"
              ? HelpCircle
              : XCircle;

  return (
    <span
      data-status={status}
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors",
        STATUS_STYLE[status] ?? STATUS_STYLE.not_connected,
        mismatch && "border-destructive/60 bg-destructive/15 text-destructive",
      )}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden />
      <span>{mismatch ? `${label} (Mismatch)` : label}</span>
    </span>
  );
}
