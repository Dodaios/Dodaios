import { useEffect, type RefObject } from "react";

import { scheduleSideFileWarmup } from "@/components/agentic/editor/filePrefetch";

/** A file an answer names, or the file a work-log step acted on. */
const FILE_REFERENCE = '[data-testid="chat-path-link"][data-file-ref="file"], [data-testid="thread-file-target"]';

/**
 * Once the shown conversation names a file, prepare the side editor in the
 * first quiet interval, so the first file click after a start opens at once.
 * A conversation without file references never loads the editor.
 */
export function useSideFileWarmup(scroller: RefObject<HTMLElement | null>, shownCount: number): void {
  useEffect(() => {
    const first = scroller.current?.querySelector<HTMLElement>(FILE_REFERENCE);
    if (!first) return undefined;
    return scheduleSideFileWarmup(first.dataset.filePath);
  }, [scroller, shownCount]);
}
