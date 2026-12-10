import { SETTINGS_HUB_IDS } from "@/components/layout/navGroups";
import { useEventStore, type SectionId } from "@/store/events";
import { useTilingStore } from "@/store/tiling";

/** Sections that fill the whole window instead of sitting beside the sidebar. */
const FULLSCREEN_SECTIONS: readonly SectionId[] = ["docs", "memory", "factory"];

/** Sections hosted in the Extensions surface beside the 52 px icon rail. */
export const PLUGIN_SECTIONS: readonly SectionId[] = ["plugins", "mcps", "skills"];

/** True when `section` belongs to the Plugins, MCPs & Skills surface. */
export function isPluginSection(section: string): section is "plugins" | "mcps" | "skills" {
  return (PLUGIN_SECTIONS as readonly string[]).includes(section);
}

/** Sections that keep the 52 px icon rail visible and provide their own left navigation column. */
export const RAIL_ONLY_SECTIONS: readonly SectionId[] = [...PLUGIN_SECTIONS, "agents"];

/** True when `section` renders beside the 52 px icon rail without the chat/project list. */
export function isRailOnlySection(section: string): boolean {
  return (RAIL_ONLY_SECTIONS as readonly string[]).includes(section);
}

/** True when a section floats as a full-window dialog covering the sidebar. */
export function isOverlaySection(section: string): boolean {
  return (SETTINGS_HUB_IDS as readonly string[]).includes(section);
}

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

/**
 * Whether the section on screen hides or covers the app sidebar (either a
 * fullscreen section or a full-window overlay like Settings).
 * Used by the caption's leading button so it shows Home instead of a sidebar
 * toggle while the sidebar is not visible.
 */
export function useSectionCoversSidebar(): boolean {
  const fullscreen = useSectionFullscreen();
  const overlay = useEventStore((state) => isOverlaySection(state.activeSection));
  return fullscreen || overlay;
}
