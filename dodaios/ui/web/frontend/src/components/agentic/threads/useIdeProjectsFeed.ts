import { useEffect } from "react";
import { fetchIdeProjects } from "@/lib/agenticIdeApi";
import { isWindowVisible, subscribeWindowVisibility } from "@/lib/windowActivity";
import { useIdeProjectsStore } from "@/store/ideProjects";

/** How often the sidebar reads the project list while the coding view does not. */
const FEED_MS = 8000;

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
    let running = false;
    const controller = new AbortController();
    const read = () => {
      if (running || !isWindowVisible()) return;
      running = true;
      fetchIdeProjects(controller.signal)
        .then((listing) => {
          const store = useIdeProjectsStore.getState();
          if (!gone && !store.viewLive) store.publish(listing.projects, listing.active_workspace_id);
        })
        .catch((error: unknown) => {
          if (!gone) console.warn("Project list refresh failed:", error);
        })
        .finally(() => { running = false; });
    };
    read();
    const stop = subscribeWindowVisibility(read);
    const timer = window.setInterval(read, FEED_MS);
    return () => {
      gone = true;
      stop();
      controller.abort();
      window.clearInterval(timer);
    };
  }, [viewLive, refreshRequest]);
}
