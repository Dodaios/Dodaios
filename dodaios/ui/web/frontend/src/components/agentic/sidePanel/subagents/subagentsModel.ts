import type { SubagentEntry } from "@/components/agentic/threads/subagents";
import type { AgentChatProvider, SubagentCapability } from "@/lib/agentChatCatalogTypes";

export type SubagentFilterStatus = "all" | "running" | "waiting" | "done" | "failed" | "stopped";
export type SubagentViewMode = "grouped" | "flat";

export interface SubagentMetrics {
  total: number;
  running: number;
  waiting: number;
  done: number;
  failed: number;
  stopped: number;
  tokens: number;
  toolUses: number;
  groupCount: number;
}

export interface SubagentGroupSection {
  key: string;
  label: string;
  entries: SubagentEntry[];
  running: number;
  waiting: number;
  done: number;
  failed: number;
  stopped: number;
  tokens: number;
  toolUses: number;
}

/** How many rows a group or flat list renders before "Show more" to keep 500+ agent workflows smooth. */
export const SUBAGENT_PAGE_SIZE = 40;

export function aggregateMetrics(entries: readonly SubagentEntry[]): SubagentMetrics {
  let running = 0;
  let waiting = 0;
  let done = 0;
  let failed = 0;
  let stopped = 0;
  let tokens = 0;
  let toolUses = 0;
  const groups = new Set<string>();
  for (const entry of entries) {
    if (entry.status === "running") running += 1;
    else if (entry.status === "done") done += 1;
    else if (entry.status === "failed") failed += 1;
    else stopped += 1;
    if (entry.waiting) waiting += 1;
    if (entry.tokens && entry.tokens > 0) tokens += entry.tokens;
    if (entry.toolUses && entry.toolUses > 0) toolUses += entry.toolUses;
    if (entry.group) groups.add(entry.group);
  }
  return {
    total: entries.length,
    running,
    waiting,
    done,
    failed,
    stopped,
    tokens,
    toolUses,
    groupCount: groups.size,
  };
}

export function matchesStatus(entry: SubagentEntry, status: SubagentFilterStatus): boolean {
  if (status === "all") return true;
  if (status === "waiting") return entry.status === "running" && entry.waiting;
  return entry.status === status;
}

export function filterSubagents(
  entries: readonly SubagentEntry[],
  query: string,
  status: SubagentFilterStatus,
): SubagentEntry[] {
  const needle = query.trim().toLowerCase();
  return entries.filter((entry) => {
    if (!matchesStatus(entry, status)) return false;
    if (!needle) return true;
    const haystack = [
      entry.title,
      entry.agentType,
      entry.model,
      entry.group,
      entry.isolation,
      entry.prompt,
      entry.summary,
      entry.activity,
      entry.lastTool,
      entry.id,
      entry.block.subagent?.threadId ?? "",
    ].join(" ").toLowerCase();
    return haystack.includes(needle);
  });
}

/**
 * Group sub-agents by workflow phase / Agent Team / /swarm label while
 * preserving spawn order and parent->child nesting. Ungrouped agents collect
 * cleanly under one section labeled by `ungroupedLabel`.
 */
export function groupSubagents(
  entries: readonly SubagentEntry[],
  ungroupedLabel: string,
): SubagentGroupSection[] {
  const map = new Map<string, SubagentEntry[]>();
  const labels = new Map<string, string>();
  const byId = new Map(entries.map((entry) => [entry.id, entry]));

  for (const entry of entries) {
    let resolvedGroup = entry.group;
    if (!resolvedGroup && entry.parentId) {
      let cur = byId.get(entry.parentId);
      const seen = new Set<string>();
      while (cur && !seen.has(cur.id)) {
        seen.add(cur.id);
        if (cur.group) {
          resolvedGroup = cur.group;
          break;
        }
        cur = cur.parentId ? byId.get(cur.parentId) : undefined;
      }
    }
    const key = resolvedGroup ? `group:${resolvedGroup}` : "group:__ungrouped__";
    const list = map.get(key) ?? [];
    list.push(entry);
    map.set(key, list);
    if (!labels.has(key)) {
      labels.set(key, resolvedGroup || ungroupedLabel);
    }
  }

  return [...map.entries()].map(([key, list]) => {
    const metrics = aggregateMetrics(list);
    return {
      key,
      label: labels.get(key) ?? ungroupedLabel,
      entries: list,
      running: metrics.running,
      waiting: metrics.waiting,
      done: metrics.done,
      failed: metrics.failed,
      stopped: metrics.stopped,
      tokens: metrics.tokens,
      toolUses: metrics.toolUses,
    };
  });
}

export function flatOrderSubagents(entries: readonly SubagentEntry[]): SubagentEntry[] {
  const rank = (entry: SubagentEntry): number => {
    if (entry.waiting && entry.status === "running") return 0;
    if (entry.status === "running") return 1;
    if (entry.status === "failed") return 2;
    if (entry.status === "done") return 3;
    return 4;
  };
  return [...entries].sort((a, b) => {
    const diff = rank(a) - rank(b);
    return diff !== 0 ? diff : b.startedMs - a.startedMs;
  });
}

/** Map capability capture mode to its i18n key. */
export function capabilityModeKey(cap: SubagentCapability | null | undefined): string {
  if (!cap || !cap.supported || cap.mode === "none") return "ide_side_panel.subagents.mode_none";
  if (cap.mode === "stream_and_disk") {
    return cap.live_steps
      ? "ide_side_panel.subagents.mode_stream_and_disk"
      : "ide_side_panel.subagents.mode_disk";
  }
  if (cap.mode === "stream") return "ide_side_panel.subagents.mode_stream";
  return "ide_side_panel.subagents.mode_call_only";
}

const WORKFLOW_KEYS: Record<string, string> = {
  subagents: "ide_side_panel.subagents.wf_subagents",
  ultracode_workflows: "ide_side_panel.subagents.wf_ultracode",
  agent_teams: "ide_side_panel.subagents.wf_agent_teams",
  multi_agent_v2: "ide_side_panel.subagents.wf_multi_agent_v2",
  batch_subagents: "ide_side_panel.subagents.wf_batch",
  swarm: "ide_side_panel.subagents.wf_swarm",
  parallel_wait: "ide_side_panel.subagents.wf_parallel_wait",
  nested_tasks: "ide_side_panel.subagents.wf_nested_tasks",
  sidekick: "ide_side_panel.subagents.wf_sidekick",
};

export function workflowLabelKey(id: string): string {
  return WORKFLOW_KEYS[id] ?? "";
}

/** Effective coding-CLI sub-agent capability for a provider row (preferring CLI capability on dual rows). */
export function cliCapabilityOf(provider: AgentChatProvider): SubagentCapability | null {
  return provider.cli_subagent_capability ?? provider.subagent_capability ?? null;
}

/** Deduplicated coding-CLI rows from the catalog that declare a sub-agent capability. */
export function codingCliCapabilityRows(providers: readonly AgentChatProvider[]): AgentChatProvider[] {
  const seen = new Set<string>();
  const rows: AgentChatProvider[] = [];
  for (const provider of providers) {
    const cap = cliCapabilityOf(provider);
    if (!provider.agent || !cap) continue;
    const key = provider.cli_runner || provider.runner;
    if (seen.has(key)) continue;
    seen.add(key);
    rows.push(provider);
  }
  return rows;
}
