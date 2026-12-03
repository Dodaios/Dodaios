import {
  DISTRICTS,
  DISTRICT_ORDER,
  STRATA,
  type AgentExpression,
  type CampusSimState,
  type DistrictId,
  type SimAgent,
  type SimDistrictActivity,
  type Vec3,
} from "./contracts";
import type { FactoryOrder } from "../data/orders";
import {
  CampusSwarmController,
  TWO_PI,
  cloneVec3,
  normalizePositiveAngle,
  swarmPodPosition,
  wrapAngle,
} from "./simSwarm";

export { swarmPodPosition };

/**
 * Pure, deterministic headless simulation engine for the Dodaios Agent Factory
 * 2.0 Campus. Contains zero Three.js imports so Vitest unit tests can step
 * thousands of frames instantaneously in Node.
 */

const NEXUS_RING_RADIUS = 11.0;
const AGENT_WALK_SPEED = 9.0; // metres per second
const AGENT_WALK_PHASE_RATE = 8.5; // radians per second
const AGENT_YAW_TURN_RATE = 10.0; // radians per second
const MAX_SUBSTEP_DT = 0.1;
const MAX_TOTAL_DT = 60.0;

interface AgentInternal {
  data: SimAgent;
  waypoints: Vec3[];
  waypointIndex: number;
  restYaw: number;
  lastOrderState: FactoryOrder["state"];
}

/** Deterministic FNV-1a unit hash in [0, 1) matching factory HUD colors. */
export function hashUnit(text: string): number {
  let value = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index);
    value = Math.imul(value, 16777619);
  }
  return ((value >>> 0) % 100_000) / 100_000;
}

function lerpAngle(current: number, target: number, alpha: number): number {
  const clamped = alpha < 0 ? 0 : alpha > 1 ? 1 : alpha;
  return wrapAngle(current + wrapAngle(target - current) * clamped);
}

function dist3(a: Vec3, b: Vec3): number {
  return Math.hypot(b.x - a.x, b.y - a.y, b.z - a.z);
}

/**
 * Deterministic mapping from a real `FactoryOrder` to its destination campus
 * district and visual robot expression.
 */
export function resolveOrderRouting(order: FactoryOrder): {
  district: DistrictId;
  expression: AgentExpression;
  needsApproval: boolean;
} {
  if (order.question !== null || order.state === "question") {
    return {
      district: "dock",
      expression: "question",
      needsApproval: true,
    };
  }
  switch (order.state) {
    case "delivered":
      return {
        district: "dock",
        expression: "happy",
        needsApproval: false,
      };
    case "failed":
      return {
        district: "foundry",
        expression: "alert",
        needsApproval: false,
      };
    case "working": {
      if (order.check !== null && order.check.revision === order.revisions) {
        return {
          district: "arena",
          expression: order.check.passed === false ? "alert" : "focus",
          needsApproval: false,
        };
      }
      if (order.revisions > 0 || order.files > 0) {
        return {
          district: "foundry",
          expression: "focus",
          needsApproval: false,
        };
      }
      return {
        district: "studio",
        expression: "focus",
        needsApproval: false,
      };
    }
    case "idle":
    case "stopped":
      return {
        district: "spire",
        expression: "idle",
        needsApproval: false,
      };
  }
}

/**
 * Computes a unique, non-overlapping work slot inside a district for up to 12+
 * simultaneous orders, along with the natural resting yaw facing the centerpiece.
 */
export function districtWorkSlot(
  district: DistrictId,
  slotIndex: number,
  needsApproval = false,
): { pos: Vec3; yaw: number } {
  const spec = DISTRICTS[district];
  const idx = Math.max(0, Math.floor(slotIndex));

  if (district === "spire") {
    const ring = idx < 6 ? 0 : idx < 12 ? 1 : 2;
    const radius = ring === 0 ? 8.0 : ring === 1 ? 11.2 : 12.2;
    const angle =
      ring < 2
        ? ((idx % 6) * TWO_PI) / 6 + (ring === 1 ? Math.PI / 6 : 0)
        : (idx * 2.399963229728653) % TWO_PI;
    const pos: Vec3 = {
      x: spec.center.x + Math.cos(angle) * radius,
      y: spec.deckY,
      z: spec.center.z + Math.sin(angle) * radius,
    };
    const yaw = Math.atan2(pos.x - spec.center.x, pos.z - spec.center.z);
    return { pos, yaw };
  }

  if (district === "dock") {
    const beaconAngle = Math.atan2(
      spec.dockPoint.z - spec.center.z,
      spec.dockPoint.x - spec.center.x,
    );
    const baseAngle = needsApproval ? beaconAngle : beaconAngle + Math.PI;
    const ring = idx < 6 ? 0 : 1;
    const localIdx = idx % 6;
    const radius = ring === 0 ? 6.2 : 10.4;
    const step = ring === 0 ? 0.42 : 0.36;
    const angle = baseAngle + (localIdx - 2.5) * step;
    const pos: Vec3 = {
      x: spec.center.x + Math.cos(angle) * radius,
      y: spec.deckY,
      z: spec.center.z + Math.sin(angle) * radius,
    };
    const lookTarget = needsApproval ? spec.dockPoint : spec.center;
    const yaw = Math.atan2(lookTarget.x - pos.x, lookTarget.z - pos.z);
    return { pos, yaw };
  }

  const ring = idx < 6 ? 0 : idx < 12 ? 1 : 2;
  const radius =
    ring === 0 ? 5.4 : ring === 1 ? 9.2 : Math.min(spec.radius - 1.5, 11.2);
  const angle =
    ring < 2
      ? ((idx % 6) * TWO_PI) / 6 + (ring === 1 ? Math.PI / 6 : 0)
      : (idx * 2.399963229728653) % TWO_PI;
  const pos: Vec3 = {
    x: spec.center.x + Math.cos(angle) * radius,
    y: spec.deckY,
    z: spec.center.z + Math.sin(angle) * radius,
  };
  const yaw = Math.atan2(spec.center.x - pos.x, spec.center.z - pos.z);
  return { pos, yaw };
}

/**
 * Builds a clean two-segment path between districts that curves around the
 * central Nexus Plaza ring (radius 11m) so agents never walk through the Spire core.
 */
function buildAgentWaypoints(
  start: Vec3,
  fromDistrict: DistrictId,
  targetDistrict: DistrictId,
  destination: Vec3,
): Vec3[] {
  const points: Vec3[] = [];
  const pushPoint = (p: Vec3) => {
    const prev = points.length > 0 ? points[points.length - 1] : start;
    if (dist3(prev, p) > 0.15) {
      points.push(cloneVec3(p));
    }
  };

  if (fromDistrict === targetDistrict) {
    if (targetDistrict === "spire") {
      // Curve around the Spire core when relocating between plaza slots.
      const startAngle = Math.atan2(start.z, start.x);
      const endAngle = Math.atan2(destination.z, destination.x);
      const delta = wrapAngle(endAngle - startAngle);
      const arcSteps = Math.max(1, Math.ceil(Math.abs(delta) / (Math.PI / 10)));
      const startR = Math.max(8.0, Math.hypot(start.x, start.z));
      const endR = Math.max(8.0, Math.hypot(destination.x, destination.z));
      for (let step = 1; step < arcSteps; step += 1) {
        const t = step / arcSteps;
        const a = startAngle + delta * t;
        const r = startR + (endR - startR) * t;
        pushPoint({ x: Math.cos(a) * r, y: DISTRICTS.spire.deckY, z: Math.sin(a) * r });
      }
    }
    pushPoint(destination);
    return points;
  }

  // Segment 1: Leave origin district via its dock point if still inside it.
  const insideOrigin =
    fromDistrict !== "spire" &&
    Math.hypot(
      start.x - DISTRICTS[fromDistrict].center.x,
      start.z - DISTRICTS[fromDistrict].center.z,
    ) <=
      DISTRICTS[fromDistrict].radius + 1.0;

  if (insideOrigin) {
    pushPoint(DISTRICTS[fromDistrict].dockPoint);
  }

  // Nexus Plaza curved ring transition at radius 11.0m.
  const startRef = insideOrigin ? DISTRICTS[fromDistrict].dockPoint : start;
  const endRef = targetDistrict === "spire" ? destination : DISTRICTS[targetDistrict].dockPoint;
  const startAngle =
    Math.hypot(startRef.x, startRef.z) > 1e-4 ? Math.atan2(startRef.z, startRef.x) : 0;
  const endAngle = Math.hypot(endRef.x, endRef.z) > 1e-4 ? Math.atan2(endRef.z, endRef.x) : 0;
  const delta = wrapAngle(endAngle - startAngle);

  const ringEntry: Vec3 = {
    x: Math.cos(startAngle) * NEXUS_RING_RADIUS,
    y: STRATA.plazaWalkY,
    z: Math.sin(startAngle) * NEXUS_RING_RADIUS,
  };
  pushPoint(ringEntry);

  const arcSteps = Math.max(1, Math.ceil(Math.abs(delta) / (Math.PI / 12)));
  for (let step = 1; step <= arcSteps; step += 1) {
    const t = step / arcSteps;
    const angle = startAngle + delta * t;
    pushPoint({
      x: Math.cos(angle) * NEXUS_RING_RADIUS,
      y: STRATA.plazaWalkY,
      z: Math.sin(angle) * NEXUS_RING_RADIUS,
    });
  }

  // Segment 2: Enter target district via its dock point and proceed to work slot.
  if (targetDistrict !== "spire") {
    pushPoint(DISTRICTS[targetDistrict].dockPoint);
  }
  pushPoint(destination);
  return points;
}

export class CampusSimulation {
  private simTime = 0;
  private orders: readonly FactoryOrder[] = [];
  private agents = new Map<string, AgentInternal>();
  private agentOrder: string[] = [];
  private swarm = new CampusSwarmController();
  private cachedState: CampusSimState;

  constructor() {
    this.swarm.assignDrones(this.orders, this.simTime, (order) =>
      this.resolveAgentTargetDistrict(order),
    );
    this.cachedState = this.buildSnapshot();
  }

  /** Replaces the active order snapshot from the backend and updates routing. */
  setOrders(orders: readonly FactoryOrder[]): void {
    this.orders = orders;
    const incomingIds = new Set<string>();
    const desiredRouting = new Map<
      string,
      { order: FactoryOrder; district: DistrictId; expression: AgentExpression; needsApproval: boolean }
    >();

    for (const order of orders) {
      incomingIds.add(order.session_id);
      const routing = resolveOrderRouting(order);
      desiredRouting.set(order.session_id, {
        order,
        ...routing,
      });
    }

    // Remove agents whose orders disappeared.
    for (const sessionId of Array.from(this.agents.keys())) {
      if (!incomingIds.has(sessionId)) {
        this.agents.delete(sessionId);
      }
    }

    // Track occupied slots per (district, approvalGroup) so stable agents keep their slots.
    const usedSlots = new Map<string, Set<number>>();
    const slotKey = (district: DistrictId, needsApproval: boolean) =>
      district === "dock" ? `dock:${needsApproval ? "ask" : "rel"}` : district;

    const reserveSlot = (district: DistrictId, needsApproval: boolean, slotIndex: number) => {
      const key = slotKey(district, needsApproval);
      let set = usedSlots.get(key);
      if (!set) {
        set = new Set<number>();
        usedSlots.set(key, set);
      }
      set.add(slotIndex);
    };

    const allocateSlot = (district: DistrictId, needsApproval: boolean): number => {
      const key = slotKey(district, needsApproval);
      let set = usedSlots.get(key);
      if (!set) {
        set = new Set<number>();
        usedSlots.set(key, set);
      }
      let idx = 0;
      while (set.has(idx)) {
        idx += 1;
      }
      set.add(idx);
      return idx;
    };

    // First pass: keep slot indices for existing agents staying in the same district/group.
    for (const [sessionId, entry] of desiredRouting) {
      const existing = this.agents.get(sessionId);
      if (
        existing &&
        existing.data.targetDistrict === entry.district &&
        (entry.district !== "dock" || existing.data.needsApproval === entry.needsApproval)
      ) {
        reserveSlot(entry.district, entry.needsApproval, existing.data.slotIndex);
      }
    }

    // Second pass: create or update agents in deterministic order sequence.
    this.agentOrder = [];
    for (const order of orders) {
      const entry = desiredRouting.get(order.session_id);
      if (!entry) continue;
      this.agentOrder.push(order.session_id);

      const hue = hashUnit(order.session_id);
      const hasArtifacts = order.artifacts.length > 0;
      const bySubagent = order.revision?.by_subagent === true;

      // Trigger ascending cargo drone liftoff for newly delivered orders.
      if (order.state === "delivered") {
        this.swarm.maybeLaunchRelease(order, hue);
      }

      const existing = this.agents.get(order.session_id);
      if (!existing) {
        const slotIndex = allocateSlot(entry.district, entry.needsApproval);
        const slot = districtWorkSlot(entry.district, slotIndex, entry.needsApproval);
        if (order.state === "failed") {
          this.swarm.triggerQaFailFlash();
        }
        const simAgent: SimAgent = {
          sessionId: order.session_id,
          code: order.code,
          title: order.title,
          agent: order.agent,
          agentLabel: order.agent_label || order.agent,
          hue,
          state: order.state,
          district: entry.district,
          targetDistrict: entry.district,
          pos: cloneVec3(slot.pos),
          yaw: slot.yaw,
          moving: false,
          walkPhase: 0,
          expression: entry.expression,
          revisions: order.revisions,
          files: order.files,
          hasArtifacts,
          needsApproval: entry.needsApproval,
          bySubagent,
          slotIndex,
        };
        this.agents.set(order.session_id, {
          data: simAgent,
          waypoints: [],
          waypointIndex: 0,
          restYaw: slot.yaw,
          lastOrderState: order.state,
        });
        continue;
      }

      if (order.state === "failed" && existing.lastOrderState !== "failed") {
        this.swarm.triggerQaFailFlash();
      }

      const sameGroup =
        existing.data.targetDistrict === entry.district &&
        (entry.district !== "dock" || existing.data.needsApproval === entry.needsApproval);

      existing.data.code = order.code;
      existing.data.title = order.title;
      existing.data.agent = order.agent;
      existing.data.agentLabel = order.agent_label || order.agent;
      existing.data.hue = hue;
      existing.data.state = order.state;
      existing.data.expression = entry.expression;
      existing.data.revisions = order.revisions;
      existing.data.files = order.files;
      existing.data.hasArtifacts = hasArtifacts;
      existing.data.needsApproval = entry.needsApproval;
      existing.data.bySubagent = bySubagent;
      existing.lastOrderState = order.state;

      if (!sameGroup) {
        const fromDistrict = existing.data.district;
        const slotIndex = allocateSlot(entry.district, entry.needsApproval);
        const slot = districtWorkSlot(entry.district, slotIndex, entry.needsApproval);
        existing.data.slotIndex = slotIndex;
        existing.data.targetDistrict = entry.district;
        existing.restYaw = slot.yaw;
        existing.waypoints = buildAgentWaypoints(
          existing.data.pos,
          fromDistrict,
          entry.district,
          slot.pos,
        );
        existing.waypointIndex = 0;
        existing.data.moving = existing.waypoints.length > 0;
      }
    }

    this.swarm.assignDrones(this.orders, this.simTime, (order) =>
      this.resolveAgentTargetDistrict(order),
    );
    this.cachedState = this.buildSnapshot();
  }

  /**
   * Advances the deterministic campus simulation by `dt` seconds.
   * When `still === true`, ambient motions pause and agents settle immediately.
   */
  step(dt: number, still: boolean): CampusSimState {
    if (still) {
      this.settleForStillMode();
      this.cachedState = this.buildSnapshot();
      return this.cachedState;
    }

    if (!Number.isFinite(dt) || dt <= 0) {
      return this.cachedState;
    }

    let remaining = Math.min(dt, MAX_TOTAL_DT);
    while (remaining > 0) {
      const subDt = remaining > MAX_SUBSTEP_DT ? MAX_SUBSTEP_DT : remaining;
      this.stepSub(subDt);
      remaining -= subDt;
    }

    this.cachedState = this.buildSnapshot();
    return this.cachedState;
  }

  /** Returns the latest simulation snapshot. */
  state(): CampusSimState {
    return this.cachedState;
  }

  /** Returns the assigned campus district for a session, or `null` if unknown. */
  districtOf(sessionId: string): DistrictId | null {
    const entry = this.agents.get(sessionId);
    return entry ? entry.data.targetDistrict : null;
  }

  /** Returns the current world position of an agent, or `null` if unknown. */
  agentPosition(sessionId: string): Vec3 | null {
    const entry = this.agents.get(sessionId);
    return entry ? cloneVec3(entry.data.pos) : null;
  }

  private resolveAgentTargetDistrict(order: FactoryOrder): DistrictId {
    const agent = this.agents.get(order.session_id);
    return agent ? agent.data.targetDistrict : resolveOrderRouting(order).district;
  }

  private settleForStillMode(): void {
    for (const agent of this.agents.values()) {
      if (agent.waypoints.length > 0) {
        const dest = agent.waypoints[agent.waypoints.length - 1];
        agent.data.pos = cloneVec3(dest);
        agent.waypoints = [];
        agent.waypointIndex = 0;
      }
      agent.data.district = agent.data.targetDistrict;
      agent.data.yaw = agent.restYaw;
      agent.data.moving = false;
    }
    this.swarm.settleForStillMode();
  }

  private stepSub(dt: number): void {
    this.simTime += dt;

    // 1. Advance walking agents along their Nexus-curved paths.
    this.stepAgents(dt);

    // 2. Advance pooled drones, releases, rail carts, foundry cranes, and trams.
    this.swarm.step(
      dt,
      () => this.computeDistrictBusyFlags(),
      this.isFoundryActive(),
    );
  }

  private stepAgents(dt: number): void {
    const maxMove = AGENT_WALK_SPEED * dt;

    for (const agent of this.agents.values()) {
      if (agent.waypointIndex >= agent.waypoints.length) {
        agent.data.moving = false;
        agent.data.district = agent.data.targetDistrict;
        agent.data.yaw = lerpAngle(
          agent.data.yaw,
          agent.restYaw,
          Math.min(1, dt * AGENT_YAW_TURN_RATE),
        );
        continue;
      }

      let budget = maxMove;
      let moved = false;
      let lastDx = 0;
      let lastDz = 0;

      while (budget > 0 && agent.waypointIndex < agent.waypoints.length) {
        const wp = agent.waypoints[agent.waypointIndex];
        const dx = wp.x - agent.data.pos.x;
        const dy = wp.y - agent.data.pos.y;
        const dz = wp.z - agent.data.pos.z;
        const segLen = Math.hypot(dx, dy, dz);

        if (segLen <= 1e-5) {
          agent.waypointIndex += 1;
          continue;
        }

        moved = true;
        lastDx = dx;
        lastDz = dz;

        if (budget >= segLen) {
          agent.data.pos.x = wp.x;
          agent.data.pos.y = wp.y;
          agent.data.pos.z = wp.z;
          budget -= segLen;
          agent.waypointIndex += 1;
        } else {
          const ratio = budget / segLen;
          agent.data.pos.x += dx * ratio;
          agent.data.pos.y += dy * ratio;
          agent.data.pos.z += dz * ratio;
          budget = 0;
        }
      }

      if (agent.waypointIndex >= agent.waypoints.length) {
        agent.waypoints = [];
        agent.waypointIndex = 0;
        agent.data.moving = false;
        agent.data.district = agent.data.targetDistrict;
        agent.data.yaw = lerpAngle(
          agent.data.yaw,
          agent.restYaw,
          Math.min(1, dt * AGENT_YAW_TURN_RATE),
        );
      } else {
        agent.data.moving = moved;
        if (moved) {
          agent.data.walkPhase = normalizePositiveAngle(
            agent.data.walkPhase + dt * AGENT_WALK_PHASE_RATE,
          );
          if (Math.hypot(lastDx, lastDz) > 1e-4) {
            const desiredYaw = Math.atan2(lastDx, lastDz);
            agent.data.yaw = lerpAngle(
              agent.data.yaw,
              desiredYaw,
              Math.min(1, dt * AGENT_YAW_TURN_RATE),
            );
          }
        }
        // Update current district once the agent enters its target footprint.
        const targetSpec = DISTRICTS[agent.data.targetDistrict];
        const distToTarget = Math.hypot(
          agent.data.pos.x - targetSpec.center.x,
          agent.data.pos.z - targetSpec.center.z,
        );
        if (distToTarget <= targetSpec.radius) {
          agent.data.district = agent.data.targetDistrict;
        }
      }
    }
  }

  private isFoundryActive(): boolean {
    for (const agent of this.agents.values()) {
      if (agent.data.targetDistrict === "foundry" && agent.data.state === "working") {
        return true;
      }
    }
    return false;
  }

  private computeDistrictBusyFlags(): Record<DistrictId, boolean> {
    const busy: Record<DistrictId, boolean> = {
      spire: false,
      studio: false,
      foundry: false,
      swarm: false,
      arena: false,
      dock: this.swarm.hasActiveReleases(),
    };

    for (const agent of this.agents.values()) {
      if (agent.data.targetDistrict !== "spire") {
        busy[agent.data.targetDistrict] = true;
      }
      if (agent.data.moving && agent.data.district !== "spire") {
        busy[agent.data.district] = true;
      }
    }

    if (this.swarm.hasActiveTaskDrone()) {
      busy.swarm = true;
    }

    return busy;
  }

  private buildSnapshot(): CampusSimState {
    const qa = this.swarm.computeQaState(
      this.orders,
      (sessionId) => this.agents.get(sessionId)?.data.targetDistrict ?? null,
    );

    // Find first order waiting for user answer/approval.
    let approvalSessionId: string | null = null;
    for (const order of this.orders) {
      if (order.question !== null || order.state === "question") {
        approvalSessionId = order.session_id;
        break;
      }
    }
    const approvalBeaconIntensity = approvalSessionId !== null ? 1 : 0;

    // Build per-district activity summary.
    const districts = {} as Record<DistrictId, SimDistrictActivity>;
    for (const id of DISTRICT_ORDER) {
      districts[id] = { count: 0, active: false, alert: false };
    }

    const orderedAgents: SimAgent[] = [];
    for (const sessionId of this.agentOrder) {
      const entry = this.agents.get(sessionId);
      if (!entry) continue;
      const a = entry.data;
      orderedAgents.push({
        ...a,
        pos: cloneVec3(a.pos),
      });

      const summary = districts[a.targetDistrict];
      summary.count += 1;
      if (a.state === "working" || a.state === "question") {
        summary.active = true;
      }
      if (a.state === "failed" || a.needsApproval) {
        summary.alert = true;
      }
    }

    if (this.swarm.hasActiveTaskDrone()) {
      districts.swarm.active = true;
    }
    if (qa.scanning) {
      districts.arena.active = true;
    }
    if (qa.hasFailure) {
      districts.arena.alert = true;
    }
    if (this.swarm.hasActiveReleases() || approvalSessionId !== null) {
      districts.dock.active = true;
    }
    if (approvalSessionId !== null) {
      districts.dock.alert = true;
    }

    // Keep cart active flags synchronized even right after setOrders before step().
    const busyFlags = this.computeDistrictBusyFlags();
    const carts = this.swarm.snapshotCarts(busyFlags);
    const drones = this.swarm.snapshotDrones();
    const releases = this.swarm.snapshotReleases();
    const foundryCraneProgress = this.swarm.foundryCraneProgress();

    return {
      time: this.simTime,
      agents: orderedAgents,
      drones,
      carts,
      releases,
      districts,
      qaPillars: qa.pillars,
      qaScanning: qa.scanning,
      qaLaserColor: qa.laserColor,
      foundryCraneProgress,
      approvalBeaconIntensity,
      approvalSessionId,
      tramAngles: this.swarm.getTramAngles(),
    };
  }
}
