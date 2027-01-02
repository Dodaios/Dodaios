/**
 * Match a file reference clicked inside a coding-agent answer to what that
 * turn (or thread) changed, across every runner.
 *
 * Runners differ in what their tool streams carry:
 * - Claude Code, OpenCode, Grok Build, Kimi, Cursor, Codex `apply_patch`,
 *   Antigravity (with content args) and ACP `diff` blocks carry inline
 *   before/after lines (`toolDiff`).
 * - Antigravity path-only edits and Codex `file_change` carry only the file
 *   path (`touched`); shell edits (`sed`, scripts) carry no edit tool at all.
 *
 * So each turn records three things: inline `edits`, `touched` file paths, and
 * `commits` named in its prose or shell outputs. Clicking a file link matches
 * inline edits first (even across bare names or worktree prefixes) and passes
 * commit/turn context so the side File tab can fall back to git diff for
 * uncommitted or already-landed changes.
 */
import type { FileChangeStat } from "@/components/agentchat/chatPaths";
import type { TimelineItem, TurnBlock } from "@/components/agentchat/reduce";
import { isDiffTool, toolDiff, type DiffFile } from "@/components/agentchat/toolDiff";
import { absoluteFilePath } from "@/store/sideFile";
import type { EditedFile } from "./threadOverviewModel";

const MAX_COMMITS = 5;
const SHELL_TOOL = /bash|shell|powershell|pwsh|exec|command|terminal|run_command/i;
const PROSE_COMMIT = /\b(?:commit|sha|rev|revision|merged|landed)\b[^a-f0-9\n]{0,16}`?([0-9a-f]{7,40})`?\b/gi;
const MARKED_COMMIT = /(?:`|\()([0-9a-f]{8,40})(?:`|\))/gi;
const SHELL_COMMIT_SUMMARY = /^\[[^\]\n]*?\b([0-9a-f]{7,40})\]/gm;
const SHELL_COMMIT_PAREN = /\b(?:landed|contains|merged|commit)\b[^)\n]{0,80}\(([0-9a-f]{7,40})\)/gi;
const FULL_SHA = /\b[0-9a-f]{40}\b/g;
const PATH_KEYS = ["file_path", "path", "notebook_path", "filename", "file", "filePath", "TargetFile", "Path", "target_file"] as const;

export interface TurnFileChanges {
  /** Files with inline tool-call diffs in this scope (including sub-agents). */
  edits: EditedFile[];
  /** Every file path touched by an editing tool in this scope (with or without inline lines). */
  touched: string[];
  /** Commit SHAs named in prose or created by shell commands, most relevant first. */
  commits: string[];
  /** Earliest timestamp (epoch ms) for git-base lookup when an edit tool carried no lines. */
  sinceMs: number;
}

function normPath(path: string): string {
  return path.trim().replace(/\\/g, "/").replace(/^\.\//, "").replace(/\/+$/, "");
}

function isAbsolute(path: string): boolean {
  return /^(?:[a-z]:\/|\/|~(?:\/|$))/i.test(path);
}

function isWindowsLike(path: string): boolean {
  return /^[a-z]:[\\/]/i.test(path) || path.includes("\\");
}

function stripFolderPrefix(path: string, folder: string): string | null {
  const clean = normPath(path);
  const root = normPath(folder);
  if (!clean || !root) return null;
  const fold = isWindowsLike(path) || isWindowsLike(folder);
  const left = fold ? clean.toLowerCase() : clean;
  const base = fold ? root.toLowerCase() : root;
  if (left.startsWith(`${base}/`)) return clean.slice(root.length + 1);
  return null;
}

function commandText(input: unknown): string {
  if (typeof input === "string") return input;
  if (!input || typeof input !== "object" || Array.isArray(input)) return "";
  const obj = input as Record<string, unknown>;
  for (const key of ["command", "cmd", "script", "commands", "CommandLine"]) {
    const val = obj[key];
    if (typeof val === "string") return val;
    if (Array.isArray(val)) return val.map(String).join(" ");
  }
  return "";
}

function outputText(output: unknown): string {
  if (typeof output === "string") return output;
  if (!output) return "";
  try {
    return JSON.stringify(output);
  } catch {
    return "";
  }
}

/** The files an editing call names, for the runners whose calls carry no lines. */
export function touchedInputPaths(input: unknown): string[] {
  if (!input || typeof input !== "object" || Array.isArray(input)) return [];
  const obj = input as Record<string, unknown>;
  const found: string[] = [];
  if (Array.isArray(obj.changes)) {
    for (const entry of obj.changes) {
      if (entry && typeof entry === "object" && typeof (entry as Record<string, unknown>).path === "string") {
        const value = String((entry as Record<string, unknown>).path).trim();
        if (value) found.push(value);
      }
    }
  }
  for (const key of PATH_KEYS) {
    const value = obj[key];
    if (typeof value === "string" && value.trim()) {
      found.push(value.trim());
      break;
    }
  }
  return found;
}

function looksLikeCommitSha(token: string): boolean {
  if (token.length === 40) return true;
  // Short tokens require both digits and hex letters (or >=10 chars with a digit) to avoid plain numbers/words.
  return (/[0-9]/.test(token) && /[a-f]/.test(token)) || (token.length >= 10 && /[0-9]/.test(token));
}

function pushCommit(out: string[], seen: Set<string>, raw: string, strict = false): void {
  const sha = raw.trim().toLowerCase();
  if (!sha || seen.has(sha) || !/^[0-9a-f]{7,40}$/.test(sha)) return;
  if (strict && !looksLikeCommitSha(sha)) return;
  seen.add(sha);
  out.push(sha);
}

/** What one block adds on its own, its sub-agent's blocks left out. */
interface BlockChanges {
  files: readonly DiffFile[];
  touched: readonly string[];
  prose: readonly string[];
  shell: readonly string[];
}

/**
 * The reducer replaces a block it changes and keeps every other one, so an
 * event of a running turn only scans the block it is about, not the whole
 * thread's text and shell output again.
 */
const BLOCK_CHANGES = new WeakMap<TurnBlock, BlockChanges>();

function blockChanges(block: TurnBlock): BlockChanges {
  const known = BLOCK_CHANGES.get(block);
  if (known) return known;
  const changes = scanBlock(block);
  BLOCK_CHANGES.set(block, changes);
  return changes;
}

function scanBlock(block: TurnBlock): BlockChanges {
  const prose: string[] = [];
  const shell: string[] = [];
  const seen = new Set<string>();
  if (block.kind === "text") {
    for (const match of block.text.matchAll(PROSE_COMMIT)) pushCommit(prose, seen, match[1], true);
    for (const match of block.text.matchAll(MARKED_COMMIT)) pushCommit(prose, seen, match[1], true);
  }
  if (block.kind !== "tool" || block.isError || block.output === null) return { files: [], touched: [], prose, shell };

  const files = (toolDiff(block.name, block.input, block.output) ?? []).filter((file) => file.path);
  const touched = files.length ? files.map((file) => file.path)
    : isDiffTool(block.name) ? touchedInputPaths(block.input) : [];
  const out = SHELL_TOOL.test(block.name) ? outputText(block.output) : "";
  if (out) {
    for (const match of out.matchAll(SHELL_COMMIT_SUMMARY)) pushCommit(shell, seen, match[1]);
    for (const match of out.matchAll(SHELL_COMMIT_PAREN)) pushCommit(shell, seen, match[1], true);
    if (/commit|agent_land/i.test(commandText(block.input))) {
      for (const match of out.matchAll(FULL_SHA)) pushCommit(shell, seen, match[0]);
    }
  }
  return { files, touched, prose, shell };
}

function collectBlocks(
  blocks: readonly TurnBlock[],
  byPath: Map<string, EditedFile>,
  touched: Set<string>,
  proseCommits: string[],
  proseSeen: Set<string>,
  shellCommits: string[],
  shellSeen: Set<string>,
  starts: number[],
): void {
  for (const block of blocks) {
    if (block.kind === "tool" && block.subagent?.blocks.length) {
      collectBlocks(block.subagent.blocks, byPath, touched, proseCommits, proseSeen, shellCommits, shellSeen, starts);
    }
    const own = blockChanges(block);
    const blockMs = block.kind === "tool" ? block.startedMs : 0;
    for (const sha of own.prose) pushCommit(proseCommits, proseSeen, sha);
    for (const sha of own.shell) pushCommit(shellCommits, shellSeen, sha);
    for (const path of own.touched) touched.add(path);
    if (own.touched.length && blockMs > 0) starts.push(blockMs);
    for (const file of own.files) {
      const key = normPath(file.path);
      const row = byPath.get(key) ?? { path: file.path, added: 0, removed: 0, files: [], atMs: 0 };
      row.added += file.added;
      row.removed += file.removed;
      row.files.push(file);
      row.atMs = Math.max(row.atMs, blockMs);
      byPath.set(key, row);
    }
  }
}

export function mergeCommits(...groups: readonly (readonly string[])[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const group of groups) {
    for (const sha of group) {
      pushCommit(out, seen, sha);
      if (out.length >= MAX_COMMITS) return out;
    }
  }
  return out;
}

/**
 * One scan per state of a turn or a thread.
 *
 * Every file reference an answer draws asks for these while React renders:
 * its drag target and its change count each walk the whole thread, a regex
 * pass over every text block and shell output. Unkept, the cost was the number
 * of references drawn times the size of the thread: 5.9 s of 9.9 s when a
 * thread of 100 turns was opened, on a return visit as on the first
 * (measured 2026-12-15). The reducer never changes a list in place, so the
 * list itself tells whether its answer still holds.
 */
const TURN_CHANGES = new WeakMap<readonly TurnBlock[], Map<number, TurnFileChanges>>();
const THREAD_CHANGES = new WeakMap<readonly TimelineItem[], TurnFileChanges>();

/** The kept answer is shared by every caller: nobody may reorder or extend it. */
function sealed(changes: TurnFileChanges): TurnFileChanges {
  Object.freeze(changes.edits);
  Object.freeze(changes.touched);
  Object.freeze(changes.commits);
  return Object.freeze(changes);
}

/** Collect inline edits, touched edit paths, and commit refs from one turn's blocks. */
export function collectTurnChanges(blocks: readonly TurnBlock[], startedMs = 0): TurnFileChanges {
  const known = TURN_CHANGES.get(blocks)?.get(startedMs);
  if (known) return known;
  const changes = sealed(scanTurnChanges(blocks, startedMs));
  const byStart = TURN_CHANGES.get(blocks) ?? new Map<number, TurnFileChanges>();
  byStart.set(startedMs, changes);
  TURN_CHANGES.set(blocks, byStart);
  return changes;
}

function scanTurnChanges(blocks: readonly TurnBlock[], startedMs: number): TurnFileChanges {
  const byPath = new Map<string, EditedFile>();
  const touched = new Set<string>();
  const proseCommits: string[] = [];
  const proseSeen = new Set<string>();
  const shellCommits: string[] = [];
  const shellSeen = new Set<string>();
  const starts: number[] = startedMs > 0 ? [startedMs] : [];
  collectBlocks(blocks, byPath, touched, proseCommits, proseSeen, shellCommits, shellSeen, starts);
  // Newest prose mentions and newest shell commits first.
  const commits = mergeCommits([...proseCommits].reverse(), [...shellCommits].reverse());
  return {
    edits: [...byPath.values()].sort((a, b) => b.atMs - a.atMs),
    touched: [...touched],
    commits,
    sinceMs: starts.length ? Math.min(...starts) : 0,
  };
}

/** Collect inline edits, touched edit paths, and commit refs across a thread's turns. */
export function collectThreadChanges(items: readonly TimelineItem[]): TurnFileChanges {
  const known = THREAD_CHANGES.get(items);
  if (known) return known;
  const changes = sealed(scanThreadChanges(items));
  THREAD_CHANGES.set(items, changes);
  return changes;
}

function scanThreadChanges(items: readonly TimelineItem[]): TurnFileChanges {
  const byPath = new Map<string, EditedFile>();
  const touched = new Set<string>();
  const proseCommits: string[] = [];
  const proseSeen = new Set<string>();
  const shellCommits: string[] = [];
  const shellSeen = new Set<string>();
  const starts: number[] = [];
  for (const item of items) {
    if (item.type !== "turn") continue;
    if (item.startedMs > 0) starts.push(item.startedMs);
    collectBlocks(item.blocks, byPath, touched, proseCommits, proseSeen, shellCommits, shellSeen, starts);
  }
  const commits = mergeCommits([...proseCommits].reverse(), [...shellCommits].reverse());
  return {
    edits: [...byPath.values()].sort((a, b) => b.atMs - a.atMs),
    touched: [...touched],
    commits,
    sinceMs: starts.length ? Math.min(...starts) : 0,
  };
}

interface Candidate {
  item: unknown;
  /** The path as recorded, normalized. */
  path: string;
  /** The same path under the thread's folder. */
  absolute: string;
}

/** A list's paths by lower-case file name: every match below ends in the clicked name. */
const CANDIDATES = new WeakMap<object, { folder: string; byName: Map<string, Candidate[]> }>();

function fileName(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1).toLowerCase();
}

function candidatesNamed<T>(
  name: string,
  folder: string,
  items: readonly T[],
  pathOf: (item: T) => string,
): readonly Candidate[] {
  let index = CANDIDATES.get(items);
  if (index?.folder !== folder) {
    index = { folder, byName: new Map() };
    for (const item of items) {
      const path = normPath(pathOf(item));
      const absolute = folder ? normPath(absoluteFilePath(pathOf(item), folder)) : path;
      const named = index.byName.get(fileName(path));
      if (named) named.push({ item, path, absolute });
      else index.byName.set(fileName(path), [{ item, path, absolute }]);
    }
    CANDIDATES.set(items, index);
  }
  return index.byName.get(name) ?? [];
}

function matchPathCandidates<T>(
  clickedPath: string,
  folder: string,
  answerFolders: readonly string[],
  items: readonly T[],
  pathOf: (item: T) => string,
): T[] {
  const trimmed = clickedPath.trim();
  if (!trimmed || /[\\/]$/.test(trimmed)) return [];
  const raw = normPath(trimmed);
  if (!raw) return [];
  const named = candidatesNamed(fileName(raw), folder, items, pathOf);
  if (!named.length) return [];

  const exactTargets = new Set<string>([raw]);
  const relFromFolder = stripFolderPrefix(trimmed, folder);
  if (relFromFolder) exactTargets.add(relFromFolder);
  if (folder) exactTargets.add(normPath(absoluteFilePath(trimmed, folder)));
  for (const named of answerFolders) {
    if (named) exactTargets.add(normPath(absoluteFilePath(trimmed, named)));
  }
  const exactTargetsLower = new Set([...exactTargets].map((value) => value.toLowerCase()));

  // Pass 1: exact normalized path match (absolute or relative).
  const exactCase: T[] = [];
  const exactLoose: T[] = [];
  for (const { item, path: cand, absolute: candAbs } of named) {
    if (exactTargets.has(cand) || exactTargets.has(candAbs)) {
      exactCase.push(item as T);
    } else if (exactTargetsLower.has(cand.toLowerCase()) || exactTargetsLower.has(candAbs.toLowerCase())) {
      exactLoose.push(item as T);
    }
  }
  if (exactCase.length) return exactCase;
  if (exactLoose.length) return exactLoose;

  // Pass 2: unique suffix / basename match (e.g. `ThreadTimeline.tsx` or repo-relative path matching a worktree edit).
  const suffixTarget = !isAbsolute(raw) ? raw : relFromFolder;
  if (!suffixTarget) return [];
  const tail = `/${suffixTarget}`;
  const tailLower = tail.toLowerCase();
  const targetLower = suffixTarget.toLowerCase();

  const suffixCase: T[] = [];
  const suffixLoose: T[] = [];
  for (const { item, path: cand, absolute: candAbs } of named) {
    if (cand === suffixTarget || cand.endsWith(tail) || candAbs.endsWith(tail)) {
      suffixCase.push(item as T);
    } else if (
      cand.toLowerCase() === targetLower
      || cand.toLowerCase().endsWith(tailLower)
      || candAbs.toLowerCase().endsWith(tailLower)
    ) {
      suffixLoose.push(item as T);
    }
  }
  const hits = suffixCase.length ? suffixCase : suffixLoose;
  // Never guess between two distinct edited files that share a bare name.
  const distinct = new Set(hits.map((item) => normPath(pathOf(item)).toLowerCase()));
  return distinct.size === 1 ? hits : [];
}

/**
 * Find the edited file(s) matching a clicked chat reference (`ThreadTimeline.tsx`,
 * `threads/ThreadTimeline.tsx`, or an absolute path), returning `null` when none
 * or several distinct files match.
 */
export function matchEditedFile(
  clickedPath: string,
  folder: string,
  answerFolders: readonly string[],
  candidates: readonly EditedFile[],
): DiffFile[] | null {
  const hits = matchPathCandidates(clickedPath, folder, answerFolders, candidates, (item) => item.path);
  if (!hits.length) return null;
  const files = hits.flatMap((hit) => hit.files);
  return files.length ? files : null;
}

/** Minimal path + line counts shape shared by inline `EditedFile`s and git file stats. */
export interface FileStatEntry {
  path: string;
  added: number;
  removed: number;
}

/**
 * Resolve `+added −removed` line counts for a file reference from inline edits
 * or git file stats, returning null when unchanged or ambiguous.
 */
export function matchFileStat(
  clickedPath: string,
  folder: string,
  answerFolders: readonly string[],
  candidates: readonly FileStatEntry[],
): FileChangeStat | null {
  const hits = matchPathCandidates(clickedPath, folder, answerFolders, candidates, (item) => item.path);
  if (!hits.length) return null;
  let added = 0;
  let removed = 0;
  for (const hit of hits) {
    added += hit.added;
    removed += hit.removed;
  }
  return added > 0 || removed > 0 ? { added, removed } : null;
}

/** Whether an editing tool without inline diff lines touched the clicked path. */
export function matchesTouchedPath(
  clickedPath: string,
  folder: string,
  answerFolders: readonly string[],
  touched: readonly string[],
): boolean {
  return matchPathCandidates(clickedPath, folder, answerFolders, touched, (item) => item).length > 0;
}
