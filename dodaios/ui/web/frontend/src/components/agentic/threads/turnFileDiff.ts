import type { DiffFile, DiffLine } from "@/components/agentchat/toolDiff";
import { fetchFolderFileDiff, readJson, type FileDiff } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { useSideFileStore } from "@/store/sideFile";
import type { EditedFile, RecordedChange } from "./threadOverviewModel";

/** One turn's change of one file, as Git kept it when the turn ended. */
export function fetchTurnFileDiff(sessionId: string, change: RecordedChange): Promise<FileDiff> {
  const query = new URLSearchParams({ folder: change.folder, path: change.path });
  return readJson<FileDiff>(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(change.turnId)}/file-diff?${query}`,
  );
}

function asDiffFile(diff: FileDiff, path: string): DiffFile {
  const lines = diff.hunks.flatMap((hunk, index): DiffLine[] => [
    ...(index ? [{ kind: "gap", text: "" } as DiffLine] : []),
    ...hunk.lines.map(({ kind, text }) => ({ kind, text })),
  ]);
  return { path, lines, added: diff.added, removed: diff.removed, created: diff.status === "added", truncated: 0 };
}

/** The lines of a changed file: from its calls, else from Git. Empty when neither has any. */
export async function editedFileDiff(file: EditedFile, folder: string, sessionId?: string | null): Promise<DiffFile[]> {
  if (!file.recorded || !sessionId) {
    if (file.files.length || !folder) return file.files;
    return [asDiffFile(await fetchFolderFileDiff(folder, file.path, { sinceMs: file.atMs }), file.path)].filter((diff) => diff.lines.length);
  }
  const kept = await Promise.all(file.recorded.map((change) => fetchTurnFileDiff(sessionId, change)));
  return [...file.files, ...kept.map((diff) => asDiffFile(diff, file.path))].filter((diff) => diff.lines.length);
}

/** Show a changed file beside the conversation, with its change marked. */
export function openEditedFile(file: EditedFile, folder: string, sessionId?: string | null): void {
  const show = (diff: DiffFile[]) => useSideFileStore.getState().show({
    path: file.path, folder, diff: diff.length ? diff : null, ...(diff.length ? {} : { lookupGitDiff: true, sinceMs: file.atMs }),
  });
  if (!file.recorded) show(file.files);
  // Without its kept lines the file itself still opens.
  else void editedFileDiff(file, folder, sessionId).then(show, () => show([]));
}
