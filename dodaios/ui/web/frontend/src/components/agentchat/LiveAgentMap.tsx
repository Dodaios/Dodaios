import { useMemo, useState } from "react";
import { Bot, CheckCircle2, ChevronDown, ChevronRight, Loader2, OctagonX, XCircle } from "lucide-react";

import type { SubagentStatus, TimelineItem } from "./reduce";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

export interface LiveAgentEntry {
  id: string;
  label: string;
  role: string;
  status: SubagentStatus;
  activity: string;
  summary: string;
  durationMs: number | null;
}

/**
 * Extract active and completed delegated subagents from any timeline.
 * Runner-agnostic: reads normalized subagent blocks, background tasks, and
 * coding-thread references emitted by every CLI/ACP/API runner.
 */
export function extractLiveAgents(items: readonly TimelineItem[]): LiveAgentEntry[] {
  const seen = new Map<string, LiveAgentEntry>();

  for (const item of items) {
    if (item.type !== "turn") continue;

    for (const block of item.blocks) {
      if (block.kind !== "tool" || !block.subagent) continue;
      const sub = block.subagent;
      const id = sub.threadId || `${item.id}:${block.callId}`;
      seen.set(id, {
        id,
        label: sub.description || block.name,
        role: sub.agentType || sub.model || item.runner || "agent",
        status: sub.status,
        activity: sub.activity || sub.lastTool || "",
        summary: sub.summary || (typeof block.output === "string" ? block.output : ""),
        durationMs: sub.durationMs ?? block.durationMs,
      });
    }

    if (item.backgroundTasks) {
      for (const task of item.backgroundTasks) {
        const id = task.agentId || `bg:${item.id}:${task.id}`;
        if (seen.has(id)) continue;
        const status: SubagentStatus =
          item.status === "running" ? "running" : item.status === "error" ? "failed" : "done";
        seen.set(id, {
          id,
          label: task.text || task.id,
          role: task.kind || item.runner || "background",
          status,
          activity: status === "running" ? task.text : "",
          summary: "",
          durationMs: null,
        });
      }
    }

    if (item.codingThreads) {
      for (const ref of item.codingThreads) {
        const id = `thread:${ref.threadId}`;
        if (seen.has(id)) continue;
        seen.set(id, {
          id,
          label: ref.title || ref.threadId,
          role: ref.agent || item.runner || "agent",
          status: item.status === "running" ? "running" : item.status === "error" ? "failed" : "done",
          activity: "",
          summary: "",
          durationMs: item.durationMs,
        });
      }
    }
  }

  return Array.from(seen.values());
}

export interface LiveAgentMapProps {
  items?: readonly TimelineItem[];
  agents?: readonly LiveAgentEntry[];
  className?: string;
}

/**
 * Compact runner-agnostic strip above the composer showing active and
 * completed delegated subagents with status badges and expandable summaries.
 */
export function LiveAgentMap({ items, agents, className }: LiveAgentMapProps) {
  const t = useT();
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const entries = useMemo<readonly LiveAgentEntry[]>(() => {
    if (agents) return agents;
    return items ? extractLiveAgents(items) : [];
  }, [agents, items]);

  if (entries.length === 0) return null;

  const selected = entries.find((entry) => entry.id === expandedId) ?? null;

  const statusMeta = (status: SubagentStatus) => {
    switch (status) {
      case "running":
        return {
          label: t("agent_chat.live_agents_running"),
          dotClass: "bg-orange-500 animate-pulse",
          badgeClass: "border-orange-500/30 bg-orange-500/10 text-orange-600 dark:text-orange-400",
          icon: <Loader2 className="h-3 w-3 animate-spin" aria-hidden />,
        };
      case "failed":
        return {
          label: t("agent_chat.live_agents_failed"),
          dotClass: "bg-destructive",
          badgeClass: "border-destructive/30 bg-destructive/10 text-destructive",
          icon: <XCircle className="h-3 w-3" aria-hidden />,
        };
      case "stopped":
        return {
          label: t("agent_chat.live_agents_stopped"),
          dotClass: "bg-muted-foreground",
          badgeClass: "border-border bg-secondary text-muted-foreground",
          icon: <OctagonX className="h-3 w-3" aria-hidden />,
        };
      default:
        return {
          label: t("agent_chat.live_agents_done"),
          dotClass: "bg-emerald-500",
          badgeClass: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
          icon: <CheckCircle2 className="h-3 w-3" aria-hidden />,
        };
    }
  };

  return (
    <div
      data-testid="live-agent-map"
      aria-label={t("agent_chat.live_agents_label")}
      className={cn(
        "mb-2 flex flex-col gap-1.5 rounded-xl border border-border bg-card/80 px-3 py-2 text-xs",
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="inline-flex items-center gap-1 font-medium text-muted-foreground">
          <Bot className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span>{t("agent_chat.live_agents_label")}</span>
        </span>
        {entries.map((entry) => {
          const meta = statusMeta(entry.status);
          const isOpen = expandedId === entry.id;
          return (
            <button
              key={entry.id}
              type="button"
              data-testid={`live-agent-chip-${entry.id}`}
              data-status={entry.status}
              aria-expanded={isOpen}
              onClick={() => setExpandedId(isOpen ? null : entry.id)}
              className={cn(
                "inline-flex max-w-[240px] items-center gap-1.5 rounded-full border px-2 py-0.5 font-medium transition-colors",
                meta.badgeClass,
                isOpen && "ring-1 ring-ring",
              )}
            >
              {meta.icon}
              <span className="truncate">{entry.label}</span>
              <span className="shrink-0 opacity-75">{meta.label}</span>
              {isOpen ? (
                <ChevronDown className="h-3 w-3 shrink-0 opacity-70" aria-hidden />
              ) : (
                <ChevronRight className="h-3 w-3 shrink-0 opacity-70" aria-hidden />
              )}
            </button>
          );
        })}
      </div>

      {selected && (
        <div
          data-testid="live-agent-summary"
          className="rounded-lg bg-secondary/50 px-2.5 py-2 text-xs text-foreground"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
            <span className="font-medium text-foreground">{selected.label}</span>
            <span>
              {selected.role}
              {selected.durationMs !== null ? ` · ${(selected.durationMs / 1000).toFixed(1)}s` : ""}
            </span>
          </div>
          {selected.activity && selected.status === "running" && (
            <p className="mt-1 text-muted-foreground">{selected.activity}</p>
          )}
          {selected.summary && (
            <p className="mt-1 whitespace-pre-wrap text-foreground/90">{selected.summary}</p>
          )}
        </div>
      )}
    </div>
  );
}
