import { openOutsideFile, type OpenedPath } from "@/components/agentic/editor/editorApi";
import { fetchTypeahead } from "@/lib/agentChatApi";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { absoluteFilePath, useSideFileStore } from "@/store/sideFile";
import { panelWorkspace } from "@/store/ideChat";
import { matchProjectPath } from "./projectPathMatch";

/** A path with no drive, no leading slash and no `~`: an answer named it from some folder. */
export function isRelative(path: string): boolean {
  return !/^(?:[a-z]:[\\/]|[\\/]|~(?:[\\/]|$))/i.test(path.trim());
}

/** The most entries one lookup reads; the search ranks exact names first. */
const LOOKUP_LIMIT = 1000;

/**
 * The full path of the one file or folder of the project a relative path
 * means when it is not there as written (`core/config.py` for
 * `dodaios/core/config.py`); null when none or several fit.
 *
 * The candidates are the files and folders under the thread's folder whose
 * name holds the named one, from the composer's file search (`@`): it reads
 * the thread's own folder, whichever workspace is open, and the server keeps
 * the listing warm.
 */
async function findInProject(path: string, folder: string): Promise<string | null> {
  const target = path.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  const name = target.slice(target.lastIndexOf("/") + 1);
  if (!name) return null;
  const lookup = async (includeIgnored: boolean): Promise<string | null> => {
    try {
      const found = await fetchTypeahead({
        surface: "agent", provider: "", cwd: folder, trigger: "@", q: name,
        limit: LOOKUP_LIMIT, include_ignored: includeIgnored,
      });
      // Folders come back as `path/`, which is how the match tells them from files.
      const entries = found.items
        .filter((item) => item.kind === "file" || item.kind === "folder")
        .map((item) => item.value);
      const match = matchProjectPath(path, folder, entries);
      return match ? absoluteFilePath(match.path, folder) : null;
    } catch {
      return null; // The lookup is a second chance; without it the path reads as missing.
    }
  };
  // The composer's list is what git shows. A chat answer can still name an
  // ignored runtime file (`data/agent_chat.db`), so the click retries wider.
  return (await lookup(false)) ?? (await lookup(true));
}

/** Where a path an answer names turned out to be. */
export type LocatedPath =
  /** A file: `shown` is how the File tab reads it, `target` how the server knows it. */
  | { kind: "file"; shown: string; workspaceId: string; target: string }
  /** A folder of the project: the Files tab can show it. */
  | { kind: "folder"; workspaceId: string; path: string }
  /** No workspace to read from, or nothing found; `elsewhere` may still be a folder on the computer. */
  | { kind: "none"; elsewhere: string | null };

/**
 * Resolve a clicked chat path from the thread's folder. A relative path
 * can also name a unique match deeper in the project, or a home-relative
 * path such as Downloads/notes.md.
 */
export async function resolveChatPath(
  workspaceId: string,
  path: string,
  folder: string,
): Promise<{ target: OpenedPath; absolute: string }> {
  const absolute = absoluteFilePath(path, folder);
  const open = async (candidate: string) => {
    const target = await openOutsideFile(workspaceId, candidate, true);
    return { target, absolute: isRelative(target.path) ? candidate : target.path };
  };
  try {
    return await open(absolute);
  } catch (error) {
    if (!isRelative(path) || !folder) throw error;
  }
  const inProject = await findInProject(path, folder);
  if (inProject && inProject !== absolute) {
    try {
      return await open(inProject);
    } catch {
      // The project index can be stale. Try the home-relative name as well.
    }
  }
  return open(`~/${path.trim().replace(/^\.[\\/]/, "").replace(/\\/g, "/")}`);
}

/**
 * Locate a path an answer names from the thread's folder (for HTML link clicks
 * and other callers that need to know whether a path is a file or directory
 * before deciding where to open it).
 */
export async function locatePath(path: string, folder: string): Promise<LocatedPath> {
  const absolute = absoluteFilePath(path, folder);
  const workspaceId = panelWorkspace()?.id ?? useIdeProjectsStore.getState().activeWorkspaceId;
  if (!workspaceId) return { kind: "none", elsewhere: null };
  const lookUp = async (candidate: string) => {
    try {
      return await openOutsideFile(workspaceId, candidate);
    } catch {
      return null; // Not here: try the next place it may be.
    }
  };
  const as = (answer: { path: string; kind: "file" | "directory" }, shown: string): LocatedPath =>
    answer.kind === "directory"
      ? { kind: "folder", workspaceId, path: answer.path }
      : { kind: "file", shown, workspaceId, target: answer.path };

  const written = await lookUp(absolute);
  if (written) return as(written, path);
  let elsewhere = absolute;
  if (isRelative(path) && folder) {
    const inProject = await findInProject(path, folder);
    const found = inProject ? await lookUp(inProject) : null;
    if (inProject && found) return as(found, inProject);
    if (inProject) elsewhere = inProject;
    const home = `~/${path.trim().replace(/^\.[\\/]/, "").replace(/\\/g, "/")}`;
    const atHome = await lookUp(home);
    if (atHome) return as(atHome, isRelative(atHome.path) ? home : atHome.path);
  }
  return { kind: "none", elsewhere };
}

export function openPathBeside(path: string, folder: string, line?: number): void {
  useSideFileStore.getState().show({ path, folder, diff: null, fromChat: true, line });
}
