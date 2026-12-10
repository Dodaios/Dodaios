import { useEffect, useState } from "react";
import { AlertCircle, ChevronDown, ChevronRight, RotateCcw, ShieldAlert } from "lucide-react";
import { useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { AgentApproval, ApprovalDecision, SessionErrorPayload } from "@/lib/agentsApi";
import { formatClockTime, tr } from "./agentsFormat";

/** Mandatory anti-misclick delay before approval controls accept interaction. */
export const APPROVAL_ARM_DELAY_MS = 500;

export interface ApprovalRequestCardProps {
  approval: AgentApproval;
  submitting?: boolean;
  onResolve: (
    approvalId: string,
    decision: ApprovalDecision,
    saveRule?: string,
  ) => Promise<void> | void;
}

export function ApprovalRequestCard({
  approval,
  submitting = false,
  onResolve,
}: ApprovalRequestCardProps) {
  const t = useT();
  const [armed, setArmed] = useState(false);
  const [showArgs, setShowArgs] = useState(false);
  const [ruleText, setRuleText] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    setArmed(false);
    const timer = window.setTimeout(() => {
      setArmed(true);
    }, APPROVAL_ARM_DELAY_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [approval.id]);

  const handleDecision = async (decision: ApprovalDecision) => {
    if (!armed || submitting) return;
    setLocalError(null);
    try {
      const trimmedRule = ruleText.trim();
      await onResolve(
        approval.id,
        decision,
        decision === "always_allow" && trimmedRule ? trimmedRule : undefined,
      );
    } catch (err: unknown) {
      setLocalError(err instanceof Error ? err.message : "Failed to submit approval decision.");
    }
  };

  const hasArgs = Boolean(approval.arguments && Object.keys(approval.arguments).length > 0);
  const isConfirmTier = approval.risk_tier === "confirm";
  const controlsDisabled = !armed || submitting;

  return (
    <div
      role="region"
      aria-label={tr(t, "agents.approval.title", "Approval required")}
      data-testid={`approval-card-${approval.id}`}
      data-armed={armed ? "true" : "false"}
      className="rounded-lg border border-warning/40 bg-card p-4 shadow-rim"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 shrink-0 text-warning" />
          <span className="text-sm font-semibold text-foreground-strong">
            {tr(t, "agents.approval.title", "Approval required")}
          </span>
          <code
            className="rounded-control border border-border bg-secondary px-1.5 py-0.5 font-mono text-xs text-foreground"
            style={{ fontVariantLigatures: "none" }}
          >
            {approval.tool_name}
          </code>
        </div>
        <div className="flex items-center gap-2">
          {isConfirmTier && (
            <Badge variant="warning">
              {tr(t, "agents.approval.confirm_tier", "High-impact action")}
            </Badge>
          )}
          {approval.created_at && (
            <span className="text-xs text-muted-foreground tabular-nums">
              {formatClockTime(approval.created_at)}
            </span>
          )}
        </div>
      </div>

      <p className="mt-2 text-sm text-foreground">{approval.summary}</p>

      {approval.target && (
        <div className="mt-2 rounded-md border border-border bg-secondary px-2.5 py-1.5">
          <span className="text-xs text-muted-foreground">
            {tr(t, "agents.approval.target_label", "Target")}:{" "}
          </span>
          <code
            className="break-all font-mono text-xs text-foreground-strong"
            style={{ fontVariantLigatures: "none" }}
          >
            {approval.target}
          </code>
        </div>
      )}

      {hasArgs && (
        <div className="mt-2">
          <button
            type="button"
            onClick={() => setShowArgs((prev) => !prev)}
            className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            {showArgs ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
            <span>{tr(t, "agents.approval.arguments_label", "Arguments")}</span>
          </button>
          {showArgs && (
            <pre
              className="mt-1.5 max-h-40 overflow-auto rounded-md border border-border bg-surface-raised p-2.5 font-mono text-xs text-foreground"
              style={{ fontVariantLigatures: "none" }}
            >
              {JSON.stringify(approval.arguments, null, 2)}
            </pre>
          )}
        </div>
      )}

      <div className="mt-3">
        <Input
          value={ruleText}
          onChange={(e) => setRuleText(e.target.value)}
          disabled={submitting}
          aria-label={tr(t, "agents.approval.rule_placeholder", "Optional standing rule note...")}
          placeholder={tr(t, "agents.approval.rule_placeholder", "Optional standing rule note...")}
          className="h-8 text-sm"
        />
      </div>

      {localError && (
        <p role="alert" className="mt-2 text-xs text-destructive">
          {localError}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground">
          {!armed ? tr(t, "agents.approval.arming", "Review before confirming") : ""}
        </span>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={controlsDisabled}
            data-testid={`approval-allow-once-${approval.id}`}
            onClick={() => void handleDecision("allow_once")}
          >
            {tr(t, "agents.approval.allow_once", "Allow once")}
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={controlsDisabled}
            data-testid={`approval-always-allow-${approval.id}`}
            onClick={() => void handleDecision("always_allow")}
          >
            {tr(t, "agents.approval.always_allow", "Always allow")}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={controlsDisabled}
            data-testid={`approval-deny-${approval.id}`}
            onClick={() => void handleDecision("deny")}
            className="text-destructive hover:text-destructive"
          >
            {tr(t, "agents.approval.deny", "Deny")}
          </Button>
        </div>
      </div>
    </div>
  );
}

export interface SessionErrorCardProps {
  error: SessionErrorPayload;
  createdAt?: string;
  resuming?: boolean;
  onResume?: () => Promise<void> | void;
}

export function SessionErrorCard({
  error,
  createdAt,
  resuming = false,
  onResume,
}: SessionErrorCardProps) {
  const t = useT();
  const canResume =
    Boolean(onResume) && (error.retry_status === "exhausted" || error.recoverable);

  const retryBadgeVariant = error.retry_status === "retrying" ? "warning" : "destructive";
  const retryLabel =
    error.retry_status === "retrying"
      ? tr(t, "agents.error.retrying", "Retrying automatically")
      : error.retry_status === "exhausted"
        ? tr(t, "agents.error.exhausted", "Retries exhausted")
        : tr(t, "agents.error.terminal", "Stopped");

  return (
    <div
      role="alert"
      data-testid="session-error-card"
      className="rounded-lg border border-destructive/40 bg-card p-4 shadow-rim"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <AlertCircle className="h-4 w-4 shrink-0 text-destructive" />
          <span className="text-sm font-semibold text-foreground-strong">
            {tr(t, "agents.error.title", "Session error")}
          </span>
          <code
            className="rounded-control border border-border bg-secondary px-1.5 py-0.5 font-mono text-xs text-foreground-strong"
            style={{ fontVariantLigatures: "none" }}
          >
            {error.code}
          </code>
          <Badge variant={retryBadgeVariant}>{retryLabel}</Badge>
        </div>
        {createdAt && (
          <span className="text-xs text-muted-foreground tabular-nums">
            {formatClockTime(createdAt)}
          </span>
        )}
      </div>

      <p className="mt-2 text-sm text-foreground">{error.message}</p>

      {canResume && (
        <div className="mt-3 flex justify-end">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={resuming}
            data-testid="session-error-resume-btn"
            onClick={() => void onResume?.()}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>{tr(t, "agents.error.resume_cta", "Resume")}</span>
          </Button>
        </div>
      )}
    </div>
  );
}
