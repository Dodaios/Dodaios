import type { Frame } from "./walk";

/**
 * The plan of the shaft: where the works tram runs, where it stops and where
 * each production line stands. Pure numbers, so the plan can be checked
 * without drawing anything.
 *
 * The shaft is a rough vertical cavern. The tram's track winds down its wall;
 * every stop serves one line. A line leaves its stop inwards at a slant, so
 * lines on different levels cross each other when seen from above.
 */

/** Mean radius of the rock wall. */
export const SHAFT_RADIUS = 96;
/** Radius of the tram's track. */
export const TRACK_RADIUS = 76;
/** How far inside the track a stop's round plaza lies. */
export const PLAZA_INSET = 10;
export const PLAZA_RADIUS = 4.6;
/** Level of the molten pool at the bottom, and of the roof. */
export const FOUNDRY_Y = -190;
export const ROOF_Y = 92;

/** Turn and drop from one stop to the next. */
export const STOP_TURN = 1.22;
export const STOP_DROP = 24;
/** A line leaves its stop turned this far from straight inwards. */
export const LINE_SLANT = 0.44;
/** The most lines the shaft holds. */
export const MAX_LINES = 6;

/** Where the tram enters: this far before the first stop, and this much higher. */
const ENTRY_TURN = 2.05;
const ENTRY_RISE = 17;
/** The track runs on a little past the last stop. */
const EXIT_TURN = 0.45;
/** Around a stop the track is level over this turn, so the platform meets the car floor. */
const LEVEL_TURN = 0.2;

export interface TrackPoint {
  x: number;
  y: number;
  z: number;
  /** Heading of travel for a growing angle, around the vertical. */
  yaw: number;
  /** Climb of the track, in radians; negative runs downhill. */
  pitch: number;
}

export interface ShaftPlan {
  lines: number;
  /** The track's angle at each stop. */
  stopAngles: number[];
  /** The track's first and last angle. */
  startAngle: number;
  endAngle: number;
}

export function planShaft(lines: number): ShaftPlan {
  const count = Math.max(1, Math.min(MAX_LINES, Math.round(lines)));
  const stopAngles = Array.from({ length: count }, (_, index) => index * STOP_TURN);
  return { lines: count, stopAngles, startAngle: -ENTRY_TURN, endAngle: stopAngles[count - 1] + EXIT_TURN };
}

function smooth(t: number): number {
  const clamped = Math.min(1, Math.max(0, t));
  return clamped * clamped * (3 - 2 * clamped);
}

/** Deck level of a stop. */
export function stopLevel(index: number): number {
  return -index * STOP_DROP;
}

/** The track's deck level at an angle: level around each stop, an even grade between. */
export function trackLevel(plan: ShaftPlan, angle: number): number {
  const first = plan.stopAngles[0];
  if (angle <= first - LEVEL_TURN) {
    const t = (angle - plan.startAngle) / (first - LEVEL_TURN - plan.startAngle);
    return ENTRY_RISE * (1 - smooth(t));
  }
  const last = plan.stopAngles[plan.stopAngles.length - 1];
  if (angle >= last - LEVEL_TURN) return stopLevel(plan.stopAngles.length - 1);
  const index = Math.min(plan.stopAngles.length - 2, Math.max(0, Math.floor((angle - first) / STOP_TURN)));
  const from = plan.stopAngles[index] + LEVEL_TURN;
  const to = plan.stopAngles[index + 1] - LEVEL_TURN;
  return stopLevel(index) - STOP_DROP * smooth((angle - from) / (to - from));
}

/** A point of the track's centre line, at deck level. */
export function trackPoint(plan: ShaftPlan, angle: number): TrackPoint {
  const y = trackLevel(plan, angle);
  const ahead = trackLevel(plan, angle + 0.01);
  return {
    x: Math.cos(angle) * TRACK_RADIUS,
    y,
    z: Math.sin(angle) * TRACK_RADIUS,
    // Travel for a growing angle heads along (-sin, cos); a frame's +x maps to (cos yaw, -sin yaw).
    yaw: Math.atan2(-Math.cos(angle), -Math.sin(angle)),
    pitch: Math.atan2(ahead - y, 0.01 * TRACK_RADIUS),
  };
}

/** The frame of a stop: origin at its plaza, +x straight inwards, +z along the track. */
export function stopFrame(plan: ShaftPlan, index: number): Frame {
  const angle = plan.stopAngles[index];
  const radius = TRACK_RADIUS - PLAZA_INSET;
  return {
    x: Math.cos(angle) * radius,
    y: stopLevel(index),
    z: Math.sin(angle) * radius,
    yaw: Math.atan2(Math.sin(angle), -Math.cos(angle)),
  };
}

/** The frame of a line: its stop's plaza, turned by the slant. +x runs down the line. */
export function lineFrame(plan: ShaftPlan, index: number): Frame {
  const stop = stopFrame(plan, index);
  return { ...stop, yaw: stop.yaw + (index % 2 === 0 ? LINE_SLANT : -LINE_SLANT) };
}

/** Metres of track between two angles (the grade adds little and is left out). */
export function trackMetres(fromAngle: number, toAngle: number): number {
  return Math.abs(toAngle - fromAngle) * TRACK_RADIUS;
}
