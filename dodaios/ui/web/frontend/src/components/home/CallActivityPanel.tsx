import { useEffect, useId, useMemo, useState } from "react";
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  ChevronDown,
  Loader2,
  Search,
  ShieldCheck,
  Sparkles,
  Terminal,
  Wrench,
} from "lucide-react";

import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import {
  formatActionDuration,
  type DerivedVoiceActivity,
  type VoiceActionKind,
  type VoiceActionStatus,
  type VoiceCallAction,
  type VoiceCallActivityState,
  type VoiceCommandImpact,
} from "@/lib/voiceCallActivity";

function useLiveElapsed(startedTs: number | null, active: boolean): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!active || startedTs === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [active, startedTs]);
  if (!active || startedTs === null) return 0;
  return Math.max(0, now - startedTs);
}

function ActionKindIcon({
  kind,
  status,
  className,
}: {
  kind: VoiceActionKind;
  status: VoiceActionStatus;
  className?: string;
}) {
  if (status === "running") {
    if (kind === "command") return <Terminal className={cn("h-3.5 w-3.5", className)} aria-hidden />;
    if (kind === "search") return <Search className={cn("h-3.5 w-3.5", className)} aria-hidden />;
    return <Loader2 className={cn("h-3.5 w-3.5 animate-spin motion-reduce:animate-none", className)} aria-hidden />;
  }
  if (kind === "command") return <Terminal className={cn("h-3.5 w-3.5", className)} aria-hidden />;
  if (kind === "search") return <Search className={cn("h-3.5 w-3.5", className)} aria-hidden />;
  return <Wrench className={cn("h-3.5 w-3.5", className)} aria-hidden />;
}

function StatusGlyph({ status, className }: { status: VoiceActionStatus; className?: string }) {
  switch (status) {
    case "running":
      return <Loader2 className={cn("h-3 w-3 animate-spin motion-reduce:animate-none", className)} aria-hidden />;
    case "succeeded":
      return <CheckCircle2 className={cn("h-3 w-3", className)} aria-hidden />;
    case "failed":
      return <AlertCircle className={cn("h-3 w-3", className)} aria-hidden />;
    case "cancelled":
      return <Ban className={cn("h-3 w-3", className)} aria-hidden />;
  }
}

function statusTone(status: VoiceActionStatus): string {
  switch (status) {
    case "running":
      return "bg-accent/15 text-accent";
    case "succeeded":
      return "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400";
    case "failed":
      return "bg-destructive/15 text-destructive";
    case "cancelled":
      return "bg-amber-500/15 text-amber-700 dark:text-amber-300";
  }
}

function impactTone(impact: VoiceCommandImpact): string {
  switch (impact) {
    case "read":
      return "bg-secondary/80 text-muted-foreground";
    case "modify":
      return "bg-amber-500/15 text-amber-700 dark:text-amber-300";
    case "destructive":
      return "bg-destructive/15 text-destructive";
    default:
      return "bg-secondary/70 text-muted-foreground";
  }
}

function resolveActionTitle(action: VoiceCallAction, t: (key: string) => string): string {
  if (action.kind === "command") {
    return t("home.call.activity.kind_command");
  }
  if (action.labelKey) {
    const translated = t(action.labelKey);
    if (translated && translated !== action.labelKey) return translated;
  }
  if (action.kind === "search") {
    return action.label || t("home.call.activity.kind_search");
  }
  return action.label || action.toolName || t("home.call.activity.kind_tool");
}

function ActionDetailRow({ action, now }: { action: VoiceCallAction; now: number }) {
  const t = useT();
  const elapsedMs =
    action.status === "running"
      ? Math.max(0, now - action.startedTs)
      : action.durationMs;
  const durationLabel = formatActionDuration(elapsedMs);
  const title = resolveActionTitle(action, t);
  const statusLabel = t(`home.call.activity.status_${action.status}`);
  const impactLabel =
    action.impact && action.impact !== "unknown"
      ? t(`home.call.activity.impact_${action.impact}`)
      : "";

  return (
    <li
      data-testid="call-activity-item"
      data-action-id={action.id}
      data-action-kind={action.kind}
      data-action-status={action.status}
      className={cn(
        "rounded-lg border px-2.5 py-2 text-xs transition-colors",
        action.status === "running"
          ? "border-accent/35 bg-accent/[0.06]"
          : action.status === "failed"
            ? "border-destructive/30 bg-destructive/[0.05]"
            : action.status === "cancelled"
              ? "border-amber-500/25 bg-amber-500/[0.05]"
              : "border-border/60 bg-background/50",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <ActionKindIcon
            kind={action.kind}
            status={action.status}
            className={cn(
              "shrink-0",
              action.status === "running"
                ? "text-accent"
                : action.status === "failed"
                  ? "text-destructive"
                  : action.status === "cancelled"
                    ? "text-amber-600 dark:text-amber-300"
                    : "text-muted-foreground",
            )}
          />
          <span className="truncate font-medium text-foreground-strong">{title}</span>
          {action.toolName && action.toolName.toLowerCase() !== title.toLowerCase() && (
            <span className="truncate font-mono text-[10px] text-muted-foreground/80">
              {action.toolName}
            </span>
          )}
          {impactLabel && (
            <span
              data-testid="call-activity-impact"
              className={cn(
                "shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium leading-none",
                impactTone(action.impact ?? "unknown"),
              )}
            >
              {impactLabel}
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {durationLabel && (
            <span className="font-mono text-[10px] tabular-nums text-muted-foreground">
              {durationLabel}
            </span>
          )}
          <span
            data-testid="call-activity-item-status"
            className={cn(
              "inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] font-medium leading-none",
              statusTone(action.status),
            )}
          >
            <StatusGlyph status={action.status} />
            <span>{statusLabel}</span>
          </span>
        </div>
      </div>

      {action.command && (
        <div
          data-testid="call-activity-command"
          className="mt-1.5 overflow-x-auto rounded-md border border-border/50 bg-secondary/50 px-2 py-1 font-mono text-[11px] leading-snug text-foreground [overflow-wrap:anywhere]"
        >
          <span className="mr-1.5 select-none text-muted-foreground" aria-hidden>
            $
          </span>
          <span className="whitespace-pre-wrap">{action.command}</span>
        </div>
      )}

      {action.cwd && (
        <p className="mt-1 truncate font-mono text-[10px] text-muted-foreground">
          <span className="font-sans font-medium">{t("home.call.activity.detail_cwd")}:</span>{" "}
          {action.cwd}
        </p>
      )}

      {action.target && (
        <p
          data-testid="call-activity-target"
          className="mt-1 text-[11px] text-foreground-secondary [overflow-wrap:anywhere]"
        >
          {action.target}
        </p>
      )}

      {action.argsPreview && (
        <p
          data-testid="call-activity-args"
          className="mt-1 font-mono text-[10px] text-muted-foreground [overflow-wrap:anywhere]"
        >
          {action.argsPreview}
        </p>
      )}

      {action.error && (
        <p
          data-testid="call-activity-error"
          className={cn(
            "mt-1 text-[11px] [overflow-wrap:anywhere]",
            action.status === "cancelled"
              ? "text-amber-700 dark:text-amber-300"
              : "text-destructive",
          )}
        >
          <span className="font-medium">
            {t(
              action.status === "cancelled"
                ? "home.call.activity.detail_cancelled"
                : "home.call.activity.detail_error",
            )}
            :
          </span>{" "}
          {action.status === "cancelled"
            ? action.error.replace(/^cancell?ed\s*:\s*/i, "")
            : action.error}
        </p>
      )}

      {!action.error && action.resultPreview && (
        <p
          data-testid="call-activity-output"
          className="mt-1 line-clamp-2 font-mono text-[10px] text-muted-foreground [overflow-wrap:anywhere]"
        >
          {action.resultPreview}
        </p>
      )}
    </li>
  );
}

export interface CallActivityPanelProps {
  activity: VoiceCallActivityState;
  derived: DerivedVoiceActivity;
  expanded: boolean;
  onExpandedChange: (next: boolean) => void;
}

/**
 * Compact, real-event-backed activity strip and expandable redacted detail view
 * docked inside `CallWindow`.
 *
 * Shows live thinking/searching/command work and settled command/tool receipts
 * without ever inferring execution from spoken text or revealing secrets or
 * hidden reasoning.
 */
export function CallActivityPanel({
  activity,
  derived,
  expanded,
  onExpandedChange,
}: CallActivityPanelProps) {
  const t = useT();
  const detailsId = useId();
  const hasActions = activity.actions.length > 0;
  const isThinkingOnly = !hasActions && derived.phase === "thinking";
  const hasLiveWork = derived.counts.running > 0 || derived.phase === "thinking";

  const timerAnchor = derived.activeAction?.startedTs ?? activity.processingStartedTs;
  const liveElapsedMs = useLiveElapsed(timerAnchor, hasLiveWork);
  const [tickNow, setTickNow] = useState(Date.now);
  useEffect(() => {
    if (!expanded || derived.counts.running === 0) return;
    setTickNow(Date.now());
    const timer = window.setInterval(() => setTickNow(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [expanded, derived.counts.running]);

  const orderedActions = useMemo(
    () => [...activity.actions].reverse(),
    [activity.actions],
  );

  if (!hasActions && !isThinkingOnly) return null;

  const active = derived.activeAction;
  const latest = derived.latestSettled;

  // Compact factual summary for the single-line bar.
  let barLead = "";
  let barDetail = "";
  let barTone: "active" | "succeeded" | "failed" | "cancelled" | "neutral" = "neutral";

  if (active) {
    barTone = "active";
    if (active.kind === "command") {
      barLead = t("home.call.activity.phase_running_command");
      barDetail = active.command || active.toolName;
    } else if (active.kind === "search") {
      barLead = t("home.call.activity.phase_searching");
      barDetail = active.target || resolveActionTitle(active, t);
    } else {
      barLead = resolveActionTitle(active, t);
      barDetail = active.target || "";
    }
  } else if (derived.phase === "thinking") {
    barTone = "active";
    barLead = t("home.call.activity.phase_thinking");
    barDetail = hasActions ? "" : t("home.call.activity.summary_processing");
  } else if (latest) {
    barTone = latest.status === "failed" ? "failed" : latest.status === "cancelled" ? "cancelled" : "succeeded";
    const summaryParts: string[] = [];
    if (derived.counts.commands > 0) {
      summaryParts.push(
        fill(
          t(
            derived.counts.commands === 1
              ? "home.call.activity.summary_commands_one"
              : "home.call.activity.summary_commands_other",
          ),
          { count: String(derived.counts.commands) },
        ),
      );
    }
    if (derived.counts.total > derived.counts.commands) {
      summaryParts.push(
        fill(
          t(
            derived.counts.total === 1
              ? "home.call.activity.summary_actions_one"
              : "home.call.activity.summary_actions_other",
          ),
          { count: String(derived.counts.total) },
        ),
      );
    }
    barLead = summaryParts.join(" · ");
    barDetail = latest.command || latest.target || resolveActionTitle(latest, t);
  }

  const liveDuration =
    hasLiveWork && liveElapsedMs >= 500 ? formatActionDuration(liveElapsedMs) : "";

  const BarIcon = () => {
    if (active) {
      return (
        <span className="relative inline-flex shrink-0 items-center text-accent">
          <ActionKindIcon kind={active.kind} status="running" />
        </span>
      );
    }
    if (derived.phase === "thinking") {
      return (
        <Sparkles
          className="h-3.5 w-3.5 shrink-0 text-accent animate-pulse motion-reduce:animate-none"
          aria-hidden
        />
      );
    }
    if (latest) {
      return (
        <StatusGlyph
          status={latest.status}
          className={cn(
            "h-3.5 w-3.5 shrink-0",
            latest.status === "failed"
              ? "text-destructive"
              : latest.status === "cancelled"
                ? "text-amber-600 dark:text-amber-300"
                : "text-emerald-600 dark:text-emerald-400",
          )}
        />
      );
    }
    return null;
  };

  return (
    <div
      data-testid="call-activity"
      data-phase={derived.phase}
      data-tone={barTone}
      role="region"
      aria-label={t("home.call.activity.region_label")}
      className="relative mx-4 mb-1.5 mt-1 overflow-hidden rounded-xl border border-border/70 bg-secondary/35"
    >
      <div
        data-testid="call-activity-bar"
        className={cn(
          "flex min-h-[34px] items-center justify-between gap-2 px-3 py-1.5 text-xs",
          barTone === "active" && "bg-accent/[0.06]",
          barTone === "failed" && "bg-destructive/[0.06]",
          barTone === "cancelled" && "bg-amber-500/[0.06]",
        )}
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <BarIcon />
          <span
            data-testid="call-activity-summary"
            className="shrink-0 font-medium text-foreground-strong"
          >
            {barLead}
          </span>
          {barDetail && (
            <span
              data-testid="call-activity-preview"
              title={barDetail}
              className={cn(
                "min-w-0 truncate text-muted-foreground",
                (active?.kind === "command" || (!active && latest?.kind === "command")) &&
                  "font-mono text-[11px] text-foreground-secondary",
              )}
            >
              {active?.kind === "command" || (!active && latest?.kind === "command")
                ? `$ ${barDetail}`
                : barDetail}
            </span>
          )}
          {derived.counts.running > 1 && (
            <span
              data-testid="call-activity-running-count"
              className="shrink-0 rounded-full bg-accent/15 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-accent"
            >
              {fill(t("home.call.activity.summary_running_many"), {
                count: String(derived.counts.running),
              })}
            </span>
          )}
          {liveDuration && (
            <span
              data-testid="call-activity-elapsed"
              className="shrink-0 font-mono text-[10px] tabular-nums text-muted-foreground"
            >
              {liveDuration}
            </span>
          )}
          {derived.counts.failed > 0 && !active && (
            <span
              data-testid="call-activity-failed-badge"
              className="shrink-0 rounded-full bg-destructive/15 px-1.5 py-0.5 text-[10px] font-medium text-destructive"
            >
              {fill(
                t(
                  derived.counts.failed === 1
                    ? "home.call.activity.summary_failed_one"
                    : "home.call.activity.summary_failed_other",
                ),
                { count: String(derived.counts.failed) },
              )}
            </span>
          )}
          {derived.counts.cancelled > 0 && !active && (
            <span
              data-testid="call-activity-cancelled-badge"
              className="shrink-0 rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-300"
            >
              {fill(
                t(
                  derived.counts.cancelled === 1
                    ? "home.call.activity.summary_cancelled_one"
                    : "home.call.activity.summary_cancelled_other",
                ),
                { count: String(derived.counts.cancelled) },
              )}
            </span>
          )}
        </div>

        {hasActions && (
          <button
            type="button"
            data-testid="call-activity-toggle"
            aria-expanded={expanded}
            aria-controls={detailsId}
            aria-label={t(
              expanded
                ? "home.call.activity.toggle_hide"
                : "home.call.activity.toggle_show",
            )}
            onClick={() => onExpandedChange(!expanded)}
            className="inline-flex h-6 shrink-0 items-center gap-1 rounded-full border border-border/60 bg-background/60 px-2 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-surface-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span className="tabular-nums">{derived.counts.total}</span>
            <ChevronDown
              className={cn(
                "h-3 w-3 transition-transform duration-150",
                expanded && "rotate-180",
              )}
              aria-hidden
            />
          </button>
        )}
      </div>

      {hasActions && expanded && (
        <div
          id={detailsId}
          data-testid="call-activity-details"
          className="border-t border-border/60 bg-background/35 px-3 py-2"
        >
          <div className="mb-1.5 flex items-center justify-between gap-2 text-[10px] text-muted-foreground">
            <span className="font-medium uppercase tracking-wider">
              {t("home.call.activity.details_heading")}
            </span>
            <span
              data-testid="call-activity-redacted-badge"
              className="inline-flex items-center gap-1 text-muted-foreground/85"
            >
              <ShieldCheck className="h-3 w-3" aria-hidden />
              <span>{t("home.call.activity.details_redacted_note")}</span>
            </span>
          </div>
          <ul className="call-activity-list m-0 flex max-h-[168px] list-none flex-col gap-1.5 overflow-y-auto p-0 pr-0.5">
            {orderedActions.map((action) => (
              <ActionDetailRow key={action.id} action={action} now={tickNow} />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
