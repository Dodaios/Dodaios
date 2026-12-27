import { useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Cpu,
  ExternalLink,
  GitBranch,
  Layers,
  Lock,
  MessageSquare,
  RefreshCw,
  Wrench,
} from "lucide-react";
import type { TurnBlock } from "@/components/agentchat/reduce";
import { traceDuration } from "@/components/agentchat/traceEntries";
import {
  fetchDiscoveredAgents,
  shortCount,
  withTranscript,
  type DiscoveredAgent,
  type SubagentEntry,
} from "@/components/agentic/threads/subagents";
import { LiveClock, SubagentMark } from "@/components/agentic/threads/ThreadSubagents";
import { fill, useT } from "@/i18n";
import type { SubagentCapability } from "@/lib/agentChatCatalogTypes";
import { cn } from "@/lib/utils";

const POLL_RUNNING_MS = 2000;

function formatToolInput(input: unknown): string {
  if (!input || typeof input !== "object") return "";
  const rec = input as Record<string, unknown>;
  for (const key of ["command", "file_path", "path", "pattern", "query", "url", "description"]) {
    const val = rec[key];
    if (typeof val === "string" && val.trim()) return val.trim().split(/\r?\n/)[0].slice(0, 140);
  }
  try {
    const raw = JSON.stringify(input);
    return raw.length > 140 ? `${raw.slice(0, 137)}…` : raw;
  } catch {
    return "";
  }
}

function StepBlockRow({ block }: { block: TurnBlock }) {
  const t = useT();
  const [expanded, setExpanded] = useState(false);

  if (block.kind === "text") {
    return (
      <div className="rounded-lg border border-border/70 bg-card/70 px-3 py-2 text-xs leading-relaxed text-foreground whitespace-pre-wrap break-words">
        {block.text}
      </div>
    );
  }
  if (block.kind === "reasoning") {
    const preview = block.text.trim();
    return (
      <div className="rounded-lg border border-border/50 bg-secondary/40 px-2.5 py-1.5 text-xs text-muted-foreground">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex w-full items-center gap-1.5 text-left font-medium hover:text-foreground"
        >
          {expanded ? <ChevronDown className="h-3 w-3 shrink-0" /> : <ChevronRight className="h-3 w-3 shrink-0" />}
          <span>{t("ide_side_panel.subagents.reasoning")}</span>
          {block.durationMs ? (
            <span className="ml-auto tabular-nums text-[11px]">{traceDuration(block.durationMs)}</span>
          ) : null}
        </button>
        {expanded && preview && (
          <div className="mt-1.5 whitespace-pre-wrap break-words text-[11.5px] leading-relaxed text-muted-foreground">
            {preview}
          </div>
        )}
      </div>
    );
  }

  const argPreview = formatToolInput(block.input);
  const hasOutput = Boolean(block.output && block.output.trim());
  return (
    <div
      className={cn(
        "rounded-lg border px-2.5 py-1.5 text-xs",
        block.isError ? "border-destructive/40 bg-destructive/5" : "border-border/70 bg-secondary/30",
      )}
    >
      <button
        type="button"
        onClick={() => hasOutput && setExpanded((v) => !v)}
        disabled={!hasOutput}
        className="flex w-full min-w-0 items-center gap-1.5 text-left disabled:cursor-default"
      >
        {hasOutput ? (
          expanded ? <ChevronDown className="h-3 w-3 shrink-0 text-muted-foreground" /> : <ChevronRight className="h-3 w-3 shrink-0 text-muted-foreground" />
        ) : (
          <Wrench className="h-3 w-3 shrink-0 text-muted-foreground" />
        )}
        <span className="shrink-0 font-mono text-[11.5px] font-medium text-foreground">{block.name}</span>
        {argPreview && <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted-foreground">{argPreview}</span>}
        {block.durationMs ? (
          <span className="shrink-0 tabular-nums text-[11px] text-muted-foreground">{traceDuration(block.durationMs)}</span>
        ) : null}
      </button>
      {expanded && hasOutput && (
        <pre className="mt-1.5 max-h-48 overflow-auto rounded bg-background/80 p-2 font-mono text-[11px] leading-snug text-foreground-secondary whitespace-pre-wrap break-words scrollbar-jarvis">
          {block.output}
        </pre>
      )}
    </div>
  );
}

/**
 * Inline inspector shown inside the Subagents side tab when a row is clicked.
 * Loads disk transcripts on demand for discovery-backed CLIs while keeping the
 * main thread visible alongside the panel.
 */
export function SubagentDetailView({
  sessionId,
  entry,
  children,
  capability,
  onBack,
  onSelectChild,
  onOpenInThread,
}: {
  sessionId: string;
  entry: SubagentEntry;
  children: readonly SubagentEntry[];
  capability: SubagentCapability | null;
  onBack: () => void;
  onSelectChild: (id: string) => void;
  onOpenInThread: (id: string) => void;
}) {
  const t = useT();
  const threadId = entry.block.subagent?.threadId || entry.taskId || "";
  const canFetchDisk = Boolean(sessionId && threadId && capability?.disk_discovery);
  const [diskFull, setDiskFull] = useState<DiscoveredAgent | null>(null);
  const [loading, setLoading] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    setDiskFull(null);
    if (!canFetchDisk) return;
    let active = true;
    const load = async (controller: AbortController) => {
      setLoading(true);
      try {
        const rows = await fetchDiscoveredAgents(sessionId, controller.signal, { threadId });
        if (!active || controller.signal.aborted) return;
        const match = rows.find((row) => row.thread_id === threadId) ?? null;
        setDiskFull(match);
      } catch {
        // Disk transcripts may appear moments after launch; manual refresh stays available.
      } finally {
        if (active) setLoading(false);
      }
    };
    const controller = new AbortController();
    void load(controller);
    const timer = entry.status === "running"
      ? window.setInterval(() => { void load(new AbortController()); }, POLL_RUNNING_MS)
      : undefined;
    return () => {
      active = false;
      controller.abort();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [canFetchDisk, sessionId, threadId, entry.status, reloadTick]);

  const enriched = useMemo(() => withTranscript(entry, diskFull) ?? entry, [entry, diskFull]);
  const running = enriched.status === "running";
  const statusKey = `ide_threads.sub_status_${enriched.status}`;

  return (
    <div data-testid="subagent-detail-view" className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-2">
        <button
          type="button"
          onClick={onBack}
          data-testid="subagent-detail-back"
          aria-label={t("ide_side_panel.subagents.back_to_list")}
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden />
        </button>
        <SubagentMark status={enriched.status} waiting={enriched.waiting} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium text-foreground-strong">{enriched.title}</div>
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
            <span>{t(statusKey)}</span>
            {enriched.agentType && (
              <span className="rounded border border-border px-1 leading-4">{enriched.agentType}</span>
            )}
            {enriched.model && (
              <span className="rounded bg-secondary px-1.5 leading-4 text-foreground-secondary">{enriched.model}</span>
            )}
            {enriched.group && (
              <span className="inline-flex items-center gap-1 rounded bg-secondary/70 px-1.5 leading-4 text-foreground-secondary">
                <Layers className="h-2.5 w-2.5" aria-hidden />
                {enriched.group}
              </span>
            )}
            {enriched.isolation && (
              <span className="inline-flex items-center gap-1 rounded border border-border px-1 leading-4">
                <GitBranch className="h-2.5 w-2.5" aria-hidden />
                {enriched.isolation}
              </span>
            )}
          </div>
        </div>
        <button
          type="button"
          onClick={() => onOpenInThread(enriched.id)}
          data-testid="subagent-open-in-thread"
          title={t("ide_side_panel.subagents.open_in_thread")}
          className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-border bg-secondary/60 px-2 text-xs text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ExternalLink className="h-3 w-3" aria-hidden />
          <span className="hidden sm:inline">{t("ide_side_panel.subagents.open_in_thread")}</span>
        </button>
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-border/60 bg-secondary/25 px-3 py-1.5 text-[11.5px] text-muted-foreground">
        <span className="inline-flex items-center gap-1 tabular-nums">
          <Wrench className="h-3 w-3" aria-hidden />
          {fill(t(enriched.toolUses === 1 ? "ide_threads.tools_one" : "ide_threads.tools_other"), { count: enriched.toolUses ?? 0 })}
        </span>
        {enriched.tokens ? (
          <span className="inline-flex items-center gap-1 tabular-nums">
            <Cpu className="h-3 w-3" aria-hidden />
            {fill(t("ide_threads.tokens"), { count: shortCount(enriched.tokens) })}
          </span>
        ) : null}
        <span className="tabular-nums">
          {running ? (
            <LiveClock since={enriched.startedMs} />
          ) : enriched.durationMs ? (
            traceDuration(enriched.durationMs)
          ) : (
            enriched.finishedMs && enriched.finishedMs > enriched.startedMs
              ? traceDuration(enriched.finishedMs - enriched.startedMs)
              : "—"
          )}
        </span>
        {enriched.background && (
          <span className="rounded bg-secondary px-1.5 text-[10.5px] leading-4 text-foreground-secondary">
            {t("ide_side_panel.subagents.background")}
          </span>
        )}
        {canFetchDisk && (
          <button
            type="button"
            onClick={() => setReloadTick((n) => n + 1)}
            disabled={loading}
            title={t("ide_side_panel.subagents.refresh_transcript")}
            className="ml-auto inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] hover:bg-secondary hover:text-foreground disabled:opacity-50"
          >
            <RefreshCw className={cn("h-3 w-3", loading && "animate-spin")} aria-hidden />
            {t("ide_side_panel.subagents.refresh")}
          </button>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3 scrollbar-jarvis">
        <section>
          <h4 className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            {t("ide_side_panel.subagents.task_prompt")}
          </h4>
          {enriched.prompt ? (
            <div className="rounded-lg border border-border bg-secondary/35 px-3 py-2 text-xs leading-relaxed text-foreground whitespace-pre-wrap break-words">
              {enriched.prompt}
            </div>
          ) : enriched.promptEncrypted ? (
            <div className="flex items-center gap-2 rounded-lg border border-border bg-secondary/30 px-3 py-2 text-xs text-muted-foreground">
              <Lock className="h-3.5 w-3.5 shrink-0" aria-hidden />
              <span>{t("ide_threads.encrypted_prompt_notice")}</span>
            </div>
          ) : (
            <div className="text-xs text-muted-foreground">{t("ide_side_panel.subagents.no_prompt")}</div>
          )}
        </section>

        {children.length > 0 && (
          <section>
            <h4 className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              {fill(t("ide_side_panel.subagents.nested_children"), { count: children.length })}
            </h4>
            <div className="space-y-1">
              {children.map((child) => (
                <button
                  key={child.id}
                  type="button"
                  onClick={() => onSelectChild(child.id)}
                  className="flex w-full min-w-0 items-center gap-2 rounded-md border border-border/70 bg-card px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-secondary/60"
                >
                  <SubagentMark status={child.status} waiting={child.waiting} />
                  <span className="min-w-0 flex-1 truncate font-medium text-foreground">{child.title}</span>
                  {child.model && <span className="shrink-0 rounded bg-secondary px-1.5 text-[10.5px] text-foreground-secondary">{child.model}</span>}
                  <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                </button>
              ))}
            </div>
          </section>
        )}

        <section>
          <h4 className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            {t("ide_side_panel.subagents.transcript")}
          </h4>
          {enriched.blocks.length > 0 ? (
            <div className="space-y-1.5">
              {enriched.blocks.map((block, index) => (
                <StepBlockRow
                  key={block.kind === "tool" ? block.callId : `${block.kind}-${index}`}
                  block={block}
                />
              ))}
            </div>
          ) : loading ? (
            <div className="text-xs text-muted-foreground">{t("ide_side_panel.subagents.loading_transcript")}</div>
          ) : enriched.summary ? (
            <div className="rounded-lg border border-border bg-card px-3 py-2 text-xs leading-relaxed text-foreground whitespace-pre-wrap break-words">
              {enriched.summary}
            </div>
          ) : (
            <div className="flex items-start gap-2 rounded-lg border border-border/70 bg-secondary/25 px-3 py-2 text-xs text-muted-foreground">
              <MessageSquare className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
              <span>
                {running
                  ? (enriched.activity || t("ide_side_panel.subagents.working_no_steps"))
                  : (capability?.limits || t("ide_side_panel.subagents.no_transcript_available"))}
              </span>
            </div>
          )}
        </section>

        {enriched.summary && enriched.blocks.length > 0 && (
          <section>
            <h4 className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              {t("ide_side_panel.subagents.final_summary")}
            </h4>
            <div className="rounded-lg border border-border bg-card px-3 py-2 text-xs leading-relaxed text-foreground whitespace-pre-wrap break-words">
              {enriched.summary}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
