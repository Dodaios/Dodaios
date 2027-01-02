import { openOutsideFile, type OpenedPath } from "@/components/agentic/editor/editorApi";
import type { ChatDragRef } from "@/components/agentic/paneDrop";
import { fetchTypeahead } from "@/lib/agentChatApi";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { panelWorkspace } from "@/store/ideChat";
import { absoluteFilePath, chatSideFile, useSideFileStore, type BesideDiffContext } from "@/store/sideFile";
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
  try {
    const found = await fetchTypeahead({
      surface: "agent",
      provider: "",
      cwd: folder,
      trigger: "@",
      q: name,
      limit: LOOKUP_LIMIT,
      includeIgnored: true,
    });
    // Folders come back as `path/`, which is how the match tells them from files.
    const entries = found.items.filter((item) => item.kind === "file" || item.kind === "folder").map((item) => item.value);
    const match = matchProjectPath(path, folder, entries);
    return match ? absoluteFilePath(match.path, folder) : null;
  } catch {
    return null; // The lookup is a second chance; without it the path reads as missing.
  }
}

/** Where a path an answer names turned out to be. */
export type LocatedPath =
  /** A file: `shown` is how the File tab reads it, `target` how the server knows it. */
  | { kind: "file"; shown: string; workspaceId: string; target: string }
  /** A folder of the project: the Files tab can show it. */
  | { kind: "folder"; workspaceId: string; path: string }
  /** No workspace to read from, or nothing found; `elsewhere` may still be a folder on the computer. */
  | { kind: "none"; elsewhere: string | null };

function foldCandidate(candidate: string): string {
  const clean = candidate.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  return /^[a-z]:\//i.test(clean) ? clean.toLowerCase() : clean;
}

/**
 * Resolve a clicked chat path from the thread's folder. A relative path
 * can also name a file in a folder the answer named, a concrete file observed
 * earlier in the turn or thread, a unique match deeper in the project, a file
 * in an external folder/worktree the thread touched, or a home-relative path
 * such as Downloads/notes.md.
 */
export async function resolveChatPath(
  workspaceId: string,
  path: string,
  folder: string,
  answerFolders: string[] = [],
  candidates: string[] = [],
  extraFolders: string[] = [],
): Promise<{ target: OpenedPath; absolute: string }> {
  const absolute = absoluteFilePath(path, folder);
  const tried = new Set<string>();
  const open = async (candidate: string) => {
    const key = foldCandidate(candidate);
    tried.add(key);
    const target = await openOutsideFile(workspaceId, candidate, true);
    return { target, absolute: isRelative(target.path) ? candidate : target.path };
  };
  const tryOpen = async (candidate: string) => {
    const key = foldCandidate(candidate);
    if (!key || tried.has(key)) return null;
    try {
      return await open(candidate);
    } catch {
      // Not at this candidate; continue with the next fallback.
      return null;
    }
  };
  try {
    return await open(absolute);
  } catch (error) {
    if (!isRelative(path) || !folder) throw error;
  }
  // Before the project search: the answer's own folder says which copy it means.
  for (const named of answerFolders) {
    const found = await tryOpen(absoluteFilePath(path, named));
    if (found) return found;
  }
  // Next: concrete matching files observed in this turn or earlier in the thread
  // (for example an archive video read in an earlier step or a worktree script).
  for (const candidate of candidates) {
    const found = await tryOpen(candidate);
    if (found) return found;
  }
  const inProject = await findInProject(path, folder);
  if (inProject && inProject !== absolute) {
    const found = await tryOpen(inProject);
    if (found) return found;
  }
  // External folders observed in the thread (e.g. a sibling worktree or media folder).
  for (const dir of extraFolders) {
    const found = await tryOpen(absoluteFilePath(path, dir));
    if (found) return found;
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

/**
 * Resolve a file reference dragged out of a chat answer into its concrete
 * filesystem path before attaching it to a composer. Bare names and shortened
 * package paths are matched against the thread's project index (including
 * gitignored build outputs).
 */
export async function resolveDroppedChatPath(
  ref: ChatDragRef,
  fallbackFolder = "",
): Promise<string> {
  const baseFolder = ref.folder || fallbackFolder;
  const raw = ref.rawPath.trim();
  if (!raw) return "";
  if (!isRelative(raw) || !baseFolder) return absoluteFilePath(raw, baseFolder);
  const inProject = await findInProject(raw, baseFolder);
  if (inProject) return inProject;
  if (ref.answerFolders?.length) return absoluteFilePath(raw, ref.answerFolders[0]);
  return absoluteFilePath(raw, baseFolder);
}

export function openPathBeside(
  path: string,
  folder: string,
  line?: number,
  folders?: string[],
  context?: BesideDiffContext,
): void {
  useSideFileStore.getState().show(chatSideFile(path, folder, line, folders, context));
}
