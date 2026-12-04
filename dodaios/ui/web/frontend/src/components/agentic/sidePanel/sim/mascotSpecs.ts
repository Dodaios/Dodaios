/**
 * First-party geometric totem definitions for coding agents in the 3D simulation
 * and factory views.
 *
 * Each coding agent gets an original low-poly geometric figure — a distinct
 * silhouette paired with a calm accent colour and visor — rather than extruding
 * third-party vendor marks into 3D characters. Text labels and the flat 2D
 * legend identify the agent by name.
 */

/**
 * How a figure's parts take colour.
 *
 * * `flat` — each part uses its own first-party hex fill from the spec.
 * * `ink` — neutral parts follow the theme's text ink.
 * * `picture` — retained in the type union for compatibility with older callers.
 */
export type MascotPaint = "ink" | "flat" | "picture";

/** Distinct first-party geometric silhouettes for simulation figures. */
export type MascotSilhouette =
  | "arch"
  | "bot"
  | "beacon"
  | "prism"
  | "capsule"
  | "turret"
  | "monolith"
  | "spire"
  | "orbiter"
  | "frame";

/** Optional eye/visor placement descriptor in normalised totem units. */
export interface MascotRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface MascotSpec {
  /** First-party 3D silhouette shape. */
  silhouette: MascotSilhouette;
  paint: MascotPaint;
  /** Primary body accent colour (hex). */
  accent: string;
  /** Secondary plinth / crest trim colour (hex). */
  trim: string;
  /** Optional dark visor/eye markers for character orientation. */
  eyes?: readonly MascotRect[];
}

export const MASCOT_SPECS: Record<string, MascotSpec> = {
  antigravity: {
    silhouette: "arch",
    paint: "flat",
    accent: "#4f8df9",
    trim: "#a5c4ff",
  },
  claude: {
    silhouette: "bot",
    paint: "flat",
    accent: "#d97757",
    trim: "#f0b49e",
    eyes: [
      { x: -0.14, y: 0.58, width: 0.09, height: 0.13 },
      { x: 0.14, y: 0.58, width: 0.09, height: 0.13 },
    ],
  },
  codex: {
    silhouette: "beacon",
    paint: "flat",
    accent: "#10a37f",
    trim: "#7fe0c5",
  },
  cursor: {
    silhouette: "prism",
    paint: "flat",
    accent: "#8b93a7",
    trim: "#cfd6e6",
  },
  "deepseek-harness": {
    silhouette: "capsule",
    paint: "flat",
    accent: "#4d6bfe",
    trim: "#9eb0ff",
  },
  devin: {
    silhouette: "turret",
    paint: "flat",
    accent: "#12b886",
    trim: "#8ce9ca",
  },
  glm: {
    silhouette: "monolith",
    paint: "flat",
    accent: "#7c6cf6",
    trim: "#bfb8ff",
  },
  "grok-build": {
    silhouette: "spire",
    paint: "flat",
    accent: "#e2b93b",
    trim: "#f5df8c",
  },
  kimi: {
    silhouette: "orbiter",
    paint: "flat",
    accent: "#38bdf8",
    trim: "#a5e3fc",
  },
  opencode: {
    silhouette: "frame",
    paint: "flat",
    accent: "#94a3b8",
    trim: "#dce4ee",
  },
};

/** The first-party totem spec for an agent, or null for an unlisted runner. */
export function mascotSpecFor(agent: string): MascotSpec | null {
  return MASCOT_SPECS[agent] ?? null;
}
