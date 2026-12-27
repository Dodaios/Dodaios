import { useCallback, useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState, type MutableRefObject, type RefObject } from "react";
import { ChevronDown, ChevronUp, X } from "lucide-react";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { fill, useT, useUiLanguage } from "@/i18n";
import { flattenMarks } from "@/lib/plainMarks";
import { answerText, buildThreadRows, foldFinished, isSteerRow } from "./threadWork";
import "./threadFind.css";

const ALL = "thread-find";
const CURRENT = "thread-find-current";
/** Room above the first message while the bar is open, so that it never lies over it. */
const BAR_ROOM = 56;
/** How far down the visible column the found words come to stand. */
const LANDING_LINE = 0.3;

type Words = (item: TimelineItem) => string;

/**
 * What a message says on the page, folded for a caseless search: the person's
 * words and the agent's answer, never the work folded away above it. Kept per
 * item, since an item is never changed in place.
 */
function wordsReader(t: (key: string) => string, lang: string): Words {
  const known = new WeakMap<TimelineItem, string>();
  const read = (item: TimelineItem): string => {
    if (item.type === "user") return item.origin ? "" : item.text;
    if (item.type !== "turn") return "";
    const rows = buildThreadRows(item.blocks, { t, lang, status: item.status });
    const steers = rows.flatMap((row) => (row.kind === "text" && isSteerRow(row) ? [row.text] : []));
    return [...steers, answerText(item.status === "running" ? rows : foldFinished(rows).answer)].join("\n");
  };
  return (item) => {
    let words = known.get(item);
    if (words === undefined) {
      words = flattenMarks(read(item)).toLowerCase();
      known.set(item, words);
    }
    return words;
  };
}

/** Every place `needle` stands in an element's text, also across bold or linked words. */
function rangesOf(root: HTMLElement, needle: string): Range[] {
  const nodes: { node: Text; start: number }[] = [];
  let text = "";
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    nodes.push({ node, start: text.length });
    text += node.data;
  }
  const folded = text.toLowerCase();
  // A letter whose small form is longer would shift every place after it.
  if (folded.length !== text.length) return [];
  const spot = (offset: number, from: number): number => {
    let i = from;
    while (i + 1 < nodes.length && nodes[i + 1].start <= offset) i += 1;
    return i;
  };
  const ranges: Range[] = [];
  let first = 0;
  for (let hit = folded.indexOf(needle); hit >= 0; hit = folded.indexOf(needle, hit + needle.length)) {
    first = spot(hit, first);
    const last = spot(hit + needle.length - 1, first);
    const range = document.createRange();
    range.setStart(nodes[first].node, hit - nodes[first].start);
    range.setEnd(nodes[last].node, hit + needle.length - nodes[last].start);
    ranges.push(range);
  }
  return ranges;
}

/** Marks the found words over the text as it is; a web view without the API (WebKit before 17.2) only scrolls. */
function paint(name: string, ranges: Range[]): void {
  const registry = typeof CSS === "undefined" ? undefined : CSS.highlights;
  if (!registry || typeof Highlight === "undefined") return;
  if (ranges.length) registry.set(name, new Highlight(...ranges));
  else registry.delete(name);
}

const itemElement = (box: HTMLElement, id: string): HTMLElement | null =>
  [...box.querySelectorAll<HTMLElement>("[data-timeline-item-id]")].find((el) => el.dataset.timelineItemId === id) ?? null;

/** Ctrl+F belongs to a terminal's shell and to an editor's own search. */
function findBelongsElsewhere(target: EventTarget | null, scope: Element): boolean {
  if (!(target instanceof Element) || target === document.body) return false;
  return !scope.contains(target) || Boolean(target.closest(".xterm, .monaco-editor, [role=dialog]"));
}

/**
 * Find in this conversation (Ctrl+F, Cmd+F on a Mac). It searches the whole
 * thread, also the messages the page does not draw yet, starts at the newest
 * one and goes back in time with Enter, forward with Shift+Enter.
 */
export function ThreadFind({ items, shown, scroller, pinned, revealIndex, rightInset }: {
  items: readonly TimelineItem[];
  /** The items on the page right now; a jump to an earlier one lands once it is among them. */
  shown: readonly unknown[];
  scroller: RefObject<HTMLDivElement | null>;
  pinned: MutableRefObject<boolean>;
  revealIndex: (index: number) => void;
  rightInset: number;
}) {
  const t = useT();
  const lang = useUiLanguage();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  /** The message on show, by id: new messages arriving below never move it. */
  const [at, setAt] = useState<string | null>(null);
  const input = useRef<HTMLInputElement | null>(null);
  const backTo = useRef<HTMLElement | null>(null);
  const needle = useDeferredValue(open ? query.trim().toLowerCase() : "");
  const words = useMemo(() => wordsReader(t, lang), [t, lang]);
  const hits = useMemo(
    () => (needle ? items.flatMap((item, index) => (words(item).includes(needle) ? [{ id: item.id, index }] : [])) : []),
    [needle, items, words],
  );
  const current = hits.find((hit) => hit.id === at) ?? hits[hits.length - 1];
  const currentId = current?.id;
  const currentIndex = current?.index;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key.toLowerCase() !== "f" || event.shiftKey || event.altKey) return;
      if (/mac/i.test(navigator.platform) ? !event.metaKey || event.ctrlKey : !event.ctrlKey || event.metaKey) return;
      const box = scroller.current;
      if (!box || box.clientHeight === 0) return;
      if (findBelongsElsewhere(event.target, box.closest("[data-find-scope]") ?? box)) return;
      event.preventDefault();
      if (document.activeElement !== input.current) backTo.current = document.activeElement as HTMLElement | null;
      setOpen(true);
      input.current?.select();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [scroller]);

  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box || !open) return;
    box.style.paddingTop = `${BAR_ROOM}px`;
    if (box.scrollTop > 0) box.scrollTop += BAR_ROOM; // what the person reads stays put
    return () => {
      box.style.paddingTop = "";
      box.scrollTop = Math.max(0, box.scrollTop - BAR_ROOM);
    };
  }, [scroller, open]);

  // A message drawn anew (it streams, or older ones came onto the page) is painted anew.
  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box || !needle) return;
    const found = new Set(hits.map((hit) => hit.id));
    const ranges: Range[] = [];
    for (const el of box.querySelectorAll<HTMLElement>("[data-timeline-item-id]")) {
      const id = el.dataset.timelineItemId ?? "";
      if (id !== currentId && found.has(id)) ranges.push(...rangesOf(el, needle));
    }
    const here = currentId ? itemElement(box, currentId) : null;
    paint(ALL, ranges);
    paint(CURRENT, here ? rangesOf(here, needle) : []);
    return () => { paint(ALL, []); paint(CURRENT, []); };
  }, [scroller, needle, hits, currentId, shown]);

  // Go to the message once per step, never again because the thread grew.
  const landed = useRef("");
  useLayoutEffect(() => {
    const box = scroller.current;
    if (!needle) landed.current = "";
    if (!box || !needle || !currentId || currentIndex === undefined) return;
    const step = `${needle}\n${currentId}`;
    if (landed.current === step) return;
    const el = itemElement(box, currentId);
    if (!el) { revealIndex(currentIndex); return; }
    landed.current = step;
    setAt(currentId); // from here on a newer match below is counted, not jumped to
    pinned.current = false;
    const place = (rangesOf(el, needle)[0] ?? el).getBoundingClientRect?.() ?? el.getBoundingClientRect();
    box.scrollTop = Math.max(0, box.scrollTop + place.top - box.getBoundingClientRect().top - box.clientHeight * LANDING_LINE);
  }, [scroller, pinned, needle, currentId, currentIndex, revealIndex, shown]);

  const close = useCallback(() => {
    setOpen(false);
    setAt(null);
    backTo.current?.focus?.();
  }, []);

  if (!open) return null;
  const shownAt = current ? hits.indexOf(current) : 0;
  const step = (by: number) => { if (hits.length) setAt(hits[(shownAt + by + hits.length) % hits.length].id); };
  const button = "flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
  return <div role="search" aria-label={t("ide_threads.find.label")} data-testid="thread-find" style={{ right: rightInset + 16 }}
    onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); } }}
    className="absolute top-3 z-20 flex items-center gap-1 rounded-xl border border-border-strong bg-popover py-1 pl-3 pr-1 text-popover-foreground shadow-float">
    <input ref={input} autoFocus type="text" value={query} spellCheck={false} data-testid="thread-find-input"
      aria-label={t("ide_threads.find.label")} placeholder={t("ide_threads.find.label")}
      onChange={(event) => { setQuery(event.target.value); setAt(null); }}
      onKeyDown={(event) => {
        if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
        event.preventDefault();
        step(event.shiftKey ? 1 : -1);
      }}
      className="h-7 w-44 bg-transparent text-sm outline-none placeholder:text-faint-foreground" />
    <span role="status" className="min-w-12 px-1 text-right text-xs tabular-nums text-muted-foreground">
      {needle && (hits.length ? fill(t("ide_threads.find.count"), { n: shownAt + 1, count: hits.length }) : t("ide_threads.find.none"))}
    </span>
    <button type="button" className={button} disabled={!hits.length} onClick={() => step(-1)}
      aria-label={t("ide_threads.find.older")} title={t("ide_threads.find.older")}><ChevronUp aria-hidden className="h-4 w-4" /></button>
    <button type="button" className={button} disabled={!hits.length} onClick={() => step(1)}
      aria-label={t("ide_threads.find.newer")} title={t("ide_threads.find.newer")}><ChevronDown aria-hidden className="h-4 w-4" /></button>
    <button type="button" className={button} onClick={close}
      aria-label={t("ide_threads.find.close")} title={t("ide_threads.find.close")}><X aria-hidden className="h-4 w-4" /></button>
  </div>;
}
