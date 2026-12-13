import { useCallback, useEffect, useRef } from "react";
import { sectionPrefetch } from "@/lib/sectionPrefetch";
import type { SectionId } from "@/store/events";

/** Short hover/focus dwell before warming JS + locale + primary query data. */
export const SECTION_PREFETCH_DELAY_MS = 40;

/**
 * Warms a navigation destination on hover/focus (40 ms dwell) and immediately
 * on pointerDown (0 ms) so JS chunk, locale chunk, and primary API data are
 * already in flight before the click release lands.
 */
export function useSectionPrefetch(section: SectionId) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancel = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = null;
  }, []);
  useEffect(() => cancel, [section, cancel]);

  const schedule = useCallback(() => {
    cancel();
    timer.current = setTimeout(() => {
      timer.current = null;
      void sectionPrefetch.prefetch(section);
    }, SECTION_PREFETCH_DELAY_MS);
  }, [section, cancel]);

  const warmNow = useCallback(() => {
    cancel();
    void sectionPrefetch.prefetch(section);
  }, [section, cancel]);

  return {
    onMouseEnter: schedule,
    onMouseLeave: cancel,
    onFocus: schedule,
    onBlur: cancel,
    onPointerDown: warmNow,
  };
}
