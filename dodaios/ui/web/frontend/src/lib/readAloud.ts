import { useSyncExternalStore } from "react";

/**
 * Reading an answer aloud with the person's own voice (POST /api/tts/read-aloud).
 *
 * One answer reads at a time, anywhere in the app: starting another stops the
 * first. A long answer is spoken in stretches: the first is short so the voice
 * starts quickly, and the next stretch is synthesised while the current one plays.
 * Pausing holds the current audio element and remaining stretches so resuming
 * continues from the exact spot where it stopped instead of restarting.
 */

export type ReadAloudPhase = "loading" | "playing" | "paused" | "error";
export interface ReadAloudState {
  /** The answer being read (the caller's key), or null when nothing reads. */
  id: string | null;
  phase: ReadAloudPhase | null;
  error: "" | "empty" | "access" | "limit" | "voice" | "playback";
  /** Optional coding-thread session id, so the top bar can jump back to it. */
  sessionId: string | null;
}

export interface ReadAloudOptions {
  sessionId?: string | null;
}

const IDLE: ReadAloudState = { id: null, phase: null, error: "", sessionId: null };
let state: ReadAloudState = IDLE;
const listeners = new Set<() => void>();
let session = 0;
let request: AbortController | null = null;
let activeMarkdown = "";
let audio: HTMLAudioElement | null = null;
let finishPlayback: (() => void) | null = null;
let failPlayback: ((error: unknown) => void) | null = null;
let resumeGate: (() => void) | null = null;
let errorTimer: number | undefined;

function set(next: ReadAloudState): void {
  state = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The read-aloud state for one answer: idle unless that answer is the one reading. */
export function useReadAloud(id: string): { phase: ReadAloudPhase | null; error: ReadAloudState["error"] } {
  const current = useSyncExternalStore(subscribe, () => state);
  return current.id === id ? { phase: current.phase, error: current.error } : { phase: null, error: "" };
}

/** The app-wide read-aloud state, for top-bar chrome that controls playback from any screen. */
export function useActiveReadAloud(): ReadAloudState {
  return useSyncExternalStore(subscribe, () => state);
}

const REASONING_TAGS = ["think", "thinking", "thought", "reasoning", "antthinking"] as const;

function matchReasoningTag(lower: string, pos: number): { tag: string; isClose: boolean; end: number } | null {
  if (pos >= lower.length || lower[pos] !== "<") return null;
  let i = pos + 1;
  const isClose = i < lower.length && lower[i] === "/";
  if (isClose) i += 1;
  for (const tag of REASONING_TAGS) {
    if (!lower.startsWith(tag, i)) continue;
    let after = i + tag.length;
    if (after >= lower.length) continue;
    if (isClose) {
      while (after < lower.length && " \t\r\n".includes(lower[after])) after += 1;
      if (after < lower.length && lower[after] === ">") return { tag, isClose: true, end: after + 1 };
    } else if ("> \t\r\n/".includes(lower[after])) {
      const closeGt = lower.indexOf(">", after);
      if (closeGt !== -1) return { tag, isClose: false, end: closeGt + 1 };
    }
  }
  return null;
}

function fenceOpener(text: string, pos: number): { marker: string; end: number } | null {
  const n = text.length;
  let i = pos;
  let spaces = 0;
  while (i < n && text[i] === " " && spaces < 3) { i += 1; spaces += 1; }
  if (i >= n || (text[i] !== "`" && text[i] !== "~")) return null;
  const ch = text[i];
  let j = i;
  while (j < n && text[j] === ch) j += 1;
  if (j - i < 3) return null;
  const nl = text.indexOf("\n", j);
  const end = nl === -1 ? n : nl + 1;
  if (ch === "`" && text.slice(j, end).includes("`")) return null;
  return { marker: text.slice(i, j), end };
}

function isFenceClose(line: string, fence: string): boolean {
  const stripped = line.replace(/^ +/, "");
  if (line.length - stripped.length > 3) return false;
  if (!stripped.startsWith(fence)) return false;
  const rest = stripped.trim();
  for (let k = 0; k < rest.length; k += 1) if (rest[k] !== fence[0]) return false;
  return true;
}

function skipInlineCode(text: string, pos: number): number {
  const n = text.length;
  let j = pos;
  while (j < n && text[j] === "`") j += 1;
  const delim = text.slice(pos, j);
  const close = text.indexOf(delim, j);
  return close !== -1 ? close + delim.length : j;
}

/**
 * Strip inline reasoning blocks (`<think>`, `<thinking>`, `<thought>`,
 * `<reasoning>`, `<antThinking>`) in linear time without tag regexes, leaving
 * fenced code blocks and inline backtick spans untouched.
 */
function stripInlineReasoning(text: string): string {
  if (!text.includes("<")) return text;
  const lower = text.toLowerCase();
  const n = text.length;
  const out: string[] = [];
  let i = 0;
  let inTag: string | null = null;
  let fence: string | null = null;
  let sawClosed = false;
  let atLineStart = true;

  while (i < n) {
    if (inTag !== null) {
      const hit = lower.indexOf(`</${inTag}`, i);
      if (hit === -1) break;
      const matched = matchReasoningTag(lower, hit);
      if (matched && matched.tag === inTag && matched.isClose) {
        i = matched.end;
        inTag = null;
        sawClosed = true;
        atLineStart = i === 0 || text[i - 1] === "\n";
      } else {
        i = hit + 1;
      }
      continue;
    }

    if (fence !== null) {
      const nl = text.indexOf("\n", i);
      const end = nl === -1 ? n : nl + 1;
      const line = text.slice(i, end);
      out.push(line);
      if (isFenceClose(line, fence)) fence = null;
      i = end;
      atLineStart = true;
      continue;
    }

    if (atLineStart) {
      const opened = fenceOpener(text, i);
      if (opened) {
        fence = opened.marker;
        out.push(text.slice(i, opened.end));
        i = opened.end;
        atLineStart = true;
        continue;
      }
    }

    const ch = text[i];
    if (ch === "`") {
      const end = skipInlineCode(text, i);
      out.push(text.slice(i, end));
      atLineStart = text[end - 1] === "\n";
      i = end;
      continue;
    }

    if (ch === "<") {
      const matched = matchReasoningTag(lower, i);
      if (matched) {
        if (!matched.isClose) {
          inTag = matched.tag;
        } else if (!sawClosed) {
          // A stray closer with no opener means the reply opened mid-thought.
          out.length = 0;
          sawClosed = true;
        }
        i = matched.end;
        atLineStart = i === 0 || text[i - 1] === "\n";
        continue;
      }
    }

    out.push(ch);
    atLineStart = ch === "\n";
    i += 1;
  }

  return out.join("");
}

/** The words of text that may hold inline HTML: parsed inert, never run or shown. */
function textOfHtml(text: string): string {
  if (!/[<&]/.test(text)) return text;
  const doc = new DOMParser().parseFromString(text, "text/html");
  doc.querySelectorAll("think, thinking, thought, reasoning, antthinking").forEach((node) => node.remove());
  return doc.body.textContent ?? "";
}

/**
 * Markdown as it should sound: code blocks, tables, inline reasoning tags and
 * links' addresses are left out, markup signs dropped, a link read by its words.
 */
export function speakableText(markdown: string): string {
  const lines: string[] = [];
  let fence: string | null = null;
  const cleaned = stripInlineReasoning(markdown.replace(/\r\n?/g, "\n"));
  for (const raw of cleaned.split("\n")) {
    const mark = /^ {0,3}(`{3,}|~{3,})/.exec(raw)?.[1];
    if (fence) {
      if (mark && mark[0] === fence[0] && mark.length >= fence.length) fence = null;
      continue;
    }
    if (mark) { fence = mark; continue; }
    // A table row and its rule are data, not sentences.
    if (/^\s*\|.*\|\s*$/.test(raw)) continue;
    if (/^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test(raw)) continue;
    if (/^ {0,3}\[[^\]]+\]:\s/.test(raw)) continue;
    let line = raw
      .replace(/^ {0,3}#{1,6}\s+/, "")
      .replace(/^\s*>\s?/, "")
      .replace(/^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?/, "")
      .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
      .replace(/\[([^\]]+)\]\[[^\]]*\]/g, "$1")
      // A web address is not read; an autolink leaves its empty brackets behind.
      .replace(/https?:\/\/[^\s>]+/g, "")
      .replace(/<>/g, "")
      // Inline code text must stay literal when textOfHtml parses the line (e.g. `<think>`).
      .replace(/`([^`]*)`/g, (_match, inner: string) => inner.replace(/&/g, "&amp;").replace(/</g, "&lt;"))
      .replace(/(\*\*|__)(.+?)\1/g, "$2")
      .replace(/(^|[^\w*])[*_]([^*_\n]+)[*_](?=[^\w*]|$)/g, "$1$2")
      .replace(/~~(.+?)~~/g, "$1")
      .trim();
    // A list item or heading without a closing mark still ends where it ends.
    if (line && !/[.!?:;,…]$/.test(line) && /^ {0,3}(?:#{1,6}\s|[-*+]\s|\d+[.)]\s)/.test(raw)) line += ".";
    lines.push(line);
  }
  return textOfHtml(lines.join("\n")).replace(/\n{3,}/g, "\n\n").replace(/[ \t]+/g, " ").trim();
}

/** The first stretch is short so the voice starts at once; the rest are paragraph-sized. */
const FIRST_STRETCH = 220;
const STRETCH = 900;

/** Text cut into stretches at sentence ends (or, for a run-on sentence, at a space). */
export function speechStretches(text: string): string[] {
  const sentences = text.replace(/\s+/g, " ").trim().match(/[^.!?…]+(?:[.!?…]+["')\]]*\s*|$)/g) ?? [];
  const out: string[] = [];
  let current = "";
  const limit = () => (out.length === 0 ? FIRST_STRETCH : STRETCH);
  const push = () => { if (current.trim()) out.push(current.trim()); current = ""; };
  for (let sentence of sentences) {
    if (current && (current + sentence).length > limit()) push();
    while (sentence.length > limit()) {
      const cut = sentence.lastIndexOf(" ", limit());
      const at = cut > limit() / 2 ? cut : limit();
      current = sentence.slice(0, at);
      push();
      sentence = sentence.slice(at);
    }
    current += sentence;
  }
  push();
  return out;
}

class ReadAloudFailure extends Error {
  constructor(readonly reason: Exclude<ReadAloudState["error"], "">) {
    super(reason);
  }
}

async function synthesise(text: string, language: string, signal: AbortSignal) {
  const res = await fetch("/api/tts/read-aloud", {
    signal,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, language }),
  });
  if (!res.ok) {
    const status = res.headers.get("X-Voice-Status");
    if (status === "429") throw new ReadAloudFailure("limit");
    if (status === "401" || status === "403") throw new ReadAloudFailure("access");
    throw new ReadAloudFailure(res.status === 400 ? "empty" : "voice");
  }
  const blob = await res.blob();
  return { blob, language: res.headers.get("X-Read-Language") ?? language };
}

function play(url: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const element = new Audio(url);
    audio = element;
    const cleanup = () => {
      if (audio === element) audio = null;
      if (finishPlayback === onFinish) finishPlayback = null;
      if (failPlayback === onFail) failPlayback = null;
    };
    const onFinish = () => { cleanup(); resolve(); };
    const onFail = (err: unknown) => { cleanup(); reject(err); };
    finishPlayback = onFinish;
    failPlayback = onFail;
    element.onended = onFinish;
    element.onerror = () => onFail(new ReadAloudFailure("playback"));
    Promise.resolve(element.play()).catch((err) => {
      // Calling pause() while play() is still settling rejects with AbortError in Chromium.
      if (state.phase === "paused" && audio === element) return;
      onFail(err);
    });
  });
}

/** Current read-aloud phase for `id`, or null when `id` is idle. */
export function readAloudPhase(id: string): ReadAloudPhase | null {
  return state.id === id ? state.phase : null;
}

/** Whether the answer `id` is the one being read (loading, playing, or paused). */
export function isReadingAloud(id: string): boolean {
  return state.id === id && state.phase !== "error";
}

/** Pauses active playback without discarding the position or remaining stretches. */
export function pauseReadAloud(): void {
  if (state.id === null || state.phase !== "playing") return;
  audio?.pause();
  set({ id: state.id, phase: "paused", error: "", sessionId: state.sessionId });
}

/** Resumes paused playback from the exact position where it stopped. */
export function resumeReadAloud(): void {
  if (state.id === null || state.phase !== "paused") return;
  const mine = session;
  set({ id: state.id, phase: "playing", error: "", sessionId: state.sessionId });
  if (resumeGate) {
    const wake = resumeGate;
    resumeGate = null;
    wake();
    return;
  }
  if (audio) {
    const current = audio;
    Promise.resolve(current.play()).catch((err) => {
      if (mine !== session) return;
      if (state.phase === "paused" && audio === current) return;
      failPlayback?.(err);
    });
  }
}

/** Stops whatever is being read and discards its position and buffered audio. */
export function stopReadAloud(): void {
  session++;
  request?.abort();
  request = null;
  activeMarkdown = "";
  audio?.pause();
  audio = null;
  const finish = finishPlayback;
  finishPlayback = null;
  failPlayback = null;
  finish?.();
  const wake = resumeGate;
  resumeGate = null;
  wake?.();
  window.clearTimeout(errorTimer);
  if (state.id !== null) set(IDLE);
}

/**
 * Reads `markdown` aloud as the answer `id`. Calling again on the same answer
 * pauses playback when playing and resumes from the exact spot when paused;
 * calling while loading cancels it; calling on another answer stops the first.
 */
export async function toggleReadAloud(id: string, markdown: string, options?: ReadAloudOptions): Promise<void> {
  if (state.id === id) {
    if (state.phase === "playing") { pauseReadAloud(); return; }
    if (state.phase === "paused" && activeMarkdown === markdown) { resumeReadAloud(); return; }
    if (state.phase === "loading") { stopReadAloud(); return; }
  }
  stopReadAloud();
  const stretches = speechStretches(speakableText(markdown));

  const mine = session;
  const sessionId = options?.sessionId ?? null;
  activeMarkdown = markdown;
  set({ id, phase: "loading", error: "", sessionId });
  let language = "";
  const controller = new AbortController();
  request = controller;
  try {
    if (!stretches.length) throw new ReadAloudFailure("empty");
    let next = synthesise(stretches[0], language, controller.signal);
    for (let index = 0; index < stretches.length; index++) {
      const part = await next;
      if (mine !== session) return;
      language = part.language;
      if (index + 1 < stretches.length) {
        next = synthesise(stretches[index + 1], language, controller.signal);
        // The current stretch may stop or fail before we await the next one.
        void next.catch(() => undefined);
      }
      if (state.phase === "paused") {
        await new Promise<void>((resolve) => { resumeGate = resolve; });
        resumeGate = null;
        if (mine !== session) return;
      }
      set({ id, phase: "playing", error: "", sessionId });
      const url = URL.createObjectURL(part.blob);
      try {
        await play(url);
      } catch {
        throw new ReadAloudFailure("playback");
      } finally {
        URL.revokeObjectURL(url);
      }
      if (mine !== session) return;
    }
    if (mine === session) { activeMarkdown = ""; set(IDLE); }
  } catch (error) {
    if (mine !== session) return;
    audio = null;
    activeMarkdown = "";
    const reason = error instanceof ReadAloudFailure ? error.reason : "voice";
    set({ id, phase: "error", error: reason, sessionId: null });
    errorTimer = window.setTimeout(() => { if (mine === session) set(IDLE); }, 5000);
  } finally {
    controller.abort();
    if (request === controller) request = null;
  }
}
