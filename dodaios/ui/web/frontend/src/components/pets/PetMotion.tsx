import { useEffect, useRef, useState } from "react";
import { usePrefersReducedMotion } from "@/lib/windowActivity";

import { useOnScreen } from "@/components/pets/PetSprite";
import { framingStyle, resolveGesturePlan, resolveMotionPlan } from "@/lib/petMotion";
import type { PetState } from "@/lib/petStates";
import type { Gesture } from "@/lib/presence";
import type { MotionPet } from "@/lib/petsApi";
import { cn } from "@/lib/utils";

const NO_FAILURES: ReadonlySet<string> = new Set();

const FRAME_CLASS = {
  circle: "rounded-full",
  rounded: "rounded-[22%]",
  square: "",
} as const;

/**
 * A motion pet (`jarvis-motion/1`) in one state, at one size: the poster
 * first, then the state's clip on top of it once the box is on screen.
 *
 * The plan comes from `resolveMotionPlan`, so this component only renders and
 * keeps the playback bounded:
 * - Under reduced motion, below the pack's `min_motion_px`, off screen, or
 *   after the clip failed, no `<video>` exists at all; the poster stays.
 * - A new state (or a new clip) remounts the `<video>`, which aborts the old
 *   load, so a stale clip never plays over the latest state.
 * - A one-shot clip stops at its end or its `max_ms` cut-off and hands over
 *   to the pack's `idle` clip until the state changes.
 * - A gesture with its own clip plays that clip once instead of the state's;
 *   when it ends (or the pet has no such clip) the state's plan shows.
 * - A poster that cannot load leaves the pet's initial in the frame, never a
 *   broken image.
 *
 * Only ids reach the DOM (`data-*`); clip names and URLs are not logged.
 */
export function PetMotion({
  pet,
  state,
  gesture = null,
  gestureKey = 0,
  px,
  label,
  className,
}: {
  pet: MotionPet;
  state: PetState;
  gesture?: Gesture | null;
  gestureKey?: number;
  /** Edge length in CSS pixels. */
  px: number;
  /** Accessible name; decorative without one. */
  label?: string;
  className?: string;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const reduced = usePrefersReducedMotion();
  const onScreen = useOnScreen(boxRef);
  const [failed, setFailed] = useState<ReadonlySet<string>>(NO_FAILURES);
  const [posterBroken, setPosterBroken] = useState(false);
  // The state whose one-shot clip already ran out (null while none has).
  const [spent, setSpent] = useState<PetState | null>(null);
  // The gesture run (by key) whose clip already ran out.
  const [gestureSpent, setGestureSpent] = useState(-1);

  const pack = pet.motion;
  const options = { px, reduced, failed };
  const gesturePlan = gesture && gestureSpent !== gestureKey ? resolveGesturePlan(pack, gesture, gestureKey, options) : null;
  let plan = gesturePlan ?? resolveMotionPlan(pack, state, options);
  const oneShotDone = !gesturePlan && plan.kind === "clip" && !plan.loop && spent === state;
  if (oneShotDone) plan = resolveMotionPlan(pack, "idle", options);
  const ending = () => (gesturePlan ? setGestureSpent(gestureKey) : setSpent(state));

  // Leaving the state forgets that its one-shot ran, so the next time the
  // state comes round the clip plays again.
  useEffect(() => {
    setSpent((current) => (current !== null && current !== state ? null : current));
  }, [state]);

  // A different pet (a new upload) gets a fresh poster and failure record.
  useEffect(() => {
    setPosterBroken(false);
    setFailed(NO_FAILURES);
  }, [pet.id, pack.poster_url]);

  const clipUrl = plan.kind === "clip" ? plan.url : null;
  const maxMs = plan.kind === "clip" && !plan.loop ? plan.maxMs : null;
  const playing = clipUrl !== null && onScreen;

  // The one-shot cut-off: a clip longer than its declared maximum is ended
  // here even if the media never reports its end.
  const playingGesture = gesturePlan !== null;
  useEffect(() => {
    if (!playing || maxMs === null) return;
    const timer = window.setTimeout(() => (playingGesture ? setGestureSpent(gestureKey) : setSpent(state)), maxMs);
    return () => window.clearTimeout(timer);
  }, [playing, maxMs, state, clipUrl, playingGesture, gestureKey]);

  const frameClass = FRAME_CLASS[pack.frame] ?? FRAME_CLASS.circle;
  const mediaClass = "absolute inset-0 h-full w-full object-cover";
  const posterStyle = framingStyle(resolveMotionPlan(pack, state, { px, reduced: true }).framing);

  return (
    <div
      ref={boxRef}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      data-testid="pet-motion"
      data-pet={pet.id}
      data-state={state}
      data-gesture={gesturePlan ? gesture ?? undefined : undefined}
      data-plan={plan.kind}
      data-reason={plan.kind === "poster" ? plan.reason : undefined}
      className={cn("relative shrink-0 overflow-hidden bg-secondary", frameClass, className)}
      style={{ width: px, height: px }}
    >
      {posterBroken ? (
        <span
          aria-hidden
          data-testid="pet-motion-initial"
          className="absolute inset-0 grid place-items-center font-semibold uppercase text-muted-foreground"
          style={{ fontSize: Math.max(10, Math.round(px * 0.42)) }}
        >
          {pet.name.trim().charAt(0) || "?"}
        </span>
      ) : (
        <img
          src={pack.poster_url}
          alt=""
          aria-hidden
          draggable={false}
          decoding="async"
          data-testid="pet-motion-poster"
          className={cn(mediaClass, "select-none")}
          style={posterStyle}
          onError={() => setPosterBroken(true)}
        />
      )}
      {playing && plan.kind === "clip" && (
        <video
          // A new state or clip remounts the element, which aborts the old load.
          key={gesturePlan ? `gesture:${gestureKey}:${plan.url}` : `${state}:${plan.url}:${oneShotDone ? "after" : "now"}`}
          src={plan.url}
          aria-hidden
          muted
          playsInline
          autoPlay
          loop={plan.loop}
          preload="auto"
          disablePictureInPicture
          disableRemotePlayback
          data-testid="pet-motion-clip"
          data-from={plan.from}
          className={mediaClass}
          style={framingStyle(plan.framing)}
          onEnded={() => {
            if (!plan.loop) ending();
          }}
          onError={() => {
            const url = plan.url;
            setFailed((current) => new Set([...current, url]));
          }}
        />
      )}
    </div>
  );
}
