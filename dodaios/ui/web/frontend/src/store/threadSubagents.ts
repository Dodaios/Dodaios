import { create } from "zustand";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { notePlace, registerPlacePart } from "@/store/viewHistory";
import type { SubagentStatus } from "@/components/agentchat/reduce";
import type { SubagentEntry } from "@/components/agentic/threads/subagents";
import type { SubagentCapability } from "@/lib/agentChatCatalogTypes";

/**
 * The open thread's sub-agents, shared between the thread view, the sidebar,
 * and the Subagents side-panel tab.
 *
 * Only the thread view reads a thread's conversation, so only it knows which
 * sub-agents the coding agent spawned. It publishes compact rows for the
 * sidebar plus the rich entry snapshot and runner capability context for the
 * side panel. Nothing here is persisted: the list is rebuilt from the
 * conversation every time a thread opens.
 */

/** One sub-agent as the sidebar lists it. */
export interface SubagentRow {
  /** The spawning call's id: what opens it. */
  id: string;
  parentId: string | null;
  depth: number;
  title: string;
  agentType: string;
  /** The model it runs on, readable; "" when the CLI does not say. */
  model: string;
  status: SubagentStatus;
  waiting: boolean;
  threadId?: string;
  prepare?: (threadId: string) => void;
}

/** Metadata about the active coding thread published alongside its spawned sub-agents. */
export interface SubagentThreadContext {
  sessionId: string;
  title: string;
  provider: string;
  providerLabel: string;
  agentKey: string;
  runner: string;
  model: string;
  running: boolean;
  capability: SubagentCapability | null;
  prepare?: (threadId: string) => void;
}

interface ThreadSubagentsState {
  /** The thread the rows belong to; null while no thread is open. */
  sessionId: string | null;
  rows: SubagentRow[];
  /** Rich sub-agent entries for the dedicated side-panel tab. */
  entries: SubagentEntry[];
  /** Active thread + runner capability metadata for the side-panel tab. */
  context: SubagentThreadContext | null;
  /** The sub-agent whose conversation shows instead of its thread's. */
  open: { sessionId: string; id: string } | null;
  publish: (sessionId: string | null, rows: SubagentRow[]) => void;
  publishSnapshot: (context: SubagentThreadContext | null, entries: SubagentEntry[]) => void;
  /** Shows sub-agent `id` of thread `sessionId`; null shows the thread itself. */
  openAgent: (sessionId: string, id: string | null) => void;
}

function sameRows(a: readonly SubagentRow[], b: readonly SubagentRow[]): boolean {
  return a.length === b.length && a.every((row, index) => {
    const other = b[index];
    return row.id === other.id && row.parentId === other.parentId && row.depth === other.depth
      && row.title === other.title && row.agentType === other.agentType
      && row.threadId === other.threadId && row.prepare === other.prepare
      && row.model === other.model && row.status === other.status && row.waiting === other.waiting;
  });
}

function sameContext(a: SubagentThreadContext | null, b: SubagentThreadContext | null): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.sessionId === b.sessionId && a.title === b.title && a.provider === b.provider
    && a.providerLabel === b.providerLabel && a.agentKey === b.agentKey && a.runner === b.runner
    && a.model === b.model && a.running === b.running && a.capability === b.capability
    && a.prepare === b.prepare;
}

export const useThreadSubagentsStore = create<ThreadSubagentsState>((set, get) => ({
  sessionId: null,
  rows: [],
  entries: [],
  context: null,
  open: null,
  publish: (sessionId, rows) => {
    const state = get();
    // A streaming thread republishes on every event; only a real change re-renders the sidebar.
    if (state.sessionId === sessionId && sameRows(state.rows, rows)) return;
    set({ sessionId, rows });
  },
  publishSnapshot: (context, entries) => {
    const state = get();
    if (sameContext(state.context, context) && state.entries === entries) return;
    set({ context, entries });
  },
  openAgent: (sessionId, id) => {
    const current = get().open;
    if (id === null) {
      // Only that thread's own sub-agent closes: a side column never closes the main column's.
      if (current?.sessionId === sessionId) set({ open: null });
      return;
    }
    if (current?.sessionId === sessionId && current.id === id) return;
    set({ open: { sessionId, id } });
  },
}));

/** The sub-agent open in thread `sessionId`, else null. */
export function openSubagentOf(open: ThreadSubagentsState["open"], sessionId: string | null): string | null {
  return open && sessionId && open.sessionId === sessionId ? open.id : null;
}

const mainThread = () => useIdeThreadsStore.getState().selection.sessionId;

/** The sub-agent shown in place of the main column's thread, for Back. */
registerPlacePart<string | null>({
  name: "ide-subagent",
  window: "agentic-ide",
  read: () => openSubagentOf(useThreadSubagentsStore.getState().open, mainThread()),
  show: (id) => {
    const sessionId = mainThread();
    if (sessionId) useThreadSubagentsStore.getState().openAgent(sessionId, id);
  },
});
useThreadSubagentsStore.subscribe((state, previous) => {
  if (state.open !== previous.open) notePlace();
});
