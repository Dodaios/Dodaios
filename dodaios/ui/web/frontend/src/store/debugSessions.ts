import { create } from "zustand";

import { isOutsidePath } from "@/components/agentic/editor/editorApi";
import {
  fetchDebugSessions,
  removeDebugSession,
  resumeDebugSession,
  setDebugBreakpoints,
  startDebugSession,
  stopDebugSession,
  type DebugAction,
  type DebugBreakpoint,
  type DebugSession,
} from "@/lib/debugApi";
import { useCodeEditorStore } from "@/store/codeEditor";

/**
 * The Agentic IDE's debug sessions and breakpoints.
 *
 * Breakpoints belong to a workspace and survive a reload (localStorage, which
 * may be blocked: every read and write degrades to "none"). Sessions live in
 * the backend; while a program is under the debugger this store follows it
 * with one request that the server holds until something changes. With no
 * program running nothing is held open: the Debug tab asks once when it opens.
 * Nothing is asked before the debugger is first used.
 */

const BREAKPOINTS_KEY = "jarvis.agenticIde.debug.breakpoints.v1";
/** How long the server may hold one request back. */
const WAIT_S = 20;
/** The shortest time between two requests, so a chatty program cannot flood the window. */
const MIN_GAP_MS = 150;
const RETRY_MS = 2000;

export const NO_BREAKPOINTS: readonly DebugBreakpoint[] = [];

/** File types the debugger runs; the editor offers breakpoints in these only. */
const DEBUGGABLE = /\.(py|pyw|js|mjs|cjs|ts|mts|cts)$/i;

export function isDebuggablePath(path: string): boolean {
  return DEBUGGABLE.test(path);
}

function storedBreakpoints(): Record<string, DebugBreakpoint[]> {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(BREAKPOINTS_KEY) ?? "{}");
    if (!parsed || typeof parsed !== "object") return {};
    const kept: Record<string, DebugBreakpoint[]> = {};
    for (const [workspaceId, items] of Object.entries(parsed as Record<string, unknown>)) {
      if (!Array.isArray(items)) continue;
      const clean = items
        .filter((item): item is DebugBreakpoint => Boolean(item) && typeof item.path === "string" && Number.isInteger(item.line))
        .map((item) => ({ path: item.path, line: item.line, condition: typeof item.condition === "string" ? item.condition : "" }));
      if (clean.length > 0) kept[workspaceId] = clean;
    }
    return kept;
  } catch {
    return {};
  }
}

function remember(breakpoints: Record<string, DebugBreakpoint[]>): void {
  try {
    localStorage.setItem(BREAKPOINTS_KEY, JSON.stringify(breakpoints));
  } catch {
    /* storage is blocked: the breakpoints last until the window closes */
  }
}

const byPlace = (a: DebugBreakpoint, b: DebugBreakpoint) => a.path.localeCompare(b.path) || a.line - b.line;

export const isLive = (session: DebugSession) => session.status !== "exited";

/** Where a paused session stands: its innermost frame. */
export function pausedAt(session: DebugSession): { path: string; line: number } | null {
  const top = session.status === "paused" ? session.pause?.frames[0] : undefined;
  return top ? { path: top.path, line: top.line } : null;
}

interface DebugState {
  sessions: DebugSession[];
  revision: number;
  /** Why the last request for the sessions failed; empty while it works. */
  error: string;
  breakpoints: Record<string, DebugBreakpoint[]>;
  toggleBreakpoint: (workspaceId: string, path: string, line: number) => void;
  /** Replace one file's breakpoint lines (the editor moved them with an edit). */
  moveBreakpoints: (workspaceId: string, path: string, lines: readonly number[]) => void;
  removeBreakpoint: (workspaceId: string, path: string, line: number) => void;
  clearBreakpoints: (workspaceId: string) => void;
  start: (launch: { workspaceId: string; program: string; args: string; module: boolean; runtime: string }) => Promise<DebugSession>;
  act: (sessionId: string, action: DebugAction) => Promise<void>;
  stop: (sessionId: string) => Promise<void>;
  dismiss: (sessionId: string) => Promise<void>;
  /** Read the sessions once (the Debug tab opened) and follow any that still runs. */
  refresh: () => Promise<void>;
}

let following = false;
/** Per session: the pause the editor was last sent to, so one pause opens its file once. */
const shownPause = new Map<string, string>();

const pause = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));

/** Open the line a session has just paused on. */
function showNewPauses(sessions: readonly DebugSession[]): void {
  for (const session of sessions) {
    const at = pausedAt(session);
    if (!at) {
      shownPause.delete(session.id);
      continue;
    }
    const mark = String(session.pause?.seq ?? 0);
    if (shownPause.get(session.id) === mark) continue;
    shownPause.set(session.id, mark);
    // A file outside the workspace (a library the program stepped into) opens
    // only when the person asks for it from the call stack.
    if (isOutsidePath(at.path) || at.path.startsWith("<")) continue;
    useCodeEditorStore.getState().openFile(session.workspace_id, at.path, { line: at.line, preview: false });
  }
}

function accept(sessions: DebugSession[], revision: number): void {
  showNewPauses(sessions);
  useDebugStore.setState({ sessions, revision, error: "" });
}

/** Follow the sessions for as long as a program is under the debugger. */
async function follow(): Promise<void> {
  if (following) return;
  following = true;
  try {
    while (useDebugStore.getState().sessions.some(isLive)) {
      try {
        const answer = await fetchDebugSessions(useDebugStore.getState().revision, WAIT_S);
        accept(answer.sessions, answer.revision);
        await pause(MIN_GAP_MS);
      } catch (error) {
        useDebugStore.setState({ error: error instanceof Error ? error.message : String(error) });
        await pause(RETRY_MS);
      }
    }
  } finally {
    following = false;
  }
}

function merge(session: DebugSession): void {
  const { sessions } = useDebugStore.getState();
  const known = sessions.some((item) => item.id === session.id);
  const next = known ? sessions.map((item) => (item.id === session.id ? session : item)) : [...sessions, session];
  showNewPauses(next);
  useDebugStore.setState({ sessions: next });
}

/**
 * Tell the running programs of a workspace about its changed breakpoints.
 *
 * The answer is not put into the store, and neither is the answer of a step or
 * a stop: it describes the session at the moment the request was handled, and
 * the request that follows the sessions may already have delivered a newer
 * state. That request is the one source of what a running session looks like.
 */
function pushBreakpoints(workspaceId: string, breakpoints: readonly DebugBreakpoint[]): void {
  for (const session of useDebugStore.getState().sessions) {
    if (session.workspace_id !== workspaceId || !isLive(session)) continue;
    void setDebugBreakpoints(session.id, breakpoints).catch((error: unknown) => {
      useDebugStore.setState({ error: error instanceof Error ? error.message : String(error) });
    });
  }
}

export const useDebugStore = create<DebugState>((set, get) => {
  const setBreakpoints = (workspaceId: string, items: DebugBreakpoint[]) => {
    const sorted = [...items].sort(byPlace);
    const { [workspaceId]: _previous, ...others } = get().breakpoints;
    const breakpoints = sorted.length > 0 ? { ...others, [workspaceId]: sorted } : others;
    set({ breakpoints });
    remember(breakpoints);
    pushBreakpoints(workspaceId, sorted);
  };
  const of = (workspaceId: string) => get().breakpoints[workspaceId] ?? [];

  return {
    sessions: [],
    revision: -1,
    error: "",
    breakpoints: storedBreakpoints(),

    toggleBreakpoint: (workspaceId, path, line) => {
      const current = of(workspaceId);
      const without = current.filter((item) => item.path !== path || item.line !== line);
      setBreakpoints(workspaceId, without.length < current.length ? without : [...current, { path, line, condition: "" }]);
    },

    moveBreakpoints: (workspaceId, path, lines) => {
      const current = of(workspaceId);
      const here = current.filter((item) => item.path === path);
      const wanted = [...new Set(lines)].sort((a, b) => a - b);
      if (here.length === wanted.length && here.every((item, index) => item.line === wanted[index])) return;
      const moved = wanted.map((line, index) => ({ path, line, condition: here[index]?.condition ?? "" }));
      setBreakpoints(workspaceId, [...current.filter((item) => item.path !== path), ...moved]);
    },

    removeBreakpoint: (workspaceId, path, line) => {
      setBreakpoints(workspaceId, of(workspaceId).filter((item) => item.path !== path || item.line !== line));
    },

    clearBreakpoints: (workspaceId) => setBreakpoints(workspaceId, []),

    start: async ({ workspaceId, program, args, module, runtime }) => {
      const session = await startDebugSession({
        workspace_id: workspaceId,
        program,
        args,
        module,
        runtime,
        breakpoints: of(workspaceId),
      });
      merge(session);
      void follow();
      return session;
    },

    act: async (sessionId, action) => {
      await resumeDebugSession(sessionId, action);
      void follow();
    },

    stop: async (sessionId) => {
      await stopDebugSession(sessionId);
      void follow();
    },

    dismiss: async (sessionId) => {
      await removeDebugSession(sessionId);
      shownPause.delete(sessionId);
      set({ sessions: get().sessions.filter((item) => item.id !== sessionId) });
    },

    refresh: async () => {
      try {
        const answer = await fetchDebugSessions(-1, 0);
        accept(answer.sessions, answer.revision);
        void follow();
      } catch (error) {
        set({ error: error instanceof Error ? error.message : String(error) });
      }
    },
  };
});
