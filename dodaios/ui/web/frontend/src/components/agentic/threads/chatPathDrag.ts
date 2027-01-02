import { isAbsoluteChatPath, isHtmlPath, type ChatDragInfo } from "@/components/agentchat/chatPaths";
import type { TimelineItem, ToolBlock, TurnItem } from "@/components/agentchat/reduce";
import { toolDiff } from "@/components/agentchat/toolDiff";
import { prefetchBesideFile } from "@/components/agentic/sidePanel/file/sideFileWorkspace";
import { absoluteFilePath, chatSideFile, useSideFileStore, type SideFile } from "@/store/sideFile";
import { collectThreadChanges, collectTurnChanges, matchEditedFile, matchesTouchedPath, mergeCommits } from "./chatFileDiff";
import { resolveThreadPathContext } from "./threadFilePaths";

/**
 * Resolve a file reference inside a thread answer into a draggable workspace
 * path. Edited files match synchronously to their exact repo path; other
 * relative names carry `chatRef` so the drop target resolves them against the
 * project index (including gitignored build outputs).
 */
export function resolveThreadChatDrag(
  path: string,
  folder: string,
  folders: string[] | undefined,
  turn: TurnItem | null,
  items: readonly TimelineItem[] | null,
): ChatDragInfo | null {
  const trimmed = path.trim();
  if (!trimmed) return null;
  const answerFolders = folders ?? [];
  const turnChanges = turn ? collectTurnChanges(turn.blocks, turn.startedMs) : null;
  const threadChanges = items ? collectThreadChanges(items) : null;
  const matched = (turnChanges ? matchEditedFile(trimmed, folder, answerFolders, turnChanges.edits) : null)
    ?? (threadChanges ? matchEditedFile(trimmed, folder, answerFolders, threadChanges.edits) : null);
  if (matched?.[0]?.path) {
    return { path: absoluteFilePath(matched[0].path, folder) };
  }
  const candidate = absoluteFilePath(trimmed, folder);
  if (!candidate) return null;
  if (!isAbsoluteChatPath(trimmed) && folder) {
    return {
      path: candidate,
      chatRef: {
        rawPath: trimmed,
        folder,
        ...(answerFolders.length ? { answerFolders } : {}),
      },
    };
  }
  return { path: candidate };
}

/**
 * The side file a path named in a thread answer opens: the thread's folder,
 * and the change the turn or the thread made to it (tool diff, commits, start
 * time). Built once per click or hover, so both ask for the same reads.
 */
export function threadChatSideFile(
  path: string,
  folder: string,
  line: number | undefined,
  folders: string[] | undefined,
  turn: TurnItem | null,
  items: readonly TimelineItem[] | null,
): SideFile {
  const answerFolders = folders ?? [];
  const turnChanges = turn ? collectTurnChanges(turn.blocks, turn.startedMs) : null;
  const threadChanges = items ? collectThreadChanges(items) : null;
  const turnDiff = turnChanges ? matchEditedFile(path, folder, answerFolders, turnChanges.edits) : null;
  const diff = turnDiff
    ?? (threadChanges ? matchEditedFile(path, folder, answerFolders, threadChanges.edits) : null);
  const commits = mergeCommits(turnChanges?.commits ?? [], threadChanges?.commits ?? []);
  const sinceMs = turnDiff ? undefined
    : turnChanges && matchesTouchedPath(path, folder, answerFolders, turnChanges.touched) ? turnChanges.sinceMs
      : threadChanges && matchesTouchedPath(path, folder, answerFolders, threadChanges.touched) ? threadChanges.sinceMs
        : undefined;
  const preferGitDiff = turn
    ? turn.status !== "running" && (!turnDiff || turnDiff.length > 1 || commits.length > 0)
    : true;
  const { candidates, extraFolders } = resolveThreadPathContext(path, folder, answerFolders, turn, items);
  return chatSideFile(path, folder, line, folders, { diff, commits, sinceMs, preferGitDiff, candidates, extraFolders });
}

/** Open a file or folder named in a thread answer beside the conversation with diff context. */
export function openThreadChatPath(
  path: string,
  folder: string,
  line: number | undefined,
  folders: string[] | undefined,
  turn: TurnItem | null,
  items: readonly TimelineItem[] | null,
): void {
  const side = threadChatSideFile(path, folder, line, folders, turn, items);
  // An HTML file named without a line is a page to look at, not code to read.
  if (!line && !side.diff?.length && isHtmlPath(path)) {
    void import("./openHtmlLink").then((module) => module.openHtmlLink(path, folder));
    return;
  }
  // A folder opens in the Explorer's tree; the File tab's flat listing is for files.
  if (/[\\/]$/.test(path.trim())) {
    void import("./openChatPathInExplorer").then((module) => module.openChatPathInExplorer(path, folder));
    return;
  }
  useSideFileStore.getState().show(side);
}

/**
 * Start reading a file named in a thread answer, and its changes, before the
 * click lands: on hover, or at once on a press (`opening`).
 */
export function prefetchThreadChatPath(
  path: string,
  folder: string,
  folders: string[] | undefined,
  turn: TurnItem | null,
  items: readonly TimelineItem[] | null,
  opening: boolean,
): void {
  if (!path.trim() || /[\\/]$/.test(path.trim())) return;
  prefetchBesideFile(threadChatSideFile(path, folder, undefined, folders, turn, items), { opening });
}

/**
 * The side file a work-log step opens: the step's own edit when the tool
 * recorded one, else the file's git change since the step (and the thread's
 * commits) for an edit the tool did not spell out.
 */
export function threadStepSideFile(
  block: ToolBlock,
  kind: string,
  path: string,
  folder: string,
  items: readonly TimelineItem[] | null,
): SideFile {
  const diff = block.isError ? null : toolDiff(block.name, block.input, block.output);
  const { candidates, extraFolders } = !isAbsoluteChatPath(path) && items?.length
    ? resolveThreadPathContext(path, folder, [], null, items)
    : { candidates: [], extraFolders: [] };
  const resolvedContext = {
    ...(kind === "list" ? { fromChat: true } : {}),
    ...(candidates.length ? { candidates } : {}),
    ...(extraFolders.length ? { extraFolders } : {}),
  };
  if (!diff?.length && (kind === "edit" || kind === "write") && !block.isError) {
    const commits = items ? collectThreadChanges(items).commits : [];
    return {
      path,
      folder,
      diff: null,
      lookupGitDiff: true,
      ...(commits.length ? { commits } : {}),
      ...(block.startedMs > 0 ? { sinceMs: block.startedMs } : {}),
      ...resolvedContext,
    };
  }
  return { path, folder, diff: diff?.length ? diff : null, ...resolvedContext };
}
