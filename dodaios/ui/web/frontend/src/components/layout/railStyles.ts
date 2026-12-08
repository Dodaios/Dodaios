/**
 * The sidebar's rail in numbers: a 52 px column of 36 px tiles, so 8 px of
 * air stand on either side, with 18 px glyphs on them. Every button on the
 * rail shares this shape (`NavRail`, `AssistantRow`, the foot in `Sidebar`).
 */
export const RAIL_BUTTON =
  "relative flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors " +
  "hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
export const RAIL_BUTTON_ON = "bg-secondary text-foreground-strong";
export const RAIL_GLYPH = "h-[18px] w-[18px] shrink-0";
