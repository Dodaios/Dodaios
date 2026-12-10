import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ChevronDown,
  ChevronRight,
  Pause,
  Play,
  SlidersHorizontal,
  Square,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import type {
  AgentApproval,
  AgentEvent,
  AgentSession,
  AgentSummary,
  ApprovalDecision,
  ArtifactEntry,
  SessionControlAction,
  SessionErrorPayload,
} from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import {
  buildChatTimeline,
  formatBytes,
  formatClockTime,
  formatCompactNumber,
  formatDurationMs,
  formatUsd,
  formatUsdPlain,
  resolvePendingApprovals,
  statusDotClass,
  statusLabel,
  tr,
} from "./agentsFormat";
import { AgentComposer, type ComposerQuickCommand } from "./AgentComposer";
import { ApprovalRequestCard, SessionErrorCard } from "./ApprovalRequestCard";

export interface AgentChatPaneProps {
  agent: AgentSummary;
  agents: readonly AgentSummary[];
  session: AgentSession | null;
  events: readonly AgentEvent[];
  pendingApprovals: readonly AgentApproval[];
  artifacts: readonly ArtifactEntry[];
  drawerOpen: boolean;
  sending?: boolean;
  onToggleDrawer: () => void;
  onOpenTraceDrawer: () => void;
  onOpenInspector: () => void;
  onSendMessage: (text: string, attachments: string[]) => Promise<void>;
  onUploadAttachment: (file: File) => Promise<ArtifactEntry | null>;
  onControlSession: (action: SessionControlAction, text?: string) => Promise<void>;
  onResolveApproval: (
    approvalId: string,
    decision: ApprovalDecision,
    saveRule?: string,
  ) => Promise<void>;
}

export function AgentChatPane({
  agent,
  agents,
  session,
  events,
  pendingApprovals,
  artifacts,
  drawerOpen,
  sending = false,
  onToggleDrawer,
  onOpenTraceDrawer,
  onOpenInspector,
  onSendMessage,
  onUploadAttachment,
  onControlSession,
  onResolveApproval,
}: AgentChatPaneProps) {
  const t = useT();
  const [expandedRollups, setExpandedRollups] = useState<Record<string, boolean>>({});
  const [controlBusy, setControlBusy] = useState(false);
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const scrollEndRef = useRef<HTMLDivElement | null>(null);

  const timeline = useMemo(() => buildChatTimeline(events), [events]);
  const activeApprovals = useMemo(
    () => resolvePendingApprovals(pendingApprovals, events),
    [pendingApprovals, events],
  );
  const uploadedFiles = useMemo(
    () => artifacts.filter((a) => a.bucket === "uploads" || a.rel_path.startsWith("uploads/")),
    [artifacts],
  );

  const trailingSessionError = useMemo<SessionErrorPayload | null>(() => {
    if (!session?.last_error) return null;
    if (timeline.some((item) => item.kind === "session_error")) return null;
    if (typeof session.last_error === "string") {
      return {
        code: "session_error",
        retry_status: session.retry_status ?? "terminal",
        message: session.last_error,
        recoverable: session.retry_status === "exhausted",
      };
    }
    return session.last_error;
  }, [session, timeline]);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView?.({ behavior: "auto" });
  }, [timeline.length, activeApprovals.length]);

  const effectiveState = session?.state ?? (agent.status === "error" ? "terminated" : agent.status);
  const stepCount = session?.step_count ?? 0;
  const totalCost = session?.total_cost_usd ?? 0;
  const isRunning = effectiveState === "running";
  const isPausedOrRescheduled = effectiveState === "rescheduled";
  const canStop = effectiveState === "running" || effectiveState === "waiting_approval";

  const runControl = async (action: SessionControlAction, text?: string) => {
    if (controlBusy) return;
    setControlBusy(true);
    try {
      await onControlSession(action, text);
    } finally {
      setControlBusy(false);
    }
  };

  const handleQuickCommand = async (command: ComposerQuickCommand, argument?: string) => {
    if (command === "inspect") {
      onOpenInspector();
      return;
    }
    await runControl(command, argument);
  };

  const handleResolveApproval = async (
    approvalId: string,
    decision: ApprovalDecision,
    saveRule?: string,
  ) => {
    setResolvingId(approvalId);
    try {
      await onResolveApproval(approvalId, decision, saveRule);
    } finally {
      setResolvingId(null);
    }
  };

  const versionText = fill(tr(t, "agents.chat.version_badge", "v{version}"), {
    version: session?.agent_version ?? agent.current_version,
  });
  const stepCostText = fill(tr(t, "agents.chat.step_cost", "Step {steps} · ${cost}"), {
    steps: stepCount,
    cost: formatUsdPlain(totalCost),
  });

  return (
    <section
      aria-label={agent.name}
      data-testid="agent-chat-pane"
      className="flex min-h-0 min-w-0 flex-1 flex-col bg-background"
    >
      <header className="flex h-[52px] shrink-0 items-center justify-between gap-3 border-b border-border bg-background px-5">
        <div className="flex min-w-0 items-center gap-2.5">
          <h1 className="truncate text-base font-semibold text-foreground-strong">{agent.name}</h1>
          <span
            data-testid="chat-header-version"
            className="shrink-0 rounded-control border border-border bg-secondary px-1.5 py-0.5 font-mono text-xs text-muted-foreground tabular-nums"
            style={{ fontVariantLigatures: "none" }}
          >
            {versionText}
          </span>
          <span
            data-testid="chat-header-status"
            className="flex min-w-0 items-center gap-1.5 truncate text-xs text-muted-foreground tabular-nums"
          >
            <span
              aria-hidden="true"
              className={cn("h-2 w-2 shrink-0 rounded-full", statusDotClass(effectiveState))}
            />
            <span>{statusLabel(effectiveState, t)}</span>
            <span aria-hidden="true">·</span>
            <span>{stepCostText}</span>
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid="chat-activity-toggle-btn"
            aria-pressed={drawerOpen}
            title="Ctrl+Shift+I"
            onClick={onToggleDrawer}
            className={cn(
              drawerOpen && "border-accent/40 bg-accent-soft text-accent hover:bg-accent-soft",
            )}
          >
            <Activity className="h-3.5 w-3.5" />
            <span>{tr(t, "agents.chat.btn_activity", "Activity")}</span>
          </Button>

          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid="chat-inspect-btn"
            onClick={onOpenInspector}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span>{tr(t, "agents.chat.btn_inspect", "Inspect")}</span>
          </Button>

          {isRunning ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={controlBusy}
              data-testid="chat-pause-btn"
              onClick={() => void runControl("pause")}
            >
              <Pause className="h-3.5 w-3.5" />
              <span>{tr(t, "agents.chat.btn_pause", "Pause")}</span>
            </Button>
          ) : isPausedOrRescheduled ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={controlBusy}
              data-testid="chat-resume-btn"
              onClick={() => void runControl("resume")}
            >
              <Play className="h-3.5 w-3.5" />
              <span>{tr(t, "agents.chat.btn_resume", "Resume")}</span>
            </Button>
          ) : null}

          {canStop && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={controlBusy}
              data-testid="chat-stop-btn"
              onClick={() => void runControl("stop")}
              className="text-destructive hover:text-destructive"
            >
              <Square className="h-3.5 w-3.5" />
              <span>{tr(t, "agents.chat.btn_stop", "Stop")}</span>
            </Button>
          )}
        </div>
      </header>

      <div className="chat-scroller flex-1 overflow-y-auto px-5 py-6">
        <div className="mx-auto w-full max-w-reading space-y-5">
          {timeline.length === 0 && activeApprovals.length === 0 && !trailingSessionError && (
            <div className="rounded-lg border border-border bg-card p-block shadow-rim">
              <p className="text-sm font-medium text-foreground-strong">{agent.name}</p>
              <p className="mt-1 text-sm text-foreground-secondary">
                {agent.description ||
                  tr(t, "agents.chat.empty_thread", "Send a message to start this session.")}
              </p>
            </div>
          )}

          {timeline.map((item) => {
            if (item.kind === "user_message") {
              return (
                <div key={item.id} className="flex justify-end" data-testid="chat-user-message">
                  <div className="max-w-[85%] rounded-lg bg-secondary px-4 py-3 text-reading text-foreground-strong">
                    <p className="whitespace-pre-wrap break-words">{item.text}</p>
                    {item.attachments.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {item.attachments.map((att) => (
                          <span
                            key={att.rel_path}
                            className="inline-flex items-center gap-1.5 rounded-md border border-border bg-card px-2 py-0.5 font-mono text-xs text-muted-foreground"
                            style={{ fontVariantLigatures: "none" }}
                          >
                            <span>{att.name}</span>
                            <span className="tabular-nums">{formatBytes(att.size)}</span>
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="mt-1.5 text-right text-xs text-muted-foreground tabular-nums">
                      {formatClockTime(item.created_at)}
                    </div>
                  </div>
                </div>
              );
            }

            if (item.kind === "tool_rollup") {
              const expanded = Boolean(expandedRollups[item.id]);
              const count = item.steps.length;
              const duration = formatDurationMs(item.total_duration_ms);
              const label = item.has_running
                ? `${tr(t, "agents.chat.status_running", "Running")} · ${count}`
                : count === 1
                  ? fill(tr(t, "agents.chat.tool_rollup_one", "Completed 1 tool step · {duration}"), {
                      duration,
                    })
                  : fill(
                      tr(t, "agents.chat.tool_rollup", "Completed {count} tool steps · {duration}"),
                      { count, duration },
                    );

              return (
                <div
                  key={item.id}
                  data-testid="chat-tool-rollup"
                  className="rounded-lg border border-border bg-card shadow-rim"
                >
                  <div className="flex items-center justify-between gap-2 px-3 py-2">
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedRollups((prev) => ({ ...prev, [item.id]: !prev[item.id] }))
                      }
                      aria-expanded={expanded}
                      className="flex min-w-0 flex-1 items-center gap-2 text-left text-xs font-medium text-foreground-secondary hover:text-foreground"
                    >
                      {expanded ? (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                      )}
                      <span
                        aria-hidden="true"
                        className={cn(
                          "h-2 w-2 shrink-0 rounded-full",
                          item.has_error
                            ? "bg-destructive"
                            : item.has_running
                              ? "bg-success"
                              : "bg-foreground-faint",
                        )}
                      />
                      <span className="truncate tabular-nums">{label}</span>
                    </button>
                    <button
                      type="button"
                      onClick={onOpenTraceDrawer}
                      data-testid="tool-rollup-inspect-btn"
                      className="shrink-0 rounded-control px-2 py-0.5 text-xs font-medium text-muted-foreground hover:bg-secondary hover:text-foreground"
                    >
                      {tr(t, "agents.chat.tool_rollup_inspect", "Inspect")}
                    </button>
                  </div>

                  {expanded && (
                    <div className="divide-y divide-border border-t border-border px-3 py-1.5">
                      {item.steps.map((step) => (
                        <div
                          key={step.call_id}
                          className="flex items-center justify-between gap-2 py-1.5 text-xs"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span
                              aria-hidden="true"
                              className={cn(
                                "h-1.5 w-1.5 shrink-0 rounded-full",
                                step.ok === false
                                  ? "bg-destructive"
                                  : step.ok === true
                                    ? "bg-success"
                                    : "bg-warning",
                              )}
                            />
                            <code
                              className="truncate font-mono text-foreground"
                              style={{ fontVariantLigatures: "none" }}
                            >
                              {step.tool_name}
                            </code>
                          </div>
                          <span className="shrink-0 text-muted-foreground tabular-nums">
                            {step.duration_ms !== null
                              ? formatDurationMs(step.duration_ms)
                              : tr(t, "agents.chat.status_running", "Running")}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            }

            if (item.kind === "assistant_message") {
              return (
                <article
                  key={item.id}
                  data-testid="chat-assistant-message"
                  className="space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                    <span className="font-medium text-foreground-secondary">{agent.name}</span>
                    <span className="flex items-center gap-2 tabular-nums">
                      {item.tokens > 0 && <span>{formatCompactNumber(item.tokens)} tok</span>}
                      {item.cost_usd > 0 && <span>{formatUsd(item.cost_usd)}</span>}
                      <span>{formatClockTime(item.created_at)}</span>
                    </span>
                  </div>
                  <div className="whitespace-pre-wrap break-words text-reading text-foreground">
                    {item.text}
                    {item.streaming && (
                      <span
                        aria-hidden="true"
                        className="ml-1 inline-block h-3.5 w-1.5 align-middle bg-accent"
                      />
                    )}
                  </div>
                </article>
              );
            }

            if (item.kind === "session_error") {
              return (
                <SessionErrorCard
                  key={item.id}
                  error={item.error}
                  createdAt={item.created_at}
                  resuming={controlBusy}
                  onResume={() => void runControl("resume")}
                />
              );
            }

            return (
              <div
                key={item.id}
                className="flex items-center justify-between gap-2 border-l-2 border-border pl-3 text-xs text-muted-foreground"
              >
                <span className="break-words">
                  {item.is_steer
                    ? `${tr(t, "agents.chat.steer_queued", "Steering note queued")}: ${item.text}`
                    : item.text}
                </span>
                <span className="shrink-0 tabular-nums">{formatClockTime(item.created_at)}</span>
              </div>
            );
          })}

          {trailingSessionError && (
            <SessionErrorCard
              error={trailingSessionError}
              resuming={controlBusy}
              onResume={() => void runControl("resume")}
            />
          )}

          {activeApprovals.map((approval) => (
            <ApprovalRequestCard
              key={approval.id}
              approval={approval}
              submitting={resolvingId === approval.id}
              onResolve={handleResolveApproval}
            />
          ))}

          <div ref={scrollEndRef} />
        </div>
      </div>

      <AgentComposer
        sessionId={session?.id ?? null}
        sessionState={effectiveState}
        agentName={agent.name}
        agents={agents}
        currentAgentId={agent.id}
        uploadedFiles={uploadedFiles}
        sending={sending}
        onSendMessage={onSendMessage}
        onUploadAttachment={onUploadAttachment}
        onQuickCommand={handleQuickCommand}
      />
    </section>
  );
}
