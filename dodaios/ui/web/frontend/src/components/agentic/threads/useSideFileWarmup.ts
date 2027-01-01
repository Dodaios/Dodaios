import { useEffect, type RefObject } from "react";

import { scheduleSideFileWarmup, warmSyntax } from "@/components/agentic/editor/filePrefetch";

/** A file an answer names, or the file a work-log step acted on. */
const FILE_REFERENCE = '[data-testid="chat-path-link"][data-file-ref="file"], [data-testid="thread-file-target"]';

/**
 * Once the shown conversation names a file, prepare the side editor in the
 * first quiet interval, so the first file click after a start opens at once.
 * A conversation without file references never loads the editor.
 */
export function useSideFileWarmup(scroller: RefObject<HTMLElement | null>, shownCount: number): void {
  useEffect(() => {
    const root = scroller.current;
    const first = root?.querySelector<HTMLElement>(FILE_REFERENCE);
    if (!root || !first) return;
    const cancel = scheduleSideFileWarmup(first.dataset.filePath);
    // Embedded grammars can take several round trips. After a file click,
    // prepare only the next visible link's syntax on idle, never its contents.
    let idle: number | undefined;
    const onClick = (event: MouseEvent) => {
      const link = event.target instanceof Element && event.target.closest<HTMLElement>(FILE_REFERENCE);
      if (!link || !window.requestIdleCallback) return;
      if (idle !== undefined) window.cancelIdleCallback(idle);
      idle = window.requestIdleCallback(() => {
        idle = undefined;
        if (document.hidden || !root.contains(link)) return;
        const links = Array.from(root.querySelectorAll<HTMLElement>(FILE_REFERENCE));
        const next = links[links.indexOf(link) + 1];
        if (!next?.dataset.filePath) return;
        const bounds = next.getBoundingClientRect();
        const view = root.getBoundingClientRect();
        if (bounds.top < view.bottom && bounds.bottom > view.top) warmSyntax(next.dataset.filePath);
      });
    };
    root.addEventListener("click", onClick, true);
    return () => {
      cancel();
      root.removeEventListener("click", onClick, true);
      if (idle !== undefined) window.cancelIdleCallback(idle);
    };
  }, [scroller, shownCount]);
}
