import type { FactoryOrder, OrderCheck } from "../data/orders";

/**
 * Renderer-agnostic Factory simulation contract.
 *
 * Designed so the 3D WebGL/WebGPU renderer inside Dodaios and any future
 * native companion renderer consume the exact same deterministic state.
 */

export type StationId =
  | "archive"
  | "intake"
  | "printer"
  | "assembly"
  | "compiler"
  | "qa"
  | "approval"
  | "showcase";

export const STATION_IDS: readonly StationId[] = [
  "archive",
  "intake",
  "printer",
  "assembly",
  "compiler",
  "qa",
  "approval",
  "showcase",
] as const;

export type TokenSlabKind = "add" | "del" | "token" | "doc" | "file";

export type CheckGateState = "none" | "pass" | "fail" | "stale";

export type CheckKind = OrderCheck["kind"];

/** Compact real-time telemetry frame emitted by `WS /api/agent-chat/factory/stream` or fixture playback. */
export type LiveFactoryEvent =
  | {
      type: "live";
      kind: "token";
      session_id: string;
      agent_id?: string;
      text: string;
      ts_ms: number;
    }
  | {
      type: "live";
      kind: "thought";
      session_id: string;
      agent_id?: string;
      text: string;
      ts_ms: number;
    }
  | {
      type: "live";
      kind: "usage";
      session_id: string;
      input_tokens: number;
      output_tokens: number;
      ts_ms: number;
    }
  | {
      type: "live";
      kind: "tool_start";
      session_id: string;
      agent_id?: string;
      call_id: string;
      tool: string;
      category: "read" | "edit" | "check" | "plan" | "shell" | "tool";
      path: string;
      command: string;
      check_type: string;
      lines?: readonly { op: "add" | "del"; text: string }[];
      ts_ms: number;
    }
  | {
      type: "live";
      kind: "tool_done";
      session_id: string;
      agent_id?: string;
      call_id: string;
      is_error: boolean;
      duration_ms: number;
      ts_ms: number;
    }
  | {
      type: "live";
      kind: "subagent";
      phase: "started" | "progress" | "finished";
      session_id: string;
      agent_id: string;
      description: string;
      agent_type: string;
      activity: string;
      status: string;
      ts_ms: number;
    }
  | {
      type: "live";
      kind: "gate";
      open: boolean;
      session_id: string;
      summary: string;
      ts_ms: number;
    }
  | {
      type: "live";
      kind: "turn";
      phase: "started" | "finished";
      session_id: string;
      status: string;
      ts_ms: number;
    };

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

/** A real physical printed code/word slab riding a conveyor belt or mounted on a File PCB. */
export interface TokenSlab {
  readonly id: string;
  readonly sessionId: string;
  readonly bayIndex: number;
  readonly text: string;
  readonly kind: TokenSlabKind;
  readonly filePath: string;
  /** Distance along the printer-to-assembly belt in meters (0..beltLength). */
  distanceM: number;
  readonly lengthM: number;
  /** Thermal laser-etching glow (1 = freshly etched, cools to 0). */
  heat: number;
  /** Lifecycle of the physical slab. */
  stage: "belt" | "picked" | "assembled";
  /** World-space position updated every tick. */
  pos: Vec3;
  /** Slot index on the File PCB once assembled (0..11). */
  slotIndex: number;
}

/** A physical circuit-board chassis representing a file or bundle traveling downstream. */
export interface FileChassis {
  readonly id: string;
  readonly sessionId: string;
  readonly bayIndex: number;
  readonly filePath: string;
  assembledCount: number;
  stage: "assembly" | "belt_compiler" | "compiling" | "belt_qa" | "qa_scan" | "rework" | "gate" | "agv" | "showcase";
  distanceM: number;
  passed: boolean | null;
  pos: Vec3;
}

export interface PrinterHeadState {
  /** Local CNC carriage coordinates inside the printer hood (meters). */
  x: number;
  z: number;
  laserActive: boolean;
  laserHeat: number;
  activeTokenText: string;
  tokensPrinted: number;
  tokensPerSec: number;
}

export interface AssemblerArmState {
  /** Exact 3D world-space target for the 6-axis gripper tip. */
  target: Vec3;
  gripperClosed: boolean;
  welding: boolean;
  holdingSlabId: string | null;
  phase: "idle" | "reach_pick" | "lift" | "place" | "weld" | "return";
  phaseT: number;
}

export interface ScoutDroneState {
  pos: Vec3;
  yaw: number;
  pitch: number;
  active: boolean;
  carryingFile: string;
  phase: "docked" | "to_rack" | "fetch" | "to_intake" | "return";
  phaseT: number;
}

export interface AgvShuttleState {
  readonly id: string;
  readonly bayIndex: number;
  pos: Vec3;
  yaw: number;
  speed: number;
  yielding: boolean;
  carryingChassisId: string | null;
  phase: "parked" | "to_gate" | "loading" | "to_showcase" | "unloading" | "return";
  phaseT: number;
}

export interface SubAgentRobotState {
  readonly id: string;
  readonly baySlot: number;
  readonly sessionId: string;
  readonly targetBayIndex: number;
  readonly description: string;
  readonly agentType: string;
  pos: Vec3;
  yaw: number;
  doorOpen: number;
  active: boolean;
  phase: "docked" | "deploying" | "working" | "returning";
  phaseT: number;
}

export interface LeadRobotState {
  pos: Vec3;
  yaw: number;
  attention: "idle" | "planning" | "monitoring" | "approval" | "celebrating" | "alert";
  bobPhase: number;
  thoughtPulse: number;
}

export interface ProductionLineState {
  readonly bayIndex: number;
  readonly sessionId: string | null;
  readonly order: FactoryOrder | null;
  readonly hue: number;
  readonly activeStage: StationId;
  readonly printer: PrinterHeadState;
  readonly arm: AssemblerArmState;
  readonly drone: ScoutDroneState;
  readonly agv: AgvShuttleState;
  readonly lead: LeadRobotState;
  readonly qaScanProgress: number;
  readonly qaState: Record<CheckKind, CheckGateState>;
  readonly approvalGateAngle: number;
  readonly reworkActive: boolean;
  readonly compilerProgress: number;
  readonly delivered: boolean;
  readonly activeSlabs: readonly TokenSlab[];
  readonly chassis: readonly FileChassis[];
  readonly belt1OffsetM: number;
  readonly belt2OffsetM: number;
  readonly belt3OffsetM: number;
  readonly thoughtPreview: string;
  readonly currentFile: string;
  readonly liveTokensTotal: number;
}

export interface CraneState {
  x: number;
  z: number;
  hoistY: number;
  active: boolean;
  carryingSessionId: string | null;
}

export interface FactorySimSnapshot {
  readonly time: number;
  readonly timeScale: number;
  readonly paused: boolean;
  readonly lines: readonly ProductionLineState[];
  readonly subAgents: readonly SubAgentRobotState[];
  readonly crane: CraneState;
  readonly totalTokensPrinted: number;
  readonly activeOrderCount: number;
}
