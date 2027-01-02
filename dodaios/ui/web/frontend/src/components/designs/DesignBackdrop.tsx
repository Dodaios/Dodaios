/**
 * A design's moving background (docs/designs.md).
 *
 * The app's surfaces are opaque, so a layer BEHIND them would never be seen.
 * The backdrop therefore lies OVER the whole window, ignores the pointer and
 * blends into what is under it: `screen` on a dark appearance (it can only
 * add light, so white text stays white), `multiply` on a light one (it can
 * only add tint, so dark text stays dark). Its opacity is the design's
 * strength. Every motion is a transform on a few large layers that are drawn
 * once, so the page under it never repaints for the animation, and reduced
 * motion holds every layer still.
 */
import { useMemo, type CSSProperties } from "react";
import type { DesignBackground } from "@/lib/designs/designsApi";
import { hexToRgb, rgbToHsl } from "@/lib/designs/tokens";
import { useWindowActive } from "@/lib/windowActivity";
import "./designBackdrop.css";

const SPEED_FACTOR: Record<DesignBackground["speed"], number> = { slow: 1, medium: 0.6, fast: 0.35 };

/** The colour as the blend needs it: deep on dark, soft on light. */
function tune(hex: string, dark: boolean, style: DesignBackground["style"]): string {
  const [h, s, l] = rgbToHsl(hexToRgb(hex));
  let light: number;
  if (dark) {
    if (style === "snow") light = Math.max(l, 78);
    else if (style === "stars") light = Math.max(l, 70);
    else light = Math.min(l, 48);
  } else {
    if (style === "snow") light = Math.min(Math.max(l, 52), 72);
    else if (style === "stars") light = Math.min(Math.max(l, 35), 60);
    else light = Math.max(l, 82);
  }
  return `hsl(${h.toFixed(1)} ${s.toFixed(1)}% ${light.toFixed(1)}%)`;
}

/** A fixed pseudo-random sequence, so the stars and snow stand still across renders. */
function seeded(seed: number): () => number {
  let x = seed;
  return () => {
    x = (x * 1664525 + 1013904223) % 4294967296;
    return x / 4294967296;
  };
}

interface SnowLayerSpec {
  cols: number;
  rows: number;
  minCore: number;
  maxCore: number;
  feather: number;
}

const SNOW_LAYERS: readonly SnowLayerSpec[] = [
  { cols: 4, rows: 4, minCore: 0.65, maxCore: 1.1, feather: 1.9 },
  { cols: 4, rows: 3, minCore: 1.1, maxCore: 1.75, feather: 1.7 },
  { cols: 3, rows: 3, minCore: 1.65, maxCore: 2.5, feather: 1.55 },
];

/**
 * Three seamless repeating tiles of soft snowflakes (far, mid, near).
 *
 * Stratified cells keep flakes balanced across the tile with generous padding
 * away from the edges so no radial circle is ever clipped at a tile seam.
 */
function buildSnowLayers(colors: readonly string[], contained: boolean): string[] {
  const rand = seeded(19);
  const scale = contained ? 0.65 : 1;
  return SNOW_LAYERS.map((spec, layer) => {
    const flakes: string[] = [];
    for (let row = 0; row < spec.rows; row += 1) {
      for (let col = 0; col < spec.cols; col += 1) {
        const x = (((col + 0.16 + rand() * 0.68) / spec.cols) * 100).toFixed(2);
        const y = (((row + 0.16 + rand() * 0.68) / spec.rows) * 100).toFixed(2);
        const core = (spec.minCore + rand() * (spec.maxCore - spec.minCore)) * scale;
        const outer = core * spec.feather;
        const color = colors[(flakes.length + layer) % Math.max(1, colors.length)] ?? "hsl(208 100% 96%)";
        const edge = color.replace(/\)$/, " / 0)");
        flakes.push(
          `radial-gradient(circle at ${x}% ${y}%, ${color} 0px, ${color} ${core.toFixed(2)}px, ${edge} ${outer.toFixed(2)}px)`,
        );
      }
    }
    return flakes.join(", ");
  });
}

interface Props {
  background: DesignBackground;
  dark: boolean;
  /** Fill the parent (a preview card) instead of the window. */
  contained?: boolean;
  /** Hold still (previews in a long list, or a paused setting). */
  still?: boolean;
}

export function DesignBackdrop({ background, dark, contained = false, still = false }: Props) {
  const { style, speed, strength } = background;
  const windowActive = useWindowActive();
  const paused = still || !windowActive;
  const colors = useMemo(
    () => background.colors.map((c) => tune(c, dark, style)),
    [background.colors, dark, style],
  );
  // Three layers of stars, each drawn once as the shadows of one point and
  // faded as a whole: a few animated layers instead of one per star.
  const starLayers = useMemo(() => {
    if (style !== "stars") return [];
    const rand = seeded(7);
    const perLayer = contained ? 9 : 40;
    return [0, 1, 2].map((layer) =>
      Array.from({ length: perLayer }, (_, i) => {
        const x = (rand() * 100).toFixed(2);
        const y = (rand() * 100).toFixed(2);
        const size = (0.4 + rand() * (contained ? 0.6 : 1)).toFixed(2);
        const color = colors[(i + layer) % Math.max(1, colors.length)] ?? "white";
        return `${x}cqw ${y}cqh ${(Number(size) * 3).toFixed(1)}px ${size}px ${color}`;
      }).join(", "),
    );
  }, [style, colors, contained]);
  const snowLayers = useMemo(() => {
    if (style !== "snow") return [];
    return buildSnowLayers(colors, contained);
  }, [style, colors, contained]);

  if (style === "none" || colors.length === 0 || strength <= 0) return null;

  const factor = SPEED_FACTOR[speed] ?? 1;
  const rootStyle = {
    opacity: Math.min(1, Math.max(0, strength)),
    mixBlendMode: dark ? "screen" : "multiply",
    "--design-speed": String(factor),
  } as CSSProperties;
  const ring = (i: number) => colors[i % colors.length];

  return (
    <div
      aria-hidden
      data-testid="design-backdrop"
      data-style={style}
      data-still={paused ? "true" : undefined}
      className={contained ? "design-backdrop design-backdrop--contained" : "design-backdrop"}
      style={rootStyle}
    >
      {style === "glow" &&
        [0, 1, 2, 3].map((i) => (
          <span
            key={i}
            className={`design-glow design-glow-${i}`}
            style={{ background: `radial-gradient(closest-side, ${ring(i)}, transparent)` }}
          />
        ))}
      {style === "waves" &&
        [0, 1, 2].map((i) => (
          <span
            key={i}
            className={`design-wave design-wave-${i}`}
            style={{ background: `radial-gradient(ellipse 50% 50% at 50% 50%, ${ring(i)}, transparent 70%)` }}
          />
        ))}
      {style === "gradient" && (
        <span
          className="design-sweep"
          style={{
            background: `linear-gradient(90deg, ${[...colors, colors[0]].join(", ")})`,
          }}
        />
      )}
      {style === "stars" &&
        starLayers.map((shadow, i) => (
          <span key={i} className={`design-stars design-stars-${i}`} style={{ boxShadow: shadow }} />
        ))}
      {style === "snow" &&
        snowLayers.map((image, i) => (
          <span key={i} className={`design-snow design-snow-${i}`} style={{ backgroundImage: image }} />
        ))}
    </div>
  );
}
