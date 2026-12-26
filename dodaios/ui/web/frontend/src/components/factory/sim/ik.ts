import type { Vec3 } from "./types";

/**
 * Analytical 6-Axis Industrial Robot Arm Inverse Kinematics Solver.
 *
 * Solves exact waist yaw, shoulder pitch, elbow pitch, and downward-pointing
 * wrist compensation so the twin pneumatic gripper jaws physically meet the
 * exact 3D world-space coordinate of a moving Token Slab or File PCB socket.
 */

export interface ArmDimensions {
  /** Height from pedestal top to shoulder pivot center (meters). */
  readonly shoulderHeight: number;
  /** Forward horizontal offset from waist center to shoulder pivot (meters). */
  readonly shoulderOffset: number;
  /** Length of upper arm boom (shoulder -> elbow, meters). */
  readonly upperLen: number;
  /** Length of forearm boom (elbow -> wrist, meters). */
  readonly forearmLen: number;
  /** Vertical reach from wrist center down to gripper contact point (meters). */
  readonly toolDrop: number;
}

export const ASSEMBLER_ARM_DIMS: Readonly<ArmDimensions> = {
  shoulderHeight: 0.56,
  shoulderOffset: 0.16,
  upperLen: 1.55,
  forearmLen: 1.48,
  toolDrop: 0.36,
};

export interface ArmJointAngles {
  /** Rotation around vertical Y axis (radians; 0 faces +X). */
  readonly waistYaw: number;
  /** Angle of upper arm from vertical +Y forward toward target (radians). */
  readonly shoulderPitch: number;
  /** Interior bend angle at elbow (radians; positive bends forward/down). */
  readonly elbowPitch: number;
  /** Wrist pitch so the gripper head stays strictly vertical pointing downward. */
  readonly wristPitch: number;
  /** True when target lay inside the reachable envelope without clamping. */
  readonly reachable: boolean;
}

/**
 * Solve exact joint angles for a 6-axis industrial arm whose base sits at `base`
 * to position its downward-facing gripper jaws at `target`.
 */
export function solveArmIK(
  base: Readonly<Vec3>,
  target: Readonly<Vec3>,
  dims: Readonly<ArmDimensions> = ASSEMBLER_ARM_DIMS,
): ArmJointAngles {
  const dx = target.x - base.x;
  const dz = target.z - base.z;
  const horizDist = Math.hypot(dx, dz);
  // Three.js Y-up rotation.y maps local +X to (cos(yaw), 0, -sin(yaw)).
  const waistYaw = horizDist > 1e-5 ? Math.atan2(-dz, dx) : 0;

  // Target wrist pivot lies `toolDrop` directly above the desired gripper jaw tip.
  const wristR = Math.max(0.18, horizDist - dims.shoulderOffset);
  const wristY = target.y + dims.toolDrop - (base.y + dims.shoulderHeight);

  const l1 = dims.upperLen;
  const l2 = dims.forearmLen;
  const maxReach = l1 + l2 - 0.04;
  const minReach = Math.abs(l1 - l2) + 0.08;
  const rawDist = Math.hypot(wristR, wristY);
  const reachable = rawDist <= maxReach && rawDist >= minReach;
  const dist = Math.max(minReach, Math.min(maxReach, rawDist));

  // Scale (wristR, wristY) onto the reachable sphere if clamped.
  const scale = rawDist > 1e-5 ? dist / rawDist : 1;
  const r = wristR * scale;
  const y = wristY * scale;

  // Law of cosines for elbow-up industrial configuration.
  const cosElbow = Math.max(-1, Math.min(1, (dist * dist - l1 * l1 - l2 * l2) / (2 * l1 * l2)));
  const elbowInterior = Math.acos(cosElbow); // 0 = straight, PI = folded

  const targetAngleFromUp = Math.atan2(r, y); // 0 = straight up (+Y), PI/2 = horizontal (+R)
  const cosAlpha = Math.max(-1, Math.min(1, (l1 * l1 + dist * dist - l2 * l2) / (2 * l1 * dist)));
  const alpha = Math.acos(cosAlpha);

  // Elbow-up keeps the arm arched gracefully above conveyors and worktables.
  const shoulderPitch = Math.max(-0.55, Math.min(1.65, targetAngleFromUp - alpha));
  const elbowPitch = Math.max(0.15, Math.min(2.55, elbowInterior));
  // Keep tool pointing straight down (-Y = angle PI from +Y).
  const wristPitch = Math.PI - (shoulderPitch + elbowPitch);

  return { waistYaw, shoulderPitch, elbowPitch, wristPitch, reachable };
}

/** Forward kinematics check: returns world-space gripper tip position for verification tests. */
export function forwardArmTip(
  base: Readonly<Vec3>,
  joints: Readonly<ArmJointAngles>,
  dims: Readonly<ArmDimensions> = ASSEMBLER_ARM_DIMS,
): Vec3 {
  const r1 = dims.shoulderOffset + Math.sin(joints.shoulderPitch) * dims.upperLen;
  const y1 = dims.shoulderHeight + Math.cos(joints.shoulderPitch) * dims.upperLen;

  const absForearm = joints.shoulderPitch + joints.elbowPitch;
  const r2 = r1 + Math.sin(absForearm) * dims.forearmLen;
  const y2 = y1 + Math.cos(absForearm) * dims.forearmLen;

  const absTool = absForearm + joints.wristPitch;
  const rTip = r2 + Math.sin(absTool) * dims.toolDrop;
  const yTip = y2 + Math.cos(absTool) * dims.toolDrop;

  return {
    x: base.x + Math.cos(joints.waistYaw) * rTip,
    y: base.y + yTip,
    z: base.z - Math.sin(joints.waistYaw) * rTip,
  };
}

/** Smooth cubic ease in-out. */
export function smoothstep01(t: number): number {
  const c = Math.max(0, Math.min(1, t));
  return c * c * (3 - 2 * c);
}

/** Smooth raised transfer arc between two 3D points (lifts `arcHeight` meters at midpoint). */
export function arcLerp(a: Readonly<Vec3>, b: Readonly<Vec3>, t: number, arcHeight: number): Vec3 {
  const u = smoothstep01(t);
  const lift = Math.sin(u * Math.PI) * arcHeight;
  return {
    x: a.x + (b.x - a.x) * u,
    y: a.y + (b.y - a.y) * u + lift,
    z: a.z + (b.z - a.z) * u,
  };
}
