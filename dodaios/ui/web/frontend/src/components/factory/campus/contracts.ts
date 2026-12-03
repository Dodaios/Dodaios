/**
 * Frozen spatial, visual, and behavioral contracts for the Dodaios Agent Factory
 * 2.0 Campus. Every district builder, simulation system, renderer, and
 * automated verification gate imports its layout constants from this single
 * source of truth.
 */

export type DistrictId = "spire" | "studio" | "foundry" | "swarm" | "arena" | "dock";

export type CameraPreset = "overview" | "tactical" | DistrictId | "walk" | "follow";

export type LightingMood = "day" | "night";

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

export interface DistrictSpec {
  id: DistrictId;
  /** Center position in world metres. */
  center: Vec3;
  /** Footprint radius in metres; districts are guaranteed not to overlap. */
  radius: number;
  /** Primary walkable deck elevation in metres. */
  deckY: number;
  /** Signature accent color (hex) for lighting, holo-rails, and HUD pills. */
  accentHex: number;
  accentCss: string;
  /** Ideal camera viewpoint + target for inspecting this district. */
  cameraPos: Vec3;
  cameraTarget: Vec3;
  /** Waypoint where agent robots & rail carts dock at this district. */
  dockPoint: Vec3;
  /** Keyboard shortcut 1..6. */
  shortcut: "1" | "2" | "3" | "4" | "5" | "6";
}

/** Strict vertical elevation strata (metres) preventing coplanar Z-fighting. */
export const STRATA = {
  waterY: -1.8,
  terrainY: 0.0,
  plazaWalkY: 0.14,
  districtDeckY: 0.62,
  swarmDeckY: 1.18,
  trackBaseY: 0.68,
  decalOffsetY: 0.045,
  monorailDeckY: 7.4,
  droneCruiseY: 12.5,
} as const;

/** Tight camera frustum bounds for high 24-bit depth buffer precision (zero Z-fighting). */
export const CAMERA_BOUNDS = {
  near: 0.8,
  far: 420,
  fov: 42,
  minDistance: 12,
  maxDistance: 145,
} as const;

/** Hard performance & cleanliness budgets enforced by automated verification. */
export const SCENE_BUDGETS = {
  maxTriangles: 260_000,
  maxDrawCalls: 180,
  maxMeshes: 1600,
  maxMaterials: 80,
  minCoplanarGapM: 0.008,
} as const;

export const CAMPUS_RADIUS = 74;
export const NEXUS_RADIUS = 17.5;
export const MONORAIL_RADIUS = 25.5;

export const DISTRICT_ORDER: readonly DistrictId[] = [
  "spire",
  "studio",
  "foundry",
  "swarm",
  "arena",
  "dock",
] as const;

/**
 * Six architecturally distinct districts arranged organically around the
 * central Nexus Plaza. Distances between every pair exceed sum(radii) + 4m.
 */
export const DISTRICTS: Record<DistrictId, DistrictSpec> = {
  spire: {
    id: "spire",
    center: { x: 0, y: 0, z: 0 },
    radius: 13.5,
    deckY: STRATA.districtDeckY,
    accentHex: 0x38d9f5,
    accentCss: "#38d9f5",
    cameraPos: { x: 24, y: 22, z: 26 },
    cameraTarget: { x: 0, y: 7.5, z: 0 },
    dockPoint: { x: 0, y: STRATA.districtDeckY, z: 11.2 },
    shortcut: "1",
  },
  studio: {
    id: "studio",
    center: { x: -36, y: 0, z: -24 },
    radius: 13.5,
    deckY: STRATA.districtDeckY,
    accentHex: 0x4de6ff,
    accentCss: "#4de6ff",
    cameraPos: { x: -16, y: 18, z: -4 },
    cameraTarget: { x: -36, y: 3.5, z: -24 },
    dockPoint: { x: -24.5, y: STRATA.districtDeckY, z: -16.5 },
    shortcut: "2",
  },
  foundry: {
    id: "foundry",
    center: { x: -36, y: 0, z: 24 },
    radius: 15.0,
    deckY: STRATA.districtDeckY,
    accentHex: 0xffb338,
    accentCss: "#ffb338",
    cameraPos: { x: -12, y: 24, z: 46 },
    cameraTarget: { x: -36, y: 3.5, z: 24 },
    dockPoint: { x: -23.0, y: STRATA.districtDeckY, z: 16.5 },
    shortcut: "3",
  },
  swarm: {
    id: "swarm",
    center: { x: 2, y: 0, z: -42 },
    radius: 14.0,
    deckY: STRATA.swarmDeckY,
    accentHex: 0x52b8ff,
    accentCss: "#52b8ff",
    cameraPos: { x: 22, y: 21, z: -18 },
    cameraTarget: { x: 2, y: 4.0, z: -42 },
    dockPoint: { x: 2, y: STRATA.swarmDeckY, z: -29.5 },
    shortcut: "4",
  },
  arena: {
    id: "arena",
    center: { x: 40, y: 0, z: -8 },
    radius: 14.5,
    deckY: STRATA.districtDeckY,
    accentHex: 0x39e596,
    accentCss: "#39e596",
    cameraPos: { x: 20, y: 19, z: 16 },
    cameraTarget: { x: 40, y: 4.2, z: -8 },
    dockPoint: { x: 27.0, y: STRATA.districtDeckY, z: -5.5 },
    shortcut: "5",
  },
  dock: {
    id: "dock",
    center: { x: 28, y: 0, z: 34 },
    radius: 14.5,
    deckY: STRATA.districtDeckY,
    accentHex: 0xff7052,
    accentCss: "#ff7052",
    cameraPos: { x: 6, y: 20, z: 58 },
    cameraTarget: { x: 28, y: 4.0, z: 34 },
    dockPoint: { x: 17.5, y: STRATA.districtDeckY, z: 25.0 },
    shortcut: "6",
  },
};

export const OVERVIEW_CAMERAS: Record<"overview" | "tactical", { pos: Vec3; target: Vec3 }> = {
  overview: {
    pos: { x: 66, y: 58, z: 80 },
    target: { x: 0, y: 2.0, z: 4 },
  },
  tactical: {
    pos: { x: 0, y: 94, z: 48 },
    target: { x: 0, y: 0, z: 2 },
  },
};

/** Style Bible color palette (Stylized High-Craft PBR). */
export const PALETTE = {
  day: {
    skyTop: 0x2f6aa8,
    skyHorizon: 0xf2c997,
    skyBottom: 0x6f96b0,
    fog: 0xdcc4a6,
    fogDensity: 0.0018,
    sunColor: 0xffe2b3,
    sunIntensity: 1.55,
    hemiSky: 0x8bc2f5,
    hemiGround: 0x5c4f42,
    hemiIntensity: 0.56,
    ambientIntensity: 0.14,
    water: 0x1e5c7d,
  },
  night: {
    skyTop: 0x050b18,
    skyHorizon: 0x11223d,
    skyBottom: 0x050a14,
    fog: 0x0a1426,
    fogDensity: 0.0026,
    sunColor: 0x76a8f5,
    sunIntensity: 0.32,
    hemiSky: 0x2a4f85,
    hemiGround: 0x12151f,
    hemiIntensity: 0.24,
    ambientIntensity: 0.1,
    water: 0x081a2e,
  },
  ceramic: 0xd8d2c6,
  warmConcrete: 0xb5ae9e,
  darkSlate: 0x333b47,
  gunmetal: 0x232a34,
  brushedBrass: 0xc4903e,
  copper: 0xb06836,
  safetyYellow: 0xf0b126,
  foliageLight: 0x458550,
  foliageDark: 0x2a5c36,
  terracotta: 0xa3583d,
  glassTint: 0x8dd2e6,
} as const;

export type AgentExpression = "focus" | "happy" | "question" | "alert" | "idle";
export type DroneRole = "scout" | "builder" | "qa" | "courier";
export type PillarStatus = "idle" | "running" | "passed" | "failed";

export interface SimAgent {
  sessionId: string;
  code: string;
  title: string;
  agent: string;
  agentLabel: string;
  hue: number;
  state: "question" | "working" | "delivered" | "failed" | "stopped" | "idle";
  district: DistrictId;
  targetDistrict: DistrictId;
  pos: Vec3;
  yaw: number;
  moving: boolean;
  walkPhase: number;
  expression: AgentExpression;
  revisions: number;
  files: number;
  hasArtifacts: boolean;
  needsApproval: boolean;
  bySubagent: boolean;
  slotIndex: number;
}

export interface SimDrone {
  id: number;
  role: DroneRole;
  active: boolean;
  podIndex: number;
  targetSessionId: string | null;
  pos: Vec3;
  yaw: number;
  bobPhase: number;
  thrusterPower: number;
}

export interface SimRailCart {
  id: number;
  district: DistrictId;
  active: boolean;
  progress: number;
  pos: Vec3;
  yaw: number;
  colorHex: number;
}

export interface SimReleaseFlight {
  sessionId: string;
  progress: number;
  pos: Vec3;
  hue: number;
}

export interface SimCheckPillar {
  kind: "test" | "types" | "lint" | "build";
  status: PillarStatus;
}

export interface SimDistrictActivity {
  count: number;
  active: boolean;
  alert: boolean;
}

export interface CampusSimState {
  time: number;
  agents: SimAgent[];
  drones: SimDrone[];
  carts: SimRailCart[];
  releases: SimReleaseFlight[];
  districts: Record<DistrictId, SimDistrictActivity>;
  qaPillars: SimCheckPillar[];
  qaScanning: boolean;
  qaLaserColor: number;
  foundryCraneProgress: [number, number];
  approvalBeaconIntensity: number;
  approvalSessionId: string | null;
  tramAngles: [number, number];
}

