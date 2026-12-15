// REST client for the Agentic IDE's debugger (`/api/agentic-ide/debug`).
// Same-origin fetch with `no-store`: a cached reading of a running program is a lie.

import { fill, translate } from "@/i18n";

export interface DebugVariable {
  name: string;
  type: string;
  value: string;
  /** "data", "function", "class" or "module". */
  kind: string;
  /** Not 0: the variable has children, read with {@link expandDebugVariable}. */
  ref: number;
}

export interface DebugScope {
  /** "local", "module", "closure" or "block"; the UI translates it. */
  name: string;
  /** Variables left out because the scope holds more than the limit. */
  more: number;
  variables: DebugVariable[];
}

export interface DebugFrame {
  id: number;
  name: string;
  /** The editor's path: relative to the workspace, absolute outside it. */
  path: string;
  line: number;
  scopes: DebugScope[];
}

export type DebugPauseReason = "breakpoint" | "exception" | "step" | "pause";

export interface DebugPause {
  /** Counts the session's pauses: two stops on the same line differ in it. */
  seq: number;
  reason: DebugPauseReason | string;
  thread: string;
  exception: { type: string; message: string } | null;
  more_frames: number;
  frames: DebugFrame[];
}

export interface DebugBreakpoint {
  path: string;
  line: number;
  condition: string;
  /** Absent or null until the runtime answered; false when it could not place it. */
  verified?: boolean | null;
  message?: string;
}

export type DebugStatus = "starting" | "running" | "paused" | "exited";

export interface DebugSession {
  id: string;
  workspace_id: string;
  language: string;
  label: string;
  args: string[];
  module: boolean;
  status: DebugStatus;
  runtime: string;
  exit_code: number | null;
  /** The person ended it with Stop; the exit code is then the system's, not the program's. */
  stopped: boolean;
  error: string;
  started_at: number;
  pause: DebugPause | null;
  breakpoints: DebugBreakpoint[];
  output: { stream: string; text: string }[];
  output_dropped: number;
}

export type DebugAction = "continue" | "next" | "step" | "out" | "pause";

/** What part of a paused session travels to the agent. */
export type DebugSelection =
  | { kind: "session" }
  | { kind: "scope"; frame: number; scope: number }
  | { kind: "variable"; frame: number; scope: number; name: string }
  | { kind: "expression"; frame: number; expression: string };

export interface DebugContextLabel {
  program: string;
  kind: DebugSelection["kind"];
  reason: string;
  name?: string;
  scope?: string;
}

export interface DebugContext {
  text: string;
  label: DebugContextLabel;
}

export interface DebugLaunch {
  workspace_id: string;
  program: string;
  args: string;
  module: boolean;
  runtime: string;
  breakpoints: DebugBreakpoint[];
}

const BASE = "/api/agentic-ide/debug";
const session = (id: string) => `${BASE}/sessions/${encodeURIComponent(id)}`;

/** A refused request, with the server's code for the follow-up the UI offers. */
export class DebugRequestError extends Error {
  constructor(
    message: string,
    readonly code: string,
  ) {
    super(message);
    this.name = "DebugRequestError";
  }
}

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { cache: "no-store", ...init });
  if (res.ok) return (await res.json()) as T;
  let detail: unknown = null;
  try {
    detail = ((await res.json()) as { detail?: unknown }).detail ?? null;
  } catch {
    /* the status code is all there is */
  }
  if (detail && typeof detail === "object") {
    const { message, code } = detail as { message?: unknown; code?: unknown };
    if (typeof message === "string") throw new DebugRequestError(message, typeof code === "string" ? code : "");
  }
  const message = typeof detail === "string" ? detail : fill(translate("ide_panes.request_failed"), { status: res.status });
  throw new DebugRequestError(message, "");
}

function json(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

const wire = (items: readonly DebugBreakpoint[]) =>
  items.map(({ path, line, condition }) => ({ path, line, condition }));

/** Every session; with `wait` the answer is held back until something changes. */
export function fetchDebugSessions(since: number, wait: number): Promise<{ revision: number; sessions: DebugSession[] }> {
  const query = new URLSearchParams({ since: String(since), wait: String(wait) });
  return send(`${BASE}/sessions?${query.toString()}`);
}

export function startDebugSession(launch: DebugLaunch): Promise<DebugSession> {
  return send(`${BASE}/sessions`, json("POST", { ...launch, breakpoints: wire(launch.breakpoints) }));
}

export function resumeDebugSession(id: string, action: DebugAction): Promise<DebugSession> {
  return send(`${session(id)}/resume`, json("POST", { action }));
}

export function stopDebugSession(id: string): Promise<DebugSession> {
  return send(`${session(id)}/stop`, { method: "POST" });
}

export function removeDebugSession(id: string): Promise<{ removed: boolean }> {
  return send(session(id), { method: "DELETE" });
}

export function setDebugBreakpoints(id: string, breakpoints: readonly DebugBreakpoint[]): Promise<DebugSession> {
  return send(`${session(id)}/breakpoints`, json("PUT", { breakpoints: wire(breakpoints) }));
}

export async function expandDebugVariable(id: string, ref: number): Promise<DebugVariable[]> {
  return (await send<{ variables: DebugVariable[] }>(`${session(id)}/expand`, json("POST", { ref }))).variables;
}

export async function evaluateDebugExpression(id: string, frame: number, expression: string): Promise<DebugVariable> {
  const body = json("POST", { frame, expression });
  return (await send<{ variable: DebugVariable }>(`${session(id)}/evaluate`, body)).variable;
}

/** The text an agent receives for (part of) a paused session. */
export function fetchDebugContext(id: string, selection: DebugSelection): Promise<DebugContext> {
  return send(`${session(id)}/context`, json("POST", selection));
}
