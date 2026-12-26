import { useEffect, useRef, useState } from "react";
import { create } from "zustand";

import { sectionWindow } from "@/lib/sectionWindows";
import { useEventStore, type SectionId } from "@/store/events";

/**
 * Back and forward for the whole window, the way a browser does it.
 *
 * A *place* is the section on screen plus what is open in it: the thread, the
 * file, the side panel's tab, a page's own detail. Each store or view that owns
 * one of those registers it as a part; this module only compares places and
 * keeps the two stacks.
 *
 * One press is one step, however many stores it moves. What the app does on its
 * own (a draft becoming a thread, a folder arriving late) updates the current
 * place instead of adding one.
 */

const MAX_HISTORY = 50;
/** How long after a press a change still counts as its result. */
const PRESS_MS = 5000;
/** Changes this soon after a step belong to it, for parts that also move without a press. */
const SETTLE_MS = 1000;
/** The longest Back waits to hear whether a closed file still exists. */
const GONE_CHECK_MS = 400;

export interface PlacePart<T> {
  name: string;
  /** The section family (`sectionWindow`) this part is on screen in. */
  window: SectionId;
  read: () => T;
  show: (value: T) => void;
  /** Identity of a value; its JSON when omitted. */
  key?: (value: T) => string;
  /** The place no longer exists (deleted, closed for good): Back passes over it. */
  gone?: (value: T) => boolean | Promise<boolean>;
  /** A change that is not navigation, e.g. a draft that got its id. */
  sameStep?: (from: T, to: T) => boolean;
  /** Also a step without a press: a voice command or an agent opened it. */
  withoutPress?: boolean;
}

interface StoredPart {
  key: string;
  value: unknown;
}

interface Place {
  section: SectionId;
  parts: Record<string, StoredPart>;
}

interface ViewHistoryState {
  current: Place | null;
  /** Older places; the last one is where Back goes. */
  past: Place[];
  /** Places left by Back; the last one is where Forward goes. */
  future: Place[];
}

const useViewHistoryStore = create<ViewHistoryState>(() => ({ current: null, past: [], future: [] }));

const parts = new Map<string, PlacePart<unknown>>();
/** Details of a page that Back opened and that has not mounted yet. */
const pending = new Map<string, StoredPart & { window: SectionId }>();
let pressedAt = -Infinity;
let steppedAt = -Infinity;
let showing = false;
let walking = false;
/** Off until the buttons are on screen: nothing is recorded before. */
let watching = false;

const keyOf = (part: PlacePart<unknown>, value: unknown) => part.key?.(value) ?? JSON.stringify(value) ?? "";

function readPlace(): Place {
  const section = useEventStore.getState().activeSection;
  const family = sectionWindow(section);
  const place: Place = { section, parts: {} };
  for (const [name, { window: owner, key, value }] of pending) if (owner === family) place.parts[name] = { key, value };
  for (const part of parts.values()) {
    if (part.window !== family) continue;
    const value = part.read();
    place.parts[part.name] = { key: keyOf(part, value), value };
  }
  return place;
}

/** The parts that differ. One a place does not know (its page had not mounted) is no difference. */
function changedParts(from: Place, to: Place): string[] {
  return Object.keys(to.parts).filter((name) => from.parts[name] && from.parts[name].key !== to.parts[name].key);
}

/** The coding workspace has several ids for one page; its layout is a part of its own. */
const sameSection = (a: Place, b: Place) =>
  a.section === b.section || (sectionWindow(a.section) === "agentic-ide" && sectionWindow(b.section) === "agentic-ide");

const samePlace = (a: Place, b: Place) => sameSection(a, b) && changedParts(a, b).length === 0;

/** Take what the app changed on its own into the current place. */
function settle(): void {
  if (watching && !showing) useViewHistoryStore.setState({ current: readPlace() });
}

/** Something that belongs to the place may have changed. */
export function notePlace(): void {
  if (!watching || showing) return;
  const { current, past } = useViewHistoryStore.getState();
  const next = readPlace();
  const now = performance.now();
  const pressed = now - pressedAt < PRESS_MS;
  const settled = now - steppedAt > SETTLE_MS;
  const step = current !== null && (!sameSection(current, next) || changedParts(current, next).some((name) => {
    const part = parts.get(name);
    if (!part || !(pressed || (part.withoutPress && settled))) return false;
    return !part.sameStep?.(current.parts[name].value, next.parts[name].value);
  }));
  if (!step) {
    useViewHistoryStore.setState({ current: next });
    return;
  }
  pressedAt = -Infinity;
  steppedAt = now;
  pending.clear();
  useViewHistoryStore.setState({ current: next, past: [...past, current].slice(-MAX_HISTORY), future: [] });
}

export function registerPlacePart<T>(part: PlacePart<T>): () => void {
  const entry = part as unknown as PlacePart<unknown>;
  parts.set(part.name, entry);
  return () => {
    if (parts.get(part.name) === entry) parts.delete(part.name);
  };
}

/** Drop every place whose part `name` matches: what it showed was deleted. */
export function forgetPlaces<T>(name: string, matches: (value: T) => boolean): void {
  const keep = (place: Place) => !place.parts[name] || !matches(place.parts[name].value as T);
  useViewHistoryStore.setState(({ past, future }) => ({ past: past.filter(keep), future: future.filter(keep) }));
}

function isGone(place: Place): boolean | Promise<boolean> {
  const waiting: Promise<boolean>[] = [];
  for (const [name, { value }] of Object.entries(place.parts)) {
    const answer = parts.get(name)?.gone?.(value);
    if (answer === true) return true;
    if (answer) waiting.push(answer);
  }
  if (waiting.length === 0) return false;
  const slow = new Promise<boolean>((resolve) => window.setTimeout(() => resolve(false), GONE_CHECK_MS));
  return Promise.race([Promise.all(waiting).then((answers) => answers.includes(true)), slow]).catch((error: unknown) => {
    // No answer does not mean the file is gone: open it, and its own view reports the problem.
    console.warn("Could not check whether a visited file still exists:", error);
    return false;
  });
}

function showPlace(place: Place): void {
  const family = sectionWindow(place.section);
  showing = true;
  try {
    const events = useEventStore.getState();
    if (events.activeSection !== place.section) events.setActiveSection(place.section);
    pending.clear();
    for (const [name, stored] of Object.entries(place.parts)) {
      if (!parts.has(name)) pending.set(name, { ...stored, window: family });
    }
    for (const part of [...parts.values()]) {
      const stored = place.parts[part.name];
      if (stored && keyOf(part, part.read()) !== stored.key) part.show(stored.value);
    }
  } finally {
    showing = false;
    steppedAt = performance.now();
  }
}

async function walk(from: "past" | "future"): Promise<void> {
  if (walking) return;
  walking = true;
  try {
    settle();
    pressedAt = -Infinity;
    for (;;) {
      const state = useViewHistoryStore.getState();
      const { current } = state;
      const target = state[from][state[from].length - 1];
      if (!current || !target) return;
      const gone = isGone(target);
      const skip = typeof gone === "boolean" ? gone : await gone;
      // The person went somewhere else while the check ran: that wins.
      const now = useViewHistoryStore.getState().current;
      if (!now || !samePlace(now, current)) return;
      const rest = state[from].slice(0, -1);
      if (skip || samePlace(current, target)) {
        useViewHistoryStore.setState({ [from]: rest });
        continue;
      }
      const other = from === "past" ? "future" : "past";
      useViewHistoryStore.setState({ current: target, [from]: rest, [other]: [...state[other], current].slice(-MAX_HISTORY) });
      showPlace(target);
      return;
    }
  } finally {
    walking = false;
  }
}

export const goBack = () => walk("past");
export const goForward = () => walk("future");

function press(): void {
  settle();
  pressedAt = performance.now();
}

/** A mouse click already counted at pointerdown; one from the keyboard has no detail. */
function onClick(event: MouseEvent): void {
  if (event.detail === 0) press();
}

function onKeyDown(event: KeyboardEvent): void {
  // Autofill sends key events without a key.
  const typing = event.key?.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey;
  if (!typing) press();
}

function watch(): () => void {
  watching = true;
  // The place the window opened on; every later one is compared with it.
  settle();
  const unsubscribe = useEventStore.subscribe((state, previous) => {
    if (state.activeSection !== previous.activeSection) notePlace();
  });
  window.addEventListener("pointerdown", press, true);
  window.addEventListener("drop", press, true);
  window.addEventListener("click", onClick, true);
  window.addEventListener("keydown", onKeyDown, true);
  return () => {
    watching = false;
    unsubscribe();
    window.removeEventListener("pointerdown", press, true);
    window.removeEventListener("drop", press, true);
    window.removeEventListener("click", onClick, true);
    window.removeEventListener("keydown", onKeyDown, true);
  };
}

/** Back/forward for the caption's buttons, which are on screen once per window. */
export function useViewHistory(): { canGoBack: boolean; canGoForward: boolean } {
  useEffect(watch, []);
  const leads = (places: Place[], current: Place | null) => current !== null && places.some((place) => !samePlace(current, place));
  return {
    canGoBack: useViewHistoryStore((state) => leads(state.past, state.current)),
    canGoForward: useViewHistoryStore((state) => leads(state.future, state.current)),
  };
}

/**
 * `useState` for what a page has open (a detail, a tab), so Back returns to it.
 * `owner` is the page's section family, `name` is unique in the app.
 */
export function useNavState<T>(owner: SectionId, name: string, initial: T | (() => T)) {
  const [value, setValue] = useState<T>(() => {
    const waiting = pending.get(name);
    if (waiting) return waiting.value as T;
    return typeof initial === "function" ? (initial as () => T)() : initial;
  });
  const latest = useRef(value);
  latest.current = value;
  useEffect(() => {
    pending.delete(name);
    return registerPlacePart<T>({
      name,
      window: owner,
      read: () => latest.current,
      show: (next) => {
        latest.current = next;
        setValue(() => next);
      },
    });
  }, [name, owner]);
  useEffect(notePlace, [value]);
  return [value, setValue] as const;
}

/** Tests only. */
export function resetViewHistory(): void {
  pending.clear();
  pressedAt = steppedAt = -Infinity;
  useViewHistoryStore.setState({ current: null, past: [], future: [] });
}
