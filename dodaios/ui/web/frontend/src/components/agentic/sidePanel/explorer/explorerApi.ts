/** The explorer's git reads: what changed in a workspace, and one file's diff. */

import { fill, translate } from "@/i18n";

/** `unchecked`: behind a filter of the repository, so Git cannot tell if it was edited. */
export type ChangeStatus = "modified" | "added" | "deleted" | "untracked" | "conflicted" | "unchecked";

/** Deleted is red; everything an agent added or edited is green. */
export const STATUS_TONE: Record<ChangeStatus, string> = {
  modified: "text-success",
  added: "text-success",
  untracked: "text-success",
  deleted: "text-destructive",
  conflicted: "text-warning",
  unchecked: "text-muted-foreground",
};
export const STATUS_LETTER: Record<ChangeStatus, string> = {
  modified: "M",
  added: "A",
  untracked: "U",
  deleted: "D",
  conflicted: "!",
  unchecked: "?",
};

/** A pane whose coding agent wrote a changed file, read from that agent's own record. */
export interface ChangeAuthor {
  /** The pane's call-sign, e.g. "T3". */
  pane: string;
  history_id: string;
  agent: string;
  display_name: string;
  /** When it last wrote the file (epoch ms); 0 when unknown. */
  last_edit_ms: number;
}

export interface ChangedFile {
  /** POSIX path relative to the workspace root. */
  path: string;
  status: ChangeStatus;
  added: number | null;
  removed: number | null;
  is_directory: boolean;
  /** Newest first; empty when no agent's record names the file (a shell edit, a closed pane). */
  authors?: ChangeAuthor[];
}

export interface WorkspaceChanges {
  workspace_id: string;
  available: boolean;
  branch: string;
  files: ChangedFile[];
  truncated: boolean;
  reason: string;
}

export interface DiffLine {
  kind: "add" | "del" | "ctx";
  text: string;
  old_no: number | null;
  new_no: number | null;
}

export interface DiffHunk {
  header: string;
  lines: DiffLine[];
}

export interface FileDiff {
  workspace_id: string;
  path: string;
  status: ChangeStatus | "unchanged";
  binary: boolean;
  added: number;
  removed: number;
  hunks: DiffHunk[];
  truncated: boolean;
}

export interface FolderFileStat {
  path: string;
  added: number;
  removed: number;
}

export interface FolderFileStats {
  available: boolean;
  files: FolderFileStat[];
}

export async function readJson<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) {
    let message = fill(translate("ide_panes.request_failed"), { status: res.status });
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* keep the status-code message */
    }
    throw new Error(message);
  }
  return (await res.json()) as T;
}

const base = (workspaceId: string) => `/api/agentic-ide/workspaces/${encodeURIComponent(workspaceId)}`;

export function fetchWorkspaceChanges(workspaceId: string): Promise<WorkspaceChanges> {
  return readJson<WorkspaceChanges>(`${base(workspaceId)}/changes`);
}

export interface FileDiffOptions {
  /** Commit SHAs named or created by a turn, checked when the working tree is clean. */
  commits?: string[];
  /** Earliest timestamp (epoch ms) for a turn that touched this file before committing. */
  sinceMs?: number;
}

function diffParams(baseParams: Record<string, string>, options?: FileDiffOptions): URLSearchParams {
  const params = new URLSearchParams(baseParams);
  if (options?.commits?.length) params.set("commits", options.commits.join(","));
  if (options?.sinceMs && options.sinceMs > 0) params.set("since_ms", String(Math.floor(options.sinceMs)));
  return params;
}

export function fetchFileDiff(workspaceId: string, path: string, options?: FileDiffOptions): Promise<FileDiff> {
  return readJson<FileDiff>(`${base(workspaceId)}/diff?${diffParams({ path }, options).toString()}`);
}

export function fetchFolderFileDiff(folder: string, path: string, options?: FileDiffOptions): Promise<FileDiff> {
  return readJson<FileDiff>(`/api/agentic-ide/git/diff?${diffParams({ folder, path }, options).toString()}`);
}

export function fetchFolderFileStats(folder: string, options?: FileDiffOptions): Promise<FolderFileStats> {
  return readJson<FolderFileStats>(`/api/agentic-ide/git/file-stats?${diffParams({ folder }, options).toString()}`);
}

/** The absolute path a terminal drop needs, from the workspace root and a relative path. */
export function absoluteWorkspacePath(root: string, relative: string): string {
  const separator = root.includes("\\") && !root.includes("/") ? "\\" : "/";
  const trimmed = root.replace(/[\\/]+$/, "");
  return `${trimmed}${separator}${relative.split("/").join(separator)}`;
}
