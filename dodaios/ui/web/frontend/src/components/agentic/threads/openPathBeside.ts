import type { DiffFile } from "@/components/agentchat/toolDiff";
import { openOutsideFile, type OpenedPath } from "@/components/agentic/editor/editorApi";
import type { ChatDragRef } from "@/components/agentic/paneDrop";
import { fetchTypeahead } from "@/lib/agentChatApi";
import { absoluteFilePath, useSideFileStore } from "@/store/sideFile";
import { matchProjectPath } from "./projectPathMatch";

/** A path with no drive, no leading slash and no `~`: an answer named it from some folder. */
function isRelative(path: string): boolean {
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

/**
 * Resolve a clicked chat path from the thread's folder. A relative path
 * can also name a file in a folder the answer named, a unique match deeper
 * in the project, or a home-relative path such as Downloads/notes.md.
 */
export async function resolveChatPath(
  workspaceId: string,
  path: string,
  folder: string,
  answerFolders: string[] = [],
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
  // Before the project search: the answer's own folder says which copy it means.
  for (const named of answerFolders) {
    try {
      return await open(absoluteFilePath(path, named));
    } catch {
      // Not in this one; the next place may hold it.
    }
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

export interface BesideDiffContext {
  diff?: DiffFile[] | null;
  commits?: string[];
  sinceMs?: number;
  preferGitDiff?: boolean;
}

export function openPathBeside(
  path: string,
  folder: string,
  line?: number,
  folders?: string[],
  context?: BesideDiffContext,
): void {
  useSideFileStore.getState().show({
    path,
    folder,
    diff: context?.diff?.length ? context.diff : null,
    fromChat: true,
    line,
    folders,
    ...(context?.commits?.length ? { commits: context.commits } : {}),
    ...(context?.sinceMs ? { sinceMs: context.sinceMs } : {}),
    ...(context?.preferGitDiff ? { preferGitDiff: true } : {}),
  });
}
