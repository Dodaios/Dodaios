import { useMemo, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight, Send } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { AgentEvent, AgentSession } from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import {
  buildLiveTrace,
  formatClockTime,
  formatCompactNumber,
  formatDurationMs,
  formatUsd,
  tr,
} from "./agentsFormat";

export interface LiveTraceTabProps {
  session: AgentSession | null;
  budgetUsdCap: number;
  events: readonly AgentEvent[];
  onSteer: (text: string) => Promise<void>;
}

function renderDiffLines(diff: string) {
  const lines = diff.split(/\r?\n/);
  return (
    <pre
      className="mt-1.5 max-h-48 overflow-auto rounded-md border border-border bg-surface-raised p-2 font-mono text-xs"
      style={{ fontVariantLigatures: "none" }}
    >
      {lines.map((line, index) => {
        const isAdd = line.startsWith("+") && !line.startsWith("+++");
        const isDel = line.startsWith("-") && !line.startsWith("---");
        return (
          <div
            key={`${index}-${line.slice(0, 12)}`}
            className={cn(
              "px-1.5",
              isAdd && "diff-line-add",
              isDel && "diff-line-del",
              !isAdd && !isDel && "text-foreground-secondary",
            )}
          >
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

export function LiveTraceTab({
  session,
  budgetUsdCap,
  events,
  onSteer,
}: LiveTraceTabProps) {
  const t = useT();
  const [expandedCalls, setExpandedCalls] = useState<Record<string, boolean>>({});
  const [thinkingOpen, setThinkingOpen] = useState(true);
  const [steerInput, setSteerInput] = useState("");
  const [steering, setSteering] = useState(false);
  const [steerError, setSteerError] = useState<string | null>(null);

  const trace = useMemo(() => buildLiveTrace(events), [events]);

  const stepCount = session?.step_count ?? trace.toolCalls.length;
  const totalTokens = session?.total_tokens ?? 0;
  const totalCost = session?.total_cost_usd ?? 0;
  const cap = budgetUsdCap > 0 ? budgetUsdCap : 2.0;
  const budgetPct = Math.min(100, Math.round((totalCost / cap) * 100));

  const handleSteerSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = steerInput.trim();
    if (!trimmed || steering) return;
    setSteering(true);
    setSteerError(null);
    try {
      await onSteer(trimmed);
      setSteerInput("");
    } catch (err: unknown) {
      setSteerError(err instanceof Error ? err.message : "Failed to queue steer.");
    } finally {
      setSteering(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="activity-trace-tab">
      <div className="border-b border-border px-4 py-3">
        <div className="grid grid-cols-3 gap-2 tabular-nums">
          <div>
            <div className="text-xs text-muted-foreground">
              {tr(t, "agents.drawer.steps_label", "Steps")}
            </div>
            <div className="text-sm font-semibold text-foreground-strong">{stepCount}</div>
          </div>
          <div>
            <div className="text-xs text-muted-foreground">
              {tr(t, "agents.drawer.tokens_label", "Tokens")}
            </div>
            <div className="text-sm font-semibold text-foreground-strong">
              {formatCompactNumber(totalTokens)}
            </div>
          </div>
          <div>
            <div className="text-xs text-muted-foreground">
              {tr(t, "agents.drawer.cost_label", "Cost")}
            </div>
            <div className="text-sm font-semibold text-foreground-strong">
              {formatUsd(totalCost)}{" "}
              <span className="text-xs font-normal text-muted-foreground">
                / {formatUsd(cap)}
              </span>
            </div>
          </div>
        </div>
        <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-secondary">
          <div
            className={cn(
              "h-full rounded-full transition-[width] duration-base",
              budgetPct >= 100
                ? "bg-destructive"
                : budgetPct >= 85
                  ? "bg-warning"
                  : "bg-accent",
            )}
            style={{ width: `${budgetPct}%` }}
          />
        </div>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto px-4 py-3">
        {trace.thinkingBlocks.length > 0 && (
          <section className="rounded-lg border border-border bg-card shadow-rim">
            <button
              type="button"
              onClick={() => setThinkingOpen((prev) => !prev)}
              aria-expanded={thinkingOpen}
              className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-medium text-foreground-strong"
            >
              <span className="flex items-center gap-1.5">
                {thinkingOpen ? (
                  <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                )}
                <span>{tr(t, "agents.drawer.thinking_label", "Reasoning")}</span>
              </span>
              <span className="text-muted-foreground tabular-nums">
                {trace.thinkingBlocks.length}
              </span>
            </button>
            {thinkingOpen && (
              <div className="space-y-2 border-t border-border px-3 py-2.5">
                {trace.thinkingBlocks.map((block) => (
                  <div key={block.turn_id} className="space-y-1">
                    <div className="text-xs text-muted-foreground tabular-nums">
                      {formatClockTime(block.created_at)}
                    </div>
                    <p className="whitespace-pre-wrap break-words text-xs text-foreground-secondary">
                      {block.text}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}

        <section className="space-y-2">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.drawer.tab_trace", "Trace")}
            </h3>
            <span className="text-xs text-muted-foreground tabular-nums">
              {trace.toolCalls.length}
            </span>
          </div>

          {trace.toolCalls.length === 0 ? (
            <p className="rounded-lg border border-border bg-card px-3 py-3 text-xs text-muted-foreground">
              {tr(t, "agents.drawer.trace_empty", "No trace events recorded yet.")}
            </p>
          ) : (
            <div className="space-y-2">
              {trace.toolCalls.map((call) => {
                const expanded = Boolean(expandedCalls[call.call_id]);
                const hasArgs = Object.keys(call.arguments).length > 0;
                return (
                  <div
                    key={call.call_id}
                    data-testid={`trace-tool-${call.call_id}`}
                    className="rounded-lg border border-border bg-card shadow-rim"
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedCalls((prev) => ({
                          ...prev,
                          [call.call_id]: !prev[call.call_id],
                        }))
                      }
                      aria-expanded={expanded}
                      className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs"
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        {expanded ? (
                          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                        )}
                        <span
                          aria-hidden="true"
                          className={cn(
                            "h-2 w-2 shrink-0 rounded-full",
                            call.ok === false
                              ? "bg-destructive"
                              : call.ok === true
                                ? "bg-success"
                                : "bg-warning",
                          )}
                        />
                        <code
                          className="truncate font-mono text-foreground-strong"
                          style={{ fontVariantLigatures: "none" }}
                        >
                          {call.tool_name}
                        </code>
                      </span>
                      <span className="shrink-0 text-muted-foreground tabular-nums">
                        {call.duration_ms !== null
                          ? formatDurationMs(call.duration_ms)
                          : tr(t, "agents.chat.status_running", "Running")}
                      </span>
                    </button>

                    {expanded && (
                      <div className="space-y-2.5 border-t border-border px-3 py-2.5 text-xs">
                        <div className="flex items-center justify-between text-muted-foreground tabular-nums">
                          <span>
                            {call.ok === true
                              ? tr(t, "agents.drawer.tool_ok", "OK")
                              : call.ok === false
                                ? tr(t, "agents.drawer.tool_failed", "Failed")
                                : tr(t, "agents.chat.status_running", "Running")}
                          </span>
                          <span>{formatClockTime(call.created_at)}</span>
                        </div>

                        {hasArgs && (
                          <div>
                            <div className="text-xs font-medium text-muted-foreground">
                              {tr(t, "agents.drawer.tool_args", "Arguments")}
                            </div>
                            <pre
                              className="mt-1 max-h-36 overflow-auto rounded-md border border-border bg-surface-raised p-2 font-mono text-xs text-foreground"
                              style={{ fontVariantLigatures: "none" }}
                            >
                              {JSON.stringify(call.arguments, null, 2)}
                            </pre>
                          </div>
                        )}

                        {call.output !== null && (
                          <div>
                            <div className="text-xs font-medium text-muted-foreground">
                              {tr(t, "agents.drawer.tool_output", "Output")}
                            </div>
                            <pre
                              className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-surface-raised p-2 font-mono text-xs text-foreground"
                              style={{ fontVariantLigatures: "none" }}
                            >
                              {call.output || "—"}
                            </pre>
                          </div>
                        )}

                        {call.diff && (
                          <div>
                            <div className="text-xs font-medium text-muted-foreground">
                              {tr(t, "agents.drawer.tool_diff", "Diff")}
                            </div>
                            {renderDiffLines(call.diff)}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {trace.steers.length > 0 && (
          <section className="space-y-1.5">
            <h3 className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.chat.steer_queued", "Steering note queued")}
            </h3>
            {trace.steers.map((item) => (
              <div
                key={item.seq}
                className="flex items-center justify-between gap-2 rounded-md border border-border bg-card px-2.5 py-1.5 text-xs"
              >
                <span className="truncate text-foreground">{item.text}</span>
                <span className="shrink-0 text-muted-foreground tabular-nums">
                  {formatClockTime(item.created_at)}
                </span>
              </div>
            ))}
          </section>
        )}
      </div>

      <form
        onSubmit={(e) => void handleSteerSubmit(e)}
        className="border-t border-border bg-sidebar p-3"
      >
        <div className="flex items-center gap-2">
          <Input
            value={steerInput}
            onChange={(e) => setSteerInput(e.target.value)}
            disabled={steering || !session}
            data-testid="trace-steer-input"
            aria-label={tr(t, "agents.drawer.steer_placeholder", "Steer active run...")}
            placeholder={tr(t, "agents.drawer.steer_placeholder", "Steer active run...")}
            className="h-8 text-sm"
          />
          <Button
            type="submit"
            variant="outline"
            size="sm"
            disabled={steering || !session || steerInput.trim().length === 0}
            data-testid="trace-steer-btn"
          >
            <Send className="h-3.5 w-3.5" />
            <span>{tr(t, "agents.drawer.steer_send", "Steer")}</span>
          </Button>
        </div>
        {steerError && (
          <p role="alert" className="mt-1 text-xs text-destructive">
            {steerError}
          </p>
        )}
      </form>
    </div>
  );
}
