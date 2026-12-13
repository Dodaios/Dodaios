import { isDiffTool, toolDiff } from "@/components/agentchat/toolDiff";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";

import { isOpaqueDocument } from "./outputTitle";

export type AgentState = "idle" | "working" | "question" | "delivered" | "failed" | "stopped";
export type OutputKind = "change" | "check" | "document" | "image" | "model" | "page";

export interface AlpineAgent {
  id: string;
  sessionId: string;
  name: string;
  title: string;
  state: AgentState;
  updatedMs: number;
  turnId?: string;
  turnStartedMs?: number;
}
export interface AlpineOutput {
  id: string;
  projectId: string;
  agentId: string;
  sessionId: string;
  turnId: string;
  name: string;
  path: string;
  kind: OutputKind;
  version: string;
  atMs: number;
  url: string;
  body: string;
  passed?: boolean | null;
  /** True when the transcript's diff renderer shortened the displayed change. */
  truncated?: boolean;
}
export interface AlpineLink { id: string; from: string; to: string }
export interface AlpineProject {
  id: string;
  name: string;
  agents: AlpineAgent[];
  outputs: AlpineOutput[];
  links: AlpineLink[];
  updatedMs: number;
}

const key = (...parts: (string | number)[]) => JSON.stringify(parts);
const string = (value: unknown) => typeof value === "string" ? value : "";

export function stateOf(session: AgentChatSession): AgentState {
  if (session.pending_approvals?.length || session.pending_questions?.length ||
      (session.needs && ["plan", "credential", "question", "reply"].includes(session.needs))) return "question";
  if (session.running) return "working";
  if (session.outcome === "error" || session.needs === "failed") return "failed";
  if (session.outcome === "cancelled") return "stopped";
  return session.outcome === "done" ? "delivered" : "idle";
}

function toolText(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(toolText).filter(Boolean).join("\n");
  if (value && typeof value === "object") {
    const item = value as Record<string, unknown>;
    return toolText(item.text ?? item.output ?? item.stdout ?? item.content);
  }
  return "";
}

function commandOf(input: unknown): string {
  if (typeof input === "string") return input;
  if (!input || typeof input !== "object") return "";
  const args = input as Record<string, unknown>;
  return toolText(args.command ?? args.cmd);
}

const checkCommand = /(?:^|&&\s*|;\s*|\n\s*)(?:(?:python(?:3)?\s+-m|npx|uv\s+run)\s+)?(?:pytest|vitest|jest|ruff|mypy|tsc|cargo\s+(?:test|check)|go\s+test|(?:npm|yarn|pnpm)\s+(?:run\s+)?(?:test|lint|build)|python(?:3)?\s+\S*run_gates\.py)(?:\s|$)/i;
const archive = /!?\[([^\]\n]*)\]\((\/api\/outputs\/chat-media-([a-f0-9]{24})\/files\/tasks\/chat\/artifacts\/files\/media\.(png|jpe?g|gif|webp|avif|html?)\/download\?disposition=inline)(?:#[^\s)]*)?\)/gi;
function checkVerdict(text: string, failed: boolean): boolean | null {
  if (failed || /\b[1-9]\d*\s+(?:failed|errors?)\b/i.test(text) || /^\s*FAIL(?:ED)?\s+\S+/m.test(text)) return false;
  return /(?:\b[1-9]\d*\s+(?:passed|passing)\b|\bAll checks passed\b|\bno issues found\b)/i.test(text) ? true : null;
}

export function mainAgent(session: AgentChatSession): AlpineAgent {
  return { id: session.session_id, sessionId: session.session_id, name: session.cli_title || session.title || session.code || session.session_id,
    title: session.model || session.provider, state: stateOf(session), updatedMs: session.updated_ms };
}

/** Fold only user-visible events. A turn, actor and call must agree before a result can be attributed. */
export function foldSession(projectId: string, session: AgentChatSession, events: AgentChatEvent[]) {
  const agent = mainAgent(session);
  const children = new Map<string, AlpineAgent>();
  const links = new Map<string, AlpineLink>();
  const outputs = new Map<string, AlpineOutput>();
  const calls = new Map<string, AgentChatEvent>();
  const resolvedCalls = new Set<string>();
  const lastText = new Map<string, AgentChatEvent>();
  const completed = new Set<string>();
  const seen = new Set<number>();
  const turnStarts = new Set<string>();
  const childTurns = new Map<string,string>();
  const sid = session.session_id;
  const sourceUrl = "/api/agent-chat/sessions/" + encodeURIComponent(sid);
  function put(event: AgentChatEvent, owner: string, kind: OutputKind, name: string, path: string, body: string, more: Partial<AlpineOutput> = {}) {
    const turnId = string(event.payload.turn_id);
    const id = key(sid, turnId, event.seq, kind, path);
    outputs.set(id, { id, projectId, sessionId: sid, agentId: owner, turnId, kind, name, path,
      version: String(event.seq), atMs: event.ts_ms, url: sourceUrl, body, ...more });
  }
  for (const event of [...events].sort((a, b) => a.seq - b.seq)) {
    if (!Number.isSafeInteger(event.seq) || event.seq <= (session.cleared_seq ?? 0) || seen.has(event.seq)) continue;
    seen.add(event.seq);
    const p = event.payload;
    const turn = string(p.turn_id);
    if (!turn) continue;
    const child = string(p.agent_id);
    const owner = child ? key(sid, turn, child) : sid;
    if (event.kind === "turn_started" && !child && !turnStarts.has(turn)) {
      turnStarts.add(turn);
      agent.turnId = turn;
      agent.turnStartedMs = event.ts_ms;
      if (!session.running && agent.state !== "question") agent.state = "stopped";
    }
    if (!turnStarts.has(turn)) continue;
    if (event.kind === "subagent_started" && child) {
      childTurns.set(owner, turn);
      children.set(owner, {id: owner, sessionId: sid, name: string(p.agent_type) || child, title: string(p.description), state: "working", updatedMs: event.ts_ms});
      links.set(owner, { id: owner, from: sid, to: owner });
    } else if (event.kind === "subagent_finished" && children.has(owner)) {
      const row = children.get(owner)!;
      const status = string(p.status);
      row.state = status === "done" ? "delivered" : status === "failed" ? "failed" : "stopped";
      row.updatedMs = event.ts_ms;
    } else if (child && !children.has(owner)) {
      continue;
    } else if (event.kind === "tool_call" && p.call_id) {
      const callKey = key(turn, child, string(p.call_id));
      if (!resolvedCalls.has(callKey)) calls.set(callKey, event);
    } else if (event.kind === "tool_result" && p.call_id) {
      const callKey = key(turn, child, string(p.call_id));
      const call = calls.get(callKey);
      if (!call) continue;
      calls.delete(callKey);
      resolvedCalls.add(callKey);
      const tool = string(call.payload.name);
      const input = call.payload.input;
      if (tool.replace(/^collaboration\./, "") === "send_message" && !p.is_error && input && typeof input === "object") {
        const args = input as Record<string,unknown>;
        const body = string(args.message);
        const recipient = string(args.target);
        if (body && recipient) put(event,owner,"document",body.split(/\r?\n/,1)[0].slice(0,100),recipient,body);
      } else if (isDiffTool(tool) && !p.is_error) {
        const files = toolDiff(tool, input, p.output) ?? [];
        for (const file of files) {
          if (!file.path) continue;
          const body = file.lines.map(line => ({add: "+", del: "-", ctx: " ", gap: "…"}[line.kind]) + line.text).join("\n");
          put(event, owner, "change", file.path.split(/[\\/]/).pop() || file.path, file.path, body, { truncated: file.truncated > 0 });
        }
      } else {
        const command = commandOf(input);
        if (!checkCommand.test(command)) continue;
        const body = toolText(p.output);
        put(event, owner, "check", command, "", body, { passed: checkVerdict(body, p.is_error === true) });
      }
    } else if (event.kind === "assistant_text" && string(p.text).trim()) {
      const text = string(p.text);
      for (const match of text.replace(/```[\s\S]*?(?:```|$)/g, "").matchAll(archive)) {
        const [,label,url,digest,ext] = match;
        const kind = /^htm/i.test(ext) ? "page" : "image";
        put(event,owner,kind,label || ("media." + ext),url,"",{url, version:digest});
      }
      if (!child && !p.media_only) lastText.set(turn, event);
    } else if (event.kind === "turn_finished" && !child && !completed.has(turn)) {
      completed.add(turn);
      if (turn === agent.turnId && !session.running && agent.state !== "question") {
        agent.state = p.status === "done" ? "delivered" : p.status === "error" ? "failed" : "stopped";
      }
      if (p.status === "done") {
        const answer = lastText.get(turn);
        if (answer) {
          const body = string(answer.payload.text);
          put(answer, owner, "document", body.trim().split(/\r?\n/, 1)[0].slice(0, 100), "", body);
        }
      }
      for (const row of children.values()) {
        if (row.state === "working" && childTurns.get(row.id) === turn) row.state = "stopped";
      }
    }
  }
  // An unclosed child on a thread which is no longer running has no evidence of ongoing work.
  if (!session.running) for (const row of children.values()) if (row.state === "working") row.state = "stopped";
  return { agents: [agent, ...children.values()], links: [...links.values()], outputs: [...outputs.values()] };
}

/** Project milestones follow open orders, otherwise the most recently active thread. */
export function stageForProject(project?: AlpineProject): "planned" | "active" | "review" | "complete" {
  if (!project) return "planned";
  const parents = project.agents.filter(agent => agent.id === agent.sessionId);
  const active = parents.filter(agent => agent.state === "working" || agent.state === "question");
  const orders = active.length ? active : parents.slice().sort((a,b) => b.updatedMs - a.updatedMs).slice(0,1);
  let delivered = false;
  for (const order of orders) {
    if (order.state === "question" || order.state === "failed") return "review";
    const outputs = project.outputs.filter(output => output.sessionId === order.id &&
      (output.agentId === order.id ? output.turnId === order.turnId : output.atMs >= (order.turnStartedMs ?? Infinity)));
    const checks = new Map<string,AlpineOutput>();
    for (const output of outputs) {
      if (output.kind !== "check" || output.passed == null) continue;
      const current = checks.get(output.name);
      if (!current || output.atMs > current.atMs || (output.atMs === current.atMs && Number(output.version) > Number(current.version))) {
        checks.set(output.name,output);
      }
    }
    if ([...checks.values()].some(check => check.passed === false)) return "review";
    if (order.state === "delivered" && outputs.some(output => output.kind !== "check" && !isOpaqueDocument(output))) delivered = true;
  }
  if (active.length) return "active";
  return delivered ? "complete" : "planned";
}
