import { BackSide, CylinderGeometry, Euler, Group, Mesh, MeshBasicMaterial, Quaternion, Vector3 } from "three";

import { Batch } from "./batch";
import { SHAFT_RADIUS, TRACK_RADIUS, trackMetres, trackPoint, type ShaftPlan } from "./layout";
import type { FactoryMaterials } from "./materials";
import { boltedPlate, ibeam, rod, strut } from "./parts";

/**
 * The works tram: a rack railway that winds down the shaft wall and stops at
 * every line. The person arrives in it, can get off at any stop and board
 * again, and can call it to the stop they stand at.
 */

/** Rail top below the car floor. */
const RAIL_DROP = 0.92;
const GAUGE = 1.5;
const CAR_LENGTH = 7.6;
const CAR_WIDTH = 2.7;
const CRUISE_M_S = 10.5;
const ACCELERATION = 1.5;
/** How long the car waits at a stop when nobody is aboard. */
const DWELL_S = 10;
/** The first ride starts this far inside the portal. */
const START_INSET = 0.2;

export interface TramState {
  angle: number;
  target: number;
  down: boolean;
  docked: number | null;
}

export interface Tram {
  group: Group;
  /** The moving car, for parenting a camera or a figure to it. */
  car: Group;
  /** The stop the car stands at with its doors open, or null while it moves. */
  atStop: () => number | null;
  /** The stop it will reach next, and whether it is heading down the shaft. */
  nextStop: () => number;
  headingDown: () => boolean;
  /** Seconds until it leaves a stop by itself; null while a passenger holds it. */
  leavesIn: () => number | null;
  speed: () => number;
  /** The way the car points, around the vertical. */
  heading: () => number;
  /** A passenger keeps the car at a stop until they get off or send it on. */
  setPassenger: (aboard: boolean) => void;
  rideOn: () => void;
  /** Send the car to a stop without waiting at the ones between. */
  callTo: (stop: number) => void;
  /** Where a passenger's feet are, in the world. */
  seat: (target: Vector3) => Vector3;
  /** Put the car at a stop at once (a return to the world, a reduced-motion start). */
  placeAtStop: (stop: number) => void;
  /** Where the car is and where it is going, to take a ride up again exactly where it was left. */
  snapshot: () => TramState;
  restore: (state: TramState) => void;
  update: (dt: number) => void;
  dispose: () => void;
}

function buildTrack(batch: Batch, plan: ShaftPlan): void {
  const stepAngle = 2 / TRACK_RADIUS;
  const steps = Math.ceil((plan.endAngle - plan.startAngle) / stepAngle);
  let previous = trackPoint(plan, plan.startAngle);
  for (let step = 1; step <= steps; step += 1) {
    const angle = plan.startAngle + step * stepAngle;
    const point = trackPoint(plan, angle);
    for (const side of [-GAUGE / 2, GAUGE / 2]) {
      const inward = (radiusPoint: typeof point, a: number): [number, number, number] =>
        [radiusPoint.x - Math.cos(a) * side, radiusPoint.y - RAIL_DROP, radiusPoint.z - Math.sin(a) * side];
      strut(batch, "steel", inward(previous, angle - stepAngle), inward(point, angle), 0.13, 0.07);
    }
    // The rack between the rails, the sleeper and the girder that carries them.
    strut(batch, "iron", [previous.x, previous.y - RAIL_DROP - 0.02, previous.z], [point.x, point.y - RAIL_DROP - 0.02, point.z], 0.09, 0.12);
    batch.within(point.x, point.y - RAIL_DROP - 0.12, point.z, point.yaw, () => {
      batch.box("rust", 0.22, 0.12, GAUGE + 0.7, 0, 0, 0);
      if (step % 2 === 0) batch.box("iron", 0.1, 0.05, 0.16, 0.5, 0.11, 0);
    });
    ibeam(batch, "bronzeDark", [previous.x, previous.y - RAIL_DROP - 0.6, previous.z], [point.x, point.y - RAIL_DROP - 0.6, point.z], 0.78, 0.5);
    if (step % 4 === 0) {
      // A bracket back to the wall: an arm, a brace from below and a lamp on the inner side.
      const reach = SHAFT_RADIUS - 5;
      const wall: [number, number, number] = [Math.cos(angle) * reach, point.y - RAIL_DROP - 0.6, Math.sin(angle) * reach];
      ibeam(batch, "bronzeDark", [point.x, point.y - RAIL_DROP - 0.6, point.z], wall, 0.5, 0.3);
      strut(batch, "iron", [point.x, point.y - RAIL_DROP - 0.9, point.z], [wall[0], wall[1] - 7, wall[2]], 0.24, 0.24);
      if (step % 8 === 0) {
        const post: [number, number, number] = [Math.cos(angle) * (TRACK_RADIUS + 2.1), point.y - RAIL_DROP, Math.sin(angle) * (TRACK_RADIUS + 2.1)];
        rod(batch, "iron", post, [post[0], post[1] + 4.3, post[2]], 0.06, 6);
        batch.sphere("lamp", 0.13, post[0], post[1] + 4.3, post[2], 6);
      }
    }
    previous = point;
  }
}

/** The portal the track comes out of: a framed mouth and a dark bore behind it. */
function buildPortal(group: Group, batch: Batch, plan: ShaftPlan): void {
  const mouth = trackPoint(plan, plan.startAngle + 0.24);
  batch.within(mouth.x, mouth.y - RAIL_DROP, mouth.z, mouth.yaw, () => {
    for (const side of [-3.3, 3.3]) batch.box("bronzeDark", 1.3, 7.4, 1.1, 0, 3.4, side);
    batch.box("bronzeDark", 1.3, 1.5, 7.8, 0, 7.4, 0);
    batch.box("hazard", 1.34, 0.5, 7.8, 0, 6.5, 0);
    for (const side of [-2.6, 2.6]) batch.sphere("lamp", 0.2, -0.8, 6, side, 6);
  });
  const bore = new Mesh(
    new CylinderGeometry(4.3, 4.3, 46, 14, 1, true),
    new MeshBasicMaterial({ color: "#050302", side: BackSide }),
  );
  const middle = trackPoint(plan, plan.startAngle - 0.06);
  bore.position.set(middle.x, middle.y + 1.6, middle.z);
  bore.rotation.set(0, middle.yaw, Math.PI / 2, "YXZ");
  bore.name = "portal-bore";
  group.add(bore);
}

/** The car, built around its floor at y = 0 with +x forward and +z the open, inward side. */
function buildCar(materials: FactoryMaterials): { car: Group; wheels: Group[] } {
  const batch = new Batch();
  const half = CAR_LENGTH / 2;
  const wide = CAR_WIDTH / 2;
  // Underframe and floor.
  ibeam(batch, "bronzeDark", [-half, -0.28, -wide + 0.25], [half, -0.28, -wide + 0.25], 0.36, 0.2);
  ibeam(batch, "bronzeDark", [-half, -0.28, wide - 0.25], [half, -0.28, wide - 0.25], 0.36, 0.2);
  batch.box("iron", CAR_LENGTH, 0.08, CAR_WIDTH, 0, -0.04, 0);
  batch.box("hazard", CAR_LENGTH, 0.085, 0.16, 0, -0.04, wide - 0.08);
  for (const end of [-half - 0.2, half + 0.2]) {
    batch.box("bronze", 0.3, 0.5, CAR_WIDTH - 0.2, end, -0.3, 0);
    batch.cyl("steel", 0.13, 0.5, end + Math.sign(end) * 0.3, -0.3, -0.7, "x", 10);
    batch.cyl("steel", 0.13, 0.5, end + Math.sign(end) * 0.3, -0.3, 0.7, "x", 10);
  }
  // Corner and door posts, the roof and its ribs.
  for (const x of [-half + 0.1, -1.2, 1.2, half - 0.1]) {
    batch.box("bronzeDark", 0.14, 2.5, 0.14, x, 1.25, -wide + 0.07);
    if (Math.abs(x) > 2) batch.box("bronzeDark", 0.14, 2.5, 0.14, x, 1.25, wide - 0.07);
  }
  batch.box("bronze", CAR_LENGTH + 0.5, 0.1, CAR_WIDTH + 0.5, 0, 2.55, 0);
  batch.box("bronzeDark", CAR_LENGTH - 1.2, 0.34, 1.2, 0, 2.77, 0);
  for (let rib = -3; rib <= 3; rib += 1) batch.box("iron", 0.08, 0.1, CAR_WIDTH + 0.3, rib * 1.1, 2.47, 0);
  // The wall side: a waist of riveted plate with a rail of windows above it.
  boltedPlate(batch, "bronze", CAR_LENGTH - 0.2, 1.05, 0, 0.53, -wide + 0.04, "z");
  batch.box("bronzeDark", CAR_LENGTH - 0.2, 0.1, 0.12, 0, 1.1, -wide + 0.04);
  batch.box("bronzeDark", CAR_LENGTH - 0.2, 0.1, 0.12, 0, 2.2, -wide + 0.04);
  // The open side: a low plate at both ends, the doorway between, a grab rail.
  for (const x of [-2.5, 2.5]) boltedPlate(batch, "bronze", 2.4, 1.05, x, 0.53, wide - 0.04, "z");
  for (const x of [-2.5, 2.5]) rod(batch, "steel", [x - 1.2, 1.12, wide - 0.04], [x + 1.2, 1.12, wide - 0.04], 0.03);
  // The ends: plate below, an open window above, a headlamp.
  for (const end of [-half + 0.05, half - 0.05]) {
    boltedPlate(batch, "bronze", CAR_WIDTH - 0.2, 1.05, end, 0.53, 0, "x");
    batch.box("bronzeDark", 0.1, 0.1, CAR_WIDTH - 0.2, end, 1.1, 0);
    batch.cyl("brass", 0.2, 0.2, end + Math.sign(end) * 0.16, 2.05, 0, "x", 12);
    batch.cyl("lamp", 0.15, 0.04, end + Math.sign(end) * 0.27, 2.05, 0, "x", 12);
  }
  // A bench along the wall side, a hand lever, and two lanterns under the roof.
  batch.box("rust", CAR_LENGTH - 2.4, 0.08, 0.5, 0, 0.5, -wide + 0.36);
  for (const x of [-2.2, 0, 2.2]) batch.box("iron", 0.06, 0.5, 0.46, x, 0.25, -wide + 0.36);
  batch.cyl("steel", 0.03, 1.05, half - 0.7, 0.52, -0.5, "y", 6);
  batch.sphere("brass", 0.07, half - 0.7, 1.08, -0.5, 6);
  for (const x of [-1.9, 1.9]) {
    rod(batch, "iron", [x, 2.5, 0], [x, 2.2, 0], 0.015, 4);
    batch.cyl("brass", 0.1, 0.16, x, 2.1, 0, "y", 8);
    batch.sphere("lamp", 0.07, x, 2.05, 0, 6);
  }
  const car = batch.build(materials, "tram-car");
  car.traverse((node) => { node.matrixAutoUpdate = false; });
  car.matrixAutoUpdate = true;

  // Two bogies whose wheels turn with the speed.
  const wheels: Group[] = [];
  for (const x of [-2.4, 2.4]) {
    const frame = new Batch();
    frame.box("iron", 1.9, 0.22, GAUGE + 0.3, x, -0.56, 0);
    frame.box("bronzeDark", 1.6, 0.3, 0.5, x, -0.5, 0);
    frame.cyl("steel", 0.2, 0.34, x, -0.78, 0, "z", 14);
    car.add(frame.build(materials, "bogie"));
    for (const offset of [-0.62, 0.62]) {
      const wheel = new Batch();
      for (const side of [-GAUGE / 2, GAUGE / 2]) {
        wheel.cyl("steel", 0.3, 0.1, 0, 0, side, "z", 16);
        wheel.cyl("iron", 0.34, 0.03, 0, 0, side + Math.sign(side) * 0.06, "z", 16);
        wheel.box("iron", 0.5, 0.07, 0.04, 0, 0, side - Math.sign(side) * 0.06);
      }
      wheel.cyl("iron", 0.06, GAUGE, 0, 0, 0, "z", 8);
      const turning = wheel.build(materials, "wheelset");
      turning.position.set(x + offset, -RAIL_DROP + 0.3, 0);
      car.add(turning);
      wheels.push(turning);
    }
  }
  return { car, wheels };
}

export function buildTram(plan: ShaftPlan, materials: FactoryMaterials): Tram {
  const group = new Group();
  group.name = "tram";
  const batch = new Batch();
  buildTrack(batch, plan);
  buildPortal(group, batch, plan);
  group.add(batch.build(materials, "tram-track"));
  const { car, wheels } = buildCar(materials);
  group.add(car);

  const lastStop = plan.stopAngles.length - 1;
  let angle = plan.startAngle + START_INSET;
  let speed = 0;
  let target = 0;
  let down = true;
  let dwell = 0;
  let docked: number | null = null;
  let passenger = false;
  let express: number | null = null;
  const quaternion = new Quaternion();
  const tilt = new Quaternion();
  const euler = new Euler();
  const zAxis = new Vector3(0, 0, 1);

  const place = () => {
    const point = trackPoint(plan, angle);
    car.position.set(point.x, point.y, point.z);
    quaternion.setFromEuler(euler.set(0, point.yaw, 0));
    tilt.setFromAxisAngle(zAxis, point.pitch);
    car.quaternion.copy(quaternion.multiply(tilt));
  };
  place();

  const leave = () => {
    if (docked === null) return;
    if (express !== null && express !== docked) {
      down = express > docked;
      target = express;
    } else {
      express = null;
      if (docked >= lastStop) down = false;
      else if (docked <= 0) down = true;
      target = docked + (down ? 1 : -1);
    }
    docked = null;
  };

  return {
    group,
    car,
    atStop: () => docked,
    nextStop: () => (docked !== null ? docked : target),
    headingDown: () => (docked === null ? down : docked < lastStop && (down || docked === 0)),
    leavesIn: () => (docked === null || passenger ? null : Math.max(0, dwell)),
    speed: () => speed,
    heading: () => trackPoint(plan, angle).yaw,
    setPassenger: (aboard) => {
      passenger = aboard;
      if (!aboard && docked !== null) dwell = DWELL_S;
    },
    rideOn: () => leave(),
    callTo: (stop) => {
      const wanted = Math.max(0, Math.min(lastStop, stop));
      if (docked === wanted) return;
      express = wanted;
      if (docked !== null) leave();
      else {
        const ahead = down ? plan.stopAngles[wanted] > angle : plan.stopAngles[wanted] < angle;
        if (!ahead) down = !down;
        target = wanted;
      }
    },
    seat: (out) => out.set(0.4, 0, 0.35).applyQuaternion(car.quaternion).add(car.position),
    placeAtStop: (stop) => {
      docked = Math.max(0, Math.min(lastStop, stop));
      angle = plan.stopAngles[docked];
      speed = 0;
      dwell = DWELL_S;
      express = null;
      place();
    },
    snapshot: () => ({ angle, target, down, docked }),
    restore: (state) => {
      angle = Math.max(plan.startAngle, Math.min(plan.endAngle, state.angle));
      target = Math.max(0, Math.min(lastStop, state.target));
      down = state.down;
      docked = state.docked === null ? null : Math.max(0, Math.min(lastStop, state.docked));
      if (docked !== null) angle = plan.stopAngles[docked];
      speed = 0;
      dwell = DWELL_S;
      express = null;
      place();
    },
    update: (dt) => {
      if (docked !== null) {
        if (passenger) return;
        dwell -= dt;
        if (dwell <= 0) leave();
        return;
      }
      const goal = plan.stopAngles[target];
      const remaining = trackMetres(angle, goal);
      const braking = Math.sqrt(2 * ACCELERATION * Math.max(0, remaining - 0.02));
      const wanted = Math.min(CRUISE_M_S, braking);
      speed = wanted > speed ? Math.min(wanted, speed + ACCELERATION * dt) : wanted;
      const travel = Math.min(remaining, Math.max(0.02, speed) * dt);
      angle += (goal > angle ? 1 : -1) * (travel / TRACK_RADIUS);
      for (const wheel of wheels) wheel.rotation.z -= ((goal > angle ? 1 : -1) * travel) / 0.3;
      if (remaining - travel < 0.01) {
        angle = goal;
        speed = 0;
        docked = target;
        dwell = DWELL_S;
        express = null;
      }
      place();
    },
    dispose: () => {
      group.traverse((node) => {
        const mesh = node as Mesh;
        if (mesh.geometry) mesh.geometry.dispose();
      });
    },
  };
}
