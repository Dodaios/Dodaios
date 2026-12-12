import type { FactoryOrder } from "../data/orders";
import { stepConveyorBelt } from "./beltSolver";
import {
  BAY_ZS,
  BELT2_LENGTH,
  BELT3_LENGTH,
  BELT_DECK_Y,
  leadOperatorPadWorld,
  LINE_X,
  SUBAGENT_BAY_XS,
  SUBAGENT_BAY_Z,
} from "./hallLayout";
import { arcLerp, smoothstep01 } from "./ik";
import type {
  AgvShuttleState,
  AssemblerArmState,
  CheckGateState,
  CheckKind,
  CraneState,
  FileChassis,
  LeadRobotState,
  PrinterHeadState,
  ScoutDroneState,
  SubAgentRobotState,
  TokenSlab,
  TokenSlabKind,
  Vec3,
} from "./types";

/**
 * Pure deterministic steppers for downstream manufacturing, logistics robots,
 * Repo Scout Drones, player-yielding AGVs, Lead Architect operators, North-Wall
 * Sub-Agent robots, and the shared full-span Overhead Hall Crane.
 */

export const BELT2_SPEED = 1.45;
export const BELT3_SPEED = 1.35;
export const AGV_YIELD_RADIUS = 2.6;

export interface QueuedToken {
  readonly text: string;
  readonly kind: TokenSlabKind;
  readonly filePath: string;
}

export interface InternalBay {
  readonly bayIndex: number;
  sessionId: string | null;
  order: FactoryOrder | null;
  hue: number;
  seenRevisionIds: Set<string>;
  printQueue: QueuedToken[];
  printCooldown: number;
  recentPrintTimestamps: number[];
  slabs: TokenSlab[];
  chassis: FileChassis[];
  nextSlot: number;
  slabSeq: number;
  chassisSeq: number;
  belt1OffsetM: number;
  belt2OffsetM: number;
  belt3OffsetM: number;
  printer: PrinterHeadState;
  arm: AssemblerArmState;
  armPickStart: Vec3;
  armPlaceTarget: Vec3;
  drone: ScoutDroneState;
  droneTargetRackY: number;
  agv: AgvShuttleState;
  lead: LeadRobotState;
  qaScanProgress: number;
  qaState: Record<CheckKind, CheckGateState>;
  approvalGateAngle: number;
  reworkActive: boolean;
  compilerProgress: number;
  thoughtPreview: string;
  currentFile: string;
  liveTokensTotal: number;
  tokenLineBuf: string;
  liveGateClosed: boolean | null;
}

export function stepDownstreamChassis(bay: InternalBay, dt: number, z0: number): void {
  let anyCompiling = false;
  let anyScanning = false;

  const belt2Items = bay.chassis.filter((c) => c.stage === "belt_compiler");
  const scrolled2 = stepConveyorBelt(
    belt2Items.map((c) => ({
      get distanceM() { return c.distanceM; },
      set distanceM(v: number) { c.distanceM = v; },
      lengthM: 1.2,
    })),
    dt,
    { lengthM: BELT2_LENGTH, speedMS: BELT2_SPEED, stopAtM: BELT2_LENGTH - 0.3 },
  );
  if (belt2Items.length > 0) bay.belt2OffsetM += scrolled2;

  const belt3Items = bay.chassis.filter((c) => c.stage === "belt_qa");
  const scrolled3 = stepConveyorBelt(
    belt3Items.map((c) => ({
      get distanceM() { return c.distanceM; },
      set distanceM(v: number) { c.distanceM = v; },
      lengthM: 1.0,
    })),
    dt,
    { lengthM: BELT3_LENGTH, speedMS: BELT3_SPEED, stopAtM: BELT3_LENGTH - 0.25 },
  );
  if (belt3Items.length > 0) bay.belt3OffsetM += scrolled3;

  const gateClosed = bay.order?.state === "question" || bay.liveGateClosed === true;

  for (const ch of bay.chassis) {
    switch (ch.stage) {
      case "assembly": {
        ch.pos = { x: LINE_X.assemblyCenter, y: BELT_DECK_Y + 0.06, z: z0 };
        break;
      }
      case "belt_compiler": {
        ch.pos = { x: LINE_X.belt2Start + ch.distanceM, y: BELT_DECK_Y + 0.06, z: z0 };
        if (ch.distanceM >= BELT2_LENGTH - 0.4) {
          ch.stage = "compiling";
          ch.distanceM = 0;
        }
        break;
      }
      case "compiling": {
        anyCompiling = true;
        ch.distanceM += dt / 1.8;
        ch.pos = { x: LINE_X.compilerCenter, y: BELT_DECK_Y + 0.14, z: z0 };
        if (ch.distanceM >= 1) {
          ch.stage = "belt_qa";
          ch.distanceM = 0;
        }
        break;
      }
      case "belt_qa": {
        ch.pos = { x: LINE_X.belt3Start + ch.distanceM, y: BELT_DECK_Y + 0.06, z: z0 };
        if (ch.distanceM >= BELT3_LENGTH - 0.3) {
          ch.stage = "qa_scan";
          ch.distanceM = 0;
        }
        break;
      }
      case "qa_scan": {
        anyScanning = true;
        ch.distanceM += dt / 2.2;
        ch.pos = { x: LINE_X.qaCenter, y: BELT_DECK_Y + 0.1, z: z0 };
        if (ch.distanceM >= 1) {
          if (bay.reworkActive) {
            ch.passed = false;
            ch.stage = "rework";
            ch.distanceM = 0;
          } else {
            ch.passed = true;
            ch.stage = "gate";
            ch.distanceM = 0;
          }
        }
        break;
      }
      case "rework": {
        // Physically return along elevated rework return rail back to Assembly Cell.
        ch.distanceM += dt / 3.4;
        const u = smoothstep01(ch.distanceM);
        ch.pos = {
          x: LINE_X.qaCenter + (LINE_X.assemblyCenter - LINE_X.qaCenter) * u,
          y: BELT_DECK_Y + 1.45,
          z: z0 - 1.15,
        };
        if (ch.distanceM >= 1) {
          ch.stage = "assembly";
          ch.assembledCount = 0;
          ch.distanceM = 0;
          if (bay.order?.check?.passed !== false) bay.reworkActive = false;
        }
        break;
      }
      case "gate": {
        ch.pos = { x: LINE_X.gateCenter, y: BELT_DECK_Y + 0.08, z: z0 };
        if (!gateClosed && bay.agv.phase === "parked") {
          bay.agv.carryingChassisId = ch.id;
          bay.agv.phase = "to_gate";
          bay.agv.phaseT = 0;
          ch.stage = "agv";
        }
        break;
      }
      case "agv": {
        ch.pos = { x: bay.agv.pos.x, y: 0.62, z: bay.agv.pos.z };
        break;
      }
      case "showcase": {
        ch.pos = { x: LINE_X.showcaseCenter, y: 1.25, z: z0 };
        break;
      }
    }
  }

  bay.compilerProgress = anyCompiling ? (bay.compilerProgress + dt * 0.55) % 1 : 0;
  bay.qaScanProgress = anyScanning ? (bay.qaScanProgress + dt * 0.8) % 1 : 0;

  // Keep only the latest 1 delivered core on the showcase pedestal.
  const showcased = bay.chassis.filter((c) => c.stage === "showcase");
  if (showcased.length > 1) {
    for (const extra of showcased.slice(0, -1)) {
      const idx = bay.chassis.indexOf(extra);
      if (idx >= 0) bay.chassis.splice(idx, 1);
    }
  }
}

export function stepScoutDrone(bay: InternalBay, dt: number, z0: number, simTime: number): void {
  const d = bay.drone;
  const dockPos: Vec3 = { x: LINE_X.archiveRackMax + 0.9, y: 3.6, z: z0 };
  const rackPos: Vec3 = { x: LINE_X.archiveRackMax + 0.65, y: bay.droneTargetRackY, z: z0 };
  const intakePos: Vec3 = { x: LINE_X.intakeCenter, y: 2.65, z: z0 };

  if (d.phase === "docked") {
    d.pos.x = dockPos.x;
    d.pos.y = dockPos.y + Math.sin(simTime * 2.2 + bay.bayIndex) * 0.08;
    d.pos.z = dockPos.z;
    d.pitch = 0;
    d.active = false;
    return;
  }

  d.active = true;
  if (d.phase === "to_rack") {
    d.phaseT += dt / 1.1;
    d.pos = arcLerp(dockPos, rackPos, d.phaseT, 0.25);
    d.yaw = Math.PI;
    d.pitch = 0.14;
    if (d.phaseT >= 1) {
      d.phase = "fetch";
      d.phaseT = 0;
    }
  } else if (d.phase === "fetch") {
    d.phaseT += dt / 0.7;
    d.pos = { ...rackPos };
    d.pitch = 0;
    if (d.phaseT >= 1) {
      d.phase = "to_intake";
      d.phaseT = 0;
    }
  } else if (d.phase === "to_intake") {
    d.phaseT += dt / 1.5;
    d.pos = arcLerp(rackPos, intakePos, d.phaseT, 0.75);
    d.yaw = 0;
    d.pitch = -0.18;
    if (d.phaseT >= 1) {
      d.phase = "return";
      d.phaseT = 0;
    }
  } else if (d.phase === "return") {
    d.phaseT += dt / 1.3;
    d.pos = arcLerp(intakePos, dockPos, d.phaseT, 0.55);
    d.yaw = Math.PI;
    d.pitch = -0.14;
    if (d.phaseT >= 1) {
      d.phase = "docked";
      d.phaseT = 0;
    }
  }
}

export function stepAgv(
  bay: InternalBay,
  dt: number,
  z0: number,
  playerPos: Readonly<Vec3>,
  crane: CraneState,
): void {
  const agv = bay.agv;
  const distToPlayer = Math.hypot(agv.pos.x - playerPos.x, agv.pos.z - playerPos.z);
  agv.yielding = agv.phase !== "parked" && distToPlayer < AGV_YIELD_RADIUS;
  if (agv.yielding) {
    agv.speed = 0;
    return;
  }

  const parkX = LINE_X.agvLaneCenter;
  const gatePickX = LINE_X.gateMax + 0.85;
  const showcaseDropX = LINE_X.showcaseCenter - LINE_X.showcaseRadius - 0.95;

  if (agv.phase === "parked") {
    agv.pos.x = parkX;
    agv.pos.z = z0;
    agv.speed = 0;
    return;
  }

  if (agv.phase === "to_gate") {
    agv.phaseT += dt / 0.9;
    const u = smoothstep01(agv.phaseT);
    agv.pos.x = parkX + (gatePickX - parkX) * u;
    agv.yaw = Math.PI;
    agv.speed = 1.6;
    if (agv.phaseT >= 1) {
      agv.phase = "to_showcase";
      agv.phaseT = 0;
    }
  } else if (agv.phase === "to_showcase") {
    agv.phaseT += dt / 1.9;
    const u = smoothstep01(agv.phaseT);
    agv.pos.x = gatePickX + (showcaseDropX - gatePickX) * u;
    agv.yaw = 0;
    agv.speed = 2.1;
    if (agv.phaseT >= 1) {
      const ch = bay.chassis.find((c) => c.id === agv.carryingChassisId);
      if (ch) {
        ch.stage = "showcase";
        ch.pos = { x: LINE_X.showcaseCenter, y: 1.25, z: z0 };
      }
      crane.active = true;
      crane.carryingSessionId = bay.sessionId;
      agv.carryingChassisId = null;
      agv.phase = "return";
      agv.phaseT = 0;
    }
  } else if (agv.phase === "return") {
    agv.phaseT += dt / 1.1;
    const u = smoothstep01(agv.phaseT);
    agv.pos.x = showcaseDropX + (parkX - showcaseDropX) * u;
    agv.yaw = Math.PI;
    agv.speed = 1.5;
    if (agv.phaseT >= 1) {
      agv.phase = "parked";
      agv.phaseT = 0;
      agv.speed = 0;
    }
  }
}

export function stepGateAndLead(bay: InternalBay, dt: number, z0: number): void {
  const gateClosed = bay.order?.state === "question" || bay.liveGateClosed === true;
  const targetAngle = gateClosed ? 0.0 : 1.48;
  bay.approvalGateAngle += (targetAngle - bay.approvalGateAngle) * Math.min(1, dt * 6);

  const lead = bay.lead;
  lead.thoughtPulse = Math.max(0, lead.thoughtPulse - dt * 0.65);
  lead.bobPhase += dt * (bay.sessionId ? 2.6 : 0.8);

  const pad = leadOperatorPadWorld(bay.bayIndex);
  const targetX = gateClosed ? LINE_X.gateCenter - 0.6 : pad.x;
  const targetZ = gateClosed ? z0 + 1.9 : pad.z;
  lead.pos.x += (targetX - lead.pos.x) * Math.min(1, dt * 2.5);
  lead.pos.z += (targetZ - lead.pos.z) * Math.min(1, dt * 2.5);

  if (!bay.order) lead.attention = "idle";
  else if (gateClosed) lead.attention = "approval";
  else if (bay.reworkActive || bay.order.state === "failed") lead.attention = "alert";
  else if (bay.order.state === "delivered") lead.attention = "celebrating";
  else if (lead.thoughtPulse > 0.2) lead.attention = "planning";
  else lead.attention = "monitoring";

  const focusX = gateClosed ? LINE_X.gateCenter : bay.arm.phase !== "idle" ? LINE_X.assemblyCenter : LINE_X.printerCenter;
  lead.yaw = Math.atan2(-(z0 - lead.pos.z), focusX - lead.pos.x);
}

export function stepSubAgents(subAgents: Map<string, SubAgentRobotState>, dt: number): void {
  for (const [key, sub] of subAgents) {
    const dockX = SUBAGENT_BAY_XS[sub.baySlot];
    const workX = LINE_X.assemblyCenter - 2.6 + sub.baySlot * 0.9;
    const workZ = BAY_ZS[sub.targetBayIndex] - 2.95;

    if (sub.phase === "deploying") {
      sub.doorOpen = Math.min(1, sub.doorOpen + dt * 2.2);
      if (sub.doorOpen > 0.85) {
        sub.phaseT += dt / 2.0;
        const u = smoothstep01(sub.phaseT);
        sub.pos.x = dockX + (workX - dockX) * u;
        sub.pos.z = SUBAGENT_BAY_Z + (workZ - SUBAGENT_BAY_Z) * u;
        sub.yaw = Math.atan2(-(workZ - SUBAGENT_BAY_Z), workX - dockX);
        if (sub.phaseT >= 1) {
          sub.phase = "working";
          sub.phaseT = 0;
        }
      }
    } else if (sub.phase === "working") {
      sub.doorOpen = Math.max(0, sub.doorOpen - dt * 1.4);
      sub.pos.x = workX;
      sub.pos.z = workZ;
      sub.yaw = -Math.PI * 0.5;
    } else if (sub.phase === "returning") {
      sub.doorOpen = Math.min(1, sub.doorOpen + dt * 2.2);
      sub.phaseT += dt / 1.8;
      const u = smoothstep01(sub.phaseT);
      sub.pos.x = workX + (dockX - workX) * u;
      sub.pos.z = workZ + (SUBAGENT_BAY_Z - workZ) * u;
      sub.yaw = Math.atan2(-(SUBAGENT_BAY_Z - workZ), dockX - workX);
      if (sub.phaseT >= 1) {
        sub.phase = "docked";
        subAgents.delete(key);
      }
    }
  }
}

export function stepCrane(
  crane: CraneState,
  bays: readonly InternalBay[],
  dt: number,
  simTime: number,
): void {
  const activeBay =
    bays.find((b) => b.sessionId === crane.carryingSessionId) ??
    bays.find((b) => b.order?.state === "delivered");
  const targetZ = activeBay ? BAY_ZS[activeBay.bayIndex] : 0;
  const targetX = activeBay ? LINE_X.showcaseCenter : LINE_X.agvLaneCenter;
  crane.x += (targetX - crane.x) * Math.min(1, dt * 1.4);
  crane.z += (targetZ - crane.z) * Math.min(1, dt * 1.6);
  const wantHoist = crane.active ? 3.8 + Math.sin(simTime * 1.5) * 0.4 : 8.6;
  crane.hoistY += (wantHoist - crane.hoistY) * Math.min(1, dt * 2.2);
}
