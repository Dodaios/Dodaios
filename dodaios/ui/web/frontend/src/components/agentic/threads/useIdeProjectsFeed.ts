import { useEffect } from "react";
import { fetchIdeProjects } from "@/lib/agenticIdeApi";
import { isWindowPaused } from "@/lib/windowActivity";
import { useIdeProjectsStore } from "@/store/ideProjects";

/** How often the sidebar reads the project list while the coding view does not. */
const FEED_MS = 8000;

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
  useEffect(() => {
    if (viewLive) return;
    let gone = false;
    let reading = false;
    const read = () => {
      if (reading || document.hidden || isWindowPaused() || useIdeProjectsStore.getState().viewLive) return;
      reading = true;
      readProjectFeed()
        .then((listing) => {
          const store = useIdeProjectsStore.getState();
          if (!gone && !store.viewLive) store.publish(listing.projects, listing.active_workspace_id);
        })
        .catch((error: unknown) => console.warn("Project list refresh failed:", error))
        .finally(() => { reading = false; });
    };
    read();
    const timer = window.setInterval(read, FEED_MS);
    return () => {
      gone = true;
      window.clearInterval(timer);
    };
  }, [viewLive, refreshRequest]);
}
