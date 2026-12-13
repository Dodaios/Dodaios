import { isAbsoluteChatPath, type ChatDragInfo } from "@/components/agentchat/chatPaths";
import type { TimelineItem, TurnItem } from "@/components/agentchat/reduce";
import { absoluteFilePath } from "@/store/sideFile";
import { collectThreadChanges, collectTurnChanges, matchEditedFile, matchesTouchedPath, mergeCommits } from "./chatFileDiff";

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

/** Open a file or folder named in a thread answer beside the conversation with diff context. */
export function openThreadChatPath(
  path: string,
  folder: string,
  line: number | undefined,
  folders: string[] | undefined,
  turn: TurnItem | null,
  items: readonly TimelineItem[] | null,
): void {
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
  void import("./openPathBeside").then((module) =>
    module.openPathBeside(path, folder, line, folders, { diff, commits, sinceMs, preferGitDiff }),
  );
}
