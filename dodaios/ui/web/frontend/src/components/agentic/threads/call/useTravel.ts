import { useLayoutEffect, type RefObject } from "react";

/** Where a box last stood, for the next box that takes its place on another part of the page. */
let left: { key: string; rect: DOMRect; at: number } | null = null;

/** A box that comes this soon after the last one is the same box on its way. */
const HANDOVER_MS = 400;

/**
 * Lets the call's message box glide from the start page to the foot of the
 * chat: the two are different elements, so the new one starts where the old
 * one stood and moves to its own place.
 */
export function useTravel(ref: RefObject<HTMLElement | null>, key: string): void {
  useLayoutEffect(() => {
    const box = ref.current;
    if (!box) return;
    const from = left?.key === key && performance.now() - left.at < HANDOVER_MS ? left.rect : null;
    left = null;
    if (from && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      const to = box.getBoundingClientRect();
      const x = from.left + from.width / 2 - (to.left + to.width / 2);
      const y = from.bottom - to.bottom;
      if (Math.abs(x) > 1 || Math.abs(y) > 1) box.animate?.([{ transform: `translate(${x}px, ${y}px)` }, { transform: "none" }], { duration: 360, easing: "cubic-bezier(0.22, 0.61, 0.36, 1)" });
    }
    return () => { left = { key, rect: box.getBoundingClientRect(), at: performance.now() }; };
  }, [ref, key]);
}
