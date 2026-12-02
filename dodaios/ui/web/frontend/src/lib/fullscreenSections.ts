import { useEventStore, type SectionId } from "@/store/events";
import { useTilingStore } from "@/store/tiling";

/** Sections that fill the whole window instead of sitting beside the sidebar. */
const FULLSCREEN_SECTIONS: readonly SectionId[] = ["agents", "docs", "memory", "factory"];

/**
 * Whether the section on screen fills the window: it brings its own
 * navigation column, so the app's sidebar is not there. Tiled, the sidebar
 * stays, because the section shares the stage with others.
 */
export function useSectionFullscreen(): boolean {
  const tiled = useTilingStore((state) => state.tree !== null);
  const fills = useEventStore((state) => FULLSCREEN_SECTIONS.includes(state.activeSection));
  return fills && !tiled;
}
