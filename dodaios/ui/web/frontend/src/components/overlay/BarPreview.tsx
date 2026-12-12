/** Resting heights of the preview's level bars: a voice, held still. */
const BAR_PREVIEW_LEVELS = [0.15, 0.35, 0.6, 0.85, 1, 0.75, 0.5, 0.3, 0.15];

/**
 * The Dodaios Bar as it looks while a voice runs: a small black pill with a
 * light rim and a row of short white bars.
 *
 * Kept in its own leaf module so `DodaiosDock` can draw the bar pill without
 * pulling `VoiceOrb` (a procedural canvas renderer used only in Settings) into
 * the startup bundle.
 */
export function BarPreview() {
  const thick = 1.6;
  const gap = 2.2;
  const row = BAR_PREVIEW_LEVELS.length * thick + (BAR_PREVIEW_LEVELS.length - 1) * gap;
  const left = 23 - row / 2;
  return (
    <div className="flex h-10 w-24 shrink-0 items-center justify-center" data-testid="jarvis-bar-preview">
      <svg viewBox="0 0 46 18" width={46} height={18} aria-hidden>
        <rect x={0.5} y={0.5} width={45} height={17} rx={8.5} fill="#0c0c0c" stroke="#969696" />
        <g fill="#f4f4f4" data-testid="bar-preview-levels">
          {BAR_PREVIEW_LEVELS.map((level, i) => {
            const len = thick + (9 - thick) * level;
            return (
              <rect
                key={i}
                x={left + i * (thick + gap)}
                y={9 - len / 2}
                width={thick}
                height={len}
                rx={thick / 2}
              />
            );
          })}
        </g>
      </svg>
    </div>
  );
}
