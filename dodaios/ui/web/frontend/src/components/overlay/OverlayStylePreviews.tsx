import { VoiceOrb } from "@/components/agentic/VoiceOrb";
import type { OverlayStyle } from "@/hooks/useOverlayStyle";
import { BarPreview } from "./BarPreview";
import {
  PILL_H,
  PILL_R,
  PILL_W,
  PILL_X,
  PILL_Y,
  VIEW_H,
  VIEW_W,
} from "./voiceBars";

export { BarPreview };

/**
 * Shared visual previews for the on-screen overlay styles (Bar / Voice orb /
 * None).
 *
 * Lifted out of ``views/settings/OverlayTaskbarGroup.tsx`` so the Settings panel
 * and the in-app dock (``DodaiosDock``) draw the same graphics.
 *
 * The bar preview is the bar's own small black pill with its white level bars.
 *
 * These are still previews, not instruments: they animate nothing. Three
 * thumbnails oscillating side by side on a settings screen is noise, and with
 * no microphone behind them any motion here would be invented.
 */

/** Maps an overlay style to its preview graphic. */
export function StylePreview({ style }: { style: OverlayStyle }) {
  // The voice orb is its own portrait: the very renderer the desktop overlay
  // runs, at thumbnail size. Held at "idle" so the picker shows the calm
  // resting look rather than pretending a session is live.
  if (style === "voice_orb") return <VoiceOrb state="idle" size={46} />;
  if (style === "jarvis_bar") return <BarPreview />;
  return <NonePreview />;
}

export function NonePreview() {
  return (
    <svg
      viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
      className="w-20 opacity-50"
      aria-hidden="true"
    >
      <rect
        x={PILL_X}
        y={PILL_Y}
        width={PILL_W}
        height={PILL_H}
        rx={PILL_R}
        fill="none"
        stroke="#7c766b"
        strokeWidth="1.6"
        strokeDasharray="4 3"
      />
      {/* Diagonal "disabled" strike — kept inside the dashed box (y 11..29)
          and symmetric about its centre (50, 20) so it never juts out as a
          stub above/below the pill. */}
      <line x1="25" y1="25" x2="75" y2="15" stroke="#7c766b" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}
