import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { create } from "zustand";

import type { AgentChatStoreHook } from "@/store/agentChat";
import {
  COMPOSER_DRAFTS_STORAGE_KEY,
  COMPOSER_DRAFT_TTL_MS,
  clearPersistedDraft,
  loadPersistedDraft,
  pruneExpiredDrafts,
  readComposerDraft,
  savePersistedDraft,
  writeComposerDraft,
} from "./composerDrafts";

function fakeChatStore(): AgentChatStoreHook {
  return create(() => ({})) as unknown as AgentChatStoreHook;
}

describe("composerDrafts 7-day persistence", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it("persists and reloads drafts within the 7-day TTL", () => {
    const t0 = 1_700_000_000_000;
    savePersistedDraft("thread-1", { text: "Finish Lote 10", choices: [] }, t0);

    const fresh = loadPersistedDraft("thread-1", t0 + COMPOSER_DRAFT_TTL_MS - 1_000);
    expect(fresh).toEqual({ text: "Finish Lote 10", choices: [] });
  });

  it("expires and automatically prunes drafts older than 7 days", () => {
    const t0 = 1_700_000_000_000;
    savePersistedDraft("old-thread", { text: "Stale draft", choices: [] }, t0);
    savePersistedDraft("fresh-thread", { text: "Recent draft", choices: [] }, t0 + 10_000);

    const pruned = pruneExpiredDrafts(t0 + COMPOSER_DRAFT_TTL_MS + 1);
    expect(pruned).toBe(1);
    expect(loadPersistedDraft("old-thread", t0 + COMPOSER_DRAFT_TTL_MS + 1)).toBeNull();
    expect(loadPersistedDraft("fresh-thread", t0 + COMPOSER_DRAFT_TTL_MS + 1)?.text).toBe("Recent draft");
  });

  it("clears storage when draft becomes empty or explicitly cleared", () => {
    savePersistedDraft("thread-2", { text: "Draft", choices: [] });
    expect(localStorage.getItem(COMPOSER_DRAFTS_STORAGE_KEY)).toBeTruthy();

    savePersistedDraft("thread-2", { text: "", choices: [] });
    expect(localStorage.getItem(COMPOSER_DRAFTS_STORAGE_KEY)).toBeNull();

    savePersistedDraft("thread-3", { text: "Another", choices: [] });
    clearPersistedDraft("thread-3");
    expect(loadPersistedDraft("thread-3")).toBeNull();
  });

  it("hydrates per-session drafts across fresh Zustand chat stores", () => {
    const storeA = fakeChatStore();
    writeComposerDraft(storeA, "sess-42", { text: "Unsent reply", choices: [] });

    // A brand-new store (e.g., after reload) hydrates from localStorage.
    const storeB = fakeChatStore();
    expect(readComposerDraft(storeB, "sess-42").text).toBe("Unsent reply");

    // Clearing removes it from localStorage too.
    writeComposerDraft(storeB, "sess-42", { text: "", choices: [] });
    const storeC = fakeChatStore();
    expect(readComposerDraft(storeC, "sess-42").text).toBe("");
  });
});
