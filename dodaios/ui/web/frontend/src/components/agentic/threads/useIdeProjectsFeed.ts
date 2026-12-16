import { useCallback, useEffect, useRef } from "react";
import { fetchIdeProjects } from "@/lib/agenticIdeApi";
import { READ_SKIPPED, useSocketAwarePoll } from "@/lib/socketAwarePoll";
import { isWindowPaused } from "@/lib/windowActivity";
import { useIdeProjectsStore } from "@/store/ideProjects";

/** How often the sidebar reads the project list while the coding view does not. */
const FEED_MS = 8000;
/** Backend notices that mean the project tree changed. */
const FEED_TOPICS = ["ide_projects"] as const;
/** A workspace opened, closed or moved elsewhere (voice, the CLI, another window). */
const FEED_EVENTS = ["jarvis:agentic-ide-changed"] as const;

// The sidebar can start this read just before the lazy view takes ownership.
// Share only that initial request, never a result across a user refresh.
let firstRead: ReturnType<typeof fetchIdeProjects> | undefined;
export function readProjectFeed() {
  const { loaded, refreshRequest } = useIdeProjectsStore.getState();
  if (loaded || refreshRequest) return fetchIdeProjects();
  firstRead ??= fetchIdeProjects().finally(() => { firstRead = undefined; });
  return firstRead;
}

/**
 * The project list for the sidebar while the coding view is not on screen.
 *
 * The coding view reads projects and workspaces as one pair and publishes
 * them (`AgenticIdeView`), but only while it is on screen, and it is not even
 * loaded until a thread or a workspace is opened. The sidebar lists the
 * projects on every page, so it reads them itself until the view takes over
 * (`viewLive`). A refresh asked for through the store is answered here too.
 */
export function useIdeProjectsFeed(): void {
  const viewLive = useIdeProjectsStore((state) => state.viewLive);
  const refreshRequest = useIdeProjectsStore((state) => state.refreshRequest);
  // Bumped when an answer in flight no longer counts: the coding view took
  // over, or a refresh was asked for after that read had left.
  const generation = useRef(0);
  const read = useCallback(() => {
    // Skipped, not done: a notice it swallowed is replayed once the window is back.
    if (document.hidden || isWindowPaused() || useIdeProjectsStore.getState().viewLive) return READ_SKIPPED;
    const mine = generation.current;
    return readProjectFeed()
      .then((listing) => {
        const store = useIdeProjectsStore.getState();
        if (mine === generation.current && !store.viewLive) store.publish(listing.projects, listing.active_workspace_id);
      })
      .catch((error: unknown) => console.warn("Project list refresh failed:", error));
  }, []);
  // Every 8 s while the socket is down; while it is live the backend says when
  // the tree changed (ADR-0049, item 7) and this reads at most every 30 s.
  useSocketAwarePoll(read, { fastMs: FEED_MS, enabled: !viewLive, topics: FEED_TOPICS, events: FEED_EVENTS });
  const requested = useRef(refreshRequest);
  const wasLive = useRef(viewLive);
  useEffect(() => {
    // The coding view took over: an answer still on its way is not published.
    if (viewLive && !wasLive.current) generation.current += 1;
    wasLive.current = viewLive;
    // A refresh asked for through the store reads now, beside any read in
    // flight: that one may predate the change the refresh is about.
    if (requested.current === refreshRequest) return;
    requested.current = refreshRequest;
    generation.current += 1;
    if (!viewLive) void read();
  }, [refreshRequest, viewLive, read]);
}
