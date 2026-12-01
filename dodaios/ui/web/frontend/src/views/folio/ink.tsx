/**
 * Folio's own marks, drawn in ink: the wax seal in its three states, the green
 * seal of something verified, and the small icons of the loop's five steps.
 * All inline SVG in the page's own colours (`folio.css`), so nothing is fetched.
 */
import type { ReactNode } from "react";
import type { LoopStep } from "@/lib/folioApi";

/** A pressed blob of wax: round, but not drawn with a compass. */
const BLOB =
  "M24 3.6c4.1-.5 7.4 1.5 10.7 3.3 3.6 2 6.3 4.7 7.7 8.5 1.3 3.5 2.4 7.2 1.4 10.9-.9 3.5-2.4 7-5.1 9.6-2.6 2.5-5.6 5-9.2 6-3.6 1-7.6 1.4-11.2.2-3.5-1.2-6.9-3-9.3-5.9-2.3-2.8-4.4-6.1-4.8-9.8-.4-3.7.4-7.6 2.1-10.9 1.7-3.2 4.4-6 7.4-7.9 3.1-1.9 6.5-3.6 10.3-4Z";

export type SealState = "open" | "sealed" | "broken";

/**
 * The wax seal. `open`: the place where a seal will go. `sealed`: pressed.
 * `broken`: snapped in two, for work that was rejected. `tone="green"` is the
 * seal of something checked and found good.
 */
export function WaxSeal({
  state,
  glyph,
  size = 40,
  tone = "wax",
  className,
}: {
  state: SealState;
  /** A short mark pressed into the wax: a numeral, or nothing for the plain check. */
  glyph?: string;
  size?: number;
  tone?: "wax" | "green";
  className?: string;
}) {
  const mark: ReactNode = glyph ? (
    <text x="24" y="25" textAnchor="middle" dominantBaseline="middle" className="folio-seal__glyph">
      {glyph}
    </text>
  ) : (
    <path d="m16.5 24.5 5.2 5.2 10-11.2" className="folio-seal__check" />
  );
  return (
    <svg
      viewBox="0 0 48 48"
      width={size}
      height={size}
      aria-hidden="true"
      data-seal={state}
      data-tone={tone}
      className={`folio-seal${className ? ` ${className}` : ""}`}
    >
      {state === "open" && (
        <>
          <circle cx="24" cy="24" r="19" className="folio-seal__place" />
          {glyph && mark}
        </>
      )}
      {state === "sealed" && (
        <g className="folio-seal__wax">
          <path d={BLOB} className="folio-seal__body" />
          <circle cx="24" cy="24" r="14.5" className="folio-seal__ring" />
          <path d="M12.5 15.5c2.6-4 6.4-6.3 10.8-6.9" className="folio-seal__shine" />
          {mark}
        </g>
      )}
      {state === "broken" && (
        <g className="folio-seal__wax">
          <path d={BLOB} className="folio-seal__body" />
          <circle cx="24" cy="24" r="14.5" className="folio-seal__ring" />
          {/* The crack is drawn in the paper's colour, so the two halves stand apart. */}
          <path d="M27 2 21.5 15l6 9.500-5.500 9L25 46" className="folio-seal__crack" />
        </g>
      )}
    </svg>
  );
}

const STEP_GLYPHS: Record<LoopStep, ReactNode> = {
  // An eye: looking at the project.
  observe: (
    <>
      <path d="M1.8 8s2.4-4.2 6.200-4.200S14.200 8 14.200 8s-2.400 4.200-6.200 4.200S1.800 8 1.800 8Z" />
      <circle cx="8" cy="8" r="1.900" />
    </>
  ),
  // A quill stroke: the claim written down.
  hypothesize: (
    <>
      <path d="M13.5 2.300C9 2.700 5.600 5 4.600 9.300L4 12l2.700-.6c4.300-1 6.400-4.400 6.800-9.100Z" />
      <path d="M10 6 2.500 13.500" />
    </>
  ),
  // A retort: the attempt itself.
  experiment: (
    <>
      <path d="M6.300 2h3.400M7 2v4L3.300 12.200a1.200 1.200 0 0 0 1 1.800h7.400a1.200 1.200 0 0 0 1-1.800L9 6V2" />
      <path d="M5 10.500h6" />
    </>
  ),
  // A pair of scales: the result weighed.
  verify: (
    <>
      <path d="M8 2.500v11M4.500 13.500h7M3 5h10" />
      <path d="M3 5 1.500 9a1.700 1.700 0 0 0 3 0L3 5ZM13 5l-1.500 4a1.700 1.700 0 0 0 3 0L13 5Z" />
    </>
  ),
  // An open book: what was learned, kept.
  learn: (
    <>
      <path d="M8 4.200C6.600 3.200 4.600 2.800 2 3v9.300c2.600-.2 4.600.2 6 1.200 1.400-1 3.400-1.400 6-1.200V3c-2.600-.2-4.600.2-6 1.200Z" />
      <path d="M8 4.200v9.300" />
    </>
  ),
};

/** The ink icon of one step of the loop. */
export function StepIcon({ step }: { step: LoopStep }) {
  return (
    <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true" className="folio-ink-icon">
      {STEP_GLYPHS[step]}
    </svg>
  );
}

/** The quill that heads the sheet. */
export function QuillMark({ size = 34 }: { size?: number }) {
  return (
    <svg viewBox="0 0 48 48" width={size} height={size} aria-hidden="true" className="folio-quill">
      <path d="M42 5C29 6.500 18.500 13 15 26l-2.500 9 9-2.500C34 29 40.500 19 42 5Z" className="folio-quill__vane" />
      <path d="M33 14 7 41" className="folio-quill__shaft" />
      <path d="M24.500 11.500c-1 4-.5 7 1 9.500M35.500 17.500c-4-.5-7 .5-9.500 2.500" className="folio-quill__barb" />
      <path d="M5 44c5-1.500 9-1.500 14 0" className="folio-quill__stroke" />
    </svg>
  );
}

/** A small arrow out of the page, for links that open elsewhere. */
export function OutIcon() {
  return (
    <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true" className="folio-ink-icon">
      <path d="M6.500 3.500H3.500v9h9v-3M9 3h4v4M13 3 7.500 8.500" />
    </svg>
  );
}

/** The mark of a nudge in the journal: a hand on the shoulder, drawn as a short push. */
export function NudgeIcon() {
  return (
    <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true" className="folio-ink-icon">
      <path d="M2.500 8h9M8.500 4.500 12 8l-3.500 3.500" />
    </svg>
  );
}
