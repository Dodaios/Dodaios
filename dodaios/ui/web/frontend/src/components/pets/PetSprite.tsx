import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { resolvePetAnimation, type PetState } from "@/lib/petStates";
import type { Pet } from "@/lib/petsApi";
import { cn } from "@/lib/utils";
import {
  isWindowPaused,
  subscribeWindowActivity,
  usePrefersReducedMotion,
  useWindowActive,
} from "@/lib/windowActivity";

/**
 * Shared sprite animation clock: all mounted PetSprites share a single timer
 * instead of each spawning its own independent `setInterval`. The clock only
 * runs while at least one visible sprite needs stepping and the window is
 * active.
 */
interface SpriteTickerEntry {
  intervalMs: number;
  lastStepAt: number;
  tick: (now: number) => boolean;
}

const spriteTickers = new Set<SpriteTickerEntry>();
let sharedClockTimer: number | null = null;
let sharedClockPeriodMs = 0;
let sharedClockEpoch: number | null = null;
let windowUnsubscribe: (() => void) | null = null;

function getSharedClockEpoch(now: number): number {
  if (sharedClockEpoch === null) {
    sharedClockEpoch = now;
  }
  return sharedClockEpoch;
}

function synchronizedStepAt(now: number, epoch: number, intervalMs: number): number {
  return Math.max(0, Math.floor((now - epoch + 1e-6) / intervalMs));
}

function stopSharedClock(): void {
  if (sharedClockTimer !== null) {
    window.clearInterval(sharedClockTimer);
    sharedClockTimer = null;
    sharedClockPeriodMs = 0;
  }
}

function stepSharedClock(): void {
  if (isWindowPaused() || spriteTickers.size === 0) {
    stopSharedClock();
    return;
  }
  const now = Date.now();
  let removed = false;
  for (const entry of [...spriteTickers]) {
    if (now - entry.lastStepAt + 1 < entry.intervalMs) continue;
    // Advance by whole intervals so fake-timer leaps stay phase-accurate.
    const steps = Math.max(1, Math.floor((now - entry.lastStepAt + 1) / entry.intervalMs));
    entry.lastStepAt += steps * entry.intervalMs;
    for (let i = 0; i < steps; i += 1) {
      if (!entry.tick(now)) {
        spriteTickers.delete(entry);
        removed = true;
        break;
      }
    }
  }
  if (removed) syncSharedClock();
}

function syncSharedClock(): void {
  if (typeof window === "undefined") return;
  if (spriteTickers.size === 0 || isWindowPaused()) {
    stopSharedClock();
    if (spriteTickers.size === 0) {
      sharedClockEpoch = null;
      if (windowUnsubscribe) {
        windowUnsubscribe();
        windowUnsubscribe = null;
      }
    }
    return;
  }
  if (!windowUnsubscribe) {
    windowUnsubscribe = subscribeWindowActivity(() => syncSharedClock());
  }
  let fastest = Number.POSITIVE_INFINITY;
  for (const entry of spriteTickers) {
    if (entry.intervalMs < fastest) fastest = entry.intervalMs;
  }
  const desired = Math.max(16, Math.round(fastest));
  if (sharedClockTimer !== null && sharedClockPeriodMs === desired) return;
  stopSharedClock();
  sharedClockPeriodMs = desired;
  sharedClockTimer = window.setInterval(stepSharedClock, desired);
}

function registerSpriteTicker(
  intervalMs: number,
  tick: (now: number) => boolean,
  initialLastStepAt?: number,
): () => void {
  const safeInterval = Math.max(16, intervalMs);
  const now = Date.now();
  const entry: SpriteTickerEntry = {
    intervalMs: safeInterval,
    lastStepAt: initialLastStepAt ?? now,
    tick,
  };
  spriteTickers.add(entry);
  syncSharedClock();
  return () => {
    spriteTickers.delete(entry);
    syncSharedClock();
  };
}

/**
 * One pet, one state, drawn straight from its sprite sheet.
 *
 * The active row strip (`frames * frame_size` wide) is placed inside an
 * `overflow: hidden` box sized to one scaled cell, and each animation step
 * shifts the strip purely via GPU compositor `transform: scale(f) translate3d(...)`
 * rather than mutating `backgroundPosition` (avoiding main-thread Paint/Raster
 * and AXTree invalidation on every tick). All visible sprites share one clock
 * and stop automatically when off-screen, paused, or under reduced motion.
 */
export function PetSprite({
  pet,
  state,
  act,
  onActComplete,
  scale = 1,
  px,
  label,
  className,
}: {
  pet: Pick<Pet, "sheet_url" | "frame_size" | "animations" | "acts" | "acts_sheet_url">;
  state: PetState;
  /** Optional one-shot act name from `pet.acts` (played from `pet.acts_sheet_url`). */
  act?: string | null;
  /** Called once a one-shot `act` finishes playing its last frame. */
  onActComplete?: () => void;
  /** Display factor; rounded to a whole number so pixels stay square. */
  scale?: number;
  /** Exact edge length in CSS pixels; overrides `scale`. */
  px?: number;
  /** Accessible name; the sprite is decorative without one. */
  label?: string;
  className?: string;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const cellRef = useRef<HTMLDivElement>(null);
  const onActCompleteRef = useRef(onActComplete);
  onActCompleteRef.current = onActComplete;
  const reduced = usePrefersReducedMotion();
  const windowActive = useWindowActive();
  const onScreen = useOnScreen(boxRef);

  const size = pet.frame_size;
  const factor = px !== undefined && px > 0 ? px / size : Math.max(1, Math.round(scale));
  const crisp = Number.isInteger(factor);
  const actSpec = act && pet.acts_sheet_url ? pet.acts?.[act] ?? null : null;
  const activeAct = actSpec ? act ?? null : null;
  const animation = actSpec ?? resolvePetAnimation(pet.animations, state);
  const sheetUrl = actSpec && pet.acts_sheet_url ? pet.acts_sheet_url : pet.sheet_url;
  const row = animation?.row ?? 0;
  const frames = animation?.frames ?? 1;
  const fps = animation?.fps ?? 1;
  const loop = animation?.loop ?? true;
  const accentFrames = animation?.accent_frames ?? 0;
  const accentEvery = animation?.accent_every ?? 1;
  const swing = !activeAct && state === "talking";
  const drawable = animation !== null;

  // Reset the transform in the same commit as the sheet and row. A passive
  // effect lets a shorter row paint once with the previous strip's offset.
  useLayoutEffect(() => {
    const cell = cellRef.current;
    if (!cell || !drawable) return;
    let currentFrame = -1;
    const place = (frame: number) => {
      if (frame === currentFrame) return;
      currentFrame = frame;
      cell.style.transform = `scale(${factor}) translate3d(${-frame * size}px, 0px, 0)`;
    };
    if (frames <= 1 || reduced || !onScreen || !windowActive) {
      place(0);
      return;
    }
    const intervalMs = 1000 / Math.max(1, fps);
    if (loop || swing) {
      // Lock all looping/swinging sprites to the shared clock epoch so two
      // mounted PetMarks playing the same state always render the exact same
      // frame in lockstep, regardless of when each instance mounted.
      const now = Date.now();
      const epoch = getSharedClockEpoch(now);
      const initialStep = synchronizedStepAt(now, epoch, intervalMs);
      place(spriteFrameAt(initialStep, frames, { loop, accentFrames, accentEvery, swing }));
      const alignedLastStepAt = epoch + initialStep * intervalMs;
      return registerSpriteTicker(
        intervalMs,
        (tickNow) => {
          const step = synchronizedStepAt(tickNow, epoch, intervalMs);
          place(spriteFrameAt(step, frames, { loop, accentFrames, accentEvery, swing }));
          return true;
        },
        alignedLastStepAt,
      );
    }
    place(0);
    let step = 0;
    return registerSpriteTicker(intervalMs, () => {
      step += 1;
      if (step >= frames) {
        if (activeAct) {
          onActCompleteRef.current?.();
        }
        return false;
      }
      place(spriteFrameAt(step, frames, { loop, accentFrames, accentEvery, swing }));
      return true;
    });
    // Primitives only: the animation object is rebuilt on every render, and
    // depending on it would restart the row each time a parent repaints.
  }, [
    drawable,
    activeAct,
    row,
    frames,
    fps,
    loop,
    accentFrames,
    accentEvery,
    swing,
    size,
    factor,
    reduced,
    onScreen,
    windowActive,
    sheetUrl,
  ]);

  return (
    <div
      ref={boxRef}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      data-testid="pet-sprite"
      data-state={state}
      data-act={activeAct ?? undefined}
      className={cn("relative shrink-0 overflow-hidden", className)}
      style={{ width: size * factor, height: size * factor }}
    >
      {drawable && (
        <div
          ref={cellRef}
          data-testid="pet-sprite-cell"
          className={cn("absolute left-0 top-0 bg-no-repeat", crisp && "[image-rendering:pixelated]")}
          style={{
            width: size * Math.max(1, frames),
            height: size,
            backgroundImage: `url("${sheetUrl.replace(/"/g, "%22")}")`,
            backgroundPosition: `0px ${-row * size}px`,
            transform: `scale(${factor}) translate3d(0px, 0px, 0)`,
            transformOrigin: "0 0",
          }}
        />
      )}
    </div>
  );
}

/**
 * The frame for timer `step`: a swing goes 0, 1, …, n-1, …, 1; a one-shot
 * holds its last cell; a looping row with an accent plays its ordinary cells
 * `accentEvery` times, then the accent cells once.
 */
export function spriteFrameAt(
  step: number,
  frames: number,
  {
    loop = true,
    accentFrames = 0,
    accentEvery = 1,
    swing = false,
  }: { loop?: boolean; accentFrames?: number; accentEvery?: number; swing?: boolean } = {},
): number {
  const count = Math.max(1, Math.floor(frames));
  const at = Math.max(0, Math.floor(step));
  if (count === 1) return 0;
  if (swing) {
    const period = 2 * (count - 1);
    const position = at % period;
    return position < count ? position : period - position;
  }
  if (!loop) return Math.min(at, count - 1);
  const accent = Math.max(0, Math.min(count - 1, Math.floor(accentFrames)));
  if (accent === 0) return at % count;
  const base = count - accent;
  const every = Math.max(1, Math.floor(accentEvery));
  const position = at % (base * every + accent);
  return position < base * every ? position % base : base + (position - base * every);
}

/** The largest whole-number factor that keeps a frame within `maxPx`. */
export function integerScaleFor(frameSize: number, maxPx: number): number {
  if (frameSize <= 0) return 1;
  return Math.max(1, Math.floor(maxPx / frameSize));
}

/**
 * Whether the element is in the viewport. Without IntersectionObserver
 * (jsdom, very old engines) it counts as visible, so the sprite still plays.
 */
function useOnScreen(ref: React.RefObject<HTMLElement>): boolean {
  const [visible, setVisible] = useState(true);
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (entry) setVisible(entry.isIntersecting);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return visible;
}
