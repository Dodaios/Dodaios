/**
 * Should a canvas be rendering frames right now?
 *
 * Combines three signals: explicit occlusion (`CanvasActivity`), viewport
 * intersection (`IntersectionObserver`), and unified window activity
 * (`useWindowActive`: Electron minimize/hide/blur + `document.hidden`).
 *
 * The society README mandates this pattern for every world/card canvas.
 */
import { createContext, useContext, useEffect, useState, type RefObject } from "react";
import { useWindowActive } from "@/lib/windowActivity";

/** Explicit occlusion, independent of viewport geometry. */
export const CanvasActivity = createContext(true);

export function useCanvasAwake(hostRef: RefObject<HTMLElement | null>): boolean {
  const active = useContext(CanvasActivity);
  const windowActive = useWindowActive();
  const [awake, setAwake] = useState(true);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    if (typeof IntersectionObserver === "undefined") return; // old shells: stay awake
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) setAwake(entry.isIntersecting);
      },
      { threshold: 0.05 },
    );
    observer.observe(host);
    return () => observer.disconnect();
  }, [hostRef]);

  return active && windowActive && awake;
}

export default useCanvasAwake;
