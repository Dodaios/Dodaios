import { useSocketAwarePoll, READ_SKIPPED } from "@/lib/socketAwarePoll";
import { isWindowPaused } from "@/lib/windowActivity";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { useThreadChatStore } from "./threadModel";

const FEED_MS = 10_000;
const FEED_TOPICS = ["thread_groups"] as const;

/** Keeps the sidebar's groups current: read on a change notice, and slowly as a fallback. */
export function useThreadGroupsFeed(): void {
  useSocketAwarePoll((reason) => {
    if (document.hidden || isWindowPaused()) return READ_SKIPPED;
    // A changed group may name a chat this window has not listed yet.
    if (reason === "notice") void useThreadChatStore.getState().loadSessions();
    return useThreadGroupsStore.getState().read();
  }, { fastMs: FEED_MS, topics: FEED_TOPICS });
}
