import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MutableRefObject, type RefObject } from "react";
import { STEER_PREFIX, type TimelineItem, type UserItem } from "@/components/agentchat/reduce";
import { fill, useT } from "@/i18n";
import { flattenMarks } from "@/lib/plainMarks";
import { cn } from "@/lib/utils";
import { splitLeadingQuotes } from "./threadQuotes";

/** One message the person wrote, as a mark on the rail. */
export interface PromptMark {
  id: string;
  /** Where the message stands in the timeline's items (for revealing a windowed-out one). */
  index: number;
  /** The message as one plain line. */
  prompt: string;
  /** The start of the agent's answer to it, as one plain line; empty while none came. */
  reply: string;
}

/** A rail needs at least this many messages before it helps anyone find one. */
export const PROMPT_RAIL_MIN = 2;
const REPLY_CHARS = 280;
/** Room kept above a message the rail jumps to. */
const JUMP_MARGIN = 16;
/** How far down the visible column a message may start and still count as the one being read. */
const READING_LINE = 0.3;

/** A message somebody wrote into the thread, not one the app sent on its own. */
export function isTypedPrompt(item: TimelineItem): item is UserItem {
  return item.type === "user" && !item.origin && !item.teamEvent;
}

function promptLine(item: UserItem): string {
  const { body } = splitLeadingQuotes(item.text);
  const line = flattenMarks(body || item.text);
  if (line) return line;
  return item.attachments.map((file) => file.name).filter(Boolean).join(", ");
}

/** The answer's last piece of final prose: what the person read when the turn ended. */
function replyLine(items: readonly TimelineItem[], from: number): string {
  let reply = "";
  for (let i = from; i < items.length; i += 1) {
    const item = items[i];
    if (isTypedPrompt(item)) break;
    if (item.type !== "turn") continue;
    for (const block of item.blocks) {
      if (block.kind !== "text" || block.id.startsWith(STEER_PREFIX)) continue;
      const line = flattenMarks(block.text);
      if (line) reply = line;
    }
  }
  return reply.length > REPLY_CHARS ? `${reply.slice(0, REPLY_CHARS - 1).trimEnd()}…` : reply;
}

/** Every message the person typed into the thread, oldest first, with the answer it got. */
export function promptMarks(items: readonly TimelineItem[]): PromptMark[] {
  const marks: PromptMark[] = [];
  items.forEach((item, index) => {
    if (!isTypedPrompt(item)) return;
    marks.push({ id: item.id, index, prompt: promptLine(item), reply: replyLine(items, index + 1) });
  });
  return marks;
}

function promptElements(box: HTMLElement): Map<string, HTMLElement> {
  const found = new Map<string, HTMLElement>();
  box.querySelectorAll<HTMLElement>("[data-prompt-id]").forEach((el) => {
    const id = el.dataset.promptId;
    if (id) found.set(id, el);
  });
  return found;
}

function offsetIn(box: HTMLElement, el: HTMLElement): number {
  return el.getBoundingClientRect().top - box.getBoundingClientRect().top;
}

function reducedMotion(): boolean {
  return Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
}

/**
 * A strip of short lines beside the conversation, one per message the person
 * wrote. Hovering a line shows that message and the start of its answer; a
 * click scrolls the conversation up to the message. The line of the message
 * being read stands out.
 */
export function ThreadPromptRail({ items, shown, scroller, pinned, revealIndex }: {
  /** The timeline's items, all of them, also those windowed out of the page. */
  items: readonly TimelineItem[];
  /** The items on the page right now; a pending jump lands once its message is among them. */
  shown: readonly unknown[];
  scroller: RefObject<HTMLDivElement | null>;
  pinned: MutableRefObject<boolean>;
  /** Bring a windowed-out item, and everything after it, onto the page. */
  revealIndex: (index: number) => void;
}) {
  const t = useT();
  const marks = useMemo(() => promptMarks(items), [items]);
  const [active, setActive] = useState(-1);
  const [hover, setHover] = useState<{ at: number; top: number } | null>(null);
  const rail = useRef<HTMLDivElement | null>(null);
  const ticks = useRef<(HTMLButtonElement | null)[]>([]);
  const pending = useRef<string | null>(null);
  const hideTimer = useRef<number | undefined>(undefined);

  const measure = useCallback(() => {
    const box = scroller.current;
    if (!box || marks.length === 0) return;
    const found = promptElements(box);
    const line = box.clientHeight * READING_LINE;
    let reading = 0;
    for (let i = 0; i < marks.length; i += 1) {
      const el = found.get(marks[i].id);
      // A message windowed out of the page sits above everything on it.
      if (el && offsetIn(box, el) > line) break;
      reading = i;
    }
    setActive(reading);
  }, [scroller, marks]);

  useEffect(() => {
    const box = scroller.current;
    if (!box) return;
    let frame: number | undefined;
    const onScroll = () => {
      if (frame !== undefined) return;
      frame = requestAnimationFrame(() => { frame = undefined; measure(); });
    };
    box.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    return () => {
      box.removeEventListener("scroll", onScroll);
      if (frame !== undefined) cancelAnimationFrame(frame);
    };
  }, [scroller, measure, shown]);

  const land = useCallback((el: HTMLElement, smooth: boolean) => {
    const box = scroller.current;
    if (!box) return;
    pinned.current = false;
    const target = () => Math.max(0, box.scrollTop + offsetIn(box, el) - JUMP_MARGIN);
    if (!smooth || typeof box.scrollTo !== "function") {
      box.scrollTop = target();
      return;
    }
    box.scrollTo({ top: target(), behavior: "smooth" });
    // Turns that paint on the way can shift the message a little; settle on it once the glide ends.
    box.addEventListener("scrollend", () => {
      if (Math.abs(offsetIn(box, el) - JUMP_MARGIN) > 4) box.scrollTop = target();
    }, { once: true });
  }, [scroller, pinned]);

  const jump = useCallback((mark: PromptMark) => {
    const box = scroller.current;
    if (!box) return;
    const el = promptElements(box).get(mark.id);
    if (el) {
      pending.current = null;
      land(el, !reducedMotion());
      return;
    }
    pending.current = mark.id;
    revealIndex(mark.index);
    // The fork windows rows by measured height instead of by count, so the
    // message may take a few scroll passes to render: nudge towards it and
    // land as soon as its row exists. Gives up after a dozen tries; the rail
    // still shows where the message sits.
    let tries = 0;
    const retry = () => {
      const current = scroller.current;
      if (!current || pending.current !== mark.id) return;
      const found = promptElements(current).get(mark.id);
      if (found) {
        pending.current = null;
        land(found, false);
        return;
      }
      tries += 1;
      if (tries >= 12) { pending.current = null; return; }
      revealIndex(mark.index);
      window.setTimeout(retry, 90);
    };
    window.setTimeout(retry, 90);
  }, [scroller, land, revealIndex]);

  useLayoutEffect(() => {
    const id = pending.current;
    const box = scroller.current;
    if (!id || !box) return;
    const el = promptElements(box).get(id);
    if (!el) return;
    pending.current = null;
    land(el, false);
  }, [shown, scroller, land]);

  useEffect(() => () => window.clearTimeout(hideTimer.current), []);

  const show = useCallback((at: number) => {
    window.clearTimeout(hideTimer.current);
    const tick = ticks.current[at];
    const host = rail.current?.offsetParent;
    if (!tick || !(host instanceof HTMLElement)) {
      setHover({ at, top: 0 });
      return;
    }
    const tickRect = tick.getBoundingClientRect();
    const hostRect = host.getBoundingClientRect();
    const centre = tickRect.top + tickRect.height / 2 - hostRect.top;
    setHover({ at, top: Math.max(8, Math.min(centre - 20, hostRect.height - 132)) });
  }, []);
  const hideSoon = useCallback(() => {
    window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => setHover(null), 140);
  }, []);
  const keepOpen = useCallback(() => window.clearTimeout(hideTimer.current), []);

  const onKey = useCallback((event: KeyboardEvent<HTMLButtonElement>, at: number) => {
    const next = event.key === "ArrowUp" ? at - 1 : event.key === "ArrowDown" ? at + 1
      : event.key === "Home" ? 0 : event.key === "End" ? marks.length - 1 : null;
    if (next === null) {
      if (event.key === "Escape") setHover(null);
      return;
    }
    event.preventDefault();
    const to = Math.max(0, Math.min(marks.length - 1, next));
    ticks.current[to]?.focus();
  }, [marks.length]);

  if (marks.length < PROMPT_RAIL_MIN) return null;
  const focusable = active >= 0 && active < marks.length ? active : marks.length - 1;
  const card = hover && marks[hover.at];

  return <>
    <div ref={rail} role="toolbar" aria-orientation="vertical" aria-label={t("ide_threads.prompt_rail")}
      data-testid="thread-prompt-rail"
      onPointerLeave={hideSoon}
      className="group/rail absolute left-0.5 top-1/2 z-10 flex max-h-[60%] -translate-y-1/2 flex-col overflow-hidden py-1">
      {marks.map((mark, at) => {
        const lit = at === active || hover?.at === at;
        return <button key={mark.id} type="button"
          ref={(el) => { ticks.current[at] = el; }}
          data-testid="thread-prompt-tick" data-active={at === active || undefined}
          tabIndex={at === focusable ? 0 : -1}
          aria-label={fill(t("ide_threads.prompt_rail_jump"), { n: at + 1, prompt: mark.prompt })}
          aria-current={at === active ? "location" : undefined}
          onPointerEnter={() => show(at)} onFocus={() => show(at)} onBlur={hideSoon}
          onClick={() => jump(mark)} onKeyDown={(event) => onKey(event, at)}
          className="flex min-h-[3px] w-4 shrink basis-2 items-center pl-0.5 focus-visible:outline-none">
          <span aria-hidden className={cn(
            "h-0.5 rounded-full transition-[width,background-color] duration-100",
            lit ? "w-3 bg-foreground" : "w-2 bg-muted-foreground/40 group-hover/rail:bg-muted-foreground/70",
          )} />
        </button>;
      })}
    </div>
    {card && hover && <button type="button" data-testid="thread-prompt-card"
      tabIndex={-1} aria-hidden
      onPointerEnter={keepOpen} onPointerLeave={hideSoon} onClick={() => jump(card)}
      style={{ top: hover.top }}
      className="absolute left-6 z-20 w-[min(320px,calc(100%-2.5rem))] rounded-xl border border-border bg-popover px-3 py-2.5 text-left text-popover-foreground shadow-float">
      <span className="block truncate text-sm font-semibold">{card.prompt}</span>
      {card.reply && <span className="mt-1 line-clamp-3 text-sm leading-5 text-muted-foreground">{card.reply}</span>}
    </button>}
  </>;
}
