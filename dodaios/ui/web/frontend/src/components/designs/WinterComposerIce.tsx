/**
 * Frozen ice rim, snow-ice crust, and hanging crystalline icicles framing
 * prompt input composers whenever the built-in Winter design is active.
 *
 * Purely decorative (`aria-hidden`, `pointer-events: none`), using per-instance
 * `useId()` gradient ids so multiple composers on screen never collide.
 */
import { useId } from "react";

interface Props {
  compact?: boolean;
}

export function WinterComposerIce({ compact = false }: Props) {
  const uid = useId().replace(/:/g, "");
  const iceCoreId = `wi-core-${uid}`;
  const iceTopId = `wi-top-${uid}`;
  const iceFacetId = `wi-facet-${uid}`;

  return (
    <span
      aria-hidden="true"
      data-testid="winter-composer-ice"
      className={compact ? "winter-composer-ice winter-composer-ice--sm" : "winter-composer-ice"}
    >
      {/* Full-perimeter crystalline ice glaze hugging the composer border */}
      <span className="winter-composer-ice-ring" />

      {/* Shared SVG gradient defs (zero-size hidden defs container) */}
      <svg className="winter-composer-ice-defs" aria-hidden="true">
        <defs>
          <linearGradient id={iceCoreId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#ffffff" stopOpacity="0.96" />
            <stop offset="28%" stopColor="#d7f0ff" stopOpacity="0.92" />
            <stop offset="72%" stopColor="#7cc6f5" stopOpacity="0.82" />
            <stop offset="100%" stopColor="#469ae0" stopOpacity="0.62" />
          </linearGradient>
          <linearGradient id={iceTopId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#ffffff" stopOpacity="0.98" />
            <stop offset="52%" stopColor="#d8f0ff" stopOpacity="0.9" />
            <stop offset="100%" stopColor="#7ec3f2" stopOpacity="0.32" />
          </linearGradient>
          <linearGradient id={iceFacetId} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#ffffff" stopOpacity="0.94" />
            <stop offset="55%" stopColor="#b8e4ff" stopOpacity="0.55" />
            <stop offset="100%" stopColor="#4f9de0" stopOpacity="0.15" />
          </linearGradient>
        </defs>
      </svg>

      {/* Top rim frozen snow-ice drift stretching into the Santa hat cuff */}
      <svg
        viewBox="0 0 400 18"
        preserveAspectRatio="none"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="winter-ice-top-crust"
      >
        <path
          d="M0 7 C26 2, 54 1, 86 4 C118 7, 152 1.5, 194 3.5 C236 5.5, 268 2, 312 4 C346 5.5, 376 2.5, 400 5 L400 10 C372 11.5, 344 8.5, 308 11 C264 14, 232 9.5, 192 11.5 C154 13.5, 118 10, 82 12 C48 13.8, 22 10.5, 0 11 Z"
          fill={`url(#${iceTopId})`}
        />
        <path
          d="M6 5.6 C42 2.4, 92 4.8, 146 3.4 C198 2, 254 4.8, 314 3.6 C348 3, 376 3.5, 396 4.8"
          stroke="#ffffff"
          strokeWidth="1.4"
          strokeLinecap="round"
          opacity="0.88"
        />
      </svg>

      {/* Top-left corner frozen frost crystal cluster + delicate mini icicles */}
      <svg
        viewBox="0 0 108 32"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="winter-ice-top-left"
      >
        {/* Corner-hugging frozen frost shoulder */}
        <path
          d="M2 24 C2.5 11.5, 11 3.5, 24 3 C42 2.2, 66 2.5, 96 4 C102 4.3, 105 7.5, 98 9.2 C86 11, 74 8.5, 62 10 C48 11.8, 34 8.8, 21 10.6 C12.5 11.8, 7.8 17, 6.2 25 C5.4 28, 2 27.5, 2 24 Z"
          fill={`url(#${iceTopId})`}
          stroke="#6eb4e8"
          strokeWidth="0.6"
          strokeOpacity="0.45"
        />
        {/* Crisp translucent mini icicles along top-left rim */}
        <path d="M18 9.2 L20.4 18.8 L23 9.4 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.45" strokeOpacity="0.5" />
        <path d="M29 9.5 L31.8 22.5 L35 9.6 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.45" strokeOpacity="0.5" />
        <path d="M40 9.4 L41.8 15.6 L43.8 9.6 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.4" strokeOpacity="0.45" />
        <path d="M62 9.4 L64.2 19.2 L66.8 9.2 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.45" strokeOpacity="0.48" />
        <path d="M78 8.8 L79.8 14.5 L81.8 8.8 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.4" strokeOpacity="0.42" />
        {/* Glass specular streaks */}
        <path d="M31.2 10.5 L31.6 19.5" stroke="#ffffff" strokeWidth="0.9" strokeLinecap="round" opacity="0.9" />
        <path d="M63.8 10.2 L64.1 16.8" stroke="#ffffff" strokeWidth="0.8" strokeLinecap="round" opacity="0.85" />
        <path d="M7 18.5 C9.5 10.5, 16 6.2, 27 5.5 C46 4.8, 70 5, 92 6" stroke="#ffffff" strokeWidth="1.5" strokeLinecap="round" opacity="0.9" />
      </svg>

      {/* Top-center mini icicle accent */}
      <svg
        viewBox="0 0 88 22"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="winter-ice-top-mid"
      >
        <path
          d="M4 5 C20 2, 46 2, 82 5 C86 5.6, 85 8.8, 78 9.4 C58 10.8, 30 10.2, 10 9.2 C3 8.8, 1 6, 4 5 Z"
          fill={`url(#${iceTopId})`}
        />
        <path d="M20 8.5 L22.2 17.5 L24.6 8.6 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.42" strokeOpacity="0.48" />
        <path d="M34 9 L36.6 20 L39.4 9.1 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.45" strokeOpacity="0.52" />
        <path d="M56 8.8 L58 15.2 L60 8.8 Z" fill={`url(#${iceCoreId})`} stroke="#5ca7e2" strokeWidth="0.4" strokeOpacity="0.45" />
        <path d="M36 10.2 L36.4 17.5" stroke="#ffffff" strokeWidth="0.85" strokeLinecap="round" opacity="0.9" />
      </svg>

      {/* Bottom-left crystalline icicles hanging cleanly below the bottom rim */}
      <svg
        viewBox="0 0 128 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="winter-ice-bottom-left"
      >
        <path
          d="M4 2 C34 1, 86 1, 124 2.5 C126 5.5, 118 6.8, 108 6.5 C78 6, 38 6.8, 12 6 C4 5.6, 1 3.5, 4 2 Z"
          fill={`url(#${iceFacetId})`}
        />
        <path d="M12 4.5 L15.2 18.8 L18.8 4.8 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.5" strokeOpacity="0.55" />
        <path d="M23 4.8 L25.2 12.6 L27.6 5 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.45" strokeOpacity="0.48" />
        <path d="M36 4.8 L39.8 22.8 L43.6 5 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.52" strokeOpacity="0.58" />
        <path d="M49 5 L51.4 14.5 L54 5 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.45" strokeOpacity="0.48" />
        <path d="M74 4.8 L77.2 19.6 L80.6 4.8 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.5" strokeOpacity="0.54" />
        <path d="M87 4.8 L89.2 12.2 L91.5 4.8 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.42" strokeOpacity="0.45" />
        <path d="M104 4.6 L106.8 16.5 L109.8 4.6 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.46" strokeOpacity="0.5" />
        <path d="M39 6.2 L39.5 19.4" stroke="#ffffff" strokeWidth="1" strokeLinecap="round" opacity="0.92" />
        <path d="M14.8 6 L15.1 15.6" stroke="#ffffff" strokeWidth="0.9" strokeLinecap="round" opacity="0.88" />
        <path d="M76.8 6 L77.1 16.2" stroke="#ffffff" strokeWidth="0.9" strokeLinecap="round" opacity="0.88" />
      </svg>

      {/* Bottom-right crystalline icicles hanging cleanly below the bottom rim */}
      <svg
        viewBox="0 0 116 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="winter-ice-bottom-right"
      >
        <path
          d="M4 2.5 C34 1, 78 1, 112 2.5 C114 5.2, 108 6.4, 98 6.2 C68 5.8, 32 6.5, 10 5.8 C3 5.5, 1 3.8, 4 2.5 Z"
          fill={`url(#${iceFacetId})`}
        />
        <path d="M12 4.6 L15 16.8 L18.2 4.8 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.48" strokeOpacity="0.52" />
        <path d="M26 4.8 L28.2 12.2 L30.6 4.8 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.42" strokeOpacity="0.46" />
        <path d="M46 4.8 L49.6 21.8 L53.4 4.8 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.52" strokeOpacity="0.58" />
        <path d="M60 4.8 L62.4 13.6 L65 4.8 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.45" strokeOpacity="0.48" />
        <path d="M78 4.8 L81.4 19.5 L85 4.6 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.5" strokeOpacity="0.55" />
        <path d="M94 4.5 L96.6 15.2 L99.4 4.5 Z" fill={`url(#${iceCoreId})`} stroke="#529fd9" strokeWidth="0.46" strokeOpacity="0.5" />
        <path d="M49 6.2 L49.4 18.5" stroke="#ffffff" strokeWidth="1" strokeLinecap="round" opacity="0.92" />
        <path d="M80.8 6 L81.2 16.2" stroke="#ffffff" strokeWidth="0.9" strokeLinecap="round" opacity="0.88" />
      </svg>
    </span>
  );
}
