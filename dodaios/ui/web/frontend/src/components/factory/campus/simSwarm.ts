import {
  DISTRICTS,
  MONORAIL_RADIUS,
  NEXUS_RADIUS,
  STRATA,
  type DistrictId,
  type DroneRole,
  type PillarStatus,
  type SimCheckPillar,
  type SimDrone,
  type SimRailCart,
  type SimReleaseFlight,
  type Vec3,
} from "./contracts";
import type { FactoryOrder, OrderCheck } from "../data/orders";

/**
 * Pure, deterministic headless auxiliary simulation systems for the Dodaios
 * Agent Factory 2.0 Campus: Sub-Agent Drone Sortie controller, Rail Carts,
 * QA Pillars, Foundry Cranes, Release Flights, and Monorail Trams.
 * Contains zero Three.js imports so Vitest unit tests can step frames in Node.
 */

const OUTER_DISTRICTS: readonly DistrictId[] = [
  "studio",
  "foundry",
  "swarm",
  "arena",
  "dock",
] as const;

const PILLAR_KINDS: readonly SimCheckPillar["kind"][] = [
  "test",
  "types",
  "lint",
  "build",
] as const;

const DRONE_POOL_SIZE = 12;
const SWARM_POD_COUNT = 6;
const SWARM_POD_RING_RADIUS = 7.8;
const DRONE_FLIGHT_DURATION = 2.6; // seconds per elevated arc
const DRONE_PATROL_COUNT = 2;
const RELEASE_FLIGHT_DURATION = 5.5; // seconds for cargo drone liftoff
const QA_FAIL_FLASH_DURATION = 3.0; // seconds QA Arena holds failure alert
const TRAM_LINEAR_SPEED = 5.6; // metres per second along monorail ring
const TRAM_ANGULAR_SPEED = TRAM_LINEAR_SPEED / MONORAIL_RADIUS;
const CART_CYCLE_SPEED = 0.65; // radians per second along corridor track
export const TWO_PI = Math.PI * 2;

const DRONE_ROLES: readonly DroneRole[] = [
  "scout",
  "builder",
  "qa",
  "courier",
  "builder",
  "scout",
  "qa",
  "courier",
  "builder",
  "qa",
  "scout",
  "courier",
] as const;

const QA_COLOR_PASS = DISTRICTS.arena.accentHex;
const QA_COLOR_SCAN = DISTRICTS.spire.accentHex;
const QA_COLOR_FAIL = 0xff4455;

type DroneMode = "docked" | "deploying" | "orbiting" | "returning" | "patrol";

interface DroneInternal {
  data: SimDrone;
  mode: DroneMode;
  flightProgress: number;
  startPos: Vec3;
  targetPos: Vec3;
  orbitDistrict: DistrictId;
  orbitAngle: number;
  orbitRadius: number;
  orbitAltitude: number;
  patrolPhase: number;
}

interface CartInternal {
  data: SimRailCart;
  phase: number;
  innerPos: Vec3;
  outerPos: Vec3;
  forwardYaw: number;
  reverseYaw: number;
}

export interface QaStateSnapshot {
  pillars: SimCheckPillar[];
  scanning: boolean;
  laserColor: number;
  hasFailure: boolean;
}

export function cloneVec3(v: Vec3): Vec3 {
  return { x: v.x, y: v.y, z: v.z };
}

export function wrapAngle(angle: number): number {
  let a = angle % TWO_PI;
  if (a > Math.PI) a -= TWO_PI;
  if (a <= -Math.PI) a += TWO_PI;
  return a;
}

export function normalizePositiveAngle(angle: number): number {
  const mod = angle % TWO_PI;
  return mod < 0 ? mod + TWO_PI : mod;
}

function smoothstep(t: number): number {
  const u = t < 0 ? 0 : t > 1 ? 1 : t;
  return u * u * (3 - 2 * u);
}

/** World position of a drone docked inside one of the 6 hexagonal Swarm pods. */
export function swarmPodPosition(podIndex: number, droneId: number): Vec3 {
  const spec = DISTRICTS.swarm;
  const podAngle = ((podIndex % SWARM_POD_COUNT) * TWO_PI) / SWARM_POD_COUNT + Math.PI / 6;
  const podX = spec.center.x + Math.cos(podAngle) * SWARM_POD_RING_RADIUS;
  const podZ = spec.center.z + Math.sin(podAngle) * SWARM_POD_RING_RADIUS;
  const baySign = droneId < SWARM_POD_COUNT ? -1 : 1;
  const tangentX = -Math.sin(podAngle) * 1.05 * baySign;
  const tangentZ = Math.cos(podAngle) * 1.05 * baySign;
  return {
    x: podX + tangentX,
    y: spec.deckY + 0.85,
    z: podZ + tangentZ,
  };
}

function buildCartTrack(district: DistrictId, id: number): CartInternal {
  const spec = DISTRICTS[district];
  const dock = spec.dockPoint;
  const len = Math.hypot(dock.x, dock.z) || 1;
  const dirX = dock.x / len;
  const dirZ = dock.z / len;
  const innerPos: Vec3 = {
    x: dirX * NEXUS_RADIUS,
    y: STRATA.trackBaseY,
    z: dirZ * NEXUS_RADIUS,
  };
  const outerPos: Vec3 = {
    x: dock.x,
    y: Math.max(STRATA.trackBaseY, spec.deckY + 0.06),
    z: dock.z,
  };
  const forwardYaw = Math.atan2(outerPos.x - innerPos.x, outerPos.z - innerPos.z);
  const reverseYaw = wrapAngle(forwardYaw + Math.PI);
  return {
    data: {
      id,
      district,
      active: false,
      progress: 0,
      pos: cloneVec3(innerPos),
      yaw: forwardYaw,
      colorHex: spec.accentHex,
    },
    phase: id * 1.15,
    innerPos,
    outerPos,
    forwardYaw,
    reverseYaw,
  };
}

function createDronePool(): DroneInternal[] {
  const pool: DroneInternal[] = [];
  for (let id = 0; id < DRONE_POOL_SIZE; id += 1) {
    const podIndex = id % SWARM_POD_COUNT;
    const podPos = swarmPodPosition(podIndex, id);
    const role = DRONE_ROLES[id % DRONE_ROLES.length];
    pool.push({
      data: {
        id,
        role,
        active: false,
        podIndex,
        targetSessionId: null,
        pos: cloneVec3(podPos),
        yaw: 0,
        bobPhase: id * 0.9,
        thrusterPower: 0,
      },
      mode: "docked",
      flightProgress: 0,
      startPos: cloneVec3(podPos),
      targetPos: cloneVec3(podPos),
      orbitDistrict: "swarm",
      orbitAngle: id * 1.05,
      orbitRadius: 7.0 + (id % 3) * 1.6,
      orbitAltitude: 6.4 + (id % 3) * 1.35,
      patrolPhase: id * Math.PI,
    });
  }
  return pool;
}

function droneOrbitPoint(
  district: DistrictId,
  angle: number,
  radius: number,
  altitude: number,
): Vec3 {
  const center = DISTRICTS[district].center;
  return {
    x: center.x + Math.cos(angle) * radius,
    y: altitude,
    z: center.z + Math.sin(angle) * radius,
  };
}

function patrolPoint(phase: number, droneSlot: number): { pos: Vec3; yaw: number } {
  const offset = droneSlot * Math.PI;
  const t = phase + offset;
  const rx = 34;
  const rz = 26;
  const x = Math.cos(t) * rx;
  const z = Math.sin(t) * rz + Math.sin(t * 2) * 8;
  const y = STRATA.droneCruiseY + Math.sin(t * 1.5) * 0.85;
  const dx = -Math.sin(t) * rx;
  const dz = Math.cos(t) * rz + Math.cos(t * 2) * 16;
  return {
    pos: { x, y, z },
    yaw: Math.atan2(dx, dz),
  };
}

function elevatedArcPosition(start: Vec3, end: Vec3, progress: number): Vec3 {
  const u = smoothstep(progress);
  const baseY = start.y + (end.y - start.y) * u;
  const apexBoost = Math.max(0, STRATA.droneCruiseY - Math.max(start.y, end.y));
  const arcY = baseY + 4 * u * (1 - u) * (apexBoost + 1.5);
  return {
    x: start.x + (end.x - start.x) * u,
    y: arcY,
    z: start.z + (end.z - start.z) * u,
  };
}

function releaseFlightPosition(progress: number): Vec3 {
  const dock = DISTRICTS.dock;
  const p = progress < 0 ? 0 : progress > 1 ? 1 : progress;
  return {
    x: dock.center.x + Math.pow(p, 2.0) * 14,
    y: dock.deckY + 1.2 + Math.pow(p, 1.45) * 42,
    z: dock.center.z + Math.pow(p, 2.0) * 16,
  };
}

function deliveryKey(order: FactoryOrder): string {
  const turn = order.order?.turn_id ?? "none";
  const stamp = order.finished?.at_ms ?? order.seq;
  return `${order.session_id}:${turn}:${stamp}`;
}

function pillarPriority(status: PillarStatus): number {
  switch (status) {
    case "failed":
      return 3;
    case "running":
      return 2;
    case "passed":
      return 1;
    case "idle":
      return 0;
  }
}

function applyCheckToPillars(
  pillars: Record<SimCheckPillar["kind"], PillarStatus>,
  check: OrderCheck,
  isWorkingAtArena: boolean,
): void {
  const status: PillarStatus =
    check.passed === false
      ? "failed"
      : check.passed === true
        ? "passed"
        : isWorkingAtArena
          ? "running"
          : "idle";

  const targets: readonly SimCheckPillar["kind"][] =
    check.kind === "gate" ? PILLAR_KINDS : [check.kind];

  for (const kind of targets) {
    if (pillarPriority(status) > pillarPriority(pillars[kind])) {
      pillars[kind] = status;
    }
  }
}

export class CampusSwarmController {
  private drones: DroneInternal[] = createDronePool();
  private carts: CartInternal[] = OUTER_DISTRICTS.map((district, index) =>
    buildCartTrack(district, index),
  );
  private releases: SimReleaseFlight[] = [];
  private launchedReleases = new Set<string>();
  private cranePhases: [number, number] = [0.4, 2.5];
  private tramAngles: [number, number] = [0, Math.PI];
  private qaFailFlashTimer = 0;

  /** Launches an ascending cargo drone liftoff once per delivered order key. */
  maybeLaunchRelease(order: FactoryOrder, hue: number): void {
    const key = deliveryKey(order);
    if (!this.launchedReleases.has(key)) {
      this.launchedReleases.add(key);
      this.releases.push({
        sessionId: order.session_id,
        progress: 0,
        pos: releaseFlightPosition(0),
        hue,
      });
    }
  }

  /** Triggers or extends the QA Arena failure alert flash window. */
  triggerQaFailFlash(): void {
    this.qaFailFlashTimer = Math.max(this.qaFailFlashTimer, QA_FAIL_FLASH_DURATION);
  }

  hasActiveReleases(): boolean {
    return this.releases.length > 0;
  }

  hasActiveTaskDrone(): boolean {
    return this.drones.some((d) => d.data.active && d.data.targetSessionId !== null);
  }

  /** Settles in-flight drones immediately when entering still/reduced-motion mode. */
  settleForStillMode(): void {
    for (const drone of this.drones) {
      if (drone.mode === "deploying") {
        drone.mode = "orbiting";
        drone.flightProgress = 1;
        drone.data.pos = droneOrbitPoint(
          drone.orbitDistrict,
          drone.orbitAngle,
          drone.orbitRadius,
          drone.orbitAltitude,
        );
        drone.data.thrusterPower = 0.65;
      } else if (drone.mode === "returning") {
        const podPos = swarmPodPosition(drone.data.podIndex, drone.data.id);
        drone.mode = "docked";
        drone.flightProgress = 0;
        drone.data.active = false;
        drone.data.targetSessionId = null;
        drone.data.pos = podPos;
        drone.data.thrusterPower = 0;
      } else if (drone.mode === "patrol" && drone.flightProgress < 1) {
        const sample = patrolPoint(drone.patrolPhase, 0);
        drone.flightProgress = 1;
        drone.data.pos = sample.pos;
        drone.data.yaw = sample.yaw;
        drone.data.thrusterPower = 0.55;
      }
    }
  }

  /**
   * Allocates the 12 pooled Swarm drones across active working orders, or
   * launches 2 gentle patrol drones when all orders are idle.
   */
  assignDrones(
    orders: readonly FactoryOrder[],
    simTime: number,
    resolveOrderDistrict: (order: FactoryOrder) => DistrictId,
  ): void {
    interface DroneTask {
      sessionId: string;
      district: DistrictId;
      preferredRoles: readonly DroneRole[];
      count: number;
    }

    const workingOrders = orders.filter((order) => order.state === "working");
    // Prioritize sub-agent orders first, then orders with edits, then exploration.
    const sortedWorking = [...workingOrders].sort((a, b) => {
      const aSub = a.revision?.by_subagent ? 2 : a.revisions > 0 || a.files > 0 ? 1 : 0;
      const bSub = b.revision?.by_subagent ? 2 : b.revisions > 0 || b.files > 0 ? 1 : 0;
      return bSub - aSub;
    });

    const tasks: DroneTask[] = [];
    for (const order of sortedWorking) {
      const district: DistrictId = resolveOrderDistrict(order);
      const isSub = order.revision?.by_subagent === true;
      const hasEdits = order.revisions > 0 || order.files > 0;
      const count = isSub ? 3 : hasEdits ? 2 : 2;
      const preferredRoles: readonly DroneRole[] =
        district === "arena"
          ? ["qa", "scout", "courier"]
          : district === "foundry"
            ? ["builder", "qa", "courier"]
            : ["scout", "courier", "builder"];
      tasks.push({ sessionId: order.session_id, district, preferredRoles, count });
    }

    // Build per-drone assignment map (droneId -> { sessionId, district } | "patrol" | null).
    const assignments = new Map<number, { sessionId: string; district: DistrictId } | "patrol">();

    if (tasks.length === 0) {
      // Keep 2 gentle patrol drones lazily scouting the campus when idle.
      let assignedPatrols = 0;
      for (const drone of this.drones) {
        if (assignedPatrols >= DRONE_PATROL_COUNT) break;
        if (drone.data.role === "scout") {
          assignments.set(drone.data.id, "patrol");
          assignedPatrols += 1;
        }
      }
      for (const drone of this.drones) {
        if (assignedPatrols >= DRONE_PATROL_COUNT) break;
        if (!assignments.has(drone.data.id)) {
          assignments.set(drone.data.id, "patrol");
          assignedPatrols += 1;
        }
      }
    } else {
      // First keep drones already assigned to a still-working order to prevent churn.
      const remainingNeed = new Map<string, number>();
      const taskBySession = new Map<string, DroneTask>();
      for (const task of tasks) {
        remainingNeed.set(task.sessionId, task.count);
        taskBySession.set(task.sessionId, task);
      }

      for (const drone of this.drones) {
        const sid = drone.data.targetSessionId;
        if (!sid) continue;
        const need = remainingNeed.get(sid) ?? 0;
        const task = taskBySession.get(sid);
        if (need > 0 && task) {
          assignments.set(drone.data.id, { sessionId: sid, district: task.district });
          remainingNeed.set(sid, need - 1);
        }
      }

      // Fill remaining slots by preferred role, then any free drone.
      for (const task of tasks) {
        let need = remainingNeed.get(task.sessionId) ?? 0;
        if (need <= 0) continue;

        for (const role of task.preferredRoles) {
          if (need <= 0) break;
          const candidate = this.drones.find(
            (d) => !assignments.has(d.data.id) && d.data.role === role,
          );
          if (candidate) {
            assignments.set(candidate.data.id, {
              sessionId: task.sessionId,
              district: task.district,
            });
            need -= 1;
          }
        }

        while (need > 0) {
          const candidate = this.drones.find((d) => !assignments.has(d.data.id));
          if (!candidate) break;
          assignments.set(candidate.data.id, {
            sessionId: task.sessionId,
            district: task.district,
          });
          need -= 1;
        }
        remainingNeed.set(task.sessionId, need);
      }
    }

    // Apply transitions to each drone in the pool.
    let patrolIndex = 0;
    for (const drone of this.drones) {
      const target = assignments.get(drone.data.id);

      if (target === "patrol") {
        const slot = patrolIndex;
        patrolIndex += 1;
        drone.data.active = true;
        drone.data.targetSessionId = null;
        if (drone.mode !== "patrol") {
          drone.mode = "patrol";
          drone.patrolPhase = simTime * 0.24 + slot * Math.PI;
          const sample = patrolPoint(drone.patrolPhase, 0);
          if (drone.data.pos.y < STRATA.droneCruiseY - 2) {
            drone.startPos = cloneVec3(drone.data.pos);
            drone.targetPos = sample.pos;
            drone.flightProgress = 0;
          } else {
            drone.flightProgress = 1;
          }
        }
        continue;
      }

      if (target) {
        const changedTarget =
          drone.data.targetSessionId !== target.sessionId ||
          drone.orbitDistrict !== target.district ||
          drone.mode === "docked" ||
          drone.mode === "returning" ||
          drone.mode === "patrol";

        drone.data.active = true;
        drone.data.targetSessionId = target.sessionId;
        drone.orbitDistrict = target.district;

        if (changedTarget) {
          drone.mode = "deploying";
          drone.flightProgress = 0;
          drone.startPos = cloneVec3(drone.data.pos);
          drone.targetPos = droneOrbitPoint(
            target.district,
            drone.orbitAngle,
            drone.orbitRadius,
            drone.orbitAltitude,
          );
        }
        continue;
      }

      // Unassigned drone: smoothly return to its hexagonal docking pod.
      drone.data.targetSessionId = null;
      if (drone.mode !== "docked" && drone.mode !== "returning") {
        drone.mode = "returning";
        drone.flightProgress = 0;
        drone.startPos = cloneVec3(drone.data.pos);
        drone.targetPos = swarmPodPosition(drone.data.podIndex, drone.data.id);
        drone.data.active = true;
      }
    }
  }

  /**
   * Advances QA flash timer, pooled drones, release flights, rail carts,
   * overhead foundry cranes, and opposite monorail trams by `dt` seconds.
   */
  step(
    dt: number,
    computeDistrictBusyFlags: () => Record<DistrictId, boolean>,
    foundryActive: boolean,
  ): void {
    if (this.qaFailFlashTimer > 0) {
      this.qaFailFlashTimer = Math.max(0, this.qaFailFlashTimer - dt);
    }

    // Advance pooled sub-agent drones.
    this.stepDrones(dt);

    // Advance release liftoff cargo drones.
    this.stepReleases(dt);

    // Advance rail carts on active outer district tracks.
    this.stepCarts(dt, computeDistrictBusyFlags());

    // Advance overhead foundry cranes.
    const c1Rate = foundryActive ? 0.55 : 0.08;
    const c2Rate = foundryActive ? 0.42 : 0.06;
    this.cranePhases[0] = normalizePositiveAngle(this.cranePhases[0] + dt * c1Rate);
    this.cranePhases[1] = normalizePositiveAngle(this.cranePhases[1] + dt * c2Rate);

    // Advance opposite monorail trams around MONORAIL_RADIUS.
    this.tramAngles[0] = normalizePositiveAngle(this.tramAngles[0] + dt * TRAM_ANGULAR_SPEED);
    this.tramAngles[1] = normalizePositiveAngle(this.tramAngles[0] + Math.PI);
  }

  private stepDrones(dt: number): void {
    for (const drone of this.drones) {
      if (drone.mode === "docked") {
        drone.data.active = false;
        drone.data.thrusterPower = 0;
        continue;
      }

      drone.data.bobPhase = normalizePositiveAngle(drone.data.bobPhase + dt * 2.4);

      if (drone.mode === "patrol") {
        drone.data.active = true;
        drone.patrolPhase = normalizePositiveAngle(drone.patrolPhase + dt * 0.24);
        const sample = patrolPoint(drone.patrolPhase, 0);
        if (drone.flightProgress < 1) {
          drone.flightProgress = Math.min(1, drone.flightProgress + dt / DRONE_FLIGHT_DURATION);
          const nextPos = elevatedArcPosition(drone.startPos, sample.pos, drone.flightProgress);
          const dx = nextPos.x - drone.data.pos.x;
          const dz = nextPos.z - drone.data.pos.z;
          if (Math.hypot(dx, dz) > 1e-4) {
            drone.data.yaw = Math.atan2(dx, dz);
          }
          drone.data.pos = nextPos;
          drone.data.thrusterPower = 0.8;
        } else {
          drone.data.pos = sample.pos;
          drone.data.yaw = sample.yaw;
          drone.data.thrusterPower = 0.55 + 0.1 * Math.sin(drone.data.bobPhase);
        }
        continue;
      }

      if (drone.mode === "deploying") {
        drone.flightProgress = Math.min(1, drone.flightProgress + dt / DRONE_FLIGHT_DURATION);
        drone.orbitAngle = normalizePositiveAngle(drone.orbitAngle + dt * 0.65);
        drone.targetPos = droneOrbitPoint(
          drone.orbitDistrict,
          drone.orbitAngle,
          drone.orbitRadius,
          drone.orbitAltitude,
        );
        const nextPos = elevatedArcPosition(drone.startPos, drone.targetPos, drone.flightProgress);
        const dx = nextPos.x - drone.data.pos.x;
        const dz = nextPos.z - drone.data.pos.z;
        if (Math.hypot(dx, dz) > 1e-4) {
          drone.data.yaw = Math.atan2(dx, dz);
        }
        drone.data.pos = nextPos;
        drone.data.thrusterPower = 0.92;
        if (drone.flightProgress >= 1) {
          drone.mode = "orbiting";
        }
        continue;
      }

      if (drone.mode === "orbiting") {
        const angularSpeed = 0.75 + (drone.data.id % 3) * 0.12;
        drone.orbitAngle = normalizePositiveAngle(drone.orbitAngle + dt * angularSpeed);
        const nextPos = droneOrbitPoint(
          drone.orbitDistrict,
          drone.orbitAngle,
          drone.orbitRadius,
          drone.orbitAltitude + Math.sin(drone.data.bobPhase) * 0.45,
        );
        const dx = nextPos.x - drone.data.pos.x;
        const dz = nextPos.z - drone.data.pos.z;
        if (Math.hypot(dx, dz) > 1e-4) {
          drone.data.yaw = Math.atan2(dx, dz);
        }
        drone.data.pos = nextPos;
        drone.data.thrusterPower = 0.65 + 0.15 * Math.sin(drone.data.bobPhase * 1.5);
        continue;
      }

      if (drone.mode === "returning") {
        drone.flightProgress = Math.min(1, drone.flightProgress + dt / DRONE_FLIGHT_DURATION);
        const podPos = swarmPodPosition(drone.data.podIndex, drone.data.id);
        const nextPos = elevatedArcPosition(drone.startPos, podPos, drone.flightProgress);
        const dx = nextPos.x - drone.data.pos.x;
        const dz = nextPos.z - drone.data.pos.z;
        if (Math.hypot(dx, dz) > 1e-4) {
          drone.data.yaw = Math.atan2(dx, dz);
        }
        drone.data.pos = nextPos;
        drone.data.thrusterPower = 0.85 * (1 - drone.flightProgress * 0.7);
        if (drone.flightProgress >= 1) {
          drone.mode = "docked";
          drone.flightProgress = 0;
          drone.data.active = false;
          drone.data.pos = podPos;
          drone.data.thrusterPower = 0;
        }
      }
    }
  }

  private stepReleases(dt: number): void {
    const active: SimReleaseFlight[] = [];
    for (const flight of this.releases) {
      const nextProgress = flight.progress + dt / RELEASE_FLIGHT_DURATION;
      if (nextProgress < 1) {
        active.push({
          sessionId: flight.sessionId,
          progress: nextProgress,
          pos: releaseFlightPosition(nextProgress),
          hue: flight.hue,
        });
      }
    }
    this.releases = active;
  }

  private stepCarts(dt: number, districtBusy: Record<DistrictId, boolean>): void {
    for (const cart of this.carts) {
      const active = districtBusy[cart.data.district];
      cart.data.active = active;

      if (active) {
        const prevProgress = cart.data.progress;
        cart.phase = normalizePositiveAngle(cart.phase + dt * CART_CYCLE_SPEED);
        const progress = 0.5 - 0.5 * Math.cos(cart.phase);
        cart.data.progress = progress;
        cart.data.yaw = progress >= prevProgress ? cart.forwardYaw : cart.reverseYaw;
      } else if (cart.data.progress > 0.001) {
        const nextProgress = Math.max(0, cart.data.progress - dt * 0.45);
        cart.data.progress = nextProgress;
        cart.data.yaw = cart.reverseYaw;
        const cosVal = Math.max(-1, Math.min(1, 1 - 2 * nextProgress));
        cart.phase = Math.acos(cosVal);
      }

      const p = cart.data.progress;
      cart.data.pos = {
        x: cart.innerPos.x + (cart.outerPos.x - cart.innerPos.x) * p,
        y: cart.innerPos.y + (cart.outerPos.y - cart.innerPos.y) * p,
        z: cart.innerPos.z + (cart.outerPos.z - cart.innerPos.z) * p,
      };
    }
  }

  computeQaState(
    orders: readonly FactoryOrder[],
    getAgentTargetDistrict: (sessionId: string) => DistrictId | null,
  ): QaStateSnapshot {
    const statuses: Record<SimCheckPillar["kind"], PillarStatus> = {
      test: "idle",
      types: "idle",
      lint: "idle",
      build: "idle",
    };

    let scanning = false;
    let hasFailedOrder = false;

    for (const order of orders) {
      const isWorkingAtArena =
        order.state === "working" && getAgentTargetDistrict(order.session_id) === "arena";
      if (isWorkingAtArena) {
        scanning = true;
      }

      if (order.check !== null) {
        applyCheckToPillars(statuses, order.check, isWorkingAtArena);
      }

      if (order.state === "failed") {
        hasFailedOrder = true;
        if (order.check === null) {
          for (const kind of PILLAR_KINDS) {
            statuses[kind] = "failed";
          }
        } else {
          const targets: readonly SimCheckPillar["kind"][] =
            order.check.kind === "gate" ? PILLAR_KINDS : [order.check.kind];
          for (const kind of targets) {
            statuses[kind] = "failed";
          }
        }
      }
    }

    const pillars: SimCheckPillar[] = PILLAR_KINDS.map((kind) => ({
      kind,
      status: statuses[kind],
    }));

    const anyFailed =
      hasFailedOrder ||
      this.qaFailFlashTimer > 0 ||
      pillars.some((pillar) => pillar.status === "failed");
    const anyRunning = scanning || pillars.some((pillar) => pillar.status === "running");
    const anyPassed = pillars.some((pillar) => pillar.status === "passed");

    const laserColor = anyFailed
      ? QA_COLOR_FAIL
      : anyRunning
        ? QA_COLOR_SCAN
        : anyPassed
          ? QA_COLOR_PASS
          : QA_COLOR_PASS;

    return {
      pillars,
      scanning: anyRunning,
      laserColor,
      hasFailure: anyFailed,
    };
  }

  snapshotCarts(busyFlags: Record<DistrictId, boolean>): SimRailCart[] {
    return this.carts.map((cart) => {
      cart.data.active = busyFlags[cart.data.district];
      return {
        ...cart.data,
        pos: cloneVec3(cart.data.pos),
      };
    });
  }

  snapshotDrones(): SimDrone[] {
    return this.drones.map((drone) => ({
      ...drone.data,
      pos: cloneVec3(drone.data.pos),
    }));
  }

  snapshotReleases(): SimReleaseFlight[] {
    return this.releases.map((flight) => ({
      ...flight,
      pos: cloneVec3(flight.pos),
    }));
  }

  foundryCraneProgress(): [number, number] {
    return [
      0.5 + 0.5 * Math.sin(this.cranePhases[0]),
      0.5 + 0.5 * Math.sin(this.cranePhases[1]),
    ];
  }

  getTramAngles(): [number, number] {
    return [this.tramAngles[0], this.tramAngles[1]];
  }
}
