import { fetchIdeProjects } from "@/lib/agenticIdeApi";
import { openLocalPath } from "@/lib/openLocalPath";
import { useIdeChatStore } from "@/store/ideChat";
import { revealInExplorer } from "@/store/ideExplorer";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { absoluteFilePath, useSideFileStore } from "@/store/sideFile";
import { showCodingThreads } from "./openCodingThread";
import { isRelative, locatePath, openPathBeside, resolveChatPath } from "./openPathBeside";

/**
 * A file or folder path a chat answer names, opened the way the Explorer
 * opens it: the coding view comes forward on the workspace that holds the
 * path and the Folder tab reveals it — a folder shows its own contents.
 *
 * This is the opener for the chats that have no thread beside them (the
 * front page's chat, the society's): there an answer's path used to fall
 * through to the operating system, which opened a picture in the browser
 * instead of showing where it lives. A path no workspace holds still opens
 * in the app — the File tab lists the folder — and only a click that cannot
 * be resolved at all reaches the OS.
 */

interface WorkspaceRef {
  id: string;
  folder: string;
}

function normSlashes(path: string): string {
  return path.replace(/\\/g, "/").replace(/\/+$/, "");
}

/**
 * `path` relative to the workspace `root` (POSIX separators), "" on the root
 * itself, null when the path lies outside it. Windows folders compare
 * case-insensitively, as the explorer's own `folderKey` does.
 */
function relativeTo(root: string, path: string): string | null {
  const base = normSlashes(root);
  const target = normSlashes(path);
  if (!base || !target) return null;
  const fold = /^[a-z]:\//i.test(base);
  const left = fold ? target.toLowerCase() : target;
  const right = fold ? base.toLowerCase() : base;
  if (left === right) return "";
  if (!left.startsWith(`${right}/`)) return null;
  return target.slice(base.length + 1);
}

/** Every workspace the IDE knows, open or restorable; the chat store's rows fill in when the project list is empty. */
async function workspaceList(): Promise<WorkspaceRef[]> {
  const store = useIdeProjectsStore.getState();
  let projects = store.projects;
  if (!store.loaded) {
    const listing = await fetchIdeProjects();
    useIdeProjectsStore.getState().publish(listing.projects, listing.active_workspace_id);
    projects = listing.projects;
  }
  const refs = projects.flatMap((project) =>
    project.workspaces.map((workspace) => ({ id: workspace.id, folder: workspace.folder })),
  );
  if (refs.length > 0) return refs;
  return useIdeChatStore.getState().workspaces
    .filter((row) => row.folder)
    .map((row) => ({ id: row.id, folder: row.folder }));
}

/**
 * Open a chat-named path in the IDE's Explorer. `cwd` is the chat's working
 * folder, which a relative path resolves against — the same rule the File
 * tab's `fromChat` resolution follows.
 */
export async function openChatPathInExplorer(path: string, cwd = ""): Promise<void> {
  let workspaces: WorkspaceRef[] = [];
  try {
    workspaces = await workspaceList();
  } catch {
    // No project list: the active workspace still gives the routes a context.
  }
  const holding = (target: string) =>
    workspaces
      .map((workspace) => ({ workspace, rel: relativeTo(workspace.folder, target) }))
      .find((entry) => entry.rel !== null) ?? null;

  // The workspace the path is resolved against: the one holding it as
  // written, else the active one, else the first known.
  const written = normSlashes(absoluteFilePath(path, cwd));
  const contextId =
    holding(written)?.workspace.id ??
    useIdeProjectsStore.getState().activeWorkspaceId ??
    workspaces[0]?.id ??
    null;
  if (!contextId) {
    await openLocalPath(path, { cwd });
    return;
  }

  let opened;
  try {
    opened = await resolveChatPath(contextId, path, cwd);
  } catch {
    await openLocalPath(path, { cwd });
    return;
  }

  // A path the context workspace claims comes back relative to it; anything
  // else is absolute and may still sit inside another workspace.
  let reveal: { workspaceId: string; path: string } | null = null;
  if (isRelative(opened.target.path)) {
    reveal = { workspaceId: contextId, path: opened.target.path };
  } else {
    const hit = holding(normSlashes(opened.target.path));
    if (hit) reveal = { workspaceId: hit.workspace.id, path: hit.rel ?? "" };
  }

  showCodingThreads();
  if (reveal) {
    useIdeProjectsStore.getState().activateWorkspace(reveal.workspaceId);
    revealInExplorer({
      workspaceId: reveal.workspaceId,
      path: reveal.path,
      expandSelf: opened.target.kind === "directory",
    });
    return;
  }
  // Outside every workspace the tree cannot show it; the File tab's folder
  // listing can, so the click still stays inside the app.
  useIdeProjectsStore.getState().activateWorkspace(contextId);
  useSideFileStore.getState().show({ path: opened.target.path, folder: "", diff: null, fromChat: true });
}

/**
 * A path a thread's answer names: a folder opens in the Explorer's tree (the
 * File tab's flat listing is for files); a file, or a path no workspace holds,
 * keeps opening beside the conversation at the line the answer names.
 */
export async function openNamedPath(path: string, folder: string, line?: number): Promise<void> {
  const located = await locatePath(path, folder);
  if (located.kind === "folder") await openChatPathInExplorer(path, folder);
  else openPathBeside(path, folder, line);
}
