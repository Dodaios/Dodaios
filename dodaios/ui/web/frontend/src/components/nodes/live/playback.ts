/**
 * The playback engine: an agent's batch, played back in reading order.
 *
 * An edit lands in an open editor as one batch, already laid out in its final
 * place (so nothing jumps). This engine hides the batch's units and brings
 * them back one after another: each fades from `fromOpacity` to full over
 * `fadeMs`, `staggerMs` apart, while the presence frame grows around what has
 * been written so far and the agent's cursor glides to each unit. A long
 * batch is compressed so it never takes more than `maxBatchMs`.
 *
 * The person always wins. Typing, a click into the content or a scroll
 * finishes the playback at once, and the view stops following the writing
 * for the rest of the build. With reduced motion the batch shows at once and
 * only the presence (frame, cursor, tag) moves to where it was written.
 *
 * Nothing here touches the editor's own styles or attributes: hiding and
 * fading are Web Animations on the units, so React's next render of the
 * editor never fights them. docs/node-live-build.md, "Timings".
 *
 * The cursor moves the way a person's does in a shared document: it sets off
 * at once and settles softly (an exponential ease-out, re-aimed every frame),
 * so it keeps up with a caret that moves every few milliseconds instead of
 * restarting a slow glide each time. The arrow leans with its speed, a ring
 * opens where it lands after a longer move, and it gives a small shake when
 * the agent starts to think.
 */
import {
  LIVE_TIMING,
  VIEW_FOOT,
  VIEW_HEAD,
  bringIntoView,
  changedElements,
  elementForPath,
  grouped,
  isPinned,
  readingOrder,
  revealDelays,
  schedule,
  scrollParent,
  textEnd,
  topBlocks,
  unitsFor,
  type RevealUnit,
  type UnitMotion,
} from "./playbackDom";

export {
  LIVE_TIMING,
  changedElements,
  elementForPath,
  grouped,
  isPinned,
  readingOrder,
  revealDelays,
  schedule,
  textEnd,
  topBlocks,
  unitsFor,
  type RevealUnit,
  type UnitMotion,
};

/* --- the player ----------------------------------------------------------- */

export interface PresenceElements {
  cursor: HTMLElement;
  frame: HTMLElement;
  /** The name tag, carried by the cursor; the player only turns it to the side with room. */
  tag: HTMLElement;
  /** The arrow's own box inside the cursor: it leans as the cursor travels. */
  arrow?: HTMLElement;
  /** Wraps the arrow: it shakes once when the agent starts to think. */
  art?: HTMLElement;
  /** Opens where the cursor lands after a longer move. */
  ring?: HTMLElement;
  /** The crisp vertical text caret line shown beside the arrow tip while typing. */
  caretBar?: HTMLElement;
  /** The chip at the layer's edge that points to the agent when its work is out of view. */
  edge?: HTMLElement;
}

type Side = "up" | "down" | "left" | "right";

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Point {
  x: number;
  y: number;
}

const FRAME_PAD = 6;
const PENDING_KEYFRAMES: Keyframe[] = [{ opacity: 0 }, { opacity: 0 }];
const HOLD_MS = 600_000;
/** How long the cursor takes to cover most of the way to the caret (ms; ease-out time constant). */
const CARET_EASE_MS = 35;
/** The same for a move from one written block to the next. */
const HOP_EASE_MS = 110;
/** The frame's ease toward what has been written. */
const FRAME_EASE_MS = 90;
/** Quiet this long after a batch before the tag says the agent is working: no flash between quick batches. */
export const THINKING_AFTER_MS = 600;
/** Room the tag keeps from the layer's edges before it turns to the other side. */
const TAG_EDGE = 6;
/** The most the arrow leans as it travels (degrees). */
const LEAN_MAX_DEG = 10;
/** The speed (px per ms) at which the arrow leans about three quarters of the most. */
const LEAN_AT_PX_PER_MS = 1.6;
/** How quickly the lean follows the speed (ms; ease-out time constant). */
const LEAN_EASE_MS = 80;
/** A move at least this long ends with a ring where the cursor lands. */
const RING_AFTER_PX = 48;
const RING_KEYFRAMES: Keyframe[] = [
  { opacity: 0.95, transform: "scale(0.25)" },
  { opacity: 0, transform: "scale(1)" },
];
/** The small shake when the agent starts to think: a few swings about the tip, dying down. */
const SHAKE_KEYFRAMES: Keyframe[] = [
  { transform: "rotate(0deg)" },
  { transform: "rotate(9deg)", offset: 0.18 },
  { transform: "rotate(-7deg)", offset: 0.4 },
  { transform: "rotate(4deg)", offset: 0.62 },
  { transform: "rotate(-2deg)", offset: 0.82 },
  { transform: "rotate(0deg)" },
];

function canAnimate(el: Element): el is Element & { animate: Element["animate"] } {
  return typeof (el as { animate?: unknown }).animate === "function";
}

export function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function overlaps(a: Box, b: Box): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

/** Text that is not the content itself is filtered by `textEnd` in `playbackDom.ts`. */

/**
 * Plays batches in one editor body and moves the presence over it.
 *
 * `host` is the layer the presence is drawn in, laid over the body: its
 * coordinates are the presence's. The units are elements of the body.
 */
export class LivePlayer {
  private units: RevealUnit[] = [];
  private revealed = 0;
  private timers: number[] = [];
  /** `performance.now()` of the last scheduled reveal. */
  private slotAt = 0;
  private hidden = new Map<Element, Animation>();
  /** Units with their own motion that are prepared and not yet over. */
  private moving = new Set<UnitMotion>();
  private frameBox: Box | null = null;
  private frameRevealed = 0;
  private frameSettled = true;
  private scrollDirty = false;
  private inStandby = false;
  private standbyAnchor: Element | null = null;
  private scrollRoot: HTMLElement | null = null;
  /** Where the cursor's tip is, and where it heads, inside the layer. */
  private at: Point | null = null;
  private goal: Point | null = null;
  /** The element the cursor was last sent to, to tell a scroll (it rides along) from a new aim. */
  private aimed: Element | null = null;
  /** The arrow's lean now, and as last written (degrees). */
  private lean = 0;
  private leanShown = 0;
  /** A longer move is under way: a ring opens where it lands. */
  private ringDue = false;
  /** Where the work is when it is out of view ("" when in view). */
  private offscreen: Side | "" = "";
  /** The element the cursor last worked on, for a jump back to it. */
  private workEl: Element | null = null;
  /** The person asked to see the work again (the edge chip): bring the work into view this way instead of scrolling the body. */
  onJump: ((el: Element) => void) | null = null;
  private thinkTimer = 0;
  private loop = 0;
  private last = 0;
  private alive = true;
  /** The view scrolls to what is written; off once the person scrolled or worked. */
  following = true;

  private onScroll = (): void => {
    if (!this.alive) return;
    this.scrollDirty = true;
    this.syncVisuals(0);
  };

  constructor(
    private readonly host: HTMLElement,
    private readonly view: PresenceElements,
    private readonly reduced: () => boolean = prefersReducedMotion,
    private readonly timing = LIVE_TIMING,
  ) {
    this.host.dataset.placed = "false";
    this.scrollRoot = host.parentElement ?? host;
    this.scrollRoot.addEventListener("scroll", this.onScroll, { capture: true, passive: true });
    this.loop = window.requestAnimationFrame((now) => this.tick(now));
  }

  /** A batch is playing: units still to reveal, or text still being written. */
  get playing(): boolean {
    return this.revealed < this.units.length || this.moving.size > 0;
  }

  /** Play `units`, finishing the batch before at once. */
  play(units: RevealUnit[]): void {
    this.finish();
    this.units = [];
    this.revealed = 0;
    this.frameBox = null;
    this.frameRevealed = 0;
    this.frameSettled = true;
    this.inStandby = false;
    this.standbyAnchor = null;
    // The last batch's frame goes at once, not one tick later.
    this.view.frame.dataset.shown = "false";
    this.add(units);
  }

  /** Units that joined the running batch late (an editor that draws after React). */
  add(units: RevealUnit[]): void {
    const known = new Set(this.units.flatMap((u) => u.elements));
    const fresh = units
      .map((u) => ({ ...u, elements: u.elements.filter((el) => !known.has(el)) }))
      .filter((u) => u.elements.length > 0);
    if (fresh.length === 0) return;
    this.inStandby = false;
    this.standbyAnchor = null;
    const start = this.units.length;
    this.units = [...this.units, ...grouped(fresh, Math.max(1, this.timing.maxUnits - start))];
    this.writing();
    if (this.reduced()) {
      this.revealUpTo(this.units.length);
      return;
    }
    const added = this.units.slice(start);
    for (const unit of added) {
      if (unit.motion) {
        unit.motion.prepare(this.host);
        this.moving.add(unit.motion);
      } else if (!unit.visible) for (const el of unit.elements) this.hide(el);
    }
    // Late units queue behind the ones already scheduled, never ahead of them.
    const now = performance.now();
    const base = start > 0 ? Math.max(0, this.slotAt + this.timing.staggerMs - now) : 0;
    const { starts, lengths } = schedule(added, this.timing);
    starts.forEach((delay, i) => {
      this.timers.push(window.setTimeout(() => this.revealUpTo(start + i + 1), base + delay));
      const motion = added[i].motion;
      if (!motion) return;
      for (let k = 1; k <= motion.steps; k += 1) {
        const at = base + delay + (lengths[i] * k) / motion.steps;
        this.timers.push(window.setTimeout(() => this.stepMotion(motion, k), at));
      }
    });
    this.slotAt = now + base + (starts[starts.length - 1] ?? 0);
  }

  /** One sub-step of a unit's own motion; its last one ends the unit. */
  private stepMotion(motion: UnitMotion, step: number): void {
    if (!this.moving.has(motion)) return;
    motion.advance(step);
    if (step >= motion.steps) {
      motion.finish();
      this.moving.delete(motion);
    }
    this.followCaret(motion);
    this.settle();
  }

  /** The view keeps the writing in sight (until the person scrolled or worked). */
  private followCaret(motion: UnitMotion): void {
    const caret = this.following ? motion.caret?.() : null;
    if (!caret) return;
    const scroller = scrollParent(caret.within);
    if (scroller) bringIntoView(scroller, new DOMRect(caret.x, caret.y, 1, caret.h), this.reduced());
  }

  /** Reveal everything of the batch now. */
  finish(): void {
    for (const timer of this.timers) window.clearTimeout(timer);
    this.timers = [];
    this.revealUpTo(this.units.length, true);
    for (const motion of this.moving) motion.finish();
    this.moving.clear();
    if (this.view.caretBar) this.view.caretBar.dataset.shown = "false";
    this.settle();
  }

  /** The person acted in the node: the batch shows at once and the view stays where they put it. */
  interrupt(): void {
    this.following = false;
    this.finish();
  }

  /** The person scrolled: stop auto-scrolling the view without cancelling the live build animation. */
  pauseFollowing(): void {
    this.following = false;
  }

  /** Place the cursor softly before the first batch lands so the agent is visible while starting. */
  standby(anchorEl?: Element | null): void {
    if (!this.alive || this.playing || this.host.dataset.placed === "true") return;
    this.inStandby = true;
    this.standbyAnchor = anchorEl ?? null;
    this.host.dataset.phase = "thinking";
    this.placeStandby();
    this.host.dataset.placed = "true";
  }

  private placeStandby(): void {
    const outer = this.host.getBoundingClientRect();
    const width = this.host.clientWidth || outer.width || 400;
    const height = this.host.clientHeight || outer.height || 300;
    let left = 0;
    let top = 0;
    let w = width;
    let h = height;
    const anchorEl = this.standbyAnchor;
    if (anchorEl && anchorEl.isConnected) {
      const box = anchorEl.getBoundingClientRect();
      if (box.width > 0 && box.height > 0) {
        left = Math.max(0, box.left - outer.left);
        top = Math.max(0, box.top - outer.top);
        w = Math.min(width - left, box.width);
        h = Math.min(height - top, box.height);
      }
    }
    const padX = Math.min(48, Math.floor(width / 4));
    const padY = Math.min(48, Math.floor(height / 4));
    const x = Math.min(Math.max(padX, Math.round(left + w * 0.44)), Math.max(padX, width - padX));
    const y = Math.min(Math.max(padY, Math.round(top + h * 0.42)), Math.max(padY, height - padY));
    const point = { x, y };
    this.at = point;
    this.goal = point;
    this.view.cursor.style.transform = `translate3d(${point.x.toFixed(1)}px, ${point.y.toFixed(1)}px, 0)`;
    this.placeTag(point);
  }

  private placeTag(at: Point): void {
    const tag = this.view.tag;
    const side = at.x + 12 + tag.offsetWidth > this.host.clientWidth - TAG_EDGE ? "left" : "right";
    const vside = at.y + 14 + tag.offsetHeight > this.host.clientHeight - TAG_EDGE ? "up" : "down";
    if (tag.dataset.side !== side) tag.dataset.side = side;
    if (tag.dataset.vside !== vside) tag.dataset.vside = vside;
  }

  /** The person asked to see the agent again (the edge chip): the view goes to its work and follows it again. */
  resume(): void {
    this.following = true;
    const el = this.workEl;
    if (!el || !el.isConnected) return;
    if (this.onJump) {
      this.onJump(el);
      return;
    }
    const scroller = scrollParent(el);
    if (scroller) bringIntoView(scroller, el.getBoundingClientRect(), this.reduced());
    else if (el instanceof HTMLElement) el.scrollIntoView({ block: "nearest", behavior: this.reduced() ? "auto" : "smooth" });
  }

  destroy(): void {
    this.alive = false;
    this.scrollRoot?.removeEventListener("scroll", this.onScroll, { capture: true });
    this.scrollRoot = null;
    this.finish();
    window.clearTimeout(this.thinkTimer);
    for (const animation of this.hidden.values()) animation.cancel();
    this.hidden.clear();
    window.cancelAnimationFrame(this.loop);
    if (this.view.caretBar) this.view.caretBar.dataset.shown = "false";
    this.host.dataset.placed = "false";
  }

  /** The agent is writing: the tag shows its name. */
  private writing(): void {
    window.clearTimeout(this.thinkTimer);
    this.thinkTimer = 0;
    this.host.dataset.phase = "writing";
  }

  /** The batch is over: after a quiet moment the tag says the agent is working on. */
  private settle(): void {
    if (this.playing || this.host.dataset.phase === "thinking" || this.thinkTimer !== 0) return;
    this.thinkTimer = window.setTimeout(() => {
      this.thinkTimer = 0;
      if (this.playing) return;
      this.host.dataset.phase = "thinking";
      this.shake();
    }, this.reduced() ? 0 : THINKING_AFTER_MS);
  }

  /** The arrow's small shake as the agent starts to think (not with reduced motion, not once the agent is done). */
  private shake(): void {
    const art = this.view.art;
    if (!art || this.reduced() || !canAnimate(art)) return;
    if (this.host.dataset.placed !== "true" || this.host.dataset.building === "false") return;
    art.animate(SHAKE_KEYFRAMES, { duration: 1_100, easing: "ease-in-out" });
  }

  private hide(el: Element): void {
    if (this.hidden.has(el) || !canAnimate(el)) return;
    this.hidden.set(el, el.animate(PENDING_KEYFRAMES, { duration: HOLD_MS, fill: "forwards" }));
  }

  private revealUpTo(count: number, instant = false): void {
    const reduced = instant || this.reduced();
    while (this.revealed < Math.min(count, this.units.length)) {
      const unit = this.units[this.revealed];
      this.revealed += 1;
      if (unit.motion) {
        // Its own arrival: started on its turn, or shown at once.
        if (reduced) {
          unit.motion.finish();
          this.moving.delete(unit.motion);
        } else unit.motion.start();
      }
      for (const el of unit.motion ? [] : unit.elements) {
        this.hidden.get(el)?.cancel();
        this.hidden.delete(el);
        if (!reduced && !unit.visible && canAnimate(el)) {
          el.animate([{ opacity: this.timing.fromOpacity }, { opacity: 1 }], {
            duration: this.timing.fadeMs,
            easing: "ease-out",
          });
          const extra = unit.enter?.(el);
          if (extra && extra.length > 0) el.animate(extra, { duration: this.timing.fadeMs, easing: "ease-out" });
        }
      }
      const first = unit.elements[0];
      if (unit.onReveal && first?.isConnected) {
        try {
          unit.onReveal(first);
        } catch {
          // A type's hook must never stop the batch.
        }
      }
      const lead = unit.elements[0];
      if (
        this.following &&
        lead instanceof HTMLElement &&
        typeof lead.scrollIntoView === "function" &&
        !isPinned(lead, this.host.parentElement ?? document.body)
      ) {
        const scroller = scrollParent(lead);
        if (scroller) bringIntoView(scroller, lead.getBoundingClientRect(), reduced);
        else lead.scrollIntoView({ block: "nearest", inline: "nearest", behavior: reduced ? "auto" : "smooth" });
      }
    }
    this.settle();
  }

  /** The nearest scrolling ancestor of an element inside the host's parent: what clips the written part. */
  private clipper = new WeakMap<Element, Element | null>();

  private clipOf(el: Element): Element | null {
    if (this.clipper.has(el)) return this.clipper.get(el) ?? null;
    let found: Element | null = null;
    const stop = this.host.parentElement;
    for (let at = el.parentElement; at && at !== stop; at = at.parentElement) {
      if (typeof window.getComputedStyle !== "function") break;
      const style = window.getComputedStyle(at);
      if (/(auto|scroll|hidden)/.test(`${style.overflow} ${style.overflowY} ${style.overflowX}`)) {
        found = at;
        break;
      }
    }
    this.clipper.set(el, found);
    return found;
  }

  private hasSticky(section: Element): boolean {
    if (typeof window.getComputedStyle !== "function") return false;
    const candidates = [section, section.firstElementChild, section.querySelector("th, td")];
    for (const node of candidates) {
      if (!node) continue;
      const pos = window.getComputedStyle(node).position;
      if (pos === "sticky" || pos === "fixed") return true;
    }
    return false;
  }

  /** Visible bounds of `clip`, trimmed below a sticky `<thead>` and above a sticky `<tfoot>`. */
  private clipRect(clip: Element, el: Element): { left: number; top: number; right: number; bottom: number } {
    const view = clip.getBoundingClientRect();
    let { left, top, right, bottom } = view;
    if (!el.closest("thead")) {
      const head = clip.querySelector("thead");
      if (head && this.hasSticky(head)) {
        const headBox = head.getBoundingClientRect();
        if (headBox.height > 0 && headBox.bottom > top && headBox.bottom < bottom) top = headBox.bottom;
      }
    }
    if (!el.closest("tfoot")) {
      const foot = clip.querySelector("tfoot");
      if (foot && this.hasSticky(foot)) {
        const footBox = foot.getBoundingClientRect();
        if (footBox.height > 0 && footBox.top < bottom && footBox.top > top) bottom = footBox.top;
      }
    }
    return { left, top, right, bottom };
  }

  /** The element's box inside the layer, cut to the scrolling area it sits in; w and h are 0 when it is scrolled out of view. */
  private local(el: Element, clipped = true): Box {
    const outer = this.host.getBoundingClientRect();
    const box = el.getBoundingClientRect();
    let left = box.left;
    let top = box.top;
    let right = box.right;
    let bottom = box.bottom;
    const clip = clipped ? this.clipOf(el) : null;
    if (clip) {
      const view = this.clipRect(clip, el);
      left = Math.max(left, view.left);
      top = Math.max(top, view.top);
      right = Math.min(right, view.right);
      bottom = Math.min(bottom, view.bottom);
      if (right <= left || bottom <= top) return { x: 0, y: 0, w: 0, h: 0 };
    }
    return { x: left - outer.left, y: top - outer.top, w: right - left, h: bottom - top };
  }

  /** The written part of the batch, padded, inside the layer; null when none of it is in view. */
  private frameTarget(): Box | null {
    let box: Box | null = null;
    const written = this.units.slice(0, this.revealed);
    const last = written[written.length - 1];
    for (const unit of last?.solo ? [last] : written) {
      if (unit.framed === false) continue;
      for (const el of unit.elements) {
        if (!el.isConnected) continue;
        const b = this.local(el);
        if (b.w === 0 && b.h === 0) continue;
        box = box === null
          ? b
          : {
              x: Math.min(box.x, b.x),
              y: Math.min(box.y, b.y),
              w: Math.max(box.x + box.w, b.x + b.w) - Math.min(box.x, b.x),
              h: Math.max(box.y + box.h, b.y + b.h) - Math.min(box.y, b.y),
            };
      }
    }
    if (box === null) return null;
    const width = this.host.clientWidth;
    const height = this.host.clientHeight;
    const x0 = Math.max(1, box.x - FRAME_PAD);
    const y0 = Math.max(1, box.y - FRAME_PAD);
    const x1 = Math.min(width - 1, box.x + box.w + FRAME_PAD);
    const y1 = Math.min(height - 1, box.y + box.h + FRAME_PAD);
    if (x1 - x0 < 4 || y1 - y0 < 4) return null;
    return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
  }

  /** Where the arrow's tip goes for a text point in viewport pixels: just after it, low on its line (a gesture's point, h 0, exactly). */
  private textPoint(point: { x: number; y: number; h: number }): Point {
    const outer = this.host.getBoundingClientRect();
    return { x: point.x - outer.left + (point.h > 0 ? 2 : 0), y: point.y - outer.top + point.h * 0.8 };
  }

  /** The part of the layer where `el` can be seen: its scrolling area cut to the layer, inside the layer. */
  private visibleArea(el: Element | null): Box {
    const width = this.host.clientWidth;
    const height = this.host.clientHeight;
    let box: Box = { x: 0, y: 0, w: width, h: height };
    const clip = el ? this.clipOf(el) : null;
    if (clip && el) {
      const outer = this.host.getBoundingClientRect();
      const view = this.clipRect(clip, el);
      const x0 = Math.max(0, view.left - outer.left);
      const y0 = Math.max(0, view.top - outer.top);
      const x1 = Math.min(width, view.right - outer.left);
      const y1 = Math.min(height, view.bottom - outer.top);
      if (x1 > x0 && y1 > y0) box = { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
    }
    return box;
  }

  /**
   * Where the arrow points for a written element: the end of its last line of
   * text, where a writer's hand would rest; for a picture, a chart or a
   * shape, its lower right corner, or the corner of the part of it in view.
   */
  private anchor(el: Element, view: Box): { point: Point; box: Box | null } | null {
    if (!el.isConnected) return null;
    const end = textEnd(el);
    if (end) return { point: this.textPoint(end), box: null };
    const b = this.local(el, false);
    if (b.w === 0 && b.h === 0) return null;
    const x0 = Math.max(b.x, view.x);
    const y0 = Math.max(b.y, view.y);
    const x1 = Math.min(b.x + b.w, view.x + view.w);
    const y1 = Math.min(b.y + b.h, view.y + view.h);
    // Partly in view (a tall chart, a wide table): the corner of what can be seen.
    if (x1 > x0 && y1 > y0) return { point: { x: x0 + Math.max(4, x1 - x0 - 12), y: y0 + Math.max(4, y1 - y0 - 8) }, box: b };
    return { point: { x: b.x + Math.max(8, b.w - 12), y: b.y + Math.max(8, b.h - 8) }, box: b };
  }

  /** Which way the point lies when it is out of the visible area, or "" when it can be seen. */
  private sideOf(point: Point, view: Box): Side | "" {
    const pad = 2;
    if (point.y < view.y - pad) return "up";
    if (point.y > view.y + view.h + pad) return "down";
    if (point.x < view.x - pad) return "left";
    if (point.x > view.x + view.w + pad) return "right";
    return "";
  }

  /** The chip at the edge toward the work, beside where it is; hidden when the work can be seen. */
  private placeEdge(side: Side | "", point: Point | null, view: Box): void {
    const edge = this.view.edge;
    if (this.offscreen !== side) {
      this.offscreen = side;
      this.host.dataset.offscreen = side;
      if (edge) edge.dataset.side = side;
    }
    if (!edge || !side || !point) return;
    const w = edge.offsetWidth || 120;
    const h = edge.offsetHeight || 24;
    const clampX = (x: number) => Math.min(Math.max(x, view.x + 8), view.x + view.w - w - 8);
    const clampY = (y: number) => Math.min(Math.max(y, view.y + 8), view.y + view.h - h - 8);
    // Clear of the floating bar at the body's foot.
    const foot = view.h > 3 * (VIEW_FOOT + VIEW_HEAD) ? VIEW_FOOT - 24 : 8;
    // The middle of the edge: a chip that follows every line the agent writes would wander.
    const middleX = clampX(view.x + (view.w - w) / 2);
    const middleY = clampY(view.y + (view.h - h) / 2);
    let x = middleX;
    let y = middleY;
    if (side === "up") y = view.y + 10;
    else if (side === "down") y = view.y + view.h - h - foot;
    else if (side === "left") x = view.x + 10;
    else x = view.x + view.w - w - 10;
    edge.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
  }

  private tick(now: number): void {
    if (!this.alive) return;
    const dt = this.last === 0 ? 16 : Math.min(64, now - this.last);
    this.last = now;
    this.syncVisuals(dt);
    this.loop = window.requestAnimationFrame((time) => this.tick(time));
  }

  private syncVisuals(dt: number): void {
    if (!this.alive) return;
    const reduced = this.reduced();

    if (this.inStandby && this.revealed === 0) {
      this.placeStandby();
      this.scrollDirty = false;
      return;
    }

    if (this.revealed !== this.frameRevealed) {
      this.frameRevealed = this.revealed;
      this.frameSettled = false;
    }

    /* The frame eases only while growing to include a newly revealed unit; once settled or during a
       scroll, it snaps rigidly to the content's measured bounding box so nothing lags or drifts. */
    const target = this.frameTarget();
    const frame = this.view.frame;
    if (target === null) {
      this.frameBox = null;
      this.frameSettled = true;
    } else if (this.frameBox === null || reduced || this.scrollDirty || this.frameSettled) {
      this.frameBox = target;
      this.frameSettled = true;
    } else if (!overlaps(this.frameBox, target)) {
      this.frameBox = target;
      this.frameSettled = true;
      if (canAnimate(frame)) frame.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 180, easing: "ease-out" });
    } else if (dt > 0) {
      const k = 1 - Math.exp(-dt / FRAME_EASE_MS);
      const f = this.frameBox;
      const next = {
        x: f.x + (target.x - f.x) * k,
        y: f.y + (target.y - f.y) * k,
        w: f.w + (target.w - f.w) * k,
        h: f.h + (target.h - f.h) * k,
      };
      if (
        Math.abs(target.x - next.x) < 0.5 &&
        Math.abs(target.y - next.y) < 0.5 &&
        Math.abs(target.w - next.w) < 0.5 &&
        Math.abs(target.h - next.h) < 0.5
      ) {
        this.frameBox = target;
        this.frameSettled = true;
      } else {
        this.frameBox = next;
      }
    }
    if (this.frameBox === null) {
      frame.dataset.shown = "false";
    } else {
      const f = this.frameBox;
      frame.dataset.shown = "true";
      frame.style.transform = `translate3d(${f.x.toFixed(1)}px, ${f.y.toFixed(1)}px, 0)`;
      frame.style.width = `${f.w.toFixed(1)}px`;
      frame.style.height = `${f.h.toFixed(1)}px`;
    }

    /* The cursor: at the caret while text is being written, else at the end of the last unit written. */
    if (this.moving.size > 0) {
      const outer = this.host.getBoundingClientRect();
      for (const own of this.moving) own.update?.(outer);
    }
    const lastUnit = this.revealed > 0 ? this.units[this.revealed - 1] : null;
    const el = lastUnit ? lastUnit.elements[lastUnit.elements.length - 1] : null;
    const caret = lastUnit?.motion && this.moving.has(lastUnit.motion) ? (lastUnit.motion.caret?.() ?? null) : null;
    const view = this.visibleArea(caret ? caret.within : el);
    let point: Point | null = null;
    let side: Side | "" = "";
    if (caret) {
      point = this.textPoint(caret);
      side = this.sideOf(point, view);
    } else if (el) {
      const anchored = this.anchor(el, view);
      if (anchored) {
        point = anchored.point;
        side = anchored.box
          ? (anchored.box.y + anchored.box.h < view.y ? "up" : anchored.box.y > view.y + view.h ? "down"
            : anchored.box.x + anchored.box.w < view.x ? "left" : anchored.box.x > view.x + view.w ? "right" : "")
          : this.sideOf(point, view);
      }
    }
    if (el) this.workEl = caret ? caret.within : el;
    /* Out of view (the person scrolled away, or the view stopped following): no cursor stuck at
       the edge, but a chip there that points to the work and brings it back. */
    this.placeEdge(point ? side : "", point, view);
    if (point && side) {
      // It reappears where the work is, not after a flight from where it was hidden.
      this.at = null;
      this.goal = null;
      point = null;
    }
    if (point) {
      const before = this.at ? { ...this.at } : null;
      let ride = { x: 0, y: 0 };
      if (this.at === null || this.goal === null || reduced || this.scrollDirty) {
        this.at = { ...point };
      } else if (!caret && el === this.aimed) {
        // The same element moved (a scroll, a reflow): the cursor rides along instead of trailing it.
        ride = { x: point.x - this.goal.x, y: point.y - this.goal.y };
        this.at = { x: this.at.x + ride.x, y: this.at.y + ride.y };
      } else if (!caret && el !== this.aimed && Math.hypot(point.x - this.at.x, point.y - this.at.y) >= RING_AFTER_PX) {
        this.ringDue = true;
      }
      if (caret) this.ringDue = false;
      this.goal = point;
      this.aimed = caret ? null : el;
      if (!this.scrollDirty && dt > 0) {
        const k = 1 - Math.exp(-dt / (caret ? CARET_EASE_MS : HOP_EASE_MS));
        this.at = { x: this.at.x + (point.x - this.at.x) * k, y: this.at.y + (point.y - this.at.y) * k };
      }

      /* The arrow leans with its speed, as a hand tilts a mouse it moves; riding along a scroll is no move. */
      const arrow = this.view.arrow;
      if (arrow) {
        let targetLean = 0;
        if (before && !reduced && !this.scrollDirty && dt > 0) {
          const vx = (this.at.x - before.x - ride.x) / dt;
          const vy = (this.at.y - before.y - ride.y) / dt;
          targetLean = LEAN_MAX_DEG * Math.tanh(((vx - vy) * Math.SQRT1_2) / LEAN_AT_PX_PER_MS);
        }
        if (dt > 0) {
          this.lean = reduced ? 0 : this.lean + (targetLean - this.lean) * (1 - Math.exp(-dt / LEAN_EASE_MS));
          if (Math.abs(this.lean - this.leanShown) > 0.05) {
            this.leanShown = this.lean;
            arrow.style.transform = Math.abs(this.lean) < 0.05 ? "" : `rotate(${this.lean.toFixed(2)}deg)`;
          }
        }
      }

      /* Landed after a longer move: a ring opens where it stands. */
      if (this.ringDue && Math.hypot(point.x - this.at.x, point.y - this.at.y) < 2) {
        this.ringDue = false;
        const ring = this.view.ring;
        if (ring && !reduced && canAnimate(ring)) ring.animate(RING_KEYFRAMES, { duration: 600, easing: "ease-out" });
      }
      this.view.cursor.style.transform = `translate3d(${this.at.x.toFixed(1)}px, ${this.at.y.toFixed(1)}px, 0)`;
      if (this.host.dataset.placed !== "true") this.host.dataset.placed = "true";
      this.placeTag(this.at);
    }
    const caretBar = this.view.caretBar;
    if (caretBar) {
      if (caret && caret.h > 0 && point !== null) {
        const outer = this.host.getBoundingClientRect();
        const y = caret.y - outer.top;
        caretBar.dataset.shown = "true";
        caretBar.style.transform = `translate3d(${(point.x - 2).toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
        caretBar.style.height = `${Math.max(10, caret.h).toFixed(1)}px`;
      } else {
        caretBar.dataset.shown = "false";
      }
    }
    this.scrollDirty = false;
  }
}
