/**
 * The colours each figure base came with. The 3D figures are gone; saved
 * agents still name a base, and their swatch takes its default colours here.
 */
import basePalettes from "./basePalettes.json";

import type { FigureArchetype, FigureRecipe, Palette } from "./figureRecipe";

interface BasePalette {
  archetype: FigureArchetype;
  /** "rogue" — the value a recipe's `base` carries. */
  base: string;
  palette: Palette;
}

const BASES = basePalettes as BasePalette[];

/** Base ids a recipe may still carry from before the catalog existed. */
const LEGACY_BASES: Record<string, string> = { medium: "rogue", small: "rogue", large: "rogue" };

/** The base behind a recipe; one whose archetype drifted is still found by name. */
export function catalogBaseFor(recipe: Pick<FigureRecipe, "archetype" | "base">): BasePalette | null {
  const base = LEGACY_BASES[recipe.base] ?? recipe.base;
  return (
    BASES.find((b) => b.archetype === recipe.archetype && b.base === base) ??
    BASES.find((b) => b.base === base) ??
    null
  );
}
