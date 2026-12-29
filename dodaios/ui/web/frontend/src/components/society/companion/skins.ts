/**
 * Companion designs ("skins"): a colour gradient with an optional looping
 * effect, worn instead of the flat companion colour. `companion.skin` in the
 * avatar JSON; `CompanionSkin` in `dodaios/society/companion.py` validates the
 * same shape (the shared fixture `tests/contract/fixtures/agent-companion.json`
 * pins both).
 *
 * The appearance keeps a plain `color` beside the skin, set to the design's
 * blended colour, so surfaces that know one colour (chat bubble tint, thinking
 * dots, accessory tints) still match the design.
 */
import { z } from "zod";

export const SKIN_PATTERNS = ["linear", "radial"] as const;
/** Effects drawn here. Saved ids stay open: an unknown one draws no effect. */
export const SKIN_EFFECTS = ["none", "stars", "shimmer", "flow", "glow", "sparkle"] as const;
export type SkinEffect = typeof SKIN_EFFECTS[number];

const HEX = /^#[0-9a-fA-F]{6}$/;
// eslint-disable-next-line no-control-regex
const PLAIN_TEXT = /^[^\x00-\x1f\x7f]*$/;

export const skinSchema = z.object({
  colors: z.array(z.string().regex(HEX)).min(2).max(4),
  pattern: z.enum(SKIN_PATTERNS).default("linear"),
  angle: z.number().int().min(0).max(359).default(135),
  effect: z.string().regex(/^[a-z]{1,20}$/).default("none"),
  name: z.string().max(40).regex(PLAIN_TEXT).default(""),
}).strict();
export type CompanionSkin = z.infer<typeof skinSchema>;

/** The effect to draw; an id from a newer build draws nothing. */
export function skinEffect(skin: CompanionSkin): SkinEffect {
  return (SKIN_EFFECTS as readonly string[]).includes(skin.effect) ? skin.effect as SkinEffect : "none";
}

function rgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** Relative luminance, 0 (black) to 1 (white). */
export function luminance(color: string): number {
  const [r, g, b] = rgb(color).map(v => { const c = v / 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}

/** The brightest stop: what a glow or a sparkle shines in. */
export function skinHighlight(colors: readonly string[]): string {
  return [...colors].sort((a, b) => luminance(b) - luminance(a))[0]!;
}

/** Gradient end points in the unit box for a CSS angle (0 = up, 90 = right). */
export function angleVector(angle: number): [number, number, number, number] {
  const rad = angle * Math.PI / 180;
  const dx = Math.sin(rad) / 2;
  const dy = -Math.cos(rad) / 2;
  const r = (v: number) => Math.round(v * 1000) / 1000;
  return [r(0.5 - dx), r(0.5 - dy), r(0.5 + dx), r(0.5 + dy)];
}

