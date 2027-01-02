/** Shared view and movement input types for the Factory controls and memory. */

export type ViewMode = "first" | "third";

export interface MoveInput {
  /** -1..1 each: forward/back and right/left. */
  forward: number;
  strafe: number;
  run: boolean;
  jump: boolean;
  /** Look movement since the last frame, in radians. */
  lookYaw: number;
  lookPitch: number;
}
