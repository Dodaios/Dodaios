/**
 * Persistence and viewport-clamping helpers for the floating `VoiceBubble`'s
 * open/closed state, position, and mouse-wheel orb/look size.
 */

const OPEN_KEY = "jarvis.agenticIde.voiceBubbleOpen";
const POS_KEY = "jarvis.agenticIde.voiceBubblePos";
const SIZE_KEY = "jarvis.agenticIde.voiceBubbleSize";

/** The bubble's minimum column width; the drag clamp keeps this much reachable. */
export const BUBBLE_WIDTH_PX = 256;
/** How much of the bubble must stay inside the window after a drag/resize. */
export const MIN_VISIBLE_PX = 88;
export const DEFAULT_ORB_SIZE_PX = 132;
export const MIN_ORB_SIZE_PX = 88;
export const MAX_ORB_SIZE_PX = 360;
export const ORB_SIZE_STEP_PX = 12;
export const ORB_STAGE_PADDING_PX = 28;

export interface BubblePos {
  x: number;
  y: number;
}

export function clampOrbSize(size: number): number {
  const maxByWindow = Math.max(
    MIN_ORB_SIZE_PX,
    Math.min(MAX_ORB_SIZE_PX, window.innerWidth - 48, window.innerHeight - 160),
  );
  return Math.round(Math.min(Math.max(size, MIN_ORB_SIZE_PX), maxByWindow));
}

export function storedOrbSize(): number {
  try {
    const raw = window.localStorage.getItem(SIZE_KEY);
    if (!raw) return DEFAULT_ORB_SIZE_PX;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? clampOrbSize(parsed) : DEFAULT_ORB_SIZE_PX;
  } catch {
    return DEFAULT_ORB_SIZE_PX;
  }
}

export function storeOrbSize(size: number): void {
  try {
    if (size === DEFAULT_ORB_SIZE_PX) {
      window.localStorage.removeItem(SIZE_KEY);
    } else {
      window.localStorage.setItem(SIZE_KEY, String(size));
    }
  } catch {
    /* private mode — size simply resets on reload */
  }
}

export function storedVoiceBubbleOpen(): boolean {
  try {
    return window.localStorage.getItem(OPEN_KEY) === "open";
  } catch {
    return false;
  }
}

export function storeVoiceBubbleOpen(open: boolean): void {
  try {
    window.localStorage.setItem(OPEN_KEY, open ? "open" : "closed");
  } catch {
    /* private mode — the preference just will not survive this session */
  }
}

export function bubbleWidthFor(orbSize: number): number {
  return Math.max(BUBBLE_WIDTH_PX, orbSize + ORB_STAGE_PADDING_PX);
}

/** Under the toolbar, hugging the right edge — where the old panel lived. */
export function defaultPos(orbSize: number = DEFAULT_ORB_SIZE_PX): BubblePos {
  return {
    x: Math.max(8, window.innerWidth - bubbleWidthFor(orbSize) - 24),
    y: 88,
  };
}

/** Keep enough of the bubble inside the window to grab it back. */
export function clampPos(pos: BubblePos, orbSize: number = DEFAULT_ORB_SIZE_PX): BubblePos {
  const width = bubbleWidthFor(orbSize);
  return {
    x: Math.min(
      Math.max(pos.x, MIN_VISIBLE_PX - width),
      window.innerWidth - MIN_VISIBLE_PX,
    ),
    y: Math.min(Math.max(pos.y, 0), window.innerHeight - MIN_VISIBLE_PX),
  };
}

export function storedPos(orbSize: number = DEFAULT_ORB_SIZE_PX): BubblePos | null {
  try {
    const raw = window.localStorage.getItem(POS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<BubblePos>;
    if (typeof parsed.x !== "number" || typeof parsed.y !== "number") return null;
    return clampPos({ x: parsed.x, y: parsed.y }, orbSize);
  } catch {
    return null;
  }
}

export function storePos(pos: BubblePos): void {
  try {
    window.localStorage.setItem(POS_KEY, JSON.stringify(pos));
  } catch {
    /* private mode — the bubble simply opens at the default spot next time */
  }
}
