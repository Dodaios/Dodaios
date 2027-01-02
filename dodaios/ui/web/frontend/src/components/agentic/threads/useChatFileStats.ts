/**
 * Resolves inline `+added −removed` line counts for highlighted file links in
 * a coding-agent turn across every runner.
 *
 * Inline tool-call edits (`turnChanges.edits`) resolve synchronously with zero
 * network traffic. When a finished turn's answer names files not covered by
 * inline tool diffs (e.g. Antigravity path-only edits, Codex `file_change`,
 * shell edits, or already-landed commits), one cached git numstat call fills
 * in the counts for the whole turn at once.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { localPathFromChatHref } from "@/components/agentchat/chatLinks";
import { splitLocation, type FileChangeStat } from "@/components/agentchat/chatPaths";
import { fileRefsInMarkdown, namedFolders } from "@/components/agentchat/fileRefs";
import type { TimelineItem, TurnItem } from "@/components/agentchat/reduce";
import {
  fetchFolderFileStats,
  type FolderFileStat,
} from "@/components/agentic/sidePanel/explorer/explorerApi";
import {
  collectThreadChanges,
  collectTurnChanges,
  matchEditedFile,
  matchesTouchedPath,
  matchFileStat,
  mergeCommits,
  type TurnFileChanges,
} from "./chatFileDiff";

const LOCAL_LINK = /\]\((?:<([^>\n]+)>|([^)\s]+))\)/g;
const CACHE_TTL_MS = 10_000;
const MAX_CACHE_ENTRIES = 64;
const EMPTY_STATS: readonly FolderFileStat[] = [];

interface CacheEntry {
  at: number;
  files?: readonly FolderFileStat[];
  pending?: Promise<readonly FolderFileStat[]>;
}

const statsCache = new Map<string, CacheEntry>();

function cacheKey(folder: string, commits: readonly string[], sinceMs: number): string {
  // Quantise sinceMs to whole seconds (matching git's commit timestamp resolution).
  const sinceSec = sinceMs > 0 ? Math.floor(sinceMs / 1000) : 0;
  return `${folder}|${commits.join(",")}|${sinceSec}`;
}

function loadFolderFileStats(
  folder: string,
  commits: readonly string[],
  sinceMs: number,
  fresh = false,
): Promise<readonly FolderFileStat[]> {
  if (!folder || typeof fetch !== "function") return Promise.resolve(EMPTY_STATS);
  const key = cacheKey(folder, commits, sinceMs);
  const now = Date.now();
  const cached = statsCache.get(key);
  if (!fresh && cached?.pending) return cached.pending;
  if (!fresh && cached?.files && now - cached.at < CACHE_TTL_MS) return Promise.resolve(cached.files);

  const pending = fetchFolderFileStats(folder, {
    commits: commits.length ? [...commits] : undefined,
    sinceMs: sinceMs > 0 ? sinceMs : undefined,
  })
    .then((result) => {
      const files = result?.available && Array.isArray(result.files) ? result.files : EMPTY_STATS;
      statsCache.set(key, { at: Date.now(), files });
      if (statsCache.size > MAX_CACHE_ENTRIES) {
        const oldest = statsCache.keys().next().value;
        if (oldest !== undefined) statsCache.delete(oldest);
      }
      return files;
    })
    .catch(() => {
      statsCache.set(key, { at: Date.now(), files: EMPTY_STATS });
      return EMPTY_STATS;
    });

  statsCache.set(key, { at: cached?.at ?? 0, files: cached?.files, pending });
  return pending;
}

/** Clear the in-memory git file-stat cache (for tests). */
export function clearChatFileStatsCache(): void {
  statsCache.clear();
}

function referencedPaths(markdown: string): string[] {
  if (!markdown) return [];
  const paths = fileRefsInMarkdown(markdown);
  for (const match of markdown.matchAll(LOCAL_LINK)) {
    const local = localPathFromChatHref(match[1] ?? match[2]);
    if (local) paths.push(splitLocation(local).path);
  }
  return paths;
}

function sameChanges(a: TurnFileChanges, b: TurnFileChanges): boolean {
  return a.sinceMs === b.sinceMs
    && a.edits.length === b.edits.length
    && a.touched.length === b.touched.length
    && a.commits.length === b.commits.length
    && a.commits.every((sha, i) => sha === b.commits[i])
    && a.touched.every((path, i) => path === b.touched[i])
    && a.edits.every((edit, i) => {
      const other = b.edits[i];
      return edit.path === other.path && edit.files.length === other.files.length
        && edit.files.every((file, j) => file === other.files[j]);
    });
}

/**
 * The turn's changes, the same object until they differ. Most events of a
 * running turn (a thought, a read, a word of the answer) change no file, and a
 * new object would redraw every file reference of the turn.
 */
function useTurnChanges(turn: TurnItem, active: boolean): TurnFileChanges | null {
  const kept = useRef<TurnFileChanges | null>(null);
  return useMemo(() => {
    const next = active ? collectTurnChanges(turn.blocks, turn.startedMs) : null;
    if (!next || !kept.current || !sameChanges(kept.current, next)) kept.current = next;
    return kept.current;
  }, [active, turn.blocks, turn.startedMs]);
}

/**
 * Returns a `ChatFileStat` lookup function for one rendered `ThreadTurn`, or
 * null when the turn is outside a coding thread (`active` is false).
 */
export function useTurnFileStat(
  turn: TurnItem,
  folder: string,
  getThreadItems: (() => readonly TimelineItem[]) | null,
  active: boolean,
): ((path: string, answerFolders?: string[]) => FileChangeStat | null) | null {
  const turnChanges = useTurnChanges(turn, active);
  const answerTexts = useMemo(() => {
    if (!active || turn.status === "running") return "";
    return turn.blocks
      .filter((block) => block.kind === "text")
      .map((block) => block.text)
      .join("\n");
  }, [active, turn.status, turn.blocks]);

  const gitQuery = useMemo(() => {
    if (!active || !folder || turn.status === "running" || !turnChanges || !answerTexts) return null;
    const refs = referencedPaths(answerTexts);
    if (!refs.length) return null;
    const answerFolders = namedFolders(answerTexts);
    const threadChanges = getThreadItems ? collectThreadChanges(getThreadItems()) : null;
    const commits = mergeCommits(turnChanges.commits, threadChanges?.commits ?? []);
    const unmatchedRefs = refs.filter((ref) => !matchFileStat(ref, folder, answerFolders, turnChanges.edits));
    const hasMultiEdit = refs.some((ref) => (matchEditedFile(ref, folder, answerFolders, turnChanges.edits)?.length ?? 0) > 1);
    if (!unmatchedRefs.length && !hasMultiEdit && !commits.length) return null;
    const sinceMs = unmatchedRefs.some((ref) => matchesTouchedPath(ref, folder, answerFolders, turnChanges.touched))
      ? turnChanges.sinceMs
      : threadChanges && unmatchedRefs.some((ref) => matchesTouchedPath(ref, folder, answerFolders, threadChanges.touched))
        ? threadChanges.sinceMs
        : 0;
    return { key: cacheKey(folder, commits, sinceMs), commits, sinceMs };
  }, [active, folder, turn.status, turnChanges, answerTexts, getThreadItems]);

  const [gitState, setGitState] = useState<{ key: string; files: readonly FolderFileStat[] } | null>(null);
  const gitStats = gitQuery && gitState?.key === gitQuery.key ? gitState.files : EMPTY_STATS;
  const wasRunningRef = useRef(turn.status === "running");

  useEffect(() => {
    if (turn.status === "running") {
      wasRunningRef.current = true;
      return;
    }
    const fresh = wasRunningRef.current;
    wasRunningRef.current = false;
    if (!gitQuery) return;
    let cancelled = false;
    void loadFolderFileStats(folder, gitQuery.commits, gitQuery.sinceMs, fresh).then((files) => {
      if (!cancelled) setGitState({ key: gitQuery.key, files });
    });
    return () => { cancelled = true; };
  }, [folder, turn.status, gitQuery?.key]);

  const lookup = useCallback((path: string, answerFolders?: string[]): FileChangeStat | null => {
    if (!turnChanges) return null;
    const folders = answerFolders ?? [];
    const turnFiles = matchEditedFile(path, folder, folders, turnChanges.edits);
    const fromTurn = matchFileStat(path, folder, folders, turnChanges.edits);
    const preferGit = turn.status !== "running" && (
      !fromTurn || (turnFiles?.length ?? 0) > 1 || Boolean(gitQuery?.commits.length)
    );
    if (preferGit && gitStats.length) {
      const fromGit = matchFileStat(path, folder, folders, gitStats);
      if (fromGit) return fromGit;
    }
    if (fromTurn) return fromTurn;
    if (gitStats.length) {
      const fromGit = matchFileStat(path, folder, folders, gitStats);
      if (fromGit) return fromGit;
    }
    if (getThreadItems) {
      const threadChanges = collectThreadChanges(getThreadItems());
      return matchFileStat(path, folder, folders, threadChanges.edits);
    }
    return null;
  }, [turnChanges, turn.status, folder, gitQuery, gitStats, getThreadItems]);

  return active ? lookup : null;
}
