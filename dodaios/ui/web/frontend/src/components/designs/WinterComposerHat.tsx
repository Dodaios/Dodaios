/**
 * Festive Santa hat perched on the top-right corner of prompt input composers
 * while the built-in Winter design is active.
 *
 * Purely decorative (`aria-hidden`, `pointer-events: none`), rendered with
 * per-instance gradient ids (`useId`) so multiple composers on screen never
 * collide in SVG `<defs>`.
 */
import { useId } from "react";
import { useDesignsStore } from "@/store/designs";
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
  const sheenId = `wh-sheen-${uid}`;
  const tailId = `wh-tail-${uid}`;
  const furId = `wh-fur-${uid}`;
  const pomId = `wh-pom-${uid}`;
  const cuffShadowId = `wh-shadow-${uid}`;
  const shadowBlurId = `wh-blur-${uid}`;

  return (
    <span
      aria-hidden="true"
      data-testid="winter-composer-hat"
      data-size={size}
      className={`winter-composer-hat winter-composer-hat--${size}`}
    >
      <svg
        viewBox="0 0 96 84"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="h-full w-full overflow-visible"
      >
        <defs>
          {/* Main crimson velvet crown gradient */}
          <linearGradient id={velvetId} x1="22" y1="14" x2="68" y2="60" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#f53d51" />
            <stop offset="38%" stopColor="#d6152c" />
            <stop offset="78%" stopColor="#a40c20" />
            <stop offset="100%" stopColor="#6c0514" />
          </linearGradient>

          {/* Soft velvet highlight catching overhead light */}
          <radialGradient id={sheenId} cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(38 25) rotate(28) scale(23 14)">
            <stop offset="0%" stopColor="#ff949f" stopOpacity="0.66" />
            <stop offset="55%" stopColor="#ff4d63" stopOpacity="0.18" />
            <stop offset="100%" stopColor="#d6152c" stopOpacity="0" />
          </radialGradient>

          {/* Drooping tail shading as it folds over the right edge */}
          <linearGradient id={tailId} x1="56" y1="18" x2="84" y2="52" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#e61f36" />
            <stop offset="52%" stopColor="#b90f24" />
            <stop offset="100%" stopColor="#770616" />
          </linearGradient>

          {/* Plush snow-white fleece cuff */}
          <linearGradient id={furId} x1="40" y1="44" x2="43" y2="69" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#ffffff" />
            <stop offset="55%" stopColor="#f5f8fd" />
            <stop offset="86%" stopColor="#d7e3f0" />
            <stop offset="100%" stopColor="#bacce0" />
          </linearGradient>

          {/* Dimensional snowy pom-pom */}
          <radialGradient id={pomId} cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(79 50) rotate(45) scale(13)">
            <stop offset="0%" stopColor="#ffffff" />
            <stop offset="58%" stopColor="#f0f5fc" />
            <stop offset="88%" stopColor="#cddbeb" />
            <stop offset="100%" stopColor="#b2c6dc" />
          </radialGradient>

          {/* Soft diffused contact shadow cast onto the composer corner */}
          <linearGradient id={cuffShadowId} x1="16" y1="59" x2="69" y2="69" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#0b1b2e" stopOpacity="0.1" />
            <stop offset="50%" stopColor="#0b1b2e" stopOpacity="0.18" />
            <stop offset="100%" stopColor="#0b1b2e" stopOpacity="0.08" />
          </linearGradient>

          <filter id={shadowBlurId} x="-15%" y="-30%" width="130%" height="180%">
            <feGaussianBlur stdDeviation="2.1" />
          </filter>
        </defs>

        {/* Grounded soft contact shadow under the fur cuff */}
        <path
          d="M16 58 C31 55, 52 58, 67 65 C52 68, 30 65, 16 58 Z"
          fill={`url(#${cuffShadowId})`}
          filter={`url(#${shadowBlurId})`}
        />

        {/* Drooping right tail behind the main fold */}
        <path
          d="M52 15 C69 15, 84 28, 84 48 C84 51, 79 53, 75 50 C71 42, 65 36, 56 35 Z"
          fill={`url(#${tailId})`}
        />

        {/* Main plush crimson velvet crown */}
        <path
          d="M17 51 C20 31, 31 11, 51 12 C62 12.5, 69 19, 70 29 C64 27, 58 29, 57 35 C61 40, 65 48, 66 57 C49 50, 32 49, 17 51 Z"
          fill={`url(#${velvetId})`}
        />

        {/* Velvet loft highlight across upper dome */}
        <path
          d="M21 47 C24 30, 34 15, 50 15 C58 15.5, 63 19, 65 25 C56 23, 45 26, 36 35 C30 41, 25 45, 21 47 Z"
          fill={`url(#${sheenId})`}
        />

        {/* Soft fabric fold shadow where the tip bends over */}
        <path
          d="M54 22 C60 25, 63 30, 60 36 C56 39, 52 37, 50 33 C53 31, 55 27, 54 22 Z"
          fill="#5c030f"
          opacity="0.44"
        />

        {/* Subtle velvet shading directly above the fur cuff */}
        <path
          d="M17 50 C33 45, 51 47, 66 56 L66 59 C50 51, 32 49, 17 53 Z"
          fill="#58040f"
          opacity="0.34"
        />

        {/* Fluffy snow-white pom-pom on the drooping right tip */}
        <path
          d="M82 43.5 C85.5 43.2, 88.8 45.2, 89.8 48.2 C92.2 50.2, 92.2 54.2, 89.8 56.6 C89.2 59.8, 86.2 62.2, 82.8 61.8 C79.8 63.6, 75.8 62.6, 74.2 59.6 C71.2 58.2, 70.4 54.4, 72.2 51.4 C71.8 48, 74.4 44.8, 77.8 44.6 C79 43.2, 80.6 43.2, 82 43.5 Z"
          fill={`url(#${pomId})`}
          stroke="#adc2d9"
          strokeWidth="0.6"
          strokeOpacity="0.55"
        />
        <ellipse cx="78.8" cy="49.2" rx="4.2" ry="3.1" transform="rotate(-18 78.8 49.2)" fill="#ffffff" opacity="0.9" />
        <circle cx="84.5" cy="53" r="2.2" fill="#ffffff" opacity="0.58" />

        {/* Plush scalloped snow-white fur cuff hugging the top-right composer corner */}
        <path
          d="M12.5 52.5 C10.5 48.8, 13.5 44.6, 18 45.4 C21 42.4, 26.8 42.4, 30.2 44.8 C34 42.4, 40.4 42.8, 43.8 45.6 C48.2 43.8, 54.2 45.4, 57.2 48.8 C61.8 48, 66.8 50.8, 68.4 54.8 C71.6 57.2, 71.2 62.4, 67.4 64.2 C63.6 66, 58.8 64.6, 55.6 62 C51.4 63.4, 45.8 62.6, 42.2 60 C37.8 61.4, 32.2 60.8, 28.6 58.8 C24.4 60.4, 18.8 59.8, 15.8 57.4 C12.4 57.2, 11.2 54.8, 12.5 52.5 Z"
          fill={`url(#${furId})`}
          stroke="#adc2d9"
          strokeWidth="0.6"
          strokeOpacity="0.55"
        />

        {/* Fleece cuff fluffy top highlights */}
        <path
          d="M17.5 48.6 C24.5 45.8, 35.5 45.8, 45 48.4 C53 50.6, 60 53.2, 65.5 57.2"
          stroke="#ffffff"
          strokeWidth="2.6"
          strokeLinecap="round"
          opacity="0.86"
        />
        <ellipse cx="24" cy="48.5" rx="4.5" ry="2.2" transform="rotate(-8 24 48.5)" fill="#ffffff" opacity="0.76" />
        <ellipse cx="42" cy="48.8" rx="5.2" ry="2.3" transform="rotate(8 42 48.8)" fill="#ffffff" opacity="0.76" />
        <ellipse cx="58.5" cy="54.2" rx="4.4" ry="2.2" transform="rotate(20 58.5 54.2)" fill="#ffffff" opacity="0.68" />

        {/* Subtle underside fleece contour */}
        <path
          d="M18 56.8 C28 56.2, 43 57.4, 56 61.2 C60 62.4, 63.5 63.2, 66.5 62.6"
          stroke="#9eb6cf"
          strokeWidth="1.1"
          strokeLinecap="round"
          opacity="0.45"
        />
      </svg>
    </span>
  );
}
