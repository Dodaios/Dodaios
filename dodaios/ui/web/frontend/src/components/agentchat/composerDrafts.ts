import { useCallback, useEffect } from "react";
import { createStore, useStore } from "zustand";

import type { AgentChatStoreHook } from "@/store/agentChat";
import type { NodeType } from "@/components/nodes/nodeModel";
import type { ReplyTarget } from "./replyQuote";
import type { ToolChoice } from "./toolChoices";

export type { ReplyTarget };

export interface MessageDraft {
  text: string;
  choices: ToolChoice[];
  /** "New" in the Nodes library: the type chip in front of the box ("Dodaios Slides"). */
  nodeType?: NodeType;
  /** Pinned assistant message the next prompt is replying to. */
  replyTo?: ReplyTarget;
}

/** Seven-day TTL (in milliseconds) for persisted unsent composer drafts. */
export const COMPOSER_DRAFT_TTL_MS = 604_800_000;

/** localStorage key holding persisted per-thread composer drafts. */
export const COMPOSER_DRAFTS_STORAGE_KEY = "dodaios.composer.drafts.v1";

interface PersistedDraftEntry {
  draft: MessageDraft;
  updatedAt: number;
}

type PersistedDraftMap = Record<string, PersistedDraftEntry>;

const EMPTY_DRAFT: MessageDraft = { text: "", choices: [] };
const createDraftStore = () => createStore<{ drafts: Map<string | null, MessageDraft> }>(() => ({ drafts: new Map() }));
// Keep unsent text in memory, owned by its chat store, across view unmounts.
// Separate stores also isolate the front page from IDE panes and other agents.
const stores = new WeakMap<AgentChatStoreHook, ReturnType<typeof createDraftStore>>();
const hydratedKeys = new WeakMap<AgentChatStoreHook, Set<string>>();
const focusListeners = new WeakMap<AgentChatStoreHook, Set<() => void>>();
export interface ComposerDraftTarget { sessionId: string | null; superseded?: boolean }
const blankTargets = new WeakMap<AgentChatStoreHook, ComposerDraftTarget>();

function isDraftEmpty(draft: MessageDraft): boolean {
  return !draft.text && draft.choices.length === 0 && !draft.nodeType && !draft.replyTo;
}

function readStorageMap(): PersistedDraftMap {
  try {
    if (typeof window === "undefined" || !window.localStorage) return {};
    const raw = window.localStorage.getItem(COMPOSER_DRAFTS_STORAGE_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    return parsed as PersistedDraftMap;
  } catch {
    return {};
  }
}

function writeStorageMap(map: PersistedDraftMap): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    if (Object.keys(map).length === 0) {
      window.localStorage.removeItem(COMPOSER_DRAFTS_STORAGE_KEY);
    } else {
      window.localStorage.setItem(COMPOSER_DRAFTS_STORAGE_KEY, JSON.stringify(map));
    }
  } catch {
    // Ignore storage quota / private browsing errors gracefully.
  }
}

/**
 * Prune any persisted drafts older than {@link COMPOSER_DRAFT_TTL_MS} (7 days).
 * Returns the number of expired entries removed.
 */
export function pruneExpiredDrafts(nowMs: number = Date.now()): number {
  const map = readStorageMap();
  let removed = 0;
  const next: PersistedDraftMap = {};
  for (const [key, entry] of Object.entries(map)) {
    if (
      !entry ||
      typeof entry !== "object" ||
      typeof entry.updatedAt !== "number" ||
      !Number.isFinite(entry.updatedAt) ||
      nowMs - entry.updatedAt > COMPOSER_DRAFT_TTL_MS ||
      !entry.draft ||
      isDraftEmpty(entry.draft)
    ) {
      removed += 1;
      continue;
    }
    next[key] = entry;
  }
  if (removed > 0) writeStorageMap(next);
  return removed;
}

/** Load a non-expired persisted draft for ``threadKey``, pruning stale entries. */
export function loadPersistedDraft(threadKey: string, nowMs: number = Date.now()): MessageDraft | null {
  if (!threadKey) return null;
  pruneExpiredDrafts(nowMs);
  const map = readStorageMap();
  const entry = map[threadKey];
  if (!entry || nowMs - entry.updatedAt > COMPOSER_DRAFT_TTL_MS) return null;
  return {
    text: typeof entry.draft.text === "string" ? entry.draft.text : "",
    choices: Array.isArray(entry.draft.choices) ? entry.draft.choices : [],
    ...(entry.draft.nodeType ? { nodeType: entry.draft.nodeType } : {}),
    ...(entry.draft.replyTo ? { replyTo: entry.draft.replyTo } : {}),
  };
}

/** Persist a thread draft with a 7-day TTL (clears the entry if empty). */
export function savePersistedDraft(
  threadKey: string,
  draft: MessageDraft,
  nowMs: number = Date.now(),
): void {
  if (!threadKey) return;
  pruneExpiredDrafts(nowMs);
  const map = readStorageMap();
  if (isDraftEmpty(draft)) {
    if (threadKey in map) {
      delete map[threadKey];
      writeStorageMap(map);
    }
    return;
  }
  map[threadKey] = { draft, updatedAt: nowMs };
  writeStorageMap(map);
}

/** Delete a persisted draft for ``threadKey``. */
export function clearPersistedDraft(threadKey: string): void {
  if (!threadKey) return;
  const map = readStorageMap();
  if (threadKey in map) {
    delete map[threadKey];
    writeStorageMap(map);
  }
}

function hydrateThreadIfNeeded(chat: AgentChatStoreHook, sessionId: string | null): void {
  if (sessionId === null) return;
  let seen = hydratedKeys.get(chat);
  if (!seen) {
    seen = new Set<string>();
    hydratedKeys.set(chat, seen);
  }
  if (seen.has(sessionId)) return;
  seen.add(sessionId);
  const store = composerDraftsFor(chat);
  if (store.getState().drafts.has(sessionId)) return;
  const persisted = loadPersistedDraft(sessionId);
  if (persisted && !isDraftEmpty(persisted)) {
    store.setState(({ drafts }) => {
      const next = new Map(drafts);
      next.set(sessionId, persisted);
      return { drafts: next };
    });
  }
}

function sameReplyTarget(a: ReplyTarget | undefined, b: ReplyTarget | undefined): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.id === b.id && a.text === b.text && a.author === b.author;
}

/** Subscribe a mounted composer to programmatic focus requests for its chat store. */
export function onComposerFocusRequest(chat: AgentChatStoreHook, listener: () => void): () => void {
  let set = focusListeners.get(chat);
  if (!set) {
    set = new Set();
    focusListeners.set(chat, set);
  }
  set.add(listener);
  return () => {
    set?.delete(listener);
  };
}

/** Focus the mounted composer for `chat` (e.g. after clicking Reply on a message). */
export function requestComposerFocus(chat: AgentChatStoreHook): void {
  const set = focusListeners.get(chat);
  if (!set) return;
  for (const listener of set) listener();
}

/** Pin or clear the reply target on the active session draft and focus the composer when pinning. */
export function setComposerReplyTo(
  chat: AgentChatStoreHook,
  sessionId: string | null,
  replyTo: ReplyTarget | undefined,
): void {
  const { replyTo: _old, ...rest } = readComposerDraft(chat, sessionId);
  writeComposerDraft(chat, sessionId, replyTo ? { ...rest, replyTo } : rest);
  if (replyTo) requestComposerFocus(chat);
}

/** Capture before sending so a late failure restores the chat that was created. */
export function captureComposerDraftTarget(chat: AgentChatStoreHook, sessionId: string | null): ComposerDraftTarget {
  if (sessionId !== null) return { sessionId };
  let target = blankTargets.get(chat);
  if (!target || target.sessionId !== null) {
    target = { sessionId: null };
    blankTargets.set(chat, target);
  }
  return target;
}

export function resetBlankComposerDraftTarget(chat: AgentChatStoreHook): void {
  const previous = blankTargets.get(chat);
  if (previous?.sessionId === null) previous.superseded = true;
  writeComposerDraft(chat, null, EMPTY_DRAFT);
  blankTargets.set(chat, { sessionId: null });
}

/** Transfer unsent text/chips before opening the assigned session. */
export function bindComposerDraftTarget(chat: AgentChatStoreHook, target: ComposerDraftTarget, sessionId: string): boolean {
  const currentBlank = target.sessionId === null && blankTargets.get(chat) === target;
  target.sessionId = sessionId;
  target.superseded = false;
  if (!currentBlank) return false;
  const source = readComposerDraft(chat, null);
  const destination = readComposerDraft(chat, sessionId);
  writeComposerDraft(chat, sessionId, {
    text: [source.text, destination.text].filter(Boolean).join("\n"),
    choices: [...source.choices, ...destination.choices.filter((row) => !source.choices.some((sent) => sent.id === row.id))],
    ...((source.nodeType ?? destination.nodeType) ? { nodeType: source.nodeType ?? destination.nodeType } : {}),
    ...((source.replyTo ?? destination.replyTo) ? { replyTo: source.replyTo ?? destination.replyTo } : {}),
  });
  writeComposerDraft(chat, null, EMPTY_DRAFT);
  return true;
}

export function composerDraftsFor(chat: AgentChatStoreHook) {
  let store = stores.get(chat);
  if (!store) {
    store = createDraftStore();
    stores.set(chat, store);
  }
  return store;
}

export function readComposerDraft(chat: AgentChatStoreHook, sessionId: string | null): MessageDraft {
  hydrateThreadIfNeeded(chat, sessionId);
  return composerDraftsFor(chat).getState().drafts.get(sessionId) ?? EMPTY_DRAFT;
}

export function writeComposerDraft(chat: AgentChatStoreHook, sessionId: string | null, draft: MessageDraft) {
  const store = composerDraftsFor(chat);
  const previous = readComposerDraft(chat, sessionId);
  if (
    previous.text === draft.text &&
    previous.nodeType === draft.nodeType &&
    sameReplyTarget(previous.replyTo, draft.replyTo) &&
    JSON.stringify(previous.choices) === JSON.stringify(draft.choices)
  ) return;
  store.setState(({ drafts }) => {
    const next = new Map(drafts);
    if (!isDraftEmpty(draft)) next.set(sessionId, draft);
    else next.delete(sessionId);
    return { drafts: next };
  });
  if (sessionId !== null) {
    savePersistedDraft(sessionId, draft);
  }
}

/** Merge a failed submission back into whatever the user typed since sending. */
export function restoreComposerDraft(
  chat: AgentChatStoreHook,
  sessionId: string | null,
  sent: MessageDraft,
): void {
  const current = readComposerDraft(chat, sessionId);
  const nodeType = sent.nodeType ?? current.nodeType;
  const replyTo = sent.replyTo ?? current.replyTo;
  writeComposerDraft(chat, sessionId, {
    text: [sent.text, current.text].filter(Boolean).join("\n"),
    choices: [...sent.choices, ...current.choices.filter((row) => !sent.choices.some((item) => item.id === row.id))],
    ...(nodeType ? { nodeType } : {}),
    ...(replyTo ? { replyTo } : {}),
  });
}

export function useComposerDraft(chat: AgentChatStoreHook, sessionId: string | null): MessageDraft {
  hydrateThreadIfNeeded(chat, sessionId);
  return useStore(composerDraftsFor(chat), (state) => state.drafts.get(sessionId) ?? EMPTY_DRAFT);
}

/** Subscribe a composer to pinned reply state and focus requests for its chat store. */
export function useComposerReply(
  chat: AgentChatStoreHook,
  sessionId: string | null,
  focus: () => void,
): { replyTo: ReplyTarget | undefined; clearReplyTo: () => void } {
  const replyTo = useStore(composerDraftsFor(chat), (state) => state.drafts.get(sessionId)?.replyTo);
  useEffect(() => onComposerFocusRequest(chat, focus), [chat, focus]);
  const clearReplyTo = useCallback(() => {
    setComposerReplyTo(chat, sessionId, undefined);
    focus();
  }, [chat, sessionId, focus]);
  return { replyTo, clearReplyTo };
}
