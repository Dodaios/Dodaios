/**
 * Pull requests dragged from the sidebar into any input field or composer.
 *
 * Mirrors `threadMentions.ts` and `fileMentions.ts`:
 * - A PR travels under `PR_DRAG_MIME` (so rich composers recognize it mid-drag)
 *   AND as `text/plain` / `text/uri-list` (so any plain `<input>`, `<textarea>`,
 *   `[contenteditable]`, or external app accepts the drop natively).
 * - Inside `ThreadComposer`, a dropped PR lands at the drop caret as `@PR #<n>`,
 *   drawn inline by `MagicWordText` with GitHub's PR icon in its state colour,
 *   and converts to `[PR #<n>](https://github.com/<owner>/<repo>/pull/<n>)` on send.
 * - Inside other composers (`DodaiosComposer`, `AgentComposer`, `VoiceComposer`,
 *   or terminal panes), a drop inserts the PR URL (or `<repo>#<n>`) at the caret.
 */

import { useCallback, useSyncExternalStore, type RefObject } from "react";

export const PR_DRAG_MIME = "application/x-jarvis-pull-request";

export type PullRequestDragState = "open" | "draft" | "queued" | "merged" | "closed";

const VALID_STATES = new Set<PullRequestDragState>(["open", "draft", "queued", "merged", "closed"]);

export interface PullRequestDragPayload {
  number: number;
  state: PullRequestDragState;
  repo: string;
  url: string;
  title: string;
}

export interface PullRequestMention extends PullRequestDragPayload {
  /** Short label shown after `@` inside the composer (`PR #2459`). */
  label: string;
}

export interface PullRequestMentionSpan {
  start: number;
  end: number;
  pr: PullRequestMention;
}

let activeDraggedPr: PullRequestDragPayload | null = null;
const draggedPrListeners = new Set<() => void>();

const knownPrStates = new Map<string, PullRequestDragState>();
const prStateListeners = new Set<() => void>();

function prStateKey(repo: string, number: number): string {
  return `${repo.toLowerCase()}#${number}`;
}

/** Record live or dragged PR states so sent message chips keep the real GitHub icon and colour. */
export function rememberPullRequestStates(
  items: readonly { repo: string; number: number; state: PullRequestDragState }[],
): void {
  let changed = false;
  for (const item of items) {
    if (!item.repo || !Number.isInteger(item.number) || item.number <= 0) continue;
    if (!VALID_STATES.has(item.state)) continue;
    const key = prStateKey(item.repo, item.number);
    if (knownPrStates.get(key) !== item.state) {
      knownPrStates.set(key, item.state);
      changed = true;
    }
  }
  if (changed) {
    for (const listener of prStateListeners) listener();
  }
}

/** Last known GitHub state for `repo#number`, or null when unseen. */
export function knownPullRequestState(repo: string, number: number): PullRequestDragState | null {
  return knownPrStates.get(prStateKey(repo, number)) ?? null;
}

/** Subscribe to the live GitHub state of a pull request for sent chat chips. */
export function usePullRequestState(repo: string, number: number): PullRequestDragState {
  return useSyncExternalStore(
    (listener) => {
      prStateListeners.add(listener);
      return () => { prStateListeners.delete(listener); };
    },
    () => knownPullRequestState(repo, number) ?? "open",
  );
}

/** Record the pull request currently being dragged, or null when the drag ends. */
export function setDraggedPullRequest(pr: PullRequestDragPayload | null): void {
  if (activeDraggedPr === pr) return;
  activeDraggedPr = pr;
  for (const listener of draggedPrListeners) listener();
}

export function draggedPullRequest(): PullRequestDragPayload | null {
  return activeDraggedPr;
}

/** The pull request being dragged right now, for composers that highlight drop targets. */
export function useDraggedPullRequest(): PullRequestDragPayload | null {
  return useSyncExternalStore((listener) => {
    draggedPrListeners.add(listener);
    return () => { draggedPrListeners.delete(listener); };
  }, draggedPullRequest);
}

/** Plain text representation inserted into ordinary inputs, composers, or terminals. */
export function formatPullRequestPlainText(pr: Pick<PullRequestDragPayload, "url" | "repo" | "number">): string {
  if (pr.url) return pr.url;
  if (pr.repo) return `${pr.repo}#${pr.number}`;
  return `PR #${pr.number}`;
}

/** Load a `DataTransfer` with one pull request for both rich composers and plain inputs. */
export function loadPullRequestDrag(dt: DataTransfer, pr: PullRequestDragPayload): void {
  rememberPullRequestStates([pr]);
  dt.effectAllowed = "copy";
  dt.setData(PR_DRAG_MIME, JSON.stringify(pr));
  const plain = formatPullRequestPlainText(pr);
  dt.setData("text/plain", plain);
  if (pr.url) dt.setData("text/uri-list", pr.url);
}

/** True while a drag carries a sidebar pull request (answerable mid-drag from types). */
export function dragCarriesPullRequest(dt: DataTransfer | null): boolean {
  if (!dt) return false;
  return Array.from(dt.types ?? []).includes(PR_DRAG_MIME);
}

/** Read a pull request drag payload from a `DataTransfer`, or null if absent/invalid. */
export function readPullRequestDrag(dt: DataTransfer | null): PullRequestDragPayload | null {
  if (!dt) return null;
  const raw = dt.getData(PR_DRAG_MIME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<PullRequestDragPayload>;
    if (typeof parsed.number !== "number" || !Number.isInteger(parsed.number) || parsed.number <= 0) return null;
    const state: PullRequestDragState = typeof parsed.state === "string" && VALID_STATES.has(parsed.state as PullRequestDragState)
      ? parsed.state as PullRequestDragState
      : "open";
    return {
      number: parsed.number,
      state,
      repo: typeof parsed.repo === "string" ? parsed.repo : "",
      url: typeof parsed.url === "string" ? parsed.url : "",
      title: typeof parsed.title === "string" ? parsed.title : "",
    };
  } catch {
    return null;
  }
}

/**
 * Insert `insert` into `current` at `[start, end]` (or at the end when null),
 * keeping spaces around adjacent words and returning the next caret offset.
 */
export function insertTextAtSelection(
  current: string,
  insert: string,
  start: number | null,
  end: number | null,
): { text: string; caret: number } {
  const from = start === null ? current.length : Math.max(0, Math.min(start, current.length));
  const to = end === null ? from : Math.max(from, Math.min(end, current.length));
  const before = current.slice(0, from);
  const after = current.slice(to);
  const lead = before && !/\s$/.test(before) ? " " : "";
  const tail = after && !/^\s/.test(after) ? " " : "";
  const placed = `${lead}${insert}${tail}`;
  return {
    text: before + placed + after,
    caret: before.length + lead.length + insert.length + (tail ? 1 : 0),
  };
}

/** Unique inline label for a dragged pull request inside one composer draft. */
export function prMentionLabel(
  pr: Pick<PullRequestDragPayload, "number" | "repo">,
  taken: readonly string[] = [],
): string {
  const base = `PR #${pr.number}`;
  if (!taken.includes(base)) return base;
  if (pr.repo) {
    const qualified = `${pr.repo}#${pr.number}`;
    if (!taken.includes(qualified)) return qualified;
  }
  for (let n = 2; ; n++) {
    const numbered = `${base} (${n})`;
    if (!taken.includes(numbered)) return numbered;
  }
}

/** Every place in `text` where a pull request mention still stands whole. */
export function prMentionSpans(text: string, prs: readonly PullRequestMention[]): PullRequestMentionSpan[] {
  const spans: PullRequestMentionSpan[] = [];
  const byLength = [...prs].sort((a, b) => b.label.length - a.label.length);
  const taken = (start: number, end: number) => spans.some((span) => start < span.end && end > span.start);
  for (const pr of byLength) {
    const token = `@${pr.label}`;
    for (let at = text.indexOf(token); at >= 0; at = text.indexOf(token, at + 1)) {
      const end = at + token.length;
      if (/[\p{L}\p{N}_]/u.test(text.charAt(end))) continue;
      if (!taken(at, end)) spans.push({ start: at, end, pr });
    }
  }
  return spans.sort((a, b) => a.start - b.start);
}

/** The text that is sent: every intact PR mention as a Markdown GitHub PR link. */
export function prMentionsToLinks(text: string, prs: readonly PullRequestMention[]): string {
  let out = "";
  let at = 0;
  for (const span of prMentionSpans(text, prs)) {
    const replacement = span.pr.url
      ? `[${span.pr.label}](${span.pr.url})`
      : formatPullRequestPlainText(span.pr);
    out += text.slice(at, span.start) + replacement;
    at = span.end;
  }
  return out + text.slice(at);
}

const GITHUB_PR_LINK = /\[([^[\]\n]{1,200})\]\((https:\/\/github\.com\/([A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+)\/pull\/([1-9]\d*))\)/g;

/** Convert Markdown GitHub PR links in a recalled message back into inline `@PR #n` mentions. */
export function linksToPullRequestMentions(text: string): { text: string; prs: PullRequestMention[] } {
  const prs: PullRequestMention[] = [];
  const back = text.replace(GITHUB_PR_LINK, (_whole, label: string, url: string, repo: string, numStr: string) => {
    const number = Number(numStr);
    let existing = prs.find((row) => row.url === url);
    if (!existing) {
      const cleanLabel = label.replace(/[[\]()@\n\r\t]/g, " ").split(/\s+/).filter(Boolean).join(" ") || `PR #${number}`;
      const unique = prs.some((row) => row.label === cleanLabel)
        ? prMentionLabel({ number, repo }, prs.map((row) => row.label))
        : cleanLabel;
      existing = { label: unique, number, state: knownPullRequestState(repo, number) ?? "open", repo, url, title: "" };
      prs.push(existing);
    }
    return `@${existing.label}`;
  });
  return { text: back, prs };
}

/** Split a sent user message into plain text and inline GitHub PR links. */
export function splitPullRequestLinks(
  text: string,
): Array<{ text: string } | { label: string; url: string; repo: string; number: number }> {
  const parts: Array<{ text: string } | { label: string; url: string; repo: string; number: number }> = [];
  let at = 0;
  for (const match of text.matchAll(GITHUB_PR_LINK)) {
    const start = match.index ?? 0;
    if (start > at) parts.push({ text: text.slice(at, start) });
    parts.push({
      label: match[1],
      url: match[2],
      repo: match[3],
      number: Number(match[4]),
    });
    at = start + match[0].length;
  }
  if (at < text.length) parts.push({ text: text.slice(at) });
  return parts;
}

/** Per-thread draft storage for dragged inline pull request mentions. */
export const draftPrMentions = new Map<string, PullRequestMention[]>();

/** Build or reuse a `PullRequestMention` for a dropped sidebar pull request. */
export function prepareDroppedPrMention(
  payload: PullRequestDragPayload,
  existing: readonly PullRequestMention[],
): { mention: PullRequestMention; isNew: boolean } {
  rememberPullRequestStates([payload]);
  const known = existing.find((row) =>
    (payload.url && row.url === payload.url)
    || (row.repo.toLowerCase() === payload.repo.toLowerCase() && row.number === payload.number),
  );
  if (known) return { mention: known, isNew: false };
  const label = prMentionLabel(payload, existing.map((row) => row.label));
  return {
    mention: { ...payload, label },
    isNew: true,
  };
}

/** Drop handler for composers that insert plain PR URLs at the active selection or chip field. */
export function usePullRequestTextDrop(opts: {
  fieldRef?: RefObject<{ getDraft: () => { text: string }; insertText: (text: string) => void; focus: () => void } | null>;
  inputRef: RefObject<HTMLTextAreaElement | HTMLInputElement | null>;
  getText: () => string;
  setText: (next: string) => void;
}) {
  const { fieldRef, inputRef, getText, setText } = opts;
  const carryingPr = useDraggedPullRequest() !== null;
  const onDropPullRequest = useCallback(
    (pr: PullRequestDragPayload) => {
      const text = formatPullRequestPlainText(pr);
      const field = fieldRef?.current;
      if (field) {
        const existing = field.getDraft().text;
        const prefix = existing && !/\s$/.test(existing) ? " " : "";
        field.insertText(`${prefix}${text} `);
        field.focus();
        return;
      }
      const box = inputRef.current;
      const placed = insertTextAtSelection(
        getText(),
        text,
        box?.selectionStart ?? null,
        box?.selectionEnd ?? null,
      );
      setText(placed.text);
      box?.focus();
      requestAnimationFrame(() => box?.setSelectionRange(placed.caret, placed.caret));
    },
    [fieldRef, inputRef, getText, setText],
  );
  return { carryingPr, onDropPullRequest };
}
