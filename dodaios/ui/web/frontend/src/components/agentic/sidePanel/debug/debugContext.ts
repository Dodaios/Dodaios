import { create } from "zustand";

import { fetchDebugContext, type DebugContextLabel, type DebugSelection, type DebugSession } from "@/lib/debugApi";

/**
 * Staged debug data (a paused session, one frame's variables, one variable or
 * an expression's value) waiting to travel with the next message of a thread's
 * composer. The backend writes the text once, when the person attaches it, so
 * every coding-agent runner receives the same block inside the message.
 */
export interface DebugAttachment {
  id: string;
  sessionId: string;
  /** What the composer names it; translated where it is shown. */
  label: DebugContextLabel;
  /** The block the agent receives. */
  text: string;
  createdAt: number;
}

export const NO_DEBUG_ATTACHMENTS: readonly DebugAttachment[] = [];

let nextSeq = 1;
function newId(): string {
  return `dbg-${Date.now().toString(36)}-${(nextSeq++).toString(36)}`;
}

/** Put the staged debug blocks in front of what the person typed. */
export function formatDebugContextForPrompt(items: readonly DebugAttachment[], userText: string): string {
  const body = userText.trim();
  const blocks = items.map((item) => item.text.trim()).filter((text) => text.length > 0);
  if (blocks.length === 0) return body;
  const block = blocks.join("\n\n");
  return body ? `${block}\n\n${body}` : block;
}

interface DebugContextState {
  byTarget: Record<string, DebugAttachment[]>;
  focusNonce: Record<string, number>;
  add: (targetKey: string, item: Omit<DebugAttachment, "id" | "createdAt">) => DebugAttachment;
  remove: (targetKey: string, id: string) => void;
  clear: (targetKey: string) => void;
  take: (targetKey: string) => DebugAttachment[];
  restore: (targetKey: string, items: readonly DebugAttachment[]) => void;
  requestFocus: (targetKey: string) => void;
}

export const useDebugContextStore = create<DebugContextState>((set, get) => ({
  byTarget: {},
  focusNonce: {},

  add: (targetKey, item) => {
    const created: DebugAttachment = { ...item, id: newId(), createdAt: Date.now() };
    set((state) => ({
      byTarget: { ...state.byTarget, [targetKey]: [...(state.byTarget[targetKey] ?? []), created] },
    }));
    return created;
  },

  remove: (targetKey, id) => {
    set((state) => {
      const list = state.byTarget[targetKey];
      if (!list) return state;
      const next = list.filter((item) => item.id !== id);
      if (next.length > 0) return { byTarget: { ...state.byTarget, [targetKey]: next } };
      const { [targetKey]: _removed, ...rest } = state.byTarget;
      return { byTarget: rest };
    });
  },

  clear: (targetKey) => {
    set((state) => {
      if (!(targetKey in state.byTarget)) return state;
      const { [targetKey]: _removed, ...rest } = state.byTarget;
      return { byTarget: rest };
    });
  },

  take: (targetKey) => {
    const current = get().byTarget[targetKey];
    if (!current || current.length === 0) return [];
    get().clear(targetKey);
    return current;
  },

  restore: (targetKey, items) => {
    if (items.length === 0) return;
    set((state) => ({
      byTarget: { ...state.byTarget, [targetKey]: [...items, ...(state.byTarget[targetKey] ?? [])] },
    }));
  },

  requestFocus: (targetKey) => {
    set((state) => ({
      focusNonce: { ...state.focusNonce, [targetKey]: (state.focusNonce[targetKey] ?? 0) + 1 },
    }));
  },
}));

/**
 * Read (part of) a paused session from the backend and stage it for a
 * composer. Rejects with the server's reason when the program has moved on.
 */
export async function attachDebugContext(
  targetKey: string,
  session: Pick<DebugSession, "id">,
  selection: DebugSelection,
): Promise<DebugAttachment> {
  const context = await fetchDebugContext(session.id, selection);
  const store = useDebugContextStore.getState();
  const created = store.add(targetKey, { sessionId: session.id, label: context.label, text: context.text });
  store.requestFocus(targetKey);
  return created;
}
