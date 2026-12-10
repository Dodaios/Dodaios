import type {
  AgentApproval,
  AgentEvent,
  AgentStatus,
  AgentSummary,
  ArtifactEntry,
  RetryStatus,
  SessionErrorPayload,
  SessionState,
  StarterTemplate,
} from "@/lib/agentsApi";

/** Resolve a translation key with a literal fallback when the chunk has not yet populated it. */
export function tr(t: (key: string) => string, key: string, fallback: string): string {
  const value = t(key);
  return value === key ? fallback : value;
}

export function formatUsd(amount: number | null | undefined): string {
  if (typeof amount !== "number" || !Number.isFinite(amount)) return "$0.00";
  if (amount > 0 && amount < 0.01) return `$${amount.toFixed(4)}`;
  return `$${amount.toFixed(2)}`;
}

export function formatUsdPlain(amount: number | null | undefined): string {
  if (typeof amount !== "number" || !Number.isFinite(amount)) return "0.00";
  if (amount > 0 && amount < 0.01) return amount.toFixed(4);
  return amount.toFixed(2);
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return "0 ms";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const mins = Math.floor(seconds / 60);
  const rem = Math.round(seconds % 60);
  return `${mins}m ${rem}s`;
}

export function formatDurationSeconds(seconds: number | null | undefined): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) return "0m";
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded}s`;
  const hours = Math.floor(rounded / 3600);
  const mins = Math.floor((rounded % 3600) / 60);
  if (hours === 0) return `${mins}m`;
  return `${hours}h ${mins}m`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  const mb = kb / 1024;
  return `${mb.toFixed(1)} MB`;
}

export function formatCompactNumber(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "0";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(Math.round(value));
}

export function formatClockTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "—";
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function formatShortDate(dateStr: string): string {
  const parts = dateStr.split("-");
  if (parts.length !== 3) return dateStr;
  return `${parts[1]}/${parts[2]}`;
}

export function statusDotClass(status: AgentStatus | SessionState): string {
  switch (status) {
    case "running":
      return "bg-success";
    case "waiting_approval":
    case "rescheduled":
      return "bg-warning";
    case "error":
    case "terminated":
      return "bg-destructive";
    case "idle":
    default:
      return "bg-foreground-faint";
  }
}

export function statusLabel(
  status: AgentStatus | SessionState,
  t?: (key: string) => string,
): string {
  const resolve = (key: string, fallback: string) => (t ? tr(t, key, fallback) : fallback);
  switch (status) {
    case "running":
      return resolve("agents.chat.status_running", "Running");
    case "waiting_approval":
      return resolve("agents.chat.status_waiting_approval", "Approval required");
    case "rescheduled":
      return resolve("agents.chat.status_rescheduled", "Rescheduled");
    case "error":
      return resolve("agents.roster.status.error", "Error");
    case "terminated":
      return resolve("agents.chat.status_terminated", "Stopped");
    case "idle":
    default:
      return resolve("agents.chat.status_idle", "Idle");
  }
}

export function agentNeedsAttention(agent: AgentSummary): boolean {
  return (
    agent.pending_approvals > 0 ||
    agent.unread_attention ||
    agent.status === "waiting_approval" ||
    agent.status === "error"
  );
}

/** Semantic CSS variables already defined for both light and dark appearances in index.css. */
const TINT_VARS = [
  "--viz-trigger",
  "--viz-reasoning",
  "--viz-terminal",
  "--viz-file",
  "--viz-integration",
  "--viz-result",
] as const;

export function agentTintVar(agent: Pick<AgentSummary, "id" | "tint_index">): string {
  if (typeof agent.tint_index === "number" && Number.isFinite(agent.tint_index)) {
    const idx = Math.abs(Math.trunc(agent.tint_index)) % TINT_VARS.length;
    return TINT_VARS[idx];
  }
  let hash = 0;
  for (let i = 0; i < agent.id.length; i += 1) {
    hash = (hash * 31 + agent.id.charCodeAt(i)) | 0;
  }
  return TINT_VARS[Math.abs(hash) % TINT_VARS.length];
}

const DEFAULT_LOCAL_ENV = {
  tier: "local_workspace" as const,
  workspace_mode: "isolated_dir" as const,
  repo_path: null,
  network_policy: "default" as const,
  pinned_packages: [] as string[],
};

export const FALLBACK_STARTER_TEMPLATES: readonly StarterTemplate[] = [
  {
    id: "research-analyst",
    name: "Research analyst",
    description: "Gathers sources, compares evidence, and writes structured summaries.",
    is_team: false,
    team_role: "standalone",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: DEFAULT_LOCAL_ENV,
    instructions: "Gather sources, compare evidence, and produce concise structured briefs.",
    skills: [],
    suggested_prompt: "Research topics thoroughly, compare evidence, and write structured briefs.",
  },
  {
    id: "repo-maintainer",
    name: "Repository maintainer",
    description: "Inspects codebases, drafts fixes, and runs checks in a worktree.",
    is_team: false,
    team_role: "standalone",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: { ...DEFAULT_LOCAL_ENV, workspace_mode: "git_worktree" },
    instructions: "Inspect code changes, run verification tests, and draft focused fixes.",
    skills: [],
    suggested_prompt: "Monitor repository health, run verification tests, and draft focused fixes.",
  },
  {
    id: "ops-monitor",
    name: "Operations monitor",
    description: "Tracks logs, flags anomalies, and prepares incident notes.",
    is_team: false,
    team_role: "standalone",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: DEFAULT_LOCAL_ENV,
    instructions: "Inspect runtime health, flag anomalies, and summarize recovery steps.",
    skills: [],
    suggested_prompt: "Inspect operational status, flag anomalies, and summarize recovery steps.",
  },
  {
    id: "starter-team-3",
    name: "Starter team · 3 agents",
    description: "One coordinator hub paired with research and execution specialists.",
    is_team: true,
    team_role: "coordinator",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: DEFAULT_LOCAL_ENV,
    instructions: "Coordinate research and execution specialists on a shared objective.",
    skills: [],
    suggested_prompt: "Coordinate research and execution across a three-agent hub-and-spoke team.",
  },
];

// --- Durable Composer Draft Persistence ---

const DRAFT_PREFIX = "dodaios.agents.draft.";

export function readSessionDraft(sessionId: string | null | undefined): string {
  if (!sessionId) return "";
  try {
    return window.localStorage.getItem(`${DRAFT_PREFIX}${sessionId}`) ?? "";
  } catch {
    return "";
  }
}

export function writeSessionDraft(sessionId: string | null | undefined, text: string): void {
  if (!sessionId) return;
  try {
    if (!text) {
      window.localStorage.removeItem(`${DRAFT_PREFIX}${sessionId}`);
    } else {
      window.localStorage.setItem(`${DRAFT_PREFIX}${sessionId}`, text);
    }
  } catch {
    /* ignore storage restrictions in private or test environments */
  }
}

export function clearSessionDraft(sessionId: string | null | undefined): void {
  writeSessionDraft(sessionId, "");
}

// --- Event Stream Reduction for Tier 1 Chat & Tier 2 Live Trace ---

export interface TraceToolEntry {
  call_id: string;
  tool_name: string;
  step: number;
  arguments: Record<string, unknown>;
  ok: boolean | null;
  output: string | null;
  duration_ms: number | null;
  diff: string | null;
  created_at: string;
  seq: number;
}

export type ChatTimelineItem =
  | {
      kind: "user_message";
      id: string;
      seq: number;
      text: string;
      attachments: ArtifactEntry[];
      created_at: string;
    }
  | {
      kind: "assistant_message";
      id: string;
      seq: number;
      text: string;
      streaming: boolean;
      tokens: number;
      cost_usd: number;
      step_count: number;
      created_at: string;
    }
  | {
      kind: "tool_rollup";
      id: string;
      seq: number;
      steps: TraceToolEntry[];
      total_duration_ms: number;
      has_running: boolean;
      has_error: boolean;
      created_at: string;
    }
  | {
      kind: "session_error";
      id: string;
      seq: number;
      error: SessionErrorPayload;
      created_at: string;
    }
  | {
      kind: "system_notice";
      id: string;
      seq: number;
      text: string;
      is_steer: boolean;
      created_at: string;
    };

function strField(payload: Record<string, unknown>, key: string, fallback = ""): string {
  const val = payload[key];
  return typeof val === "string" ? val : fallback;
}

function numField(payload: Record<string, unknown>, key: string, fallback = 0): number {
  const val = payload[key];
  return typeof val === "number" && Number.isFinite(val) ? val : fallback;
}

function objField(payload: Record<string, unknown>, key: string): Record<string, unknown> {
  const val = payload[key];
  if (val && typeof val === "object" && !Array.isArray(val)) {
    return val as Record<string, unknown>;
  }
  return {};
}

function parseAttachments(raw: unknown): ArtifactEntry[] {
  if (!Array.isArray(raw)) return [];
  const out: ArtifactEntry[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    const name = typeof rec.name === "string" ? rec.name : "";
    if (!name) continue;
    out.push({
      name,
      rel_path: typeof rec.rel_path === "string" ? rec.rel_path : `uploads/${name}`,
      size: typeof rec.size === "number" ? rec.size : 0,
      sha256: typeof rec.sha256 === "string" ? rec.sha256 : "",
      bucket: "uploads",
    });
  }
  return out;
}

function recordToolCallEvent(
  ev: AgentEvent,
  toolMap: Map<string, TraceToolEntry>,
): TraceToolEntry {
  const p = ev.payload ?? {};
  const callId = strField(p, "call_id", `call-${ev.seq}`);
  const entry: TraceToolEntry = {
    call_id: callId,
    tool_name: strField(p, "tool_name", "tool"),
    step: numField(p, "step", 1),
    arguments: objField(p, "arguments"),
    ok: null,
    output: null,
    duration_ms: null,
    diff: null,
    created_at: ev.created_at,
    seq: ev.seq,
  };
  toolMap.set(callId, entry);
  return entry;
}

function applyToolResultEvent(
  ev: AgentEvent,
  toolMap: Map<string, TraceToolEntry>,
): { entry: TraceToolEntry; created: boolean } {
  const p = ev.payload ?? {};
  const callId = strField(p, "call_id", `call-${ev.seq}`);
  const existing = toolMap.get(callId);
  const duration = typeof p.duration_ms === "number" ? p.duration_ms : 0;
  const ok = typeof p.ok === "boolean" ? p.ok : true;
  const output = strField(p, "output");
  const diff = typeof p.diff === "string" && p.diff.length > 0 ? p.diff : null;
  if (existing) {
    existing.ok = ok;
    existing.output = output;
    existing.duration_ms = duration;
    existing.diff = diff;
    return { entry: existing, created: false };
  }
  const entry: TraceToolEntry = {
    call_id: callId,
    tool_name: strField(p, "tool_name", "tool"),
    step: numField(p, "step", 1),
    arguments: {},
    ok,
    output,
    duration_ms: duration,
    diff,
    created_at: ev.created_at,
    seq: ev.seq,
  };
  toolMap.set(callId, entry);
  return { entry, created: true };
}

export function buildChatTimeline(events: readonly AgentEvent[]): ChatTimelineItem[] {
  const sorted = [...events].sort((a, b) => a.seq - b.seq);
  const items: ChatTimelineItem[] = [];
  const toolMap = new Map<string, TraceToolEntry>();
  const streamingTurns = new Map<string, { index: number; text: string }>();
  let currentRollup: Extract<ChatTimelineItem, { kind: "tool_rollup" }> | null = null;

  const flushRollup = () => {
    currentRollup = null;
  };

  const appendToRollup = (ev: AgentEvent, entry: TraceToolEntry, hasRunning: boolean) => {
    if (!currentRollup) {
      currentRollup = {
        kind: "tool_rollup",
        id: `rollup-${ev.seq}`,
        seq: ev.seq,
        steps: [],
        total_duration_ms: 0,
        has_running: hasRunning,
        has_error: false,
        created_at: ev.created_at,
      };
      items.push(currentRollup);
    }
    currentRollup.steps.push(entry);
    currentRollup.has_running = currentRollup.steps.some((s) => s.ok === null);
  };

  for (const ev of sorted) {
    const p = ev.payload ?? {};
    if (ev.kind === "user_message") {
      flushRollup();
      items.push({
        kind: "user_message",
        id: `ev-${ev.seq}`,
        seq: ev.seq,
        text: strField(p, "text"),
        attachments: parseAttachments(p.attachments),
        created_at: ev.created_at,
      });
    } else if (ev.kind === "tool_call") {
      const entry = recordToolCallEvent(ev, toolMap);
      appendToRollup(ev, entry, true);
    } else if (ev.kind === "tool_result") {
      const { entry, created } = applyToolResultEvent(ev, toolMap);
      if (created) {
        appendToRollup(ev, entry, false);
      }
      for (const item of items) {
        if (item.kind === "tool_rollup") {
          item.total_duration_ms = item.steps.reduce((acc, s) => acc + (s.duration_ms ?? 0), 0);
          item.has_running = item.steps.some((s) => s.ok === null);
          item.has_error = item.steps.some((s) => s.ok === false);
        }
      }
    } else if (ev.kind === "assistant_delta") {
      flushRollup();
      const turnId = strField(p, "turn_id", "default");
      const delta = strField(p, "delta");
      const prev = streamingTurns.get(turnId);
      if (prev) {
        prev.text += delta;
        const target = items[prev.index];
        if (target && target.kind === "assistant_message") {
          target.text = prev.text;
        }
      } else {
        const idx = items.length;
        items.push({
          kind: "assistant_message",
          id: `turn-${turnId}-${ev.seq}`,
          seq: ev.seq,
          text: delta,
          streaming: true,
          tokens: 0,
          cost_usd: 0,
          step_count: 0,
          created_at: ev.created_at,
        });
        streamingTurns.set(turnId, { index: idx, text: delta });
      }
    } else if (ev.kind === "assistant_message") {
      flushRollup();
      const turnId = strField(p, "turn_id", "default");
      const text = strField(p, "text");
      const tokens = numField(p, "tokens", 0);
      const costUsd = numField(p, "cost_usd", 0);
      const stepCount = numField(p, "step_count", 0);
      const prev = streamingTurns.get(turnId);
      if (prev) {
        const target = items[prev.index];
        if (target && target.kind === "assistant_message") {
          target.text = text || prev.text;
          target.streaming = false;
          target.tokens = tokens;
          target.cost_usd = costUsd;
          target.step_count = stepCount;
          streamingTurns.delete(turnId);
          continue;
        }
      }
      items.push({
        kind: "assistant_message",
        id: `ev-${ev.seq}`,
        seq: ev.seq,
        text,
        streaming: false,
        tokens,
        cost_usd: costUsd,
        step_count: stepCount,
        created_at: ev.created_at,
      });
    } else if (ev.kind === "session_error") {
      flushRollup();
      const retryRaw = strField(p, "retry_status", "terminal");
      const retryStatus: RetryStatus =
        retryRaw === "retrying" || retryRaw === "exhausted" ? retryRaw : "terminal";
      items.push({
        kind: "session_error",
        id: `err-${ev.seq}`,
        seq: ev.seq,
        error: {
          code: strField(p, "code", "internal"),
          retry_status: retryStatus,
          message: strField(p, "message", "Session encountered an error."),
          recoverable: Boolean(p.recoverable),
        },
        created_at: ev.created_at,
      });
    } else if (ev.kind === "steer_queued") {
      items.push({
        kind: "system_notice",
        id: `steer-${ev.seq}`,
        seq: ev.seq,
        text: strField(p, "text"),
        is_steer: true,
        created_at: ev.created_at,
      });
    } else if (ev.kind === "system_notice") {
      const text = strField(p, "message") || strField(p, "text");
      if (text) {
        items.push({
          kind: "system_notice",
          id: `notice-${ev.seq}`,
          seq: ev.seq,
          text,
          is_steer: false,
          created_at: ev.created_at,
        });
      }
    }
  }

  return items;
}

export interface LiveTraceSummary {
  thinkingBlocks: Array<{ turn_id: string; text: string; created_at: string }>;
  toolCalls: TraceToolEntry[];
  steers: Array<{ seq: number; text: string; applied: boolean; created_at: string }>;
}

export function buildLiveTrace(events: readonly AgentEvent[]): LiveTraceSummary {
  const sorted = [...events].sort((a, b) => a.seq - b.seq);
  const thinkingMap = new Map<string, { turn_id: string; text: string; created_at: string }>();
  const toolMap = new Map<string, TraceToolEntry>();
  const toolCalls: TraceToolEntry[] = [];
  const steers: Array<{ seq: number; text: string; applied: boolean; created_at: string }> = [];

  for (const ev of sorted) {
    const p = ev.payload ?? {};
    if (ev.kind === "thinking_delta") {
      const turnId = strField(p, "turn_id", "default");
      const delta = strField(p, "delta");
      const prev = thinkingMap.get(turnId);
      if (prev) {
        prev.text += delta;
      } else {
        thinkingMap.set(turnId, { turn_id: turnId, text: delta, created_at: ev.created_at });
      }
    } else if (ev.kind === "tool_call") {
      toolCalls.push(recordToolCallEvent(ev, toolMap));
    } else if (ev.kind === "tool_result") {
      const { entry, created } = applyToolResultEvent(ev, toolMap);
      if (created) {
        toolCalls.push(entry);
      }
    } else if (ev.kind === "steer_queued") {
      steers.push({
        seq: ev.seq,
        text: strField(p, "text"),
        applied: Boolean(p.applied),
        created_at: ev.created_at,
      });
    }
  }

  return {
    thinkingBlocks: Array.from(thinkingMap.values()),
    toolCalls,
    steers,
  };
}

/** Merge pending approvals from session REST snapshot + unresolved `approval_requested` WS events. */
export function resolvePendingApprovals(
  snapshotApprovals: readonly AgentApproval[],
  events: readonly AgentEvent[],
): AgentApproval[] {
  const resolvedIds = new Set<string>();
  const fromEvents = new Map<string, AgentApproval>();

  for (const ev of events) {
    const p = ev.payload ?? {};
    if (ev.kind === "approval_resolved") {
      const id = strField(p, "approval_id");
      if (id) resolvedIds.add(id);
    } else if (ev.kind === "approval_requested") {
      const id = strField(p, "approval_id");
      if (!id) continue;
      fromEvents.set(id, {
        id,
        session_id: ev.session_id,
        agent_id: "",
        tool_name: strField(p, "tool_name", "tool"),
        summary: strField(p, "summary", "Approve tool execution"),
        target: strField(p, "target"),
        arguments: objField(p, "arguments"),
        risk_tier: p.risk_tier === "confirm" ? "confirm" : "ask",
        status: "pending",
        decision: null,
        rule_saved: null,
        created_at_ms: typeof p.created_at_ms === "number" ? p.created_at_ms : Date.now(),
        created_at: ev.created_at,
        resolved_at: null,
      });
    }
  }

  const merged = new Map<string, AgentApproval>();
  for (const apr of snapshotApprovals) {
    if (!resolvedIds.has(apr.id) && apr.status === "pending") {
      merged.set(apr.id, apr);
    }
  }
  for (const [id, apr] of fromEvents.entries()) {
    if (!resolvedIds.has(id) && !merged.has(id)) {
      merged.set(id, apr);
    }
  }
  return Array.from(merged.values());
}

// --- Line-by-Line Instruction Diff for Immutable Agent Versions ---

export interface DiffLine {
  kind: "context" | "add" | "del";
  text: string;
}

export function computeLineDiff(beforeText: string, afterText: string): DiffLine[] {
  const a = beforeText.split(/\r?\n/);
  const b = afterText.split(/\r?\n/);
  const m = a.length;
  const n = b.length;

  if (m * n > 160_000) {
    return [
      ...a.map((text): DiffLine => ({ kind: "del", text })),
      ...b.map((text): DiffLine => ({ kind: "add", text })),
    ];
  }

  const dp: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0));
  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }

  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      out.push({ kind: "context", text: a[i] });
      i += 1;
      j += 1;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      out.push({ kind: "del", text: a[i] });
      i += 1;
    } else {
      out.push({ kind: "add", text: b[j] });
      j += 1;
    }
  }
  while (i < m) {
    out.push({ kind: "del", text: a[i] });
    i += 1;
  }
  while (j < n) {
    out.push({ kind: "add", text: b[j] });
    j += 1;
  }
  return out;
}
