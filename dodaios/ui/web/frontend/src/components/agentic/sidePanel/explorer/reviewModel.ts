import type { DiffFile } from "@/components/agentchat/toolDiff";
import type { EditedFile, RecordedChange } from "../../threads/threadOverviewModel";
import { projectPath } from "../../threads/threadPaths";
import { workspaceRelativePath } from "../../editor/filePrefetch";
import { absoluteFilePath } from "@/store/sideFile";
import type { IdeWorkspace } from "@/store/ideChat";
import type { ChangedFile } from "./explorerApi";

export interface ReviewRow {
  id: string;
  path: string;
  absolute: string;
  project: IdeWorkspace | null;
  added: number | null;
  removed: number | null;
  edits?: DiffFile[];
  /** Changes Git kept for the turns that made them (`turn_files`). */
  recorded?: RecordedChange[];
  status?: ChangedFile["status"];
}

/** A tool may alternate between relative and absolute paths, including on Windows.
 * Match only known roots. An outside edit remains readable from its recorded patch. */
export function recordedRows(edits: EditedFile[], workspace: IdeWorkspace | null, others: IdeWorkspace[]): ReviewRow[] {
  const roots = [...(workspace ? [workspace] : []), ...others].sort((a, b) => b.path.length - a.path.length);
  const rows = new Map<string, ReviewRow>();
  for (const edit of edits) {
    const absolute = absoluteFilePath(edit.path, workspace?.path ?? "").replace(/\\/g, "/");
    const id = /^[a-z]:\//i.test(absolute) ? absolute.toLowerCase() : absolute;
    const project = roots.find((root) => workspaceRelativePath(absolute, root.path)) ?? null;
    const path = workspaceRelativePath(absolute, project?.path) ?? projectPath(absolute, "");
    const prev = rows.get(id);
    const edits = [...(prev?.edits ?? []), ...edit.files];
    const recorded = [...(prev?.recorded ?? []), ...(edit.recorded ?? [])];
    rows.set(id, {
      id, path, absolute, project,
      added: (prev?.added ?? 0) + edit.added,
      removed: (prev?.removed ?? 0) + edit.removed,
      ...(edits.length ? { edits } : {}),
      ...(recorded.length ? { recorded } : {}),
    });
  }
  return [...rows.values()];
}

export function workingRows(files: ChangedFile[], project: IdeWorkspace): ReviewRow[] {
  return files.filter((file) => !file.is_directory).map(({ path, status, added, removed }) => ({
    id: path, path, absolute: absoluteFilePath(path, project.path), project, status, added, removed,
  }));
}

export interface ReviewFolder {
  folders: Map<string, ReviewFolder>;
  files: ReviewRow[];
}

export function changeTree(rows: ReviewRow[]): ReviewFolder {
  const tree: ReviewFolder = { folders: new Map(), files: [] };
  for (const row of rows) {
    let node = tree;
    for (const part of row.path.split("/").slice(0, -1).filter(Boolean)) {
      if (!node.folders.has(part)) node.folders.set(part, { folders: new Map(), files: [] });
      node = node.folders.get(part)!;
    }
    node.files.push(row);
  }
  return tree;
}
