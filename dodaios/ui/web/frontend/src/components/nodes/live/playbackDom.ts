/**
 * DOM block discovery, unit scheduling, and text-anchor geometry for `LivePlayer`.
 */
import type { RevealStep } from "./reveal";

export const LIVE_TIMING = {
  /** One unit's fade. */
  fadeMs: 220,
  /** From one unit's start to the next one's. */
  staggerMs: 90,
  /** The longest one plain fade batch plays, however many units it has. */
  maxBatchMs: 3_000,
  /** The longest a crafted motion batch (typing, drawing, cells) plays before compressing. */
  maxMotionBatchMs: 6_500,
  /** Where a unit's fade starts. */
  fromOpacity: 0.3,
  /** Units in one batch at most; more are revealed in groups. */
  maxUnits: 60,
  /** How long a batch waits for an editor that draws after React's commit (a text editor). */
  settleWaitMs: 160,
  /** How long after a batch starts a late change in the body still joins it. */
  captureMs: 700,
  /** The node window sliding in. */
  openSlideMs: 150,
} as const;

/** The unit's fade-in delays, compressed so the whole batch fits `maxBatchMs`. */
export function revealDelays(
  count: number,
  timing: { fadeMs: number; staggerMs: number; maxBatchMs: number } = LIVE_TIMING,
): number[] {
  if (count <= 0) return [];
  const room = Math.max(0, timing.maxBatchMs - timing.fadeMs);
  const step = count <= 1 ? 0 : Math.min(timing.staggerMs, room / (count - 1));
  return Array.from({ length: count }, (_, i) => Math.round(i * step));
}

/**
 * A unit's own way of arriving, for a type whose content is not best shown by
 * a plain fade (text written at a caret, a picture's skeleton).
 */
export interface UnitMotion {
  /** How long the unit takes at natural speed; long batches are compressed. */
  durationMs: number;
  /** How many times `advance` is called while the unit runs. */
  steps: number;
  prepare(host: HTMLElement): void;
  start(): void;
  advance(step: number): void;
  finish(): void;
  /** Called every frame while the unit is prepared; `host` is the presence layer's box. */
  update?(host: DOMRect): void;
  /** Where the agent is writing now, in viewport pixels; null when it is not at a point. */
  caret?(): { x: number; y: number; h: number; within: Element } | null;
}

/** One step of a batch: the elements that fade in together, and its status. */
export interface RevealUnit {
  elements: Element[];
  label?: string;
  /** Replaces the plain fade for these elements. */
  motion?: UnitMotion;
  /** Extra motion as the unit is revealed (`RevealStep.enter`). */
  enter?: (el: Element) => Keyframe[] | null;
  /** Called with the unit's first element as it is revealed (`RevealStep.onReveal`). */
  onReveal?: (el: Element) => void;
  /** False: the frame does not grow to this unit (see `RevealStep.framed`). */
  framed?: boolean;
  /** Already on screen: not hidden or faded, only visited. */
  visible?: boolean;
  /** The frame sits on this unit alone. */
  solo?: boolean;
}

/** `elements` in document order, each once, without any element inside another listed one. */
export function readingOrder(elements: readonly Element[]): Element[] {
  const unique = [...new Set(elements)].filter((el) => el.isConnected);
  const outer = unique.filter((el) => !unique.some((other) => other !== el && other.contains(el)));
  return outer.sort((a, b) => {
    if (a === b) return 0;
    return a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
  });
}

function isInline(el: Element): boolean {
  if (typeof window.getComputedStyle !== "function") return false;
  const display = window.getComputedStyle(el).display;
  return display.startsWith("inline") || display === "contents";
}

/** The block an element stands in: inline wrappers (a bold word, a link) lift to their block. */
function blockOf(el: Element, root: Element): Element {
  let at = el;
  while (at.parentElement && at.parentElement !== root && isInline(at)) at = at.parentElement;
  return at;
}

const MEDIA = "img, svg, canvas, video, picture";

/** Something to see: text, or a picture. An empty cell or a spacer is not a unit. */
function hasContent(el: Element): boolean {
  return (el.textContent ?? "").trim() !== "" || el.matches(MEDIA) || el.querySelector(MEDIA) !== null;
}

/**
 * Pinned in place (sticky or fixed, or inside such): a header or a totals row
 * that stays in view. It changes with the batch but is not written in the
 * reading order, and scrolling to it would move the view to the end.
 */
export function isPinned(el: Element, root: Element): boolean {
  if (typeof window.getComputedStyle !== "function") return false;
  for (let at: Element | null = el; at && at !== root; at = at.parentElement) {
    const position = window.getComputedStyle(at).position;
    if (position === "sticky" || position === "fixed") return true;
  }
  return false;
}

/** The elements of `root` that a batch of DOM changes added or rewrote, as reading-order blocks. */
export function changedElements(records: readonly MutationRecord[], root: Element): Element[] {
  const found: Element[] = [];
  const take = (node: Node | null) => {
    const el = node instanceof Element ? node : (node?.parentElement ?? null);
    if (!el || el === root || !root.contains(el) || !el.isConnected) return;
    const block = blockOf(el, root);
    if (!hasContent(block) || isPinned(block, root)) return;
    found.push(block);
  };
  for (const record of records) {
    if (record.type === "characterData") take(record.target);
    else if (record.type === "childList") {
      record.addedNodes.forEach((node) => {
        if (node.nodeType === Node.TEXT_NODE && !(node.textContent ?? "").trim()) return;
        take(node);
      });
    }
  }
  return readingOrder(found);
}

function shown(el: Element): boolean {
  const box = el.getBoundingClientRect();
  return box.width > 0 || box.height > 0;
}

/**
 * The body's top-level blocks: down through the wrappers that hold one child,
 * to the first element with several, whose children are the blocks.
 */
export function topBlocks(root: Element): Element[] {
  let at: Element = root;
  for (let depth = 0; depth < 12; depth += 1) {
    const children = [...at.children].filter(shown);
    if (children.length === 0) return at === root ? [] : [at];
    if (children.length > 1) return children;
    at = children[0];
  }
  return [at];
}

/** At most `max` units: consecutive units are joined into groups when there are more. */
export function grouped(units: RevealUnit[], max: number = LIVE_TIMING.maxUnits): RevealUnit[] {
  if (units.length <= max) return units;
  const size = Math.ceil(units.length / max);
  const out: RevealUnit[] = [];
  let run: RevealUnit[] = [];
  const flush = () => {
    for (let i = 0; i < run.length; i += size) {
      const part = run.slice(i, i + size);
      const reveals = part.flatMap((u) => (u.onReveal ? [u.onReveal] : []));
      out.push({
        elements: part.flatMap((u) => u.elements),
        label: part.find((u) => u.label)?.label,
        framed: part.some((u) => u.framed !== false),
        visible: part.every((u) => u.visible) || undefined,
        solo: part.some((u) => u.solo) || undefined,
        onReveal: reveals.length > 0 ? (el) => reveals.forEach((reveal) => reveal(el)) : undefined,
      });
    }
    run = [];
  };
  for (const unit of units) {
    // A unit with its own motion is never merged: its motion would be lost.
    if (unit.motion) {
      flush();
      out.push(unit);
    } else run.push(unit);
  }
  flush();
  return out;
}

/**
 * When each unit of a batch starts and how long it runs, in ms from the
 * batch's start. Plain units are `staggerMs` apart (compressed, see
 * `revealDelays`); a unit with its own motion takes its `durationMs`. If the
 * whole would pass `maxMotionBatchMs`, every start and length is scaled down.
 */
export function schedule(
  units: readonly RevealUnit[],
  timing: { fadeMs: number; staggerMs: number; maxBatchMs: number; maxMotionBatchMs?: number } = LIVE_TIMING,
): { starts: number[]; lengths: number[] } {
  if (!units.some((u) => u.motion)) {
    const starts = revealDelays(units.length, timing);
    return { starts, lengths: units.map(() => timing.staggerMs) };
  }
  const weights = units.map((u) => u.motion?.durationMs ?? timing.staggerMs);
  const before = weights.slice(0, -1).reduce((a, b) => a + b, 0);
  const ceiling = timing.maxMotionBatchMs ?? timing.maxBatchMs;
  const room = Math.max(0, ceiling - timing.fadeMs);
  const scale = Math.min(1, room / Math.max(1, before + (weights[weights.length - 1] ?? 0)));
  let at = 0;
  const starts: number[] = [];
  for (const w of weights) {
    starts.push(Math.round(at * scale));
    at += w;
  }
  return { starts, lengths: weights.map((w) => Math.floor(w * scale)) };
}

/** Room kept clear at the foot of the view for a floating bar, and at its top. */
export const VIEW_FOOT = 104;
export const VIEW_HEAD = 24;

/**
 * Scroll `scroller` the least that brings `rect` (viewport pixels) into its
 * free area. Only a tall scroller (an editor's body) keeps room for the
 * floating bar at its foot; a short one (a timeline, a cell) keeps none.
 */
export function bringIntoView(scroller: Element, rect: DOMRect, instant: boolean): void {
  const box = scroller.getBoundingClientRect();
  const roomy = box.height > 3 * (VIEW_FOOT + VIEW_HEAD);
  const bottom = box.bottom - (roomy ? VIEW_FOOT : 0);
  const top = box.top + (roomy ? VIEW_HEAD : 0);
  let delta = 0;
  if (rect.height > bottom - top || rect.top < top) delta = rect.top - top;
  else if (rect.bottom > bottom) delta = rect.bottom - bottom;
  if (Math.abs(delta) < 2) return;
  scroller.scrollBy({ top: delta, behavior: instant ? "auto" : "smooth" });
}

/** The nearest ancestor that scrolls, or null. */
export function scrollParent(el: Element | null): Element | null {
  for (let at = el; at; at = at.parentElement) {
    if (typeof window.getComputedStyle !== "function") return null;
    const overflow = window.getComputedStyle(at).overflowY;
    if ((overflow === "auto" || overflow === "scroll") && at.scrollHeight > at.clientHeight) return at;
  }
  return null;
}

/** Whether `el` is inside `root`, looking through the shadow roots that hold it (a slide's canvas). */
function within(root: Element, el: Element): boolean {
  let at: Node | null = el;
  while (at) {
    if (root.contains(at)) return true;
    const top: Node = at.getRootNode();
    at = top instanceof ShadowRoot ? top.host : null;
  }
  return false;
}

/** The marked element for a JSON Pointer, or for its nearest marked ancestor path. */
export function elementForPath(root: Element, path: string): Element | null {
  const marked = [...root.querySelectorAll("[data-live-path]")];
  if (marked.length === 0) return null;
  const byPath = new Map<string, Element>();
  for (const el of marked) {
    const key = el.getAttribute("data-live-path") ?? "";
    if (!byPath.has(key)) byPath.set(key, el);
  }
  let at = path;
  while (at) {
    const found = byPath.get(at);
    if (found) return found;
    at = at.slice(0, Math.max(0, at.lastIndexOf("/")));
  }
  return null;
}

/**
 * An adapter's steps as units the player can play. `changed` is what the
 * core saw change in the body for this batch. A step that finds nothing is
 * left out; units are kept in the steps' order.
 */
export function unitsFor(steps: readonly RevealStep[], root: Element, changed: readonly Element[]): RevealUnit[] {
  const units: RevealUnit[] = [];
  for (const step of steps) {
    const target = step.target;
    const unit = (elements: Element[]): RevealUnit => ({
      elements,
      label: step.label,
      framed: step.framed,
      enter: step.enter,
      onReveal: step.onReveal,
      motion: step.motion,
      visible: step.visible,
      solo: step.solo,
    });
    let elements: Element[] = [];
    if ("path" in target) {
      const found = elementForPath(root, target.path);
      elements = found ? [found] : [];
    } else if ("selector" in target) {
      let found: Element | null = null;
      try {
        found = root.querySelector(target.selector);
      } catch {
        // A selector the browser cannot read finds nothing.
      }
      elements = found ? [found] : [];
    } else if ("element" in target) {
      elements = within(root, target.element) ? [target.element] : [];
    } else if ("changed" in target) {
      for (const el of changed) units.push(unit([el]));
      continue;
    } else {
      for (const el of topBlocks(root)) units.push(unit([el]));
      continue;
    }
    if (elements.length > 0) units.push(unit(elements));
  }
  return grouped(units);
}

/** Text that is not the content itself: an editor's own controls, a chart's axis labels. */
const NOT_CONTENT = "button, [role='button'], select, svg, [aria-hidden='true']";

/**
 * The end of the last line of written text in `el`, in viewport pixels; null
 * when it holds no laid-out text of its own (a picture, a chart, an input, a
 * marker). An editor's controls inside it ("Add row") are not its text.
 */
export function textEnd(el: Element): { x: number; y: number; h: number } | null {
  if (typeof document.createRange !== "function" || typeof document.createTreeWalker !== "function") return null;
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const texts: Text[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if ((node as Text).data.trim() === "") continue;
    const control = node.parentElement?.closest(NOT_CONTENT) ?? null;
    if (control && control !== el && el.contains(control)) continue;
    texts.push(node as Text);
  }
  // From the last one back: a hidden label (a screen-reader text) has no box to rest on.
  for (let i = texts.length - 1; i >= 0 && i >= texts.length - 12; i -= 1) {
    const text = texts[i];
    let end = text.data.length;
    while (end > 0 && /\s/.test(text.data[end - 1] ?? "")) end -= 1;
    const range = document.createRange();
    try {
      range.setStart(text, Math.max(0, end - 1));
      range.setEnd(text, end);
    } catch {
      continue;
    }
    if (typeof range.getClientRects !== "function") return null;
    const rects = range.getClientRects();
    const rect = rects.length > 0 ? rects[rects.length - 1] : null;
    if (rect && (rect.width > 0 || rect.height > 0)) return { x: rect.right, y: rect.top, h: rect.height };
  }
  return null;
}
