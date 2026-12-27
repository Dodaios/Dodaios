import { EMPTY_TIMELINE, reduceEvents, type SubagentState, type SubagentStatus, type TextBlock, type TimelineItem, type ToolBlock, type TurnBlock, type TurnItem, type TurnStatus, type UserItem } from "@/components/agentchat/reduce";
import type { AgentChatEvent } from "@/lib/agentChatApi";

/**
 * The sub-agents of a thread, read the same way for every coding agent.
 *
 * Claude Code and Codex report their sub-agents (`subagent_*` events): those
 * carry a life — started, working, finished — and, for Claude Code, the
 * sub-agent's whole conversation. Every other CLI is read from its spawn
 * call alone: the task it was given (the call's input) and its answer (the
 * call's result). Either way a sub-agent is one entry here, keyed by the call
 * that spawned it, so the thread can count, list and open them.
 */

/** Tool names that spawn a sub-agent across all coding CLIs and ACP runtimes. */
const SPAWN_TOOLS = new Set([
  "task", "agent", "spawn_agent", "spawnagent", "subagent", "sub_agent", "spawn_subagent",
  "invoke_subagent", "create_subagent", "call_subagent", "run_subagent", "subagent_task",
  "launch_agent", "dispatch_agent", "run_agent", "create_agent", "delegate_task",
  "delegate_to_agent", "delegate", "sessions_spawn", "spawn_worker", "agent_task",
  "subtask", "spawn_teammate", "team_spawn", "swarm", "workflow", "run_workflow",
]);

export function isSpawnTool(name: string): boolean {
  const withoutMcp = name.split("__").pop() ?? name;
  const bare = (withoutMcp.split(":").pop() ?? withoutMcp).trim();
  if (!bare) return false;
  const snake = bare
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/-/g, "_")
    .toLowerCase()
    .replace(/_tool_call$/, "");
  return SPAWN_TOOLS.has(snake);
}

/** True when this call spawned a sub-agent — reported, or read off its tool name. */
export function isSubagentCall(block: ToolBlock): boolean {
  if (block.subagent) return true;
  if (!isSpawnTool(block.name)) return false;
  const bare = (block.name.split("__").pop() ?? block.name).split(":").pop()?.trim().toLowerCase() ?? "";
  if (bare === "swarm") {
    const input = record(block.input);
    const action = text(input.action).toLowerCase();
    return action === "" || action === "add";
  }
  return true;
}

/** One sub-agent as the thread shows it. */
export interface SubagentEntry {
  /** The spawning call's id — the key everything opens a sub-agent by. */
  id: string;
  turnId: string;
  /** 0 for the main agent's own sub-agents, 1 for theirs, … */
  depth: number;
  /** The sub-agent that spawned this one; null for the main agent's. */
  parentId: string | null;
  title: string;
  agentType: string;
  /** Workflow phase, Agent Team name, or /swarm title; "" when ungrouped. */
  group: string;
  /** Workspace isolation mode (`worktree` | `share` | `branch`), when isolated. */
  isolation: string;
  /** CLI task id (Claude Code / GLM workflows), when reported. */
  taskId: string;
  /** The model it runs on, readable ("Haiku 5.5"); "" when the CLI does not say. */
  model: string;
  prompt: string;
  /** True when the model runtime encrypted the delegated prompt so no plain text exists locally. */
  promptEncrypted?: boolean;
  status: SubagentStatus;
  summary: string;
  activity: string;
  lastTool: string;
  tokens: number | null;
  toolUses: number | null;
  durationMs: number | null;
  startedMs: number;
  finishedMs: number | null;
  background: boolean;
  /** An approval or a question inside it waits for the person. */
  waiting: boolean;
  /** Its conversation; empty when the CLI only reported its task and answer. */
  blocks: TurnBlock[];
  /** The CLI streamed its conversation (not only its task and answer). */
  streamed: boolean;
  block: ToolBlock;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

/** Case-insensitive field lookup across CLI tool-input conventions (e.g. `Role`, `TypeName`, `Prompt`). */
function pick(input: Record<string, unknown>, ...keys: string[]): string {
  for (const key of keys) {
    const direct = text(input[key]);
    if (direct) return direct;
  }
  const lowered = new Map<string, string>();
  for (const [k, v] of Object.entries(input)) {
    const val = text(v);
    if (val) lowered.set(k.toLowerCase(), val);
  }
  for (const key of keys) {
    const found = lowered.get(key.toLowerCase());
    if (found) return found;
  }
  return "";
}

/** The receipt a background spawn returns at once — never the agent's answer. */
export function isLaunchReceipt(output: string | null): boolean {
  if (!output) return false;
  const trimmed = output.trim();
  return /^(Async agent launched|agentId:)/i.test(trimmed)
    || /Created the following subagent:\s*\{[\s\S]*?"conversationId"/i.test(trimmed)
    || /(?:Subagent started in background|moved to the background)[\s\S]*?subagent_id:/i.test(trimmed)
    || (/(?:^|\n)\s*agent_id:\s*[\w.-]+/i.test(trimmed) && /(?:^|\n)\s*status:\s*(?:running|started|queued)\b/i.test(trimmed));
}

const ALIASES: Record<string, string> = { haiku: "Haiku", sonnet: "Sonnet", opus: "Opus", fable: "Fable", inherit: "" };

/**
 * A model id the way a person reads it: "claude-haiku-5-5" → "Haiku 5.5",
 * "sonnet" → "Sonnet". Other vendors' ids already read well and stay as given.
 */
export function modelName(raw: string): string {
  const id = raw.trim();
  if (!id) return "";
  const lower = id.toLowerCase();
  if (lower in ALIASES) return ALIASES[lower];
  if (!lower.startsWith("claude-")) return id;
  const parts = lower.slice("claude-".length).split(/[-_]/).filter((part) => !/^\d{8}$/.test(part) && part !== "latest");
  const words = parts.filter((part) => !/^\d+$/.test(part)).map((word) => word[0].toUpperCase() + word.slice(1));
  const version = parts.filter((part) => /^\d+$/.test(part)).join(".");
  return [...words, version].filter(Boolean).join(" ") || id;
}

function firstLine(value: string, max = 80): string {
  const line = value.split(/\r?\n/).find((part) => part.trim())?.trim() ?? "";
  return line.length > max ? `${line.slice(0, max - 1).trimEnd()}…` : line;
}

function waitsForPerson(blocks: TurnBlock[]): boolean {
  return blocks.some((b) => b.kind === "tool" && (
    (b.approval !== null && b.approval.decision === null)
    || (b.question !== undefined && !b.question.closed)
    || (b.credential !== undefined && b.credential.status === null)
  ));
}

/** Only delegated input fields are safe to show. A title, result or parent chat is not the task. */
function taskPrompt(input: Record<string, unknown>): string {
  const direct = pick(input, "prompt", "brief", "message", "task", "instructions", "goal", "objective", "input");
  if (direct) return direct;
  // Some runners represent a task as a sequence of typed content parts.
  const lowered = new Map(Object.entries(input).map(([key, value]) => [key.trim().toLowerCase(), value]));
  for (const key of ["prompt", "message", "items"]) {
    const parts = lowered.get(key);
    if (!Array.isArray(parts)) continue;
    const value = parts.map((part) => {
      const row = record(part);
      return (row.type === "text" || row.type === "input_text") && typeof row.text === "string" ? row.text : null;
    }).filter((part) => part !== null).join("\n").trim();
    if (value) return value;
  }
  return "";
}

/** A sub-agent read from a spawn call the CLI did not report on. */
function derived(block: ToolBlock, turnStatus: TurnStatus): SubagentState {
  const input = record(block.input);
  const prompt = taskPrompt(input);
  const description = pick(input, "description", "title", "name", "role", "label", "summary");
  const rawType = pick(input, "subagent_type", "agent_type", "profile", "typename", "type_name", "agent", "role");
  const agentType = rawType === description && !pick(input, "subagent_type", "agent_type", "profile", "typename", "type_name", "agent") ? "" : rawType;
  const output = block.output;
  const status: SubagentStatus = output !== null && !isLaunchReceipt(output)
    ? block.isError ? "failed" : "done"
    : turnStatus === "running" ? "running" : "stopped";
  return {
    description,
    agentType,
    model: pick(input, "model", "model_id", "modelid"),
    prompt,
    background: Boolean(input.run_in_background || input.background || isLaunchReceipt(output)),
    threadId: "",
    group: pick(input, "group", "team_name", "team", "phase", "workflow_name", "workflow_id"),
    isolation: pick(input, "isolation", "workspace").replace(/^inherit$/i, ""),
    status,
    summary: status === "running" || isLaunchReceipt(output) ? "" : output ?? "",
    activity: "",
    lastTool: "",
    tokens: null,
    toolUses: null,
    durationMs: block.durationMs,
    startedMs: block.startedMs,
    finishedMs: block.durationMs !== null ? block.startedMs + block.durationMs : null,
    blocks: [],
  };
}

function entryOf(block: ToolBlock, turn: TurnItem, depth: number, parentId: string | null): SubagentEntry {
  const sub = block.subagent ?? derived(block, turn.status);
  const input = record(block.input);
  const prompt = text(sub.prompt) || taskPrompt(input);
  const title = sub.description || pick(input, "description", "title", "name", "role") || firstLine(prompt) || sub.agentType || "Sub-agent";
  const rawIsolation = sub.isolation || pick(input, "isolation", "workspace");
  return {
    id: block.callId,
    turnId: turn.id,
    depth,
    parentId,
    title,
    agentType: sub.agentType || pick(input, "subagent_type", "agent_type", "profile", "typename", "type_name"),
    group: sub.group || pick(input, "group", "team_name", "team", "phase", "workflow_name", "workflow_id"),
    isolation: rawIsolation.toLowerCase() === "inherit" ? "" : rawIsolation,
    taskId: sub.taskId || "",
    model: modelName(sub.model || pick(input, "model", "model_id")),
    prompt,
    promptEncrypted: !prompt && Boolean(sub.promptEncrypted),
    status: sub.status,
    summary: sub.summary,
    activity: sub.activity,
    lastTool: sub.lastTool || "",
    tokens: sub.tokens,
    toolUses: sub.toolUses ?? (sub.blocks.length ? sub.blocks.filter((b) => b.kind === "tool").length : null),
    durationMs: sub.durationMs,
    startedMs: sub.startedMs,
    finishedMs: sub.finishedMs,
    background: sub.background,
    waiting: sub.status === "running" && (block.approval?.decision === null || waitsForPerson(sub.blocks)),
    blocks: sub.blocks,
    streamed: sub.blocks.length > 0,
    block,
  };
}

function walk(blocks: TurnBlock[], turn: TurnItem, depth: number, parentId: string | null, out: SubagentEntry[]): void {
  for (const block of blocks) {
    if (block.kind !== "tool" || !isSubagentCall(block)) continue;
    const entry = entryOf(block, turn, depth, parentId);
    out.push(entry);
    walk(entry.blocks, turn, depth + 1, entry.id, out);
  }
}

/** Every sub-agent of a thread, in the order they were spawned, nested ones after their parent. */
export function listSubagents(items: readonly TimelineItem[]): SubagentEntry[] {
  const out: SubagentEntry[] = [];
  for (const item of items) if (item.type === "turn") walk(item.blocks, item, 0, null, out);
  return out;
}

/** The sub-agent a call spawned, read for the turn it ran in. */
export function subagentEntry(block: ToolBlock, turn: TurnItem): SubagentEntry {
  return entryOf(block, turn, 0, null);
}

/** The chain from the main agent's sub-agent down to `id`; empty when it is unknown. */
export function subagentPath(entries: readonly SubagentEntry[], id: string): SubagentEntry[] {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const path: SubagentEntry[] = [];
  let at = byId.get(id);
  const visited = new Set<string>();
  while (at && !visited.has(at.id)) {
    visited.add(at.id);
    path.unshift(at);
    at = at.parentId ? byId.get(at.parentId) : undefined;
  }
  return path;
}

/** How many are still working, and how many in all. */
export function subagentCounts(entries: readonly SubagentEntry[]): { total: number; running: number; failed: number; waiting: number } {
  return {
    total: entries.length,
    running: entries.filter((entry) => entry.status === "running").length,
    failed: entries.filter((entry) => entry.status === "failed").length,
    waiting: entries.filter((entry) => entry.waiting).length,
  };
}

const TURN_STATUS: Record<SubagentStatus, TurnStatus> = { running: "running", done: "done", failed: "error", stopped: "cancelled" };

/**
 * A sub-agent's conversation as a turn, so the thread draws it exactly like
 * the main agent's work: its steps, thoughts and answer. Where the steps do
 * not end in the answer (a CLI that only reported the answer, or one that
 * streamed the steps and handed the final report back separately), the
 * reported answer closes the turn.
 */
export function subagentTurn(entry: SubagentEntry): TurnItem {
  const running = entry.status === "running";
  const endsInText = entry.blocks.length > 0 && entry.blocks[entry.blocks.length - 1].kind === "text";
  // File-backed summaries include the last real assistant message. Show
  // that while the first detailed read is pending, keeping the turn live.
  // Its own streamed blocks replace the preview without duplicating text.
  const preview = running && !!entry.block.subagent?.threadId && entry.blocks.length === 0;
  const answer: TextBlock[] = (!running || preview) && !endsInText && entry.summary.trim()
    ? [{ kind: "text", id: `answer:${entry.id}`, text: entry.summary }]
    : [];
  return {
    type: "turn",
    id: `agent:${entry.id}`,
    provider: "",
    model: entry.model,
    effort: "",
    runner: "",
    status: TURN_STATUS[entry.status],
    blocks: [...entry.blocks, ...answer],
    startedMs: entry.startedMs,
    durationMs: running ? null : entry.durationMs ?? (entry.finishedMs !== null ? Math.max(0, entry.finishedMs - entry.startedMs) : null),
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: entry.status === "failed" ? firstLine(entry.summary, 300) || null : null,
  };
}

/**
 * A sub-agent's conversation as a normal thread timeline: the task prompt as
 * a user message (when present) followed by the sub-agent's turn.
 */
export function subagentTimeline(entry: SubagentEntry, awaitingHistory = false): TimelineItem[] {
  const prompt = entry.prompt.trim();
  const items: TimelineItem[] = [];
  if (prompt) {
    const user: UserItem = {
      type: "user",
      id: `prompt:${entry.id}`,
      text: prompt,
      attachments: [],
      tsMs: entry.startedMs,
    };
    items.push(user);
  }
  // A file read that is pending or unavailable says nothing about whether
  // a completed agent produced an answer. Keep any known output and task.
  if (!awaitingHistory || entry.blocks.length || entry.summary.trim()) {
    items.push(subagentTurn(entry));
  }
  return items;
}

/** "23.4k tokens" — a count the way a dense line says it. */
export function shortCount(value: number): string {
  if (value < 1000) return String(value);
  if (value < 100_000) return `${(value / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  if (value < 1_000_000) return `${Math.round(value / 1000)}k`;
  return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
}

/** A sub-agent the CLI filed on its own (Claude/GLM, Codex, Antigravity, OpenCode, Grok, Kimi), from `/sessions/{id}/subagents`. */
export interface DiscoveredAgent {
  thread_id: string;
  parent_thread_id: string;
  nickname: string;
  role: string;
  path: string;
  prompt?: string;
  prompt_encrypted?: boolean;
  model?: string;
  runner?: string;
  started_ms: number;
  updated_ms: number;
  status: string;
  summary: string;
  events: AgentChatEvent[];
  group?: string;
  tokens?: number;
  tool_uses?: number;
  duration_ms?: number;
}

/** The sub-agents a thread's CLI filed on its own; empty for a CLI that streams them. */
export async function fetchDiscoveredAgents(
  sessionId: string, signal?: AbortSignal, selection?: "summary" | { threadId: string } | { known: string[] },
): Promise<DiscoveredAgent[]> {
  const suffix = !selection ? "" : selection === "summary" ? "?summary=true"
    : "known" in selection ? `?summary=true&known=${encodeURIComponent(selection.known.join(","))}`
    : `?thread_id=${encodeURIComponent(selection.threadId)}`;
  const res = await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/subagents${suffix}`, { signal });
  if (!res.ok) throw new Error(`sub-agents unavailable (${res.status})`);
  const body = (await res.json()) as { agents?: DiscoveredAgent[] };
  return Array.isArray(body.agents) ? body.agents : [];
}

function discoveredStatus(raw: string): SubagentStatus {
  return raw === "done" || raw === "failed" || raw === "stopped" ? raw : "running";
}

/** "/root/grok_research" → "grok research": the task name Codex gave the agent. */
function pathTitle(path: string): string {
  const tail = path.split("/").filter(Boolean).pop() ?? "";
  return tail.replace(/[_-]+/g, " ").trim();
}

/** A discovered agent's own steps, folded by the same reducer as the thread. */
function discoveredBlocks(agent: DiscoveredAgent): TurnBlock[] {
  if (!agent.events?.length) return [];
  const previous = reduced.get(agent.events);
  if (previous) return previous;
  const scratch = "discovered";
  const events: AgentChatEvent[] = [
    { seq: 0, ts_ms: agent.started_ms, kind: "turn_started", payload: { turn_id: scratch } } as AgentChatEvent,
    ...agent.events.map((event) => ({ ...event, seq: 0, payload: { ...event.payload, turn_id: scratch } })),
  ];
  const turn = reduceEvents(EMPTY_TIMELINE, events).items.find((item): item is TurnItem => item.type === "turn");
  const blocks = turn?.blocks ?? [];
  reduced.set(agent.events, blocks);
  return blocks;
}

// Re-use the same immutable transcript when its parent streams another token.
const reduced = new WeakMap<AgentChatEvent[], TurnBlock[]>();

/** Attach a transcript only while its owner is on screen. Keep nested agents
 * and live approvals even when the file only contains the agent's own steps. */
export function withTranscript(entry: SubagentEntry | null, full?: DiscoveredAgent | null): SubagentEntry | null {
  const ownerId = entry?.block.subagent?.threadId || entry?.taskId || "";
  if (!entry || !full || !full.thread_id || ownerId !== full.thread_id) return entry;
  const history = discoveredBlocks(full);
  const extras = entry.blocks.filter((block) => block.kind === "tool" && (block.subagent || block.approval || block.question || block.credential));
  const known = new Set(extras.map((block) => block.kind === "tool" ? block.callId : ""));
  const blocks = history.length >= entry.blocks.length - extras.length && history.length
    ? [...history.filter((block) => block.kind !== "tool" || !known.has(block.callId)), ...extras]
    : entry.blocks;
  const prompt = entry.prompt || text(full.prompt);
  return {
    ...entry, blocks,
    prompt,
    promptEncrypted: !prompt && Boolean(entry.promptEncrypted || full.prompt_encrypted),
    model: entry.model || modelName(full.model ?? ""),
    group: entry.group || full.group || "",
    summary: entry.summary || full.summary,
    streamed: blocks.length > 0,
    tokens: entry.tokens ?? (full.tokens || null),
    toolUses: entry.toolUses ?? (full.tool_uses || blocks.filter((block) => block.kind === "tool").length || null),
    durationMs: entry.durationMs ?? (full.duration_ms || null),
    finishedMs: entry.finishedMs ?? (entry.status === "running" ? null : full.updated_ms),
  };
}

function matchesDiscovered(block: ToolBlock, threadId: string): boolean {
  if (!block.subagent) return false;
  return block.subagent.threadId === threadId
    || block.subagent.taskId === threadId
    || block.callId === threadId;
}

function findThread(blocks: TurnBlock[], threadId: string): boolean {
  return blocks.some((b) => b.kind === "tool" && (matchesDiscovered(b, threadId) || (b.subagent ? findThread(b.subagent.blocks, threadId) : false)));
}

/** `blocks` with `fn` applied to the spawn block of `threadId`, wherever it sits. */
function patchThread(blocks: TurnBlock[], threadId: string, fn: (b: ToolBlock) => ToolBlock): TurnBlock[] {
  let changed = false;
  const next = blocks.map((b) => {
    if (b.kind !== "tool" || !b.subagent) return b;
    if (matchesDiscovered(b, threadId)) { changed = true; return fn(b); }
    const inner = patchThread(b.subagent.blocks, threadId, fn);
    if (inner === b.subagent.blocks) return b;
    changed = true;
    return { ...b, subagent: { ...b.subagent, blocks: inner } };
  });
  return changed ? next : blocks;
}

/** Where a new card goes: before the first call made after it started, else before the closing answer. */
function insertAt(blocks: TurnBlock[], startedMs: number, finished: boolean): number {
  const later = blocks.findIndex((b) => b.kind === "tool" && b.startedMs > startedMs);
  if (later >= 0) return later;
  if (!finished) return blocks.length;
  let at = blocks.length;
  while (at > 0 && blocks[at - 1].kind === "text") at -= 1;
  return at;
}

/**
 * The thread with the sub-agents its CLI filed on its own folded in: a known
 * one (its spawn call named its thread) gains its steps and its end; an
 * unknown one gets a card of its own in the turn it ran in, or inside the
 * sub-agent that spawned it.
 */
export function mergeDiscovered(items: TimelineItem[], agents: readonly DiscoveredAgent[], rootThread: string): TimelineItem[] {
  if (!agents.length) return items;
  let next = items;
  for (const agent of agents) {
    const blocks = discoveredBlocks(agent);
    const status = discoveredStatus(agent.status);
    const turnIndex = next.findIndex((item) => item.type === "turn" && findThread(item.blocks, agent.thread_id));
    if (turnIndex >= 0) {
      const turn = next[turnIndex] as TurnItem;
      const patched = patchThread(turn.blocks, agent.thread_id, (b) => {
        const sub = b.subagent!;
        const prompt = text(sub.prompt) || taskPrompt(record(b.input)) || text(agent.prompt);
        return {
          ...b,
          subagent: {
            ...sub,
            threadId: sub.threadId || agent.thread_id,
            description: sub.description || pathTitle(agent.path) || agent.nickname,
            agentType: sub.agentType || (agent.role && agent.role !== "default" ? agent.role : ""),
            group: sub.group || agent.group || "",
            model: sub.model || agent.model || "",
            prompt,
            promptEncrypted: !prompt && Boolean(sub.promptEncrypted || agent.prompt_encrypted),
            blocks: blocks.length >= sub.blocks.length ? blocks : sub.blocks,
            summary: agent.summary || sub.summary,
            tokens: sub.tokens ?? (agent.tokens || null),
            toolUses: sub.toolUses ?? (agent.tool_uses || null),
            durationMs: sub.durationMs ?? (agent.duration_ms || null),
            status: (sub.status === "running" && status !== "running")
              || (sub.status === "stopped" && (status === "done" || status === "failed"))
              ? status : sub.status,
            finishedMs: sub.finishedMs ?? (status === "running" ? null : agent.updated_ms || null),
          },
        };
      });
      next = next.map((item, index) => (index === turnIndex ? { ...turn, blocks: patched } : item));
      continue;
    }
    const prefix = agent.runner ? agent.runner.replace(/-cli$/, "") : "codex";
    const pathName = pathTitle(agent.path);
    const description = pathName || agent.nickname;
    const agentType = agent.role && agent.role !== "default"
      ? agent.role
      : pathName ? agent.nickname : "";
    const spawn: ToolBlock = {
      kind: "tool", callId: `${prefix}:${agent.thread_id}`, name: "spawn_agent", input: null, output: null,
      isError: false, durationMs: null, approval: null, startedMs: agent.started_ms,
      subagent: {
        description, agentType, model: agent.model ?? "",
        group: agent.group ?? "",
        prompt: agent.prompt ?? "",
        promptEncrypted: !text(agent.prompt) && Boolean(agent.prompt_encrypted),
        background: true, threadId: agent.thread_id, status, summary: agent.summary,
        activity: "", lastTool: "",
        tokens: agent.tokens || null,
        toolUses: agent.tool_uses || null,
        durationMs: agent.duration_ms || null,
        startedMs: agent.started_ms, finishedMs: status === "running" ? null : agent.updated_ms || null, blocks,
      },
    };
    if (agent.parent_thread_id && agent.parent_thread_id !== rootThread) {
      const parentIndex = next.findIndex((item) => item.type === "turn" && findThread(item.blocks, agent.parent_thread_id));
      if (parentIndex < 0) continue;
      const turn = next[parentIndex] as TurnItem;
      const patched = patchThread(turn.blocks, agent.parent_thread_id, (b) => ({
        ...b,
        subagent: { ...b.subagent!, blocks: [...b.subagent!.blocks, spawn] },
      }));
      next = next.map((item, index) => (index === parentIndex ? { ...turn, blocks: patched } : item));
      continue;
    }
    let turnAt = -1;
    let firstTurn = -1;
    next.forEach((item, index) => {
      if (item.type !== "turn") return;
      if (firstTurn < 0) firstTurn = index;
      if (item.startedMs <= agent.started_ms + 5000) turnAt = index;
    });
    if (turnAt < 0) turnAt = firstTurn;
    if (turnAt < 0) continue;
    const turn = next[turnAt] as TurnItem;
    const running = turn.status === "running";
    // A turn that ended took its sub-agents with it.
    const placed = !running && status === "running"
      ? { ...spawn, subagent: { ...spawn.subagent!, status: "stopped" as const, finishedMs: agent.updated_ms || agent.started_ms } }
      : spawn;
    const at = insertAt(turn.blocks, agent.started_ms, !running);
    next = next.map((item, index) => (index === turnAt ? { ...turn, blocks: [...turn.blocks.slice(0, at), placed, ...turn.blocks.slice(at)] } : item));
  }
  return next;
}
