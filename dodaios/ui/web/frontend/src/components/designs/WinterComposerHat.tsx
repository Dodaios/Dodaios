/**
 * Frozen, frost-glazed Santa hat fitted snugly around the top-right rounded
 * corner of prompt input composers while the built-in Winter design is active,
 * paired with a crystalline frozen ice border (`WinterComposerIce`).
 *
 * Purely decorative (`aria-hidden`, `pointer-events: none`), rendered with
 * per-instance gradient ids (`useId`) so multiple composers on screen never
 * collide in SVG `<defs>`.
 */
import { useId } from "react";
import { useDesignsStore } from "@/store/designs";
import { WinterComposerIce } from "./WinterComposerIce";
import "./winterComposer.css";

export type WinterHatSize = "xs" | "sm" | "md";

interface Props {
  size?: WinterHatSize;
  /** Always render (used inside the Winter tile in DesignPreview). */
  force?: boolean;
}

export function WinterComposerHat({ size = "md", force = false }: Props) {
  const isWinter = useDesignsStore((s) => s.current?.id === "winter");
  const uid = useId().replace(/:/g, "");

  if (!force && !isWinter) return null;

  const velvetId = `wh-velvet-${uid}`;
  const frostVeilId = `wh-frost-${uid}`;
  const tailId = `wh-tail-${uid}`;
  const cuffIceId = `wh-cuff-${uid}`;
  const pomId = `wh-pom-${uid}`;
  const icicleId = `wh-icicle-${uid}`;
  const shadowId = `wh-shadow-${uid}`;
  const blurId = `wh-blur-${uid}`;

  return (
    <>
      {size !== "xs" && <WinterComposerIce compact={size === "sm"} />}
      <span
        aria-hidden="true"
        data-testid="winter-composer-hat"
        data-size={size}
        className={`winter-composer-hat winter-composer-hat--${size}`}
      >
        <svg
          viewBox="0 0 112 104"
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
          className="h-full w-full overflow-visible"
        >
          <defs>
            {/* Frost-chilled winter crimson velvet crown */}
            <linearGradient id={velvetId} x1="26" y1="8" x2="88" y2="62" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#e84b60" />
              <stop offset="32%" stopColor="#c71832" />
              <stop offset="72%" stopColor="#8d0d25" />
              <stop offset="100%" stopColor="#520619" />
            </linearGradient>

            {/* Translucent arctic hoarfrost glaze swept across the frozen crown */}
            <linearGradient id={frostVeilId} x1="48" y1="5" x2="66" y2="48" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#f2fbff" stopOpacity="0.88" />
              <stop offset="30%" stopColor="#b8e4ff" stopOpacity="0.54" />
              <stop offset="68%" stopColor="#7cc4f5" stopOpacity="0.16" />
              <stop offset="100%" stopColor="#7cc4f5" stopOpacity="0" />
            </linearGradient>

            {/* Frozen drooping right tip */}
            <linearGradient id={tailId} x1="68" y1="14" x2="104" y2="68" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#d9243d" />
              <stop offset="48%" stopColor="#a01028" />
              <stop offset="100%" stopColor="#5d071b" />
            </linearGradient>

            {/* Crystalline frozen snow-and-ice fur cuff */}
            <linearGradient id={cuffIceId} x1="50" y1="28" x2="64" y2="68" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#ffffff" />
              <stop offset="36%" stopColor="#e5f4ff" />
              <stop offset="74%" stopColor="#a9d5f4" />
              <stop offset="100%" stopColor="#6eaad9" />
            </linearGradient>

            {/* Frost-encrusted snowy pom-pom */}
            <radialGradient
              id={pomId}
              cx="0"
              cy="0"
              r="1"
              gradientUnits="userSpaceOnUse"
              gradientTransform="translate(92 67) rotate(42) scale(15)"
            >
              <stop offset="0%" stopColor="#ffffff" />
              <stop offset="45%" stopColor="#e2f3ff" />
              <stop offset="80%" stopColor="#9ecdf0" />
              <stop offset="100%" stopColor="#68a3d4" />
            </radialGradient>

            {/* Glistening clear icicles dripping from the frozen cuff & pom-pom */}
            <linearGradient id={icicleId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#ffffff" stopOpacity="0.96" />
              <stop offset="35%" stopColor="#d4efff" stopOpacity="0.9" />
              <stop offset="78%" stopColor="#77c0f2" stopOpacity="0.78" />
              <stop offset="100%" stopColor="#4696db" stopOpacity="0.58" />
            </linearGradient>

            {/* Soft corner-hugging shadow under the cuff */}
            <linearGradient id={shadowId} x1="20" y1="40" x2="86" y2="64" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stopColor="#091a2e" stopOpacity="0.08" />
              <stop offset="55%" stopColor="#091a2e" stopOpacity="0.18" />
              <stop offset="100%" stopColor="#091a2e" stopOpacity="0.1" />
            </linearGradient>

            <filter id={blurId} x="-15%" y="-25%" width="130%" height="160%">
              <feGaussianBlur stdDeviation="2.2" />
            </filter>
          </defs>

          {/* Soft contact shadow wrapping directly over the rounded corner arc */}
          <path
            d="M21 41 C40 40, 56 41, 70 48 C79 52, 84 58, 86 67 C79 65, 73 57, 65 52 C52 46, 37 45, 21 44 Z"
            fill={`url(#${shadowId})`}
            filter={`url(#${blurId})`}
          />

          {/* Drooping frozen right tail draping snugly down the outer right edge */}
          <path
            d="M62 11 C84 12, 102 28, 102 52 C102 59, 100 66, 96 68 C91 68, 88 61, 88 53 C87 40, 79 30, 67 27 Z"
            fill={`url(#${tailId})`}
          />

          {/* Main plush frozen velvet crown hugging the corner arc */}
          <path
            d="M22 36 C25 18, 40 6, 59 7 C73 8, 84 16, 87 28 C80 26, 73 28, 72 34 C81 40, 88 49, 90 60 C77 45, 58 36, 22 36 Z"
            fill={`url(#${velvetId})`}
          />

          {/* Frozen arctic hoarfrost veil over the upper velvet dome & fold */}
          <path
            d="M25 32 C29 17, 42 8, 59 8.5 C76 9.5, 91 20, 97 38 C91 27, 81 20, 68 20 C52 20, 38 25, 25 32 Z"
            fill={`url(#${frostVeilId})`}
          />

          {/* Crystalline snow-frost crust clinging to the top ridge of the hat */}
          <path
            d="M31 20.5 C39 11, 51 6.5, 65 8 C77 9.5, 88 16.5, 95 27.5 C86 19.5, 75 14.5, 62 14 C49 13.5, 39 16, 31 20.5 Z"
            fill="#eaf7ff"
            opacity="0.72"
          />

          {/* Deep frozen fabric crease where the tip bends over the corner */}
          <path
            d="M68 18 C75 21, 79 27, 75 34 C71 37, 67 35, 65 30 C68 28, 70 23, 68 18 Z"
            fill="#460516"
            opacity="0.46"
          />

          {/* Sparkling frost glints on the glazed crown */}
          <path d="M46 14 L47.2 16.8 L50 18 L47.2 19.2 L46 22 L44.8 19.2 L42 18 L44.8 16.8 Z" fill="#ffffff" opacity="0.92" />
          <path d="M84 22 L84.8 24 L86.8 24.8 L84.8 25.6 L84 27.6 L83.2 25.6 L81.2 24.8 L83.2 24 Z" fill="#e6f7ff" opacity="0.86" />
          <circle cx="62" cy="13" r="1.4" fill="#ffffff" opacity="0.88" />

          {/* Hanging crystal icicle frozen beneath the snowy pom-pom */}
          <path
            d="M92.6 79.5 L95.6 96.5 L98.8 79.5 Z"
            fill={`url(#${icicleId})`}
            stroke="#5ea8e3"
            strokeWidth="0.6"
            strokeOpacity="0.6"
          />
          <path d="M95.1 81.5 L95.5 92.8" stroke="#ffffff" strokeWidth="1" strokeLinecap="round" opacity="0.92" />

          {/* Frost-encrusted snowy pom-pom hanging snugly beside the right edge */}
          <path
            d="M96 62 C100 61.8, 103.5 64, 104.5 67.4 C107 69.6, 106.8 74, 104.2 76.4 C103.2 79.8, 100 82, 96.4 81.6 C93 83.4, 88.8 82, 87.4 78.8 C84.4 77, 83.8 73, 85.8 70 C85.6 66.2, 88.5 63.2, 92 63 C93.2 61.8, 94.6 61.8, 96 62 Z"
            fill={`url(#${pomId})`}
            stroke="#7ab7e6"
            strokeWidth="0.7"
            strokeOpacity="0.65"
          />
          <ellipse cx="92.5" cy="68" rx="4.2" ry="3" transform="rotate(-18 92.5 68)" fill="#ffffff" opacity="0.92" />
          <circle cx="99" cy="72" r="2.2" fill="#e6f6ff" opacity="0.75" />

          {/* Translucent crystal icicles dripping from the frozen cuff */}
          <path d="M27.5 41.5 L30.2 53.5 L33.2 41.8 Z" fill={`url(#${icicleId})`} stroke="#5ba5e0" strokeWidth="0.55" strokeOpacity="0.58" />
          <path d="M44.5 41.8 L46.6 50.2 L48.8 42.2 Z" fill={`url(#${icicleId})`} stroke="#5ba5e0" strokeWidth="0.5" strokeOpacity="0.52" />
          <path d="M62.5 45.8 L65.2 58.2 L68.2 47.6 Z" fill={`url(#${icicleId})`} stroke="#5ba5e0" strokeWidth="0.55" strokeOpacity="0.58" />
          <path d="M78.5 55.5 L80.8 66.8 L83.2 57.6 Z" fill={`url(#${icicleId})`} stroke="#5ba5e0" strokeWidth="0.5" strokeOpacity="0.55" />
          <path d="M30 43.2 L30.2 50.8" stroke="#ffffff" strokeWidth="0.85" strokeLinecap="round" opacity="0.9" />
          <path d="M65 48 L65.2 55.4" stroke="#ffffff" strokeWidth="0.85" strokeLinecap="round" opacity="0.9" />

          {/* Corner-hugging frozen fur & ice cuff wrapping smoothly from top edge around the 90deg corner onto the right edge */}
          <path
            d="M17.5 36.5 C16.2 32.8, 19.2 29.2, 23.8 30 C27.2 27.6, 33.2 27.6, 37 29.6 C41.2 27.6, 47.4 27.8, 51.4 30 C56.2 28.4, 62.6 29.6, 66.6 32.8 C71.6 32.2, 77.6 34.8, 80.6 39 C85.4 40, 89.8 44.2, 91.2 49 C94.6 52.2, 95.2 58.2, 92.2 62.4 C90.4 65.2, 85.4 65.8, 82.8 62.8 C80.2 59.8, 79.4 56.2, 76.6 53.2 C73.4 52.6, 69.8 50.2, 67.4 47.6 C63.2 47.8, 58.6 46.2, 55.2 43.8 C50.8 44.8, 45.2 44.6, 41.2 42.6 C36.8 44.2, 31.2 44, 27.4 42.2 C23.2 43.4, 18.8 42.2, 17.5 39.2 C16.8 38, 17 37.2, 17.5 36.5 Z"
            fill={`url(#${cuffIceId})`}
            stroke="#6bb0e6"
            strokeWidth="0.75"
            strokeOpacity="0.68"
          />

          {/* Crystalline glacier-white ice highlights wrapping over the cuff arc */}
          <path
            d="M23 33.4 C34 31.8, 47 32, 59.5 34.6 C71.5 37.2, 81.5 43.2, 88.2 54.5"
            stroke="#ffffff"
            strokeWidth="2.8"
            strokeLinecap="round"
            opacity="0.92"
          />
          <ellipse cx="32" cy="33.5" rx="5.2" ry="2.2" fill="#ffffff" opacity="0.82" />
          <ellipse cx="55" cy="34.8" rx="5.4" ry="2.2" transform="rotate(14 55 34.8)" fill="#ffffff" opacity="0.82" />
          <ellipse cx="77" cy="43.8" rx="5" ry="2.2" transform="rotate(38 77 43.8)" fill="#ffffff" opacity="0.76" />

          {/* Faceted ice-rim crease along the underside of the corner cuff */}
          <path
            d="M22.5 40.5 C34 40.6, 47 41.2, 59 44.4 C69 47.2, 77.5 52.5, 84.5 61.5"
            stroke="#5da6e0"
            strokeWidth="1.2"
            strokeLinecap="round"
            opacity="0.55"
          />
        </svg>
      </span>
    </>
  );
}
