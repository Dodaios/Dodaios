import { revisionDiff, type FactoryOrder } from "../data/orders";
import { hashUnit } from "../world/textures";
import { canSpawnOnBelt, stepConveyorBelt } from "./beltSolver";
import {
  stepAgv,
  stepCrane,
  stepDownstreamChassis,
  stepGateAndLead,
  stepScoutDrone,
  stepSubAgents,
  type InternalBay,
  type QueuedToken,
} from "./logisticsStep";
import {
  assemblySlotWorld,
  BAY_COUNT,
  BAY_ZS,
  BELT1_LENGTH,
  BELT_DECK_Y,
  leadOperatorPadWorld,
  LINE_X,
  SLAB_HEIGHT,
  SLAB_LENGTH,
  SUBAGENT_BAY_COUNT,
  SUBAGENT_BAY_XS,
  SUBAGENT_BAY_Z,
} from "./hallLayout";
import { arcLerp } from "./ik";
import type {
  CheckGateState,
  CheckKind,
  CraneState,
  FactorySimSnapshot,
  FileChassis,
  LiveFactoryEvent,
  ProductionLineState,
  StationId,
  SubAgentRobotState,
  TokenSlab,
  Vec3,
} from "./types";

/**
 * Pure, Deterministic Precision Gigafactory Simulation Engine (60 Hz fixed step).
 *
 * Drives the real 8-stage manufacturing pipeline across 3 parallel bays +
 * 4 Sub-Agent Docking Bays + shared Overhead Hall Crane:
 *
 *   Archive Rack (Scout Drone) -> Intake Console (Lead Architect) ->
 *   CNC Laser Token Printer (prints EVERY real word/diff line) ->
 *   Zero-Overlap Belt 1 -> 6-Axis IK Assembly Arm (picks & welds onto File PCB) ->
 *   Belt 2 -> Compiler Reactor -> Belt 3 -> QA Laser Chamber (Rework on fail!) ->
 *   Approval Gate -> Yielding AGV Shuttle -> Overhead Crane -> Showcase Pedestal.
 */

const BELT1_SPEED = 1.65;
const PICK_SENSOR_M = LINE_X.belt1PickX - LINE_X.belt1Start;
const MAX_PRINT_QUEUE = 96;
const MAX_BELT_SLABS = 12;
const MAX_ASSEMBLED_SLABS = 12;
const PRINT_INTERVAL_S = 0.58;

function emptyQa(): Record<CheckKind, CheckGateState> {
  return { test: "none", types: "none", lint: "none", build: "none", gate: "none" };
}

function makeIdleArmTarget(bayIndex: number): Vec3 {
  const z0 = BAY_ZS[bayIndex] ?? 0;
  return { x: LINE_X.assemblyCenter - 0.5, y: BELT_DECK_Y + 0.92, z: z0 - 0.35 };
}

function makeInitialBay(bayIndex: number): InternalBay {
  const z0 = BAY_ZS[bayIndex] ?? 0;
  const pad = leadOperatorPadWorld(bayIndex);
  return {
    bayIndex,
    sessionId: null,
    order: null,
    hue: 190,
    seenRevisionIds: new Set(),
    printQueue: [],
    printCooldown: 0,
    recentPrintTimestamps: [],
    slabs: [],
    chassis: [],
    nextSlot: 0,
    slabSeq: 0,
    chassisSeq: 0,
    belt1OffsetM: 0,
    belt2OffsetM: 0,
    belt3OffsetM: 0,
    printer: { x: 0, z: 0, laserActive: false, laserHeat: 0, activeTokenText: "", tokensPrinted: 0, tokensPerSec: 0 },
    arm: {
      target: makeIdleArmTarget(bayIndex),
      gripperClosed: false,
      welding: false,
      holdingSlabId: null,
      phase: "idle",
      phaseT: 0,
    },
    armPickStart: { x: LINE_X.belt1PickX, y: BELT_DECK_Y + 0.08, z: z0 },
    armPlaceTarget: assemblySlotWorld(bayIndex, 0),
    drone: {
      pos: { x: LINE_X.archiveRackMax + 0.9, y: 3.6, z: z0 },
      yaw: 0,
      pitch: 0,
      active: false,
      carryingFile: "",
      phase: "docked",
      phaseT: 0,
    },
    droneTargetRackY: 2.6,
    agv: {
      id: `agv-bay-${bayIndex}`,
      bayIndex,
      pos: { x: LINE_X.agvLaneCenter, y: 0, z: z0 },
      yaw: 0,
      speed: 0,
      yielding: false,
      carryingChassisId: null,
      phase: "parked",
      phaseT: 0,
    },
    lead: { pos: { ...pad }, yaw: -Math.PI * 0.5, attention: "idle", bobPhase: bayIndex * 1.9, thoughtPulse: 0 },
    qaScanProgress: 0,
    qaState: emptyQa(),
    approvalGateAngle: 1.48,
    reworkActive: false,
    compilerProgress: 0,
    thoughtPreview: "",
    currentFile: "",
    liveTokensTotal: 0,
    tokenLineBuf: "",
    liveGateClosed: null,
  };
}

/** Split streamed text or code lines into compact, crisp physical token slabs. */
export function tokenChunksFromText(raw: string, maxChunkChars = 22): string[] {
  const out: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (trimmed.length <= maxChunkChars) {
      out.push(trimmed);
      continue;
    }
    const words = trimmed.split(/\s+/);
    let cur = "";
    for (const word of words) {
      const piece = word.length > maxChunkChars ? `${word.slice(0, maxChunkChars - 1)}…` : word;
      if (!cur) cur = piece;
      else if (cur.length + 1 + piece.length <= maxChunkChars) cur = `${cur} ${piece}`;
      else {
        out.push(cur);
        cur = piece;
      }
    }
    if (cur) out.push(cur);
  }
  return out;
}

function buildOrderDiffTokens(order: FactoryOrder): QueuedToken[] {
  const tokens: QueuedToken[] = [];
  const revs = order.changed.length > 0 ? order.changed : order.revision ? [order.revision] : [];
  for (const rev of revs.slice(0, 4)) {
    const shortPath = rev.path.split(/[\\/]/).slice(-2).join("/");
    tokens.push({ text: shortPath, kind: "file", filePath: rev.path });
    const diff = revisionDiff(rev);
    for (const line of diff.lines) {
      if (line.kind !== "add" && line.kind !== "del") continue;
      const text = line.text.trim();
      if (!text) continue;
      tokens.push({
        text: text.length > 22 ? `${text.slice(0, 21)}…` : text,
        kind: line.kind,
        filePath: rev.path,
      });
      if (tokens.length >= 18) return tokens;
    }
  }
  if (tokens.length === 0 && order.order?.text) {
    for (const chunk of tokenChunksFromText(order.order.text).slice(0, 6)) {
      tokens.push({ text: chunk, kind: "token", filePath: order.title || "order" });
    }
  }
  return tokens;
}

function computeQaFromOrder(order: FactoryOrder | null): Record<CheckKind, CheckGateState> {
  const qa = emptyQa();
  if (!order?.check) return qa;
  const current = order.check.current ?? order.check.revision >= order.revisions;
  qa[order.check.kind] = !current
    ? "stale"
    : order.check.passed === true
      ? "pass"
      : order.check.passed === false
        ? "fail"
        : "stale";
  return qa;
}

function activeStageFor(bay: InternalBay): StationId {
  const order = bay.order;
  if (!order) return "intake";
  if (order.state === "delivered") return "showcase";
  if (order.state === "question" || bay.liveGateClosed === true) return "approval";
  if (bay.reworkActive || bay.qaState.test === "fail" || bay.qaState.build === "fail") return "qa";
  if (bay.chassis.some((c) => c.stage === "qa_scan" || c.stage === "belt_qa")) return "qa";
  if (bay.chassis.some((c) => c.stage === "compiling" || c.stage === "belt_compiler")) return "compiler";
  if (bay.arm.phase !== "idle") return "assembly";
  if (bay.printer.laserActive || bay.printQueue.length > 0) return "printer";
  if (bay.drone.active) return "archive";
  return "intake";
}

export class FactorySimulation {
  private readonly bays: InternalBay[] = [];
  private readonly subAgents = new Map<string, SubAgentRobotState>();
  private readonly crane: CraneState = { x: LINE_X.showcaseCenter, z: 0, hoistY: 9.2, active: false, carryingSessionId: null };
  private time = 0;
  private timeScale = 1;
  private paused = false;
  private playerPos: Vec3 = { x: 0, y: 0, z: 14 };
  private totalTokensPrinted = 0;

  constructor() {
    for (let i = 0; i < BAY_COUNT; i += 1) this.bays.push(makeInitialBay(i));
  }

  setPlayerPosition(x: number, y: number, z: number): void {
    this.playerPos.x = x;
    this.playerPos.y = y;
    this.playerPos.z = z;
  }

  setTimeScale(scale: number): void {
    this.timeScale = Math.max(0.25, Math.min(4, scale));
  }

  setPaused(paused: boolean): void {
    this.paused = paused;
  }

  getBayOfSession(sessionId: string): number | null {
    const found = this.bays.find((b) => b.sessionId === sessionId);
    return found ? found.bayIndex : null;
  }

  /** Bind authoritative `FactoryOrder` list onto the 3 parallel production bays cleanly. */
  setOrders(orders: readonly FactoryOrder[]): void {
    const priority: Record<FactoryOrder["state"], number> = {
      working: 5,
      question: 4,
      failed: 3,
      delivered: 2,
      stopped: 1,
      idle: 0,
    };
    const sorted = [...orders].sort((a, b) => priority[b.state] - priority[a.state] || b.updated_ms - a.updated_ms);
    const chosen = sorted.slice(0, BAY_COUNT);
    const chosenIds = new Set(chosen.map((o) => o.session_id));

    // Free bays whose orders disappeared.
    for (const bay of this.bays) {
      if (bay.sessionId && !chosenIds.has(bay.sessionId)) this.resetBay(bay);
    }

    // Keep existing bay assignments sticky so orders never jump between bays.
    // Assign the hero Center Bay (1, Z=0) first, then North (0), then South (2).
    const bayOrder = [1, 0, 2];
    for (const order of chosen) {
      let bay = this.bays.find((b) => b.sessionId === order.session_id);
      if (!bay) {
        for (const bi of bayOrder) {
          if (this.bays[bi] && this.bays[bi].sessionId === null) {
            bay = this.bays[bi];
            break;
          }
        }
        if (!bay) continue;
        this.assignOrderToBay(bay, order);
      } else {
        this.syncOrderOnBay(bay, order);
      }
    }
  }

  /** Restart one order's physical manufacturing sequence from the very first printed token. */
  replayOrder(sessionId: string): boolean {
    const bay = this.bays.find((b) => b.sessionId === sessionId);
    if (!bay || !bay.order) return false;
    const order = bay.order;
    this.resetBay(bay);
    this.assignOrderToBay(bay, order);
    return true;
  }

  /** Ingest one real-time WebSocket telemetry event (`WS /api/agent-chat/factory/stream`). */
  ingestLiveEvent(ev: LiveFactoryEvent): void {
    const bay = this.bays.find((b) => b.sessionId === ev.session_id);
    if (!bay) return;

    switch (ev.kind) {
      case "token": {
        bay.liveTokensTotal += Math.max(1, ev.text.split(/\s+/).filter(Boolean).length);
        bay.tokenLineBuf += ev.text;
        if (bay.tokenLineBuf.includes("\n") || bay.tokenLineBuf.length >= 18) {
          const chunks = tokenChunksFromText(bay.tokenLineBuf, 22);
          bay.tokenLineBuf = "";
          for (const text of chunks) {
            this.enqueueToken(bay, { text, kind: "token", filePath: bay.currentFile || "stream" });
          }
        }
        break;
      }
      case "thought": {
        bay.lead.thoughtPulse = 1.0;
        if (ev.text.trim()) bay.thoughtPreview = ev.text.trim().slice(-90);
        break;
      }
      case "usage": {
        if (ev.output_tokens > bay.liveTokensTotal) bay.liveTokensTotal = ev.output_tokens;
        break;
      }
      case "tool_start": {
        if (ev.category === "read") {
          this.dispatchScoutDrone(bay, ev.path || ev.tool);
        } else if (ev.category === "edit") {
          bay.currentFile = ev.path || bay.currentFile;
          if (ev.path) {
            const label = ev.path.split(/[\\/]/).slice(-2).join("/");
            this.enqueueToken(bay, { text: label, kind: "file", filePath: ev.path });
          }
          for (const line of ev.lines ?? []) {
            this.enqueueToken(bay, {
              text: line.text.slice(0, 22),
              kind: line.op,
              filePath: ev.path || bay.currentFile,
            });
          }
          this.ensureAssemblyChassis(bay, ev.path || bay.currentFile || "module.ts");
        } else if (ev.category === "check") {
          this.promoteChassisToTesting(bay, ev.check_type || "test");
        }
        break;
      }
      case "tool_done": {
        if (ev.is_error) {
          bay.reworkActive = true;
          bay.lead.attention = "alert";
        }
        break;
      }
      case "subagent": {
        this.handleSubAgentEvent(bay, ev);
        break;
      }
      case "gate": {
        bay.liveGateClosed = !ev.open;
        if (!ev.open) bay.lead.attention = "approval";
        break;
      }
      case "turn": {
        if (ev.phase === "finished" && ev.status === "done") {
          bay.liveGateClosed = false;
          this.promoteChassisToDelivery(bay);
        }
        break;
      }
    }
  }

  /** Advance the entire physical Gigafactory simulation by `rawDt` seconds. */
  step(rawDt: number): void {
    if (this.paused) return;
    const dt = Math.min(0.05, Math.max(0, rawDt)) * this.timeScale;
    if (dt <= 0) return;
    this.time += dt;

    for (const bay of this.bays) this.stepBay(bay, dt);
    stepSubAgents(this.subAgents, dt);
    stepCrane(this.crane, this.bays, dt, this.time);
  }

  /** Dynamic obstacle cylinders for moving AGVs and deployed sub-agents (for player collision). */
  getDynamicObstacles(): { id: string; x: number; z: number; radius: number; maxY: number }[] {
    const out: { id: string; x: number; z: number; radius: number; maxY: number }[] = [];
    for (const bay of this.bays) {
      if (bay.sessionId !== null || bay.agv.phase !== "parked") {
        out.push({ id: bay.agv.id, x: bay.agv.pos.x, z: bay.agv.pos.z, radius: 0.72, maxY: 0.85 });
      }
      if (bay.sessionId !== null) {
        out.push({
          id: `lead-bay-${bay.bayIndex}`,
          x: bay.lead.pos.x,
          z: bay.lead.pos.z,
          radius: 0.48,
          maxY: 1.7,
        });
      }
    }
    for (const sub of this.subAgents.values()) {
      if (sub.phase !== "docked") {
        out.push({ id: sub.id, x: sub.pos.x, z: sub.pos.z, radius: 0.52, maxY: 1.55 });
      }
    }
    return out;
  }

  snapshot(): FactorySimSnapshot {
    return {
      time: this.time,
      timeScale: this.timeScale,
      paused: this.paused,
      lines: this.bays.map((b) => this.baySnapshot(b)),
      subAgents: Array.from(this.subAgents.values()),
      crane: { ...this.crane },
      totalTokensPrinted: this.totalTokensPrinted,
      activeOrderCount: this.bays.filter((b) => b.sessionId !== null).length,
    };
  }

  // ------------------------------------------------------------------ internals

  private resetBay(bay: InternalBay): void {
    const fresh = makeInitialBay(bay.bayIndex);
    Object.assign(bay, fresh);
  }

  private assignOrderToBay(bay: InternalBay, order: FactoryOrder): void {
    bay.sessionId = order.session_id;
    bay.order = order;
    bay.hue = Math.round(hashUnit(order.session_id) * 360);
    bay.currentFile = order.revision?.path ?? order.changed[0]?.path ?? order.title;
    bay.qaState = computeQaFromOrder(order);
    bay.reworkActive = order.check?.passed === false;

    for (const rev of order.changed) bay.seenRevisionIds.add(rev.id);
    if (order.revision) bay.seenRevisionIds.add(order.revision.id);

    // Seed real diff/order tokens into the CNC Laser Token Printer so the line immediately builds real work!
    for (const tok of buildOrderDiffTokens(order)) this.enqueueToken(bay, tok);
    if (bay.currentFile) {
      this.dispatchScoutDrone(bay, bay.currentFile);
      this.ensureAssemblyChassis(bay, bay.currentFile);
    }
    if (order.state === "delivered") {
      this.ensureDeliveredChassis(bay, bay.currentFile || order.title);
    }
  }

  private syncOrderOnBay(bay: InternalBay, order: FactoryOrder): void {
    const prevState = bay.order?.state;
    bay.order = order;
    bay.qaState = computeQaFromOrder(order);
    bay.reworkActive = order.check?.passed === false;
    if (order.state === "question") bay.liveGateClosed = true;
    else if (prevState === "question") bay.liveGateClosed = false;

    // Enqueue any newly recorded revisions' real diff lines!
    for (const rev of order.changed) {
      if (bay.seenRevisionIds.has(rev.id)) continue;
      bay.seenRevisionIds.add(rev.id);
      bay.currentFile = rev.path;
      const label = rev.path.split(/[\\/]/).slice(-2).join("/");
      this.enqueueToken(bay, { text: label, kind: "file", filePath: rev.path });
      for (const line of revisionDiff(rev).lines) {
        if (line.kind !== "add" && line.kind !== "del") continue;
        const text = line.text.trim();
        if (text) this.enqueueToken(bay, { text: text.slice(0, 22), kind: line.kind, filePath: rev.path });
      }
      this.ensureAssemblyChassis(bay, rev.path);
    }

    if (order.state === "delivered" && prevState !== "delivered") {
      this.promoteChassisToDelivery(bay);
    }
  }

  private enqueueToken(bay: InternalBay, token: QueuedToken): void {
    if (bay.printQueue.length >= MAX_PRINT_QUEUE) bay.printQueue.shift();
    bay.printQueue.push(token);
  }

  private dispatchScoutDrone(bay: InternalBay, filePath: string): void {
    bay.drone.carryingFile = filePath.split(/[\\/]/).slice(-1)[0] || filePath;
    bay.droneTargetRackY = 1.6 + hashUnit(filePath) * 2.4;
    if (bay.drone.phase === "docked" || bay.drone.phase === "return") {
      bay.drone.active = true;
      bay.drone.phase = "to_rack";
      bay.drone.phaseT = 0;
    }
  }

  private ensureAssemblyChassis(bay: InternalBay, filePath: string): FileChassis {
    const existing = bay.chassis.find((c) => c.stage === "assembly");
    if (existing) return existing;
    const z0 = BAY_ZS[bay.bayIndex] ?? 0;
    const created: FileChassis = {
      id: `ch-${bay.bayIndex}-${++bay.chassisSeq}`,
      sessionId: bay.sessionId ?? "",
      bayIndex: bay.bayIndex,
      filePath,
      assembledCount: 0,
      stage: "assembly",
      distanceM: 0,
      passed: null,
      pos: { x: LINE_X.assemblyCenter, y: BELT_DECK_Y + 0.06, z: z0 },
    };
    bay.chassis.push(created);
    return created;
  }

  private ensureDeliveredChassis(bay: InternalBay, filePath: string): void {
    if (bay.chassis.some((c) => c.stage === "showcase")) return;
    const z0 = BAY_ZS[bay.bayIndex] ?? 0;
    bay.chassis.push({
      id: `ch-${bay.bayIndex}-${++bay.chassisSeq}`,
      sessionId: bay.sessionId ?? "",
      bayIndex: bay.bayIndex,
      filePath,
      assembledCount: 8,
      stage: "showcase",
      distanceM: 0,
      passed: true,
      pos: { x: LINE_X.showcaseCenter, y: 1.25, z: z0 },
    });
  }

  private promoteChassisToTesting(bay: InternalBay, _checkType: string): void {
    const ch = bay.chassis.find((c) => c.stage === "assembly");
    if (ch) {
      ch.stage = "belt_compiler";
      ch.distanceM = 0;
    }
  }

  private promoteChassisToDelivery(bay: InternalBay): void {
    const inFlight = bay.chassis.find(
      (c) => c.stage !== "showcase" && c.stage !== "agv",
    );
    if (inFlight) {
      inFlight.stage = "belt_compiler";
      inFlight.passed = true;
    } else if (bay.currentFile) {
      this.ensureDeliveredChassis(bay, bay.currentFile);
    }
  }

  private handleSubAgentEvent(
    bay: InternalBay,
    ev: Extract<LiveFactoryEvent, { kind: "subagent" }>,
  ): void {
    const key = `${ev.session_id}:${ev.agent_id}`;
    const existing = this.subAgents.get(key);
    if (ev.phase === "finished") {
      if (existing) {
        existing.phase = "returning";
        existing.phaseT = 0;
        existing.active = false;
      }
      return;
    }
    if (existing) {
      existing.active = true;
      return;
    }
    const usedSlots = new Set(Array.from(this.subAgents.values()).map((s) => s.baySlot));
    let slot = 0;
    while (usedSlots.has(slot) && slot < SUBAGENT_BAY_COUNT - 1) slot += 1;
    const dockX = SUBAGENT_BAY_XS[slot % SUBAGENT_BAY_COUNT];
    this.subAgents.set(key, {
      id: key,
      baySlot: slot % SUBAGENT_BAY_COUNT,
      sessionId: ev.session_id,
      targetBayIndex: bay.bayIndex,
      description: ev.description || ev.agent_type || "Sub-Agent",
      agentType: ev.agent_type || "worker",
      pos: { x: dockX, y: 0, z: SUBAGENT_BAY_Z },
      yaw: Math.PI * 0.5,
      doorOpen: 0,
      active: true,
      phase: "deploying",
      phaseT: 0,
    });
  }

  private stepBay(bay: InternalBay, dt: number): void {
    const z0 = BAY_ZS[bay.bayIndex] ?? 0;

    // 1. Update CNC Laser Token Printer
    this.stepPrinter(bay, dt, z0);

    // 2. Advance Belt 1 (Printer -> Assembly Pick Sensor) with strict zero-overlap backpressure
    const beltSlabs = bay.slabs.filter((s) => s.stage === "belt");
    const scrolled1 = stepConveyorBelt(beltSlabs, dt, {
      lengthM: BELT1_LENGTH,
      speedMS: BELT1_SPEED,
      stopAtM: PICK_SENSOR_M,
    });
    bay.belt1OffsetM += scrolled1;

    for (const slab of beltSlabs) {
      slab.pos.x = LINE_X.belt1Start + slab.distanceM;
      slab.pos.y = BELT_DECK_Y + SLAB_HEIGHT * 0.5;
      slab.pos.z = z0;
      slab.heat = Math.max(0, slab.heat - dt * 0.28);
    }

    // 3. Step 6-Axis IK Robotic Assembly Arm (exact pick -> lift -> place -> weld cycle!)
    this.stepAssemblerArm(bay, dt, z0, beltSlabs);

    // 4. Step downstream File Chassis (Belt 2 -> Compiler -> Belt 3 -> QA -> Rework -> Gate -> AGV)
    stepDownstreamChassis(bay, dt, z0);

    // 5. Step Repo Scout Drone, Autonomous Yielding AGV, Approval Gate & Lead Architect Robot
    stepScoutDrone(bay, dt, z0, this.time);
    stepAgv(bay, dt, z0, this.playerPos, this.crane);
    stepGateAndLead(bay, dt, z0);
  }

  private stepPrinter(bay: InternalBay, dt: number, z0: number): void {
    bay.printCooldown = Math.max(0, bay.printCooldown - dt);
    const cutoff = this.time - 4.0;
    while (bay.recentPrintTimestamps.length > 0 && bay.recentPrintTimestamps[0] < cutoff) {
      bay.recentPrintTimestamps.shift();
    }
    bay.printer.tokensPerSec = bay.recentPrintTimestamps.length / 4.0;

    const beltSlabs = bay.slabs.filter((s) => s.stage === "belt");
    const canPrint =
      bay.printQueue.length > 0 &&
      bay.printCooldown <= 0 &&
      beltSlabs.length < MAX_BELT_SLABS &&
      canSpawnOnBelt(beltSlabs, SLAB_LENGTH);

    if (canPrint) {
      const next = bay.printQueue.shift()!;
      const spawnDist = SLAB_LENGTH * 0.5 + 0.08;
      const slab: TokenSlab = {
        id: `slab-${bay.bayIndex}-${++bay.slabSeq}`,
        sessionId: bay.sessionId ?? "",
        bayIndex: bay.bayIndex,
        text: next.text,
        kind: next.kind,
        filePath: next.filePath,
        distanceM: spawnDist,
        lengthM: SLAB_LENGTH,
        heat: 1.0,
        stage: "belt",
        pos: { x: LINE_X.belt1Start + spawnDist, y: BELT_DECK_Y + SLAB_HEIGHT * 0.5, z: z0 },
        slotIndex: 0,
      };
      bay.slabs.push(slab);
      bay.printer.laserActive = true;
      bay.printer.laserHeat = 1.0;
      bay.printer.activeTokenText = next.text;
      bay.printer.tokensPrinted += 1;
      bay.recentPrintTimestamps.push(this.time);
      this.totalTokensPrinted += 1;
      bay.printCooldown = PRINT_INTERVAL_S;
    } else if (bay.printQueue.length > 0) {
      // CNC head sweeps rapidly while preparing the next etched token.
      bay.printer.laserActive = true;
      bay.printer.laserHeat = Math.min(1, bay.printer.laserHeat + dt * 2.5);
    } else {
      bay.printer.laserActive = false;
      bay.printer.laserHeat = Math.max(0, bay.printer.laserHeat - dt * 1.8);
    }

    if (bay.printer.laserActive) {
      bay.printer.x = Math.sin(this.time * 14.0 + bay.bayIndex) * 0.72;
      bay.printer.z = Math.cos(this.time * 9.5 + bay.bayIndex) * 0.42;
    } else {
      bay.printer.x *= Math.exp(-dt * 5);
      bay.printer.z *= Math.exp(-dt * 5);
    }
  }

  private stepAssemblerArm(bay: InternalBay, dt: number, z0: number, beltSlabs: TokenSlab[]): void {
    const arm = bay.arm;
    const idlePos = makeIdleArmTarget(bay.bayIndex);

    if (arm.phase === "idle") {
      arm.welding = false;
      arm.gripperClosed = false;
      arm.holdingSlabId = null;
      // Check if a printed Token Slab has arrived at the optical pick sensor.
      const readySlab = beltSlabs.find((s) => s.distanceM >= PICK_SENSOR_M - 0.12);
      if (readySlab) {
        arm.holdingSlabId = readySlab.id;
        readySlab.stage = "picked";
        bay.armPickStart = { x: readySlab.pos.x, y: readySlab.pos.y + 0.04, z: z0 };
        bay.armPlaceTarget = assemblySlotWorld(bay.bayIndex, bay.nextSlot);
        arm.phase = "reach_pick";
        arm.phaseT = 0;
      } else {
        arm.target.x += (idlePos.x - arm.target.x) * Math.min(1, dt * 4);
        arm.target.y += (idlePos.y - arm.target.y) * Math.min(1, dt * 4);
        arm.target.z += (idlePos.z - arm.target.z) * Math.min(1, dt * 4);
      }
      return;
    }

    const held = bay.slabs.find((s) => s.id === arm.holdingSlabId) ?? null;

    if (arm.phase === "reach_pick") {
      arm.phaseT += dt / 0.34;
      arm.target = arcLerp(idlePos, bay.armPickStart, arm.phaseT, 0.22);
      if (arm.phaseT >= 1) {
        arm.gripperClosed = true;
        arm.phase = "lift";
        arm.phaseT = 0;
      }
      return;
    }

    if (arm.phase === "lift") {
      arm.phaseT += dt / 0.52;
      arm.target = arcLerp(bay.armPickStart, bay.armPlaceTarget, arm.phaseT, 0.62);
      if (held) {
        held.pos.x = arm.target.x;
        held.pos.y = arm.target.y - 0.04;
        held.pos.z = arm.target.z;
      }
      if (arm.phaseT >= 1) {
        arm.phase = "weld";
        arm.phaseT = 0;
        arm.welding = true;
      }
      return;
    }

    if (arm.phase === "weld") {
      arm.phaseT += dt / 0.42;
      arm.welding = true;
      arm.target = {
        x: bay.armPlaceTarget.x + Math.sin(arm.phaseT * Math.PI * 4) * 0.08,
        y: bay.armPlaceTarget.y + 0.03,
        z: bay.armPlaceTarget.z,
      };
      if (held) {
        held.pos = { ...bay.armPlaceTarget };
        held.heat = 0.85;
      }
      if (arm.phaseT >= 1) {
        arm.welding = false;
        arm.gripperClosed = false;
        if (held) {
          held.stage = "assembled";
          held.slotIndex = bay.nextSlot % MAX_ASSEMBLED_SLABS;
          // Keep at most 12 mounted slabs on the current File PCB.
          const assembled = bay.slabs.filter((s) => s.stage === "assembled");
          if (assembled.length > MAX_ASSEMBLED_SLABS) {
            const oldest = assembled[0];
            const idx = bay.slabs.indexOf(oldest);
            if (idx >= 0) bay.slabs.splice(idx, 1);
          }
        }
        bay.nextSlot += 1;
        const ch = this.ensureAssemblyChassis(bay, held?.filePath ?? bay.currentFile ?? "module.ts");
        ch.assembledCount += 1;
        // Once 3+ slabs are welded onto the board (or queue empty), send the File PCB downstream!
        if (ch.assembledCount >= 3 || (bay.printQueue.length === 0 && beltSlabs.length === 0)) {
          ch.stage = "belt_compiler";
          ch.distanceM = 0;
        }
        arm.holdingSlabId = null;
        arm.phase = "return";
        arm.phaseT = 0;
      }
      return;
    }

    if (arm.phase === "return") {
      arm.phaseT += dt / 0.30;
      arm.target = arcLerp(bay.armPlaceTarget, idlePos, arm.phaseT, 0.35);
      if (arm.phaseT >= 1) {
        arm.phase = "idle";
        arm.phaseT = 0;
      }
    }
  }

  private baySnapshot(bay: InternalBay): ProductionLineState {
    return {
      bayIndex: bay.bayIndex,
      sessionId: bay.sessionId,
      order: bay.order,
      hue: bay.hue,
      activeStage: activeStageFor(bay),
      printer: { ...bay.printer },
      arm: { ...bay.arm, target: { ...bay.arm.target } },
      drone: { ...bay.drone, pos: { ...bay.drone.pos } },
      agv: { ...bay.agv, pos: { ...bay.agv.pos } },
      lead: { ...bay.lead, pos: { ...bay.lead.pos } },
      qaScanProgress: bay.qaScanProgress,
      qaState: { ...bay.qaState },
      approvalGateAngle: bay.approvalGateAngle,
      reworkActive: bay.reworkActive,
      compilerProgress: bay.compilerProgress,
      delivered: bay.order?.state === "delivered" || bay.chassis.some((c) => c.stage === "showcase"),
      activeSlabs: bay.slabs,
      chassis: bay.chassis,
      belt1OffsetM: bay.belt1OffsetM,
      belt2OffsetM: bay.belt2OffsetM,
      belt3OffsetM: bay.belt3OffsetM,
      thoughtPreview: bay.thoughtPreview,
      currentFile: bay.currentFile,
      liveTokensTotal: bay.liveTokensTotal,
    };
  }
}
