import { useState, useEffect, type RefObject } from "react";

export const VIEWPORT_SETTLE_MS = 150;
/** The page size the browser accepts (`VIEW_MIN` / `VIEW_MAX` in live_runner.py). */
const MIN_PAGE = { width: 320, height: 240 };
const MAX_PAGE = { width: 2560, height: 2560 };
export function pageSizeFor(
  stage: { width: number; height: number },
): { width: number; height: number; dpr: number } {
  const scale = Math.max(1, MIN_PAGE.width / stage.width, MIN_PAGE.height / stage.height);
  const rawDpr = typeof window !== "undefined" && Number.isFinite(window.devicePixelRatio)
    ? window.devicePixelRatio
    : 1;
  const dpr = Math.round(Math.min(4, Math.max(1, rawDpr)) * 100) / 100;
  return {
    width: Math.min(Math.max(Math.round(stage.width * scale), MIN_PAGE.width), MAX_PAGE.width),
    height: Math.min(Math.max(Math.round(stage.height * scale), MIN_PAGE.height), MAX_PAGE.height),
    dpr,
  };
}

export function useOnScreen(ref: RefObject<HTMLElement>): boolean {
  const [onScreen, setOnScreen] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return undefined;
    const observer = new IntersectionObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (entry) setOnScreen(entry.isIntersecting);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref]);
  return onScreen;
}

/**
 * The size of the stage in whole pixels once it has settled, or `null` while
 * it is not measured (hidden, or no layout yet).
 */
export function useSettledSize(ref: RefObject<HTMLElement>): { width: number; height: number } | null {
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    let timer = 0;
    const read = () => {
      const box = el.getBoundingClientRect();
      const width = Math.floor(box.width);
      const height = Math.floor(box.height);
      setSize((old) => width < 1 || height < 1 ? null
        : old && old.width === width && old.height === height ? old : { width, height });
    };
    const observer = new ResizeObserver(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(read, VIEWPORT_SETTLE_MS);
    });
    observer.observe(el);
    read();
    return () => {
      observer.disconnect();
      window.clearTimeout(timer);
    };
  }, [ref]);
  return size;
}

