/**
 * Lightweight line-based scroll sync between a Markdown source editor and its
 * side-by-side rendered preview, keyed by the editor's `fileKey`.
 */
type LineListener = (line: number) => void;

const listeners = new Map<string, Set<LineListener>>();

export function subscribeSourceLine(fileKey: string, listener: LineListener): () => void {
  let set = listeners.get(fileKey);
  if (!set) {
    set = new Set();
    listeners.set(fileKey, set);
  }
  set.add(listener);
  return () => {
    set?.delete(listener);
    if (set?.size === 0) listeners.delete(fileKey);
  };
}

export function publishSourceLine(fileKey: string, line: number): void {
  const set = listeners.get(fileKey);
  if (!set || set.size === 0) return;
  for (const listener of set) listener(line);
}

/**
 * Scroll `container` so the rendered block matching 1-based `line` sits near
 * the top edge, interpolating between neighbouring blocks for smooth tracking.
 */
export function scrollContainerToLine(container: HTMLElement, line: number): void {
  const blocks = Array.from(container.querySelectorAll<HTMLElement>("[data-source-line]"));
  if (blocks.length === 0) return;

  const containerRect = container.getBoundingClientRect();
  const offsetOf = (el: HTMLElement) => el.getBoundingClientRect().top - containerRect.top + container.scrollTop;

  let prev: { line: number; top: number } | null = null;
  let next: { line: number; top: number } | null = null;

  for (const el of blocks) {
    const value = Number(el.dataset.sourceLine);
    if (!Number.isFinite(value)) continue;
    const top = offsetOf(el);
    if (value <= line) {
      if (!prev || value >= prev.line) prev = { line: value, top };
    } else {
      next = { line: value, top };
      break;
    }
  }

  let target = 0;
  if (prev && next && next.line > prev.line) {
    const ratio = (line - prev.line) / (next.line - prev.line);
    target = prev.top + (next.top - prev.top) * ratio;
  } else if (prev) {
    target = prev.top;
  } else if (next) {
    target = Math.max(0, next.top - 16);
  }

  container.scrollTop = Math.max(0, target - 12);
}
