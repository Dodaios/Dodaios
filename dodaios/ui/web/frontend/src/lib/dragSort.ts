import type { DragEvent as ReactDragEvent, PointerEvent as ReactPointerEvent } from "react";

import type { DropSide } from "@/lib/modelPreferences";

/**
 * Reordering a vertical list by dragging, with the left or the right button.
 *
 * Native drag-and-drop starts on the left button only, so this follows the
 * pointer itself. The held item moves with the pointer and its neighbours make
 * room. Letting go keeps the new place, Escape puts the item back.
 */

/** Pixels the pointer travels before a press stops being a click. */
const START_DISTANCE = 4;
/** Distance from a scrolling list's edge at which the drag scrolls it. */
const SCROLL_EDGE = 24;
/** Pixels per second, for each pixel past that distance and at most. */
const SCROLL_GAIN = 20;
const SCROLL_MAX = 1500;
/** How long the release's own click or context menu may take to arrive. */
const RELEASE_MS = 100;

/** Classes of an item while it is held; it covers the neighbours it passes. */
export const DRAG_SORT_CLASS =
  "data-[dragging]:z-10 data-[dragging]:cursor-grabbing data-[dragging]:bg-popover data-[dragging]:shadow-float data-[dragging]:ring-1 data-[dragging]:ring-border-strong";

/**
 * Props that make an element one item of a sortable list. Items are siblings
 * with the same `group`. `onMove` says which item it was dropped beside.
 */
export function dragSortProps(group: string, id: string, onMove: (target: string, side: DropSide) => void) {
  return {
    "data-sort-group": group,
    "data-sort-id": id,
    onPointerDown: (event: ReactPointerEvent<HTMLElement>) => startDrag(event.nativeEvent, event.currentTarget, onMove),
    // A logo inside the item would start a native drag and cancel this one.
    onDragStart: (event: ReactDragEvent) => event.preventDefault(),
  };
}

function scrollParent(element: HTMLElement): HTMLElement | null {
  for (let node = element.parentElement; node; node = node.parentElement) {
    if (/auto|scroll/.test(getComputedStyle(node).overflowY)) return node;
  }
  return null;
}

function startDrag(press: PointerEvent, item: HTMLElement, onMove: (target: string, side: DropSide) => void): void {
  // A finger scrolls the list, and Ctrl+click is a right-click on macOS.
  if (press.pointerType === "touch" || (press.button !== 0 && press.button !== 2) || press.ctrlKey) return;
  const items = Array.from(item.parentElement?.children ?? []).filter(
    (node): node is HTMLElement => node instanceof HTMLElement && node.dataset.sortGroup === item.dataset.sortGroup,
  );
  if (items.length < 2) return;

  const from = items.indexOf(item);
  const scroller = scrollParent(item);
  let state: "pressed" | "dragging" | "cancelled" = "pressed";
  let boxes: { top: number; bottom: number }[] = [];
  let startScroll = 0;
  let to = from;
  let pointerY = press.clientY;
  let frame = 0;
  let scrolledAt = 0;
  let heldMenu: MouseEvent | null = null;

  function begin() {
    state = "dragging";
    boxes = items.map((node) => node.getBoundingClientRect());
    startScroll = scroller?.scrollTop ?? 0;
    item.setPointerCapture?.(press.pointerId);
    item.dataset.dragging = "";
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    if (!still) items.forEach((node) => { if (node !== item) node.style.transition = "transform 150ms ease"; });
    scrolledAt = performance.now();
    frame = requestAnimationFrame(scroll);
  }

  function place() {
    const own = boxes[from];
    const wanted = pointerY - press.clientY + (scroller?.scrollTop ?? 0) - startScroll;
    const offset = Math.min(Math.max(wanted, boxes[0].top - own.top), boxes[boxes.length - 1].bottom - own.bottom);
    // A neighbour gives way once the held item's edge passes its middle.
    to = from;
    boxes.forEach((box, index) => {
      const middle = (box.top + box.bottom) / 2;
      if (index > from && own.bottom + offset > middle) to += 1;
      if (index < from && own.top + offset < middle) to -= 1;
    });
    const step = own.bottom - own.top + boxes[1].top - boxes[0].bottom;
    items.forEach((node, index) => {
      const shift = index > from && index <= to ? -step : index < from && index >= to ? step : 0;
      node.style.transform = `translateY(${node === item ? offset : shift}px)`;
    });
  }

  function scroll() {
    const now = performance.now();
    if (scroller) {
      const { top, bottom } = scroller.getBoundingClientRect();
      const past = Math.min(0, pointerY - top - SCROLL_EDGE) + Math.max(0, pointerY - bottom + SCROLL_EDGE);
      if (past) {
        const distance = Math.min(Math.abs(past) * SCROLL_GAIN, SCROLL_MAX) * (now - scrolledAt) / 1000;
        const before = scroller.scrollTop;
        scroller.scrollTop += Math.sign(past) * Math.max(1, distance);
        if (scroller.scrollTop !== before) place();
      }
    }
    scrolledAt = now;
    frame = requestAnimationFrame(scroll);
  }

  function putBack() {
    cancelAnimationFrame(frame);
    delete item.dataset.dragging;
    items.forEach((node) => {
      node.style.transition = "";
      node.style.transform = "";
    });
  }

  function end(keep: boolean) {
    listening.abort();
    const dropped = state === "dragging";
    if (dropped) putBack();
    if (state === "pressed") {
      release.abort();
      heldMenu?.target?.dispatchEvent(new MouseEvent("contextmenu", heldMenu));
    } else {
      setTimeout(() => release.abort(), RELEASE_MS);
    }
    if (dropped && keep && to !== from && item.isConnected) onMove(items[to].dataset.sortId ?? "", to > from ? "after" : "before");
  }

  const listening = new AbortController();
  const release = new AbortController();
  const during = { capture: true, signal: listening.signal };
  const untilReleased = { capture: true, signal: release.signal };

  window.addEventListener("pointermove", (event) => {
    if (event.pointerId !== press.pointerId) return;
    // The button came up where this window could not hear it.
    if (!event.buttons) return end(false);
    pointerY = event.clientY;
    if (state === "pressed" && Math.hypot(event.clientX - press.clientX, pointerY - press.clientY) >= START_DISTANCE) begin();
    if (state === "dragging") place();
  }, during);
  window.addEventListener("pointerup", (event) => {
    if (event.pointerId === press.pointerId) end(true);
  }, during);
  window.addEventListener("pointercancel", () => end(false), during);
  window.addEventListener("blur", (event) => {
    if (event.target === window) end(false);
  }, during);
  window.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || state !== "dragging") return;
    event.preventDefault();
    event.stopImmediatePropagation();
    putBack();
    state = "cancelled";
  }, during);

  /** The release of a drag is neither a click nor a request for a menu. */
  function ignore(event: Event) {
    event.preventDefault();
    event.stopPropagation();
    if (listening.signal.aborted) release.abort();
  }
  window.addEventListener("click", (event) => {
    if (state !== "pressed") ignore(event);
  }, untilReleased);
  window.addEventListener("contextmenu", (event) => {
    // macOS and Linux ask for the menu on the press, before it is known
    // whether this is a drag. It opens on the release when it was not.
    if (state === "pressed") heldMenu = event;
    ignore(event);
  }, untilReleased);
}
