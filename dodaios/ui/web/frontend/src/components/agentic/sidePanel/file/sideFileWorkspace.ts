import { prefetchSideFile } from "@/components/agentic/editor/filePrefetch";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { panelWorkspace, usePanelWorkspace } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import type { SideFile } from "@/store/sideFile";

/** The workspace the side File tab reads through: its id keys every file cache. */
export interface SideFileWorkspace {
  id: string | null;
  path: string | null;
}

function activeFolder(projects: readonly IdeProject[], activeId: string | null): string | null {
  for (const project of projects) {
    const ws = project.workspaces.find((entry) => entry.id === activeId);
    if (ws) return ws.folder;
  }
  return null;
}

/** The File tab's workspace, for the tab itself. */
export function useSideFileWorkspace(): SideFileWorkspace {
  const panel = usePanelWorkspace();
  const activeId = useIdeProjectsStore((state) => state.activeWorkspaceId);
  const activePath = useIdeProjectsStore((state) => activeFolder(state.projects, state.activeWorkspaceId));
  return { id: panel?.id ?? activeId, path: panel?.path ?? activePath };
}

/**
 * The same workspace, read once, for a hover or press that prefetches a file.
 * A prefetch through any other workspace fills cache entries the tab never reads.
 */
export function sideFileWorkspace(): SideFileWorkspace {
  const panel = panelWorkspace();
  const { projects, activeWorkspaceId } = useIdeProjectsStore.getState();
  return { id: panel?.id ?? activeWorkspaceId, path: panel?.path ?? activeFolder(projects, activeWorkspaceId) };
}

/**
 * Read a file the File tab is about to open, and its changes, through the tab's
 * own workspace. `opening` is a press: it skips the hover limit, so the read
 * starts before the click lands.
 */
export function prefetchBesideFile(file: SideFile, { opening = false }: { opening?: boolean } = {}): void {
  const { id, path } = sideFileWorkspace();
  prefetchSideFile(id, path, file, { opening });
}
