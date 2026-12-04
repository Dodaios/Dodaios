import {
  AdditiveBlending, BoxGeometry, CatmullRomCurve3, ConeGeometry, CylinderGeometry, Group,
  InstancedMesh, Matrix4, Mesh, MeshBasicMaterial, MeshStandardMaterial, PointLight,
  Quaternion, Vector3, type BufferGeometry, type Material,
} from "three";

import type { WorkshopId } from "../data/workshopRouter";
import type { GlbKit } from "./glbKit";
import { SHAFT_WALL_RADIUS, SPECIALIST_SITES, TRAM_LOOP_RADIUS, buildTramLoopCurve } from "./topology";

/**
 * 10-Station Outer Works Tram Loop & Animated Brass-and-Iron Rail Car (F057).
 *
 * Stamps the curving elevated viaduct around `buildTramLoopCurve()` via a
 * single `GlbKit.stampInstanced("rail_viaduct", ...)` pass + instanced shaft
 * wall cantilever brackets, and drives the real Blender `works_tram.glb` car
 * with warm glowing tungsten headlamps and interior amber cabin lighting across
 * all 10 named stations (`w01`–`w09` plus Station 9 at the `w10` South Overlook).
 */

export interface TenWorksTramStation {
  readonly stopIndex: number;
  readonly workshopId: WorkshopId;
  readonly name: string;
  readonly angleDeg: number;
  readonly radius: number;
  readonly y: number;
  readonly u: number;
}

export interface TenWorksTramState {
  u: number;
  target: number;
  forward: boolean;
  docked: number | null;
}

export interface TenWorksTram {
  readonly group: Group;
  readonly car: Group;
  readonly stations: readonly TenWorksTramStation[];
  update(dt: number, still: boolean): void;
  callTo(stopIndex: number): void;
  rideOn(): void;
  setPassenger(aboard: boolean): void;
  placeAtStop(stopIndex: number): void;
  atStop(): number | null;
  nextStop(): number;
  leavesIn(): number | null;
  heading(): number;
  headingDown(): boolean;
  speed(): number;
  passengerPose(target: Vector3): { x: number; y: number; z: number; yaw: number };
  snapshot(): TenWorksTramState;
  restore(state: TenWorksTramState): void;
  dispose(): void;
}

const STATION_NAMES: readonly string[] = [
  "Syntax Foundry", "Code Assembly", "App Surface Works", "Glass Diagram Works",
  "Sound Rolling Mill", "Image Printing Works", "Film Works", "3D Model Works",
  "Game World Works", "Final Assembly Overlook",
];

/** Physical forward order of the 10 stations along `buildTramLoopCurve()`. */
const LOOP_ORDER: readonly number[] = [0, 1, 2, 3, 4, 9, 5, 6, 7, 8];

const VIADUCT_SEGMENTS = 36;
const VIADUCT_MODULE_LEN = 10.0;
const VIADUCT_RAIL_TOP_LOCAL_Y = 1.462;
const TRAM_TREAD_LOCAL_Y = 0.035;
const TRAM_FLOOR_LOCAL_Y = 0.896;
const VIADUCT_DROP_Y = TRAM_FLOOR_LOCAL_Y - TRAM_TREAD_LOCAL_Y + VIADUCT_RAIL_TOP_LOCAL_Y;

const CRUISE_M_S = 11.5;
const ACCEL_M_S2 = 2.6;
const DWELL_S = 5.5;
const SOUTH_OVERLOOK_DEG = 200;
const SOUTH_OVERLOOK_R = TRAM_LOOP_RADIUS - 1.5;
const SOUTH_OVERLOOK_Y = 3.0;
const DEG = Math.PI / 180;

const _worldUp = new Vector3(0, 1, 0);
const _p0 = new Vector3();
const _p1 = new Vector3();
const _mid = new Vector3();
const _fwd = new Vector3();
const _right = new Vector3();
const _up = new Vector3();
const _basis = new Matrix4();
const _scale = new Vector3();
const _localSeat = new Vector3(0.35, TRAM_FLOOR_LOCAL_Y, 0.42);

function wrapU(u: number): number {
  const m = u % 1;
  return m < 0 ? m + 1 : m;
}

function shortestDeltaU(fromU: number, toU: number): number {
  let d = wrapU(toU) - wrapU(fromU);
  if (d >= 0.5) d -= 1;
  if (d < -0.5) d += 1;
  return d;
}

function directionalDeltaU(fromU: number, toU: number, dir: 1 | -1): number {
  return dir > 0 ? wrapU(toU - fromU) : wrapU(fromU - toU);
}

function findNearestU(curve: CatmullRomCurve3, target: Vector3): number {
  const samples = 720;
  let bestU = 0;
  let bestDistSq = Number.POSITIVE_INFINITY;
  const probe = new Vector3();
  for (let i = 0; i < samples; i += 1) {
    const u = i / samples;
    curve.getPointAt(u, probe);
    const dSq = probe.distanceToSquared(target);
    if (dSq < bestDistSq) {
      bestDistSq = dSq;
      bestU = u;
    }
  }
  let lo = bestU - 1 / samples;
  let hi = bestU + 1 / samples;
  const pA = new Vector3();
  const pB = new Vector3();
  for (let iter = 0; iter < 16; iter += 1) {
    const m1 = lo + (hi - lo) / 3;
    const m2 = hi - (hi - lo) / 3;
    curve.getPointAt(wrapU(m1), pA);
    curve.getPointAt(wrapU(m2), pB);
    if (pA.distanceToSquared(target) < pB.distanceToSquared(target)) hi = m2;
    else lo = m1;
  }
  return wrapU((lo + hi) * 0.5);
}

function buildStations(curve: CatmullRomCurve3): TenWorksTramStation[] {
  const list: TenWorksTramStation[] = SPECIALIST_SITES.map((site, idx) => ({
    stopIndex: idx,
    workshopId: site.id,
    name: STATION_NAMES[idx],
    angleDeg: site.angleDeg,
    radius: TRAM_LOOP_RADIUS,
    y: site.y,
    u: findNearestU(
      curve,
      new Vector3(Math.cos(site.angleRad) * TRAM_LOOP_RADIUS, site.y, Math.sin(site.angleRad) * TRAM_LOOP_RADIUS),
    ),
  }));
  const rad = SOUTH_OVERLOOK_DEG * DEG;
  list.push({
    stopIndex: 9,
    workshopId: "w10",
    name: STATION_NAMES[9],
    angleDeg: SOUTH_OVERLOOK_DEG,
    radius: SOUTH_OVERLOOK_R,
    y: SOUTH_OVERLOOK_Y,
    u: findNearestU(
      curve,
      new Vector3(Math.cos(rad) * SOUTH_OVERLOOK_R, SOUTH_OVERLOOK_Y, Math.sin(rad) * SOUTH_OVERLOOK_R),
    ),
  });
  return list;
}

function composeTrackBasis(p0: Vector3, p1: Vector3, outQuat: Quaternion): number {
  _fwd.subVectors(p1, p0);
  const len = _fwd.length();
  if (len > 1e-6) _fwd.divideScalar(len);
  else _fwd.set(1, 0, 0);
  _right.crossVectors(_fwd, _worldUp).normalize();
  _up.crossVectors(_right, _fwd).normalize();
  _basis.makeBasis(_fwd, _up, _right);
  outQuat.setFromRotationMatrix(_basis);
  return len;
}

function buildViaductLoop(
  kit: GlbKit, curve: CatmullRomCurve3, parent: Group,
  ownedGeoms: BufferGeometry[], ownedMats: Material[], ownedInstanced: InstancedMesh[],
): void {
  const viaductMatrices: Matrix4[] = [];
  const bracketMatrices: Matrix4[] = [];
  const segQuat = new Quaternion();
  const wallR = SHAFT_WALL_RADIUS - 3.5;

  for (let i = 0; i < VIADUCT_SEGMENTS; i += 1) {
    curve.getPointAt(i / VIADUCT_SEGMENTS, _p0);
    curve.getPointAt(((i + 1) % VIADUCT_SEGMENTS) / VIADUCT_SEGMENTS, _p1);
    const chord = composeTrackBasis(_p0, _p1, segQuat);
    _mid.addVectors(_p0, _p1).multiplyScalar(0.5).addScaledVector(_up, -VIADUCT_DROP_Y);
    const scaleX = Math.max(0.2, chord / VIADUCT_MODULE_LEN);
    viaductMatrices.push(new Matrix4().compose(_mid.clone(), segQuat.clone(), _scale.set(scaleX, 1, 1)));

    if (i % 3 === 0) {
      const ang = Math.atan2(_mid.z, _mid.x);
      const trackNode = new Vector3(_mid.x, _mid.y + 0.35, _mid.z);
      const wallNode = new Vector3(Math.cos(ang) * wallR, _mid.y - 7.5, Math.sin(ang) * wallR);
      const bQuat = new Quaternion();
      const bLen = composeTrackBasis(trackNode, wallNode, bQuat);
      bracketMatrices.push(
        new Matrix4().compose(new Vector3().addVectors(trackNode, wallNode).multiplyScalar(0.5), bQuat, new Vector3(bLen, 0.42, 0.36)),
      );
    }
  }

  if (kit.has("rail_viaduct")) {
    kit.stampInstanced("rail_viaduct", viaductMatrices, parent, "tram-viaduct");
  } else {
    const geom = new BoxGeometry(VIADUCT_MODULE_LEN, 0.6, 2.8);
    const mat = new MeshStandardMaterial({ color: "#252930", metalness: 0.82, roughness: 0.45 });
    const inst = new InstancedMesh(geom, mat, viaductMatrices.length);
    inst.name = "tram-viaduct:fallback";
    for (let i = 0; i < viaductMatrices.length; i += 1) inst.setMatrixAt(i, viaductMatrices[i]);
    inst.instanceMatrix.needsUpdate = true;
    parent.add(inst);
    ownedGeoms.push(geom);
    ownedMats.push(mat);
    ownedInstanced.push(inst);
  }

  const braceGeom = new BoxGeometry(1, 1, 1);
  const braceMat = new MeshStandardMaterial({ color: "#1d2128", metalness: 0.84, roughness: 0.44 });
  const braces = new InstancedMesh(braceGeom, braceMat, bracketMatrices.length);
  braces.name = "tram-viaduct:wall-brackets";
  for (let i = 0; i < bracketMatrices.length; i += 1) braces.setMatrixAt(i, bracketMatrices[i]);
  braces.instanceMatrix.needsUpdate = true;
  braces.computeBoundingBox();
  braces.computeBoundingSphere();
  parent.add(braces);
  ownedGeoms.push(braceGeom);
  ownedMats.push(braceMat);
  ownedInstanced.push(braces);
}

interface TramLightingRig {
  readonly frontBeam: MeshBasicMaterial;
  readonly rearBeam: MeshBasicMaterial;
  readonly frontLens: MeshStandardMaterial;
  readonly rearLens: MeshStandardMaterial;
}

function buildTramCar(
  kit: GlbKit, ownedGeoms: BufferGeometry[], ownedMats: Material[],
): { car: Group; lighting: TramLightingRig } {
  const car = new Group();
  car.name = "ten-works-tram-car";

  if (kit.has("works_tram")) {
    car.add(kit.clone("works_tram"));
  } else {
    const bodyGeom = new BoxGeometry(6.6, 2.4, 2.5);
    const bodyMat = new MeshStandardMaterial({ color: "#8e6830", metalness: 0.85, roughness: 0.35 });
    const body = new Mesh(bodyGeom, bodyMat);
    body.position.set(0, 1.8, 0);
    car.add(body);
    ownedGeoms.push(bodyGeom);
    ownedMats.push(bodyMat);
  }

  const lensGeom = new CylinderGeometry(0.11, 0.11, 0.03, 12);
  lensGeom.rotateZ(Math.PI * 0.5);
  const coneGeom = new ConeGeometry(1.15, 7.2, 16, 1, true);
  coneGeom.translate(0, -3.6, 0);
  coneGeom.rotateZ(Math.PI * 0.5);
  ownedGeoms.push(lensGeom, coneGeom);

  const frontLens = new MeshStandardMaterial({ color: "#ffe4a8", emissive: "#ffad33", emissiveIntensity: 2.3, roughness: 0.15, toneMapped: false });
  const rearLens = new MeshStandardMaterial({ color: "#ff9b5c", emissive: "#d95b1e", emissiveIntensity: 1.25, roughness: 0.2, toneMapped: false });
  const frontBeam = new MeshBasicMaterial({ color: "#ffc86b", transparent: true, opacity: 0.14, depthWrite: false, blending: AdditiveBlending, toneMapped: false });
  const rearBeam = new MeshBasicMaterial({ color: "#ff8c3a", transparent: true, opacity: 0.04, depthWrite: false, blending: AdditiveBlending, toneMapped: false });
  ownedMats.push(frontLens, rearLens, frontBeam, rearBeam);

  for (const [sign, lMat, bMat, tag] of [
    [1, frontLens, frontBeam, "front"],
    [-1, rearLens, rearBeam, "rear"],
  ] as const) {
    const lens = new Mesh(lensGeom, lMat);
    lens.position.set(sign * 3.29, 1.44, 0);
    lens.name = `tram-headlamp-${tag}`;
    car.add(lens);
    const beam = new Mesh(coneGeom, bMat);
    beam.position.set(sign * 3.31, 1.44, 0);
    if (sign < 0) beam.rotation.y = Math.PI;
    beam.renderOrder = 6;
    beam.name = `tram-beam-${tag}`;
    car.add(beam);
  }

  const ceilingGeom = new BoxGeometry(4.2, 0.04, 0.72);
  const ceilingMat = new MeshStandardMaterial({ color: "#ffd98a", emissive: "#ff9c28", emissiveIntensity: 1.65, roughness: 0.25, toneMapped: false });
  const ceiling = new Mesh(ceilingGeom, ceilingMat);
  ceiling.position.set(0, 2.42, 0);
  ceiling.name = "tram-interior-glow";
  car.add(ceiling);
  ownedGeoms.push(ceilingGeom);
  ownedMats.push(ceilingMat);

  const cabinLight = new PointLight("#ffae42", 6.5, 16, 2);
  cabinLight.position.set(0, 2.05, 0);
  car.add(cabinLight);

  return { car, lighting: { frontBeam, rearBeam, frontLens, rearLens } };
}

export function buildTenWorksTram(kit: GlbKit): TenWorksTram {
  const group = new Group();
  group.name = "ten-works-tram";
  const ownedGeoms: BufferGeometry[] = [];
  const ownedMats: Material[] = [];
  const ownedInstanced: InstancedMesh[] = [];

  const curve = buildTramLoopCurve();
  const loopLength = curve.getLength();
  const stations = buildStations(curve);

  buildViaductLoop(kit, curve, group, ownedGeoms, ownedMats, ownedInstanced);
  const { car, lighting } = buildTramCar(kit, ownedGeoms, ownedMats);
  group.add(car);

  const lastStop = stations.length - 1;
  const clampStop = (stop: number): number => Math.max(0, Math.min(lastStop, Math.round(stop)));
  const nextInLoop = (stop: number, d: 1 | -1): number => {
    const pos = LOOP_ORDER.indexOf(stop);
    return LOOP_ORDER[(pos < 0 ? 0 : pos + d + LOOP_ORDER.length) % LOOP_ORDER.length];
  };

  let u = stations[0].u;
  let speedMps = 0;
  let dir: 1 | -1 = 1;
  let docked: number | null = 0;
  let targetStop = nextInLoop(0, 1);
  let dwell = DWELL_S;
  let passenger = false;
  let express: number | null = null;
  let currentHeading = 0;
  const carQuat = new Quaternion();

  const syncLamps = (): void => {
    const forward = dir > 0;
    lighting.frontBeam.opacity = forward ? 0.14 : 0.04;
    lighting.rearBeam.opacity = forward ? 0.04 : 0.14;
    lighting.frontLens.emissiveIntensity = forward ? 2.3 : 1.25;
    lighting.rearLens.emissiveIntensity = forward ? 1.25 : 2.3;
  };

  const placeCar = (): void => {
    curve.getPointAt(wrapU(u - 0.0025), _p0);
    curve.getPointAt(wrapU(u + 0.0025), _p1);
    composeTrackBasis(_p0, _p1, carQuat);
    curve.getPointAt(u, _mid);
    car.position.copy(_mid).addScaledVector(_up, -TRAM_FLOOR_LOCAL_Y);
    car.quaternion.copy(carQuat);
    currentHeading = Math.atan2(-_fwd.z, _fwd.x);
    syncLamps();
  };
  placeCar();

  const depart = (): void => {
    if (docked === null) return;
    if (express !== null && express !== docked) {
      dir = shortestDeltaU(u, stations[express].u) >= 0 ? 1 : -1;
      targetStop = express;
    } else {
      express = null;
      dir = 1;
      targetStop = nextInLoop(docked, dir);
    }
    docked = null;
    syncLamps();
  };

  return {
    group,
    car,
    stations,
    update: (dt: number, still: boolean): void => {
      if (still) return;
      const stepDt = Math.min(Math.max(dt, 0), 0.1);
      if (stepDt <= 0) return;
      if (docked !== null) {
        if (passenger) return;
        dwell -= stepDt;
        if (dwell <= 0) depart();
        return;
      }
      const goalU = stations[targetStop].u;
      const remainingM = directionalDeltaU(u, goalU, dir) * loopLength;
      const wanted = Math.min(CRUISE_M_S, Math.sqrt(2 * ACCEL_M_S2 * Math.max(0, remainingM - 0.02)));
      speedMps = wanted > speedMps ? Math.min(wanted, speedMps + ACCEL_M_S2 * stepDt) : wanted;
      const travelM = Math.min(remainingM, Math.max(0.02, speedMps) * stepDt);
      if (remainingM - travelM <= 0.015) {
        u = goalU;
        speedMps = 0;
        docked = targetStop;
        dwell = DWELL_S;
        express = null;
      } else {
        u = wrapU(u + dir * (travelM / loopLength));
      }
      placeCar();
    },
    callTo: (stopIndex: number): void => {
      const wanted = clampStop(stopIndex);
      if (docked === wanted) return;
      express = wanted;
      if (docked !== null) depart();
      else {
        dir = shortestDeltaU(u, stations[wanted].u) >= 0 ? 1 : -1;
        targetStop = wanted;
        syncLamps();
      }
    },
    rideOn: () => depart(),
    setPassenger: (aboard: boolean) => {
      passenger = aboard;
      if (!aboard && docked !== null) dwell = DWELL_S;
    },
    placeAtStop: (stopIndex: number) => {
      const idx = clampStop(stopIndex);
      docked = idx;
      u = stations[idx].u;
      dir = 1;
      targetStop = nextInLoop(idx, 1);
      speedMps = 0;
      dwell = DWELL_S;
      express = null;
      placeCar();
    },
    atStop: () => docked,
    nextStop: () => (docked !== null ? docked : targetStop),
    leavesIn: () => (docked === null || passenger ? null : Math.max(0, dwell)),
    heading: () => currentHeading,
    headingDown: () => dir > 0,
    speed: () => speedMps,
    passengerPose: (target: Vector3) => {
      target.copy(_localSeat).applyQuaternion(car.quaternion).add(car.position);
      return { x: target.x, y: target.y, z: target.z, yaw: Math.atan2(target.x, target.z) };
    },
    snapshot: () => ({ u, target: targetStop, forward: dir > 0, docked }),
    restore: (state: TenWorksTramState) => {
      u = wrapU(state.u);
      targetStop = clampStop(state.target);
      dir = state.forward ? 1 : -1;
      docked = state.docked === null ? null : clampStop(state.docked);
      if (docked !== null) u = stations[docked].u;
      speedMps = 0;
      dwell = DWELL_S;
      express = null;
      placeCar();
    },
    dispose: () => {
      for (const inst of ownedInstanced) inst.dispose();
      for (const geom of ownedGeoms) geom.dispose();
      for (const mat of ownedMats) mat.dispose();
    },
  };
}
