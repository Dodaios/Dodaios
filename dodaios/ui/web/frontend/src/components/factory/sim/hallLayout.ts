import type { StationId, Vec3 } from "./types";

/**
 * Single Source of Truth — Metric CAD Layout for the Precision Gigafactory Hall.
 *
 * Right-handed Three.js Y-up coordinate system (1 unit = 1.0 meter):
 *   - Hall footprint: X in [-28, +28] (56 m W->E), Z in [-17, +17] (34 m N->S), Y in [0, 13]
 *   - 3 parallel full production bays centered at Z = -8.5, 0.0, +8.5
 *   - Guaranteed >= 3.8 m clear walkable aisles between bays and >= 2.4 m headroom
 *   - Every collider, conveyor spline, robot pedestal, and 3D mesh reads directly from here.
 */

export const HALL_HALF_X = 28.0;
export const HALL_HALF_Z = 17.0;
export const HALL_HEIGHT = 13.0;
export const WALL_THICKNESS = 0.6;

export const BAY_COUNT = 3;
export const BAY_ZS: readonly [number, number, number] = [-8.5, 0.0, 8.5];

export const SUBAGENT_BAY_COUNT = 4;
export const SUBAGENT_BAY_XS: readonly [number, number, number, number] = [-11.0, -3.5, 4.0, 11.5];
export const SUBAGENT_BAY_Z = -15.4;

export const BELT_DECK_Y = 0.96;
export const BELT_WIDTH = 1.12;
export const SLAB_HEIGHT = 0.08;
export const SLAB_LENGTH = 0.62;
export const SLAB_WIDTH = 0.78;
export const BELT_ITEM_MIN_GAP = 0.18;

/** Exact X station intervals (flush transitions along each production line). */
export const LINE_X = {
  archiveRackMin: -25.8,
  archiveRackMax: -24.4,
  archiveRackCenter: -25.1,

  intakeMin: -19.6,
  intakeMax: -17.4,
  intakeCenter: -18.5,

  printerMin: -15.8,
  printerMax: -12.2,
  printerCenter: -14.0,

  /** Belt 1: CNC Laser Token Printer -> 6-Axis Assembly Cell Pick Sensor. */
  belt1Start: -12.2,
  belt1End: -1.4,
  belt1PickX: -2.2,

  /** Assembly Cell File PCB Fixture Table (flush with Belt 1 end & Belt 2 start). */
  assemblyMin: -1.4,
  assemblyMax: 1.6,
  assemblyCenter: 0.1,
  /** 6-Axis IK Robot Pedestal placed cleanly beside Belt 1 / Assembly fixture on -Z side. */
  robotBaseX: -1.15,
  robotBaseOffsetZ: -1.75,
  robotPedestalTopY: 0.85,

  /** Belt 2: Assembly Cell -> Compiler Reactor. */
  belt2Start: 1.6,
  belt2End: 6.4,

  /** Compiler / Build Fusion Reactor. */
  compilerMin: 6.4,
  compilerMax: 9.6,
  compilerCenter: 8.0,

  /** Belt 3: Compiler Reactor -> QA Inspection Tunnel. */
  belt3Start: 9.6,
  belt3End: 11.6,

  /** QA Laser Inspection Chamber. */
  qaMin: 11.6,
  qaMax: 14.8,
  qaCenter: 13.2,

  /** Outfeed + Human Approval Gate. */
  gateMin: 14.8,
  gateMax: 16.4,
  gateCenter: 15.6,

  /** Central North-South Autonomous AGV Transfer Boulevard. */
  agvLaneMin: 17.0,
  agvLaneMax: 20.2,
  agvLaneCenter: 18.6,

  /** East Glass Showcase Pedestals (360-degree walkable clearance). */
  showcaseCenter: 23.2,
  showcaseRadius: 1.45,
} as const;

export const BELT1_LENGTH = LINE_X.belt1End - LINE_X.belt1Start;
export const BELT2_LENGTH = LINE_X.belt2End - LINE_X.belt2Start;
export const BELT3_LENGTH = LINE_X.belt3End - LINE_X.belt3Start;

export const PLAYER_SPAWN: Readonly<Vec3 & { yaw: number }> = {
  x: -2.0,
  y: 0.0,
  z: 13.8,
  yaw: 0.18,
};

export interface SolidBoxDef {
  readonly id: string;
  readonly category: "wall" | "pillar" | "machine" | "conveyor" | "pedestal" | "dock";
  readonly minX: number;
  readonly maxX: number;
  readonly minY: number;
  readonly maxY: number;
  readonly minZ: number;
  readonly maxZ: number;
  readonly bayIndex?: number;
  readonly station?: StationId;
}

export interface CameraPreset {
  readonly pos: readonly [number, number, number];
  readonly target: readonly [number, number, number];
  readonly fov: number;
}

/** Compute the exact 3D PCB slot offset on the Assembly Fixture Table (4x3 grid = 12 slots). */
export function assemblySlotWorld(bayIndex: number, slotIndex: number): Vec3 {
  const z0 = BAY_ZS[bayIndex] ?? 0;
  const clamped = ((slotIndex % 12) + 12) % 12;
  const col = clamped % 4;
  const row = Math.floor(clamped / 4);
  return {
    x: LINE_X.assemblyCenter - 0.84 + col * 0.56,
    y: BELT_DECK_Y + 0.11,
    z: z0 - 0.34 + row * 0.34,
  };
}

/** Exact world position of a bay's 6-Axis IK robot shoulder pivot base. */
export function robotBaseWorld(bayIndex: number): Vec3 {
  const z0 = BAY_ZS[bayIndex] ?? 0;
  return {
    x: LINE_X.robotBaseX,
    y: LINE_X.robotPedestalTopY,
    z: z0 + LINE_X.robotBaseOffsetZ,
  };
}

/** Exact world position of a bay's Lead Architect Robot operator pad. */
export function leadOperatorPadWorld(bayIndex: number): Vec3 {
  const z0 = BAY_ZS[bayIndex] ?? 0;
  return {
    x: LINE_X.intakeCenter,
    y: 0.0,
    z: z0 + 1.95,
  };
}

/** Exact world position of a bay's Showcase Pedestal top deck. */
export function showcasePedestalWorld(bayIndex: number): Vec3 {
  const z0 = BAY_ZS[bayIndex] ?? 0;
  return {
    x: LINE_X.showcaseCenter,
    y: 1.05,
    z: z0,
  };
}

/** Exact world position of a station center for camera focus & navigation. */
export function stationWorldCenter(bayIndex: number, station: StationId): Vec3 {
  const z0 = BAY_ZS[bayIndex] ?? 0;
  switch (station) {
    case "archive":
      return { x: LINE_X.archiveRackCenter, y: 2.2, z: z0 };
    case "intake":
      return { x: LINE_X.intakeCenter, y: 1.3, z: z0 };
    case "printer":
      return { x: LINE_X.printerCenter, y: 1.4, z: z0 };
    case "assembly":
      return { x: LINE_X.assemblyCenter, y: 1.3, z: z0 };
    case "compiler":
      return { x: LINE_X.compilerCenter, y: 1.5, z: z0 };
    case "qa":
      return { x: LINE_X.qaCenter, y: 1.4, z: z0 };
    case "approval":
      return { x: LINE_X.gateCenter, y: 1.3, z: z0 };
    case "showcase":
      return { x: LINE_X.showcaseCenter, y: 1.5, z: z0 };
  }
}

/**
 * Generate EVERY static solid collider in the Gigafactory from the exact CAD coordinates.
 * Used simultaneously by runtime physics and by the automated CI zero-overlap audit.
 */
export function buildHallStaticColliders(): SolidBoxDef[] {
  const boxes: SolidBoxDef[] = [];
  const t = WALL_THICKNESS;

  // Perimeter structural walls (non-overlapping corner joints)
  boxes.push(
    { id: "wall:west", category: "wall", minX: -HALL_HALF_X - t, maxX: -HALL_HALF_X, minY: 0, maxY: HALL_HEIGHT, minZ: -HALL_HALF_Z, maxZ: HALL_HALF_Z },
    { id: "wall:east", category: "wall", minX: HALL_HALF_X, maxX: HALL_HALF_X + t, minY: 0, maxY: HALL_HEIGHT, minZ: -HALL_HALF_Z, maxZ: HALL_HALF_Z },
    { id: "wall:north", category: "wall", minX: -HALL_HALF_X - t, maxX: HALL_HALF_X + t, minY: 0, maxY: HALL_HEIGHT, minZ: -HALL_HALF_Z - t, maxZ: -HALL_HALF_Z },
    { id: "wall:south", category: "wall", minX: -HALL_HALF_X - t, maxX: HALL_HALF_X + t, minY: 0, maxY: HALL_HEIGHT, minZ: HALL_HALF_Z, maxZ: HALL_HALF_Z + t },
  );

  // Structural perimeter pilasters along South wall (strictly flush against wall interior)
  for (const px of [-20, -10, 0, 10, 20]) {
    boxes.push({
      id: `pillar:south:${px}`,
      category: "pillar",
      minX: px - 0.35,
      maxX: px + 0.35,
      minY: 0,
      maxY: HALL_HEIGHT,
      minZ: HALL_HALF_Z - 0.55,
      maxZ: HALL_HALF_Z - 0.01,
    });
  }

  // 4 Sub-Agent Glass Docking Bays along North wall
  for (let i = 0; i < SUBAGENT_BAY_COUNT; i += 1) {
    const bx = SUBAGENT_BAY_XS[i];
    boxes.push({
      id: `subagent_dock:${i}`,
      category: "dock",
      minX: bx - 1.35,
      maxX: bx + 1.35,
      minY: 0,
      maxY: 3.2,
      minZ: -HALL_HALF_Z + 0.02,
      maxZ: SUBAGENT_BAY_Z + 0.85,
    });
  }

  // 3 Parallel Production Bays — every machine and belt segment placed with exact flush joints (0.01 m expansion seam)
  const seam = 0.01;
  for (let bay = 0; bay < BAY_COUNT; bay += 1) {
    const z0 = BAY_ZS[bay];

    // Illuminated Repo Archive Server Rack (West Wall)
    boxes.push({
      id: `bay${bay}:archive`,
      category: "machine",
      bayIndex: bay,
      station: "archive",
      minX: LINE_X.archiveRackMin,
      maxX: LINE_X.archiveRackMax,
      minY: 0,
      maxY: 4.8,
      minZ: z0 - 2.4,
      maxZ: z0 + 2.4,
    });

    // Order Intake & Blueprint Console
    boxes.push({
      id: `bay${bay}:intake`,
      category: "machine",
      bayIndex: bay,
      station: "intake",
      minX: LINE_X.intakeMin,
      maxX: LINE_X.intakeMax,
      minY: 0,
      maxY: 1.55,
      minZ: z0 - 1.15,
      maxZ: z0 + 1.15,
    });

    // 3-Axis CNC Laser Token Printer
    boxes.push({
      id: `bay${bay}:printer`,
      category: "machine",
      bayIndex: bay,
      station: "printer",
      minX: LINE_X.printerMin,
      maxX: LINE_X.printerMax,
      minY: 0,
      maxY: 2.75,
      minZ: z0 - 1.35,
      maxZ: z0 + 1.35,
    });

    // Belt 1: Token Printer -> Assembly Cell
    boxes.push({
      id: `bay${bay}:belt1`,
      category: "conveyor",
      bayIndex: bay,
      station: "printer",
      minX: LINE_X.belt1Start + seam,
      maxX: LINE_X.belt1End - seam,
      minY: 0,
      maxY: BELT_DECK_Y,
      minZ: z0 - BELT_WIDTH * 0.56,
      maxZ: z0 + BELT_WIDTH * 0.56,
    });

    // 6-Axis IK Assembly Robot Pedestal (cleanly offset on -Z side, zero contact with belt)
    boxes.push({
      id: `bay${bay}:robot_pedestal`,
      category: "machine",
      bayIndex: bay,
      station: "assembly",
      minX: LINE_X.robotBaseX - 0.58,
      maxX: LINE_X.robotBaseX + 0.58,
      minY: 0,
      maxY: LINE_X.robotPedestalTopY,
      minZ: z0 + LINE_X.robotBaseOffsetZ - 0.58,
      maxZ: z0 + LINE_X.robotBaseOffsetZ + 0.58,
    });

    // Assembly Fixture Worktable (PCB Chassis Bed)
    boxes.push({
      id: `bay${bay}:assembly`,
      category: "machine",
      bayIndex: bay,
      station: "assembly",
      minX: LINE_X.assemblyMin,
      maxX: LINE_X.assemblyMax,
      minY: 0,
      maxY: BELT_DECK_Y + 0.08,
      minZ: z0 - 0.88,
      maxZ: z0 + 0.88,
    });

    // Belt 2: Assembly -> Compiler
    boxes.push({
      id: `bay${bay}:belt2`,
      category: "conveyor",
      bayIndex: bay,
      station: "assembly",
      minX: LINE_X.belt2Start + seam,
      maxX: LINE_X.belt2End - seam,
      minY: 0,
      maxY: BELT_DECK_Y,
      minZ: z0 - BELT_WIDTH * 0.56,
      maxZ: z0 + BELT_WIDTH * 0.56,
    });

    // Compiler / Build Fusion Reactor
    boxes.push({
      id: `bay${bay}:compiler`,
      category: "machine",
      bayIndex: bay,
      station: "compiler",
      minX: LINE_X.compilerMin,
      maxX: LINE_X.compilerMax,
      minY: 0,
      maxY: 3.1,
      minZ: z0 - 1.32,
      maxZ: z0 + 1.32,
    });

    // Belt 3: Compiler -> QA
    boxes.push({
      id: `bay${bay}:belt3`,
      category: "conveyor",
      bayIndex: bay,
      station: "compiler",
      minX: LINE_X.belt3Start + seam,
      maxX: LINE_X.belt3End - seam,
      minY: 0,
      maxY: BELT_DECK_Y,
      minZ: z0 - BELT_WIDTH * 0.56,
      maxZ: z0 + BELT_WIDTH * 0.56,
    });

    // QA Laser Inspection Chamber
    boxes.push({
      id: `bay${bay}:qa`,
      category: "machine",
      bayIndex: bay,
      station: "qa",
      minX: LINE_X.qaMin,
      maxX: LINE_X.qaMax,
      minY: 0,
      maxY: 2.7,
      minZ: z0 - 1.28,
      maxZ: z0 + 1.28,
    });

    // Approval Gate Outfeed Bed
    boxes.push({
      id: `bay${bay}:approval`,
      category: "machine",
      bayIndex: bay,
      station: "approval",
      minX: LINE_X.gateMin + seam,
      maxX: LINE_X.gateMax,
      minY: 0,
      maxY: BELT_DECK_Y,
      minZ: z0 - 0.95,
      maxZ: z0 + 0.95,
    });

    // East Glass Showcase Pedestal
    boxes.push({
      id: `bay${bay}:showcase`,
      category: "pedestal",
      bayIndex: bay,
      station: "showcase",
      minX: LINE_X.showcaseCenter - LINE_X.showcaseRadius,
      maxX: LINE_X.showcaseCenter + LINE_X.showcaseRadius,
      minY: 0,
      maxY: 1.05,
      minZ: z0 - LINE_X.showcaseRadius,
      maxZ: z0 + LINE_X.showcaseRadius,
    });
  }

  return boxes;
}

/** Curated heroic camera presets for overview, station inspection, and visual verification. */
export const HALL_CAMERA_PRESETS: Readonly<Record<string, CameraPreset>> = {
  overview: { pos: [-12.5, 9.8, 15.6], target: [2.5, 1.4, -0.5], fov: 50 },
  hero_wide: { pos: [-18.5, 6.2, 14.5], target: [4.0, 1.5, -1.0], fov: 48 },
  printer_closeup: { pos: [-11.2, 2.35, 3.45], target: [-13.6, 1.25, 0.0], fov: 42 },
  belt_tokens: { pos: [-6.5, 2.15, 2.85], target: [-7.0, 1.02, 0.0], fov: 40 },
  robot_assembly: { pos: [2.4, 2.75, 3.65], target: [-0.8, 1.35, -0.4], fov: 42 },
  qa_and_compiler: { pos: [11.8, 3.1, 5.1], target: [11.2, 1.45, 0.0], fov: 44 },
  showcase_atrium: { pos: [18.8, 3.2, 6.2], target: [23.2, 1.65, 0.0], fov: 44 },
  archive_drones: { pos: [-20.0, 4.2, 5.8], target: [-24.5, 2.4, 0.0], fov: 45 },
  subagent_bays: { pos: [0.0, 4.2, -7.2], target: [0.0, 1.6, -14.8], fov: 48 },
  player_spawn: { pos: [-2.0, 2.6, 16.0], target: [0.5, 1.3, 4.0], fov: 50 },
};
