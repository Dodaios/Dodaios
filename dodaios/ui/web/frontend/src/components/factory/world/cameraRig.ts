import { Group, MathUtils, PerspectiveCamera, Vector3 } from "three";

import { WORKSHOP_IDS, type WorkshopId } from "../data/workshopRouter";
import { arrivalSpot } from "./catwalks";
import type { CollisionGrid } from "./collision";
import type { MoveInput, Player, ViewMode } from "./player";
import { AUDIT_CAMERA_PRESETS, type AuditCameraPresetId } from "./topology";
import type { Tram } from "./tram";
import type { Walk } from "./walk";

/**
 * Multi-Mode 3D Camera Rig (F083-F086):
 * - `"overview"`: Abyssal bird's-eye spherical orbit, pan, wheel zoom & smooth `focusWorkshop(id)`.
 * - `"walk"`: Catwalk 1st/3rd person inspector (`Player` + `Walk`) starting on W10 South Overlook.
 * - `"tram"`: Locked inside `TenWorksTram` looking out over the crimson chasm with mouse-look.
 * - `"follow"`: Smooth action chase cam tracking an active order's physical deliverable sled into W10.
 * Plus Playwright deterministic 20-angle & micro-jitter Audit API.
 */

export type CameraMode = "overview" | "walk" | "tram" | "follow";

/** Compatible with both `TenWorksTram` (`passengerPose`) and legacy `Tram` (`seat`). */
export interface TramCameraAnchor {
  heading(): number;
  passengerPose?: (target: Vector3) => { x: number; y: number; z: number; yaw: number };
  seat?: (target: Vector3) => Vector3;
  car?: Group;
}

export interface OrderPoseSource {
  getDeliverablePose(sessionId: string, outPos: Vector3, outDir: Vector3): boolean;
}

export interface CameraRigOptions {
  camera: PerspectiveCamera;
  host: HTMLElement;
  canvas: HTMLCanvasElement;
  walk: Walk;
  player: Player;
  tram: TramCameraAnchor;
  orderFlow: OrderPoseSource;
  initialMode?: CameraMode;
  onModeChange?: (mode: CameraMode) => void;
}

interface AuditOverride {
  basePos: Vector3;
  baseTarget: Vector3;
  fov: number;
  nudgeYaw: number;
  nudgePitch: number;
}

const MIN_RADIUS = 14;
const MAX_RADIUS = 115;
const MIN_ELEV = MathUtils.degToRad(8);
const MAX_ELEV = MathUtils.degToRad(82);
const DEFAULT_RADIUS = 58;
const DEFAULT_ELEV = MathUtils.degToRad(34);
const DEFAULT_AZIMUTH = 0.78;
const PAN_LIMIT = 68;
const TRAM_EYE_Y = 1.22;
const LOOK_RAD_PER_PX = 0.0042;
const KEY_TURN_RAD_S = 1.85;
const WORLD_UP = new Vector3(0, 1, 0);
const MOVE_KEYS = new Set([
  "KeyW", "KeyA", "KeyS", "KeyD", "Space", "ShiftLeft", "ShiftRight",
  "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
]);

function isTextEntry(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return Boolean(el && typeof el.closest === "function" && el.closest("input, textarea, select, [contenteditable=''], [contenteditable='true']"));
}

function shortestAngle(delta: number): number { return Math.atan2(Math.sin(delta), Math.cos(delta)); }

function sampleTramSeat(anchor: TramCameraAnchor, out: Vector3): number {
  if (anchor.passengerPose) {
    const pose = anchor.passengerPose(out);
    out.set(pose.x, pose.y, pose.z);
    return pose.yaw;
  }
  if (anchor.seat) anchor.seat(out);
  else if (anchor.car) out.copy(anchor.car.position);
  else out.set(0, 0, 0);
  return Math.atan2(out.x, out.z);
}

function wrapTramAnchor(anchor: TramCameraAnchor): Tram {
  const dummy = new Group();
  return {
    group: dummy, car: anchor.car ?? dummy,
    atStop: () => null, nextStop: () => 0, headingDown: () => true, leavesIn: () => null, speed: () => 0,
    heading: () => anchor.heading(), seat: (t: Vector3) => { sampleTramSeat(anchor, t); return t; },
    setPassenger: () => undefined, rideOn: () => undefined, callTo: () => undefined, placeAtStop: () => undefined,
    snapshot: () => ({ angle: 0, target: 0, down: true, docked: null }), restore: () => undefined,
    update: () => undefined, dispose: () => undefined,
  };
}

export class CameraRig {
  private readonly camera: PerspectiveCamera;
  private readonly host: HTMLElement;
  private readonly canvas: HTMLCanvasElement;
  private readonly walk: Walk;
  private readonly player: Player;
  private readonly tram: TramCameraAnchor;
  private readonly tramAdapter: Tram;
  private readonly orderFlow: OrderPoseSource;
  private readonly onModeChange?: (mode: CameraMode) => void;

  private mode: CameraMode;
  private enabled = true;
  private disposed = false;
  private walkReady = false;
  private auditOverride: AuditOverride | null = null;
  private collision: CollisionGrid | null = null;
  /** Where the person stands, by workshop, for the HUD. */
  private here: WorkshopId = "w10";

  private readonly orbit = {
    target: new Vector3(0, 3, 0), goalTarget: new Vector3(0, 3, 0),
    radius: DEFAULT_RADIUS, goalRadius: DEFAULT_RADIUS,
    azimuth: DEFAULT_AZIMUTH, goalAzimuth: DEFAULT_AZIMUTH,
    elev: DEFAULT_ELEV, goalElev: DEFAULT_ELEV,
  };
  private readonly tramView = { yaw: 0, pitch: -0.06, prevHeading: 0, ready: false };
  private readonly follow = {
    sessionId: null as string | null, dist: 9.5, yaw: 0, pitch: 0.24, ready: false,
    pos: new Vector3(), target: new Vector3(),
  };
  private readonly ptr = {
    button: null as number | null, shift: false, lastX: 0, lastY: 0,
    dragX: 0, dragY: 0, panX: 0, panY: 0, wheel: 0,
  };

  private readonly heldKeys = new Set<string>();
  private readonly tmpA = new Vector3();
  private readonly tmpB = new Vector3();
  private readonly tmpC = new Vector3();
  private readonly tmpD = new Vector3();
  private readonly moveScratch: MoveInput = { forward: 0, strafe: 0, run: false, jump: false, lookYaw: 0, lookPitch: 0 };

  constructor(options: CameraRigOptions) {
    this.camera = options.camera;
    this.host = options.host;
    this.canvas = options.canvas;
    this.walk = options.walk;
    this.player = options.player;
    this.tram = options.tram;
    this.tramAdapter = wrapTramAnchor(options.tram);
    this.orderFlow = options.orderFlow;
    this.onModeChange = options.onModeChange;
    this.mode = options.initialMode ?? "walk";

    // Keys are read on the window: after a click on the HUD the focus sits on a button or the
    // page, and walking must still work. Text fields and other overlays keep their keys.
    window.addEventListener("keydown", this.onKeyDown);
    window.addEventListener("keyup", this.onKeyUp);
    window.addEventListener("blur", this.onBlur);
    document.addEventListener("pointerlockchange", this.onLockChange);
    this.canvas.addEventListener("pointerdown", this.onPointerDown);
    window.addEventListener("pointermove", this.onPointerMove);
    window.addEventListener("pointerup", this.onPointerUp);
    this.canvas.addEventListener("wheel", this.onWheel, { passive: false });
    this.canvas.addEventListener("contextmenu", this.onContextMenu);

    this.applyOverviewImmediate();
    if (this.mode !== "overview") this.setMode(this.mode);
  }

  getMode(): CameraMode { return this.mode; }

  setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    if (!enabled) { this.heldKeys.clear(); this.ptr.button = null; this.releasePointer(); }
  }

  /** The pointer is captured for looking around. */
  isLooking(): boolean { return document.pointerLockElement === this.canvas; }

  releasePointer(): void {
    if (document.pointerLockElement === this.canvas) document.exitPointerLock();
  }

  /** What the person bumps into, once the world is built; re-checks where they stand. */
  setCollision(grid: CollisionGrid): void {
    this.collision = grid;
    this.player.collision = grid;
    if (this.walkReady) this.settle(this.player.position.x, this.player.position.y, this.player.position.z, this.player.yaw);
  }

  /** The workshop the person is at (or nearest to). */
  whereabouts(): WorkshopId { return this.here; }

  /** Put the person on a workshop's deck, looking into it. */
  travelTo(id: WorkshopId): void {
    const spot = arrivalSpot(id);
    this.auditOverride = null;
    if (this.mode !== "walk") { this.mode = "walk"; this.onModeChange?.("walk"); }
    this.settle(spot.x, spot.y, spot.z, spot.yaw);
    this.walkReady = true;
    this.player.aboard = false;
    this.player.figure.visible = this.player.view === "third";
    this.here = id;
  }

  /** Stand at the free place nearest to (x, y, z) that has floor under it. */
  private settle(x: number, y: number, z: number, yaw: number): void {
    const ground = this.walk.groundBelow(x, y + 1, z, 4);
    const feet = ground ? ground.y : y;
    const free = this.collision?.nearestFit(x, feet, z, (px, pz) => this.walk.footing(px, feet, pz) !== null) ?? { x, z };
    const footing = this.walk.footing(free.x, feet, free.z);
    this.player.place(free.x, footing ? footing.y : feet, free.z, yaw);
    this.player.footing = footing?.patch ?? ground?.patch ?? null;
  }

  setMode(next: CameraMode): void {
    if (this.disposed) return;
    const changed = next !== this.mode;
    const fromTram = this.mode === "tram";
    this.mode = next;
    this.auditOverride = null;
    this.ptr.button = null;
    if (next === "walk") {
      // Off the tram: on the deck of the workshop it stands at (or heads for).
      if (fromTram && this.tramStop !== null) this.travelTo(WORKSHOP_IDS[this.tramStop()] ?? "w10");
      this.ensureWalkSpawn();
      this.player.aboard = false;
      this.player.figure.visible = this.player.view === "third";
    } else {
      this.player.figure.visible = false;
    }
    if (next === "tram") this.initTramView();
    if (next === "follow") this.follow.ready = false;
    if (changed) this.onModeChange?.(next);
  }

  toggleWalkView(): ViewMode {
    this.player.view = this.player.view === "first" ? "third" : "first";
    this.player.figure.visible = this.mode === "walk" && this.player.view === "third";
    return this.player.view;
  }

  setWalkView(view: ViewMode): void {
    this.player.view = view;
    this.player.figure.visible = this.mode === "walk" && view === "third";
  }

  setFollowedOrder(sessionId: string | null): void {
    if (this.follow.sessionId !== sessionId) { this.follow.sessionId = sessionId; this.follow.ready = false; }
  }

  followOrder(sessionId: string): void { this.setFollowedOrder(sessionId); this.setMode("follow"); }

  /** Smoothly glide overview orbit to frame one of the 10 workshops heroically. */
  focusWorkshop(id: WorkshopId, immediate = false): void {
    const preset = AUDIT_CAMERA_PRESETS[id];
    if (!preset) return;
    this.auditOverride = null;
    if (this.mode !== "overview") this.setMode("overview");

    const pos = this.tmpA.set(preset.position[0], preset.position[1], preset.position[2]);
    const tgt = this.tmpB.set(preset.target[0], preset.target[1], preset.target[2]);
    const off = this.tmpC.subVectors(pos, tgt);
    const dist = MathUtils.clamp(off.length(), MIN_RADIUS, MAX_RADIUS);
    this.orbit.goalTarget.copy(tgt);
    this.orbit.goalRadius = dist;
    this.orbit.goalElev = MathUtils.clamp(Math.asin(MathUtils.clamp(off.y / Math.max(dist, 1e-4), -1, 1)), MIN_ELEV, MAX_ELEV);
    this.orbit.goalAzimuth = this.orbit.azimuth + shortestAngle(Math.atan2(off.x, off.z) - this.orbit.azimuth);

    if (immediate) {
      this.orbit.target.copy(this.orbit.goalTarget);
      this.orbit.radius = this.orbit.goalRadius;
      this.orbit.elev = this.orbit.goalElev;
      this.orbit.azimuth = this.orbit.goalAzimuth;
      this.applyOverviewImmediate();
    }
  }

  /** Playwright Audit API: teleport cleanly to one of the 20 fixed audit presets. */
  auditSetAngle(presetId: string): boolean {
    const preset = AUDIT_CAMERA_PRESETS[presetId as AuditCameraPresetId];
    if (!preset) return false;
    this.auditOverride = {
      basePos: new Vector3(preset.position[0], preset.position[1], preset.position[2]),
      baseTarget: new Vector3(preset.target[0], preset.target[1], preset.target[2]),
      fov: preset.fov ?? 46, nudgeYaw: 0, nudgePitch: 0,
    };
    this.player.figure.visible = false;
    this.applyAuditOverride();
    return true;
  }

  /** Playwright Audit API: apply deterministic sub-degree angular perturbation (radians). */
  auditNudgeCamera(dYaw: number, dPitch: number): void {
    if (!this.auditOverride) {
      const fwd = this.tmpA.set(0, 0, -1).applyQuaternion(this.camera.quaternion).normalize();
      this.auditOverride = {
        basePos: this.camera.position.clone(),
        baseTarget: this.camera.position.clone().addScaledVector(fwd, 20),
        fov: this.camera.fov, nudgeYaw: 0, nudgePitch: 0,
      };
    }
    this.auditOverride.nudgeYaw = dYaw;
    this.auditOverride.nudgePitch = dPitch;
    this.applyAuditOverride();
  }

  auditClearOverride(): void {
    this.auditOverride = null;
    if (this.mode === "walk") this.player.figure.visible = this.player.view === "third";
  }

  update(dt: number, still: boolean, externalInput?: MoveInput): void {
    if (this.disposed) return;
    const safeDt = Math.min(0.05, Math.max(0, dt));
    if (this.auditOverride) {
      this.ptr.dragX = this.ptr.dragY = this.ptr.panX = this.ptr.panY = this.ptr.wheel = 0;
      this.applyAuditOverride();
      return;
    }
    if (this.mode === "overview") this.updateOverview(safeDt, still);
    else if (this.mode === "walk") this.updateWalk(safeDt, still, externalInput);
    else if (this.mode === "tram") this.updateTram(safeDt, externalInput);
    else this.updateFollow(safeDt, still);
    this.ptr.dragX = this.ptr.dragY = this.ptr.panX = this.ptr.panY = this.ptr.wheel = 0;
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    window.removeEventListener("keydown", this.onKeyDown);
    window.removeEventListener("keyup", this.onKeyUp);
    window.removeEventListener("blur", this.onBlur);
    document.removeEventListener("pointerlockchange", this.onLockChange);
    this.releasePointer();
    this.canvas.removeEventListener("pointerdown", this.onPointerDown);
    window.removeEventListener("pointermove", this.onPointerMove);
    window.removeEventListener("pointerup", this.onPointerUp);
    this.canvas.removeEventListener("wheel", this.onWheel);
    this.canvas.removeEventListener("contextmenu", this.onContextMenu);
    this.heldKeys.clear();
  }

  private updateOverview(dt: number, still: boolean): void {
    const o = this.orbit;
    const p = this.ptr;
    if (p.dragX !== 0 || p.dragY !== 0) {
      o.goalAzimuth -= p.dragX * LOOK_RAD_PER_PX;
      o.goalElev = MathUtils.clamp(o.goalElev + p.dragY * LOOK_RAD_PER_PX, MIN_ELEV, MAX_ELEV);
    }
    if (p.wheel !== 0) {
      o.goalRadius = MathUtils.clamp(o.goalRadius * Math.exp(p.wheel * 0.0012), MIN_RADIUS, MAX_RADIUS);
    }

    const sinA = Math.sin(o.azimuth);
    const cosA = Math.cos(o.azimuth);
    if (p.panX !== 0 || p.panY !== 0) {
      const s = o.radius * 0.0016;
      o.goalTarget.x += (-p.panX * cosA - p.panY * sinA) * s;
      o.goalTarget.z += (p.panX * sinA - p.panY * cosA) * s;
    }
    const fwd = (this.isHeld("KeyW", "ArrowUp") ? 1 : 0) - (this.isHeld("KeyS", "ArrowDown") ? 1 : 0);
    const right = (this.isHeld("KeyD", "ArrowRight") ? 1 : 0) - (this.isHeld("KeyA", "ArrowLeft") ? 1 : 0);
    if (fwd !== 0 || right !== 0) {
      const spd = (this.isHeld("ShiftLeft", "ShiftRight") ? 36 : 20) * (o.radius / DEFAULT_RADIUS) * dt;
      o.goalTarget.x += (-sinA * fwd + cosA * right) * spd;
      o.goalTarget.z += (-cosA * fwd - sinA * right) * spd;
    }
    const rLen = Math.hypot(o.goalTarget.x, o.goalTarget.z);
    if (rLen > PAN_LIMIT) { o.goalTarget.x *= PAN_LIMIT / rLen; o.goalTarget.z *= PAN_LIMIT / rLen; }

    const alpha = still ? 1 : 1 - Math.exp(-9.5 * dt);
    o.target.lerp(o.goalTarget, alpha);
    o.radius += (o.goalRadius - o.radius) * alpha;
    o.azimuth += (o.goalAzimuth - o.azimuth) * alpha;
    o.elev += (o.goalElev - o.elev) * alpha;
    this.setFov(50, still ? 1 : 0.14);
    this.applyOverviewImmediate();
  }

  private applyOverviewImmediate(): void {
    const o = this.orbit;
    const cosE = Math.cos(o.elev);
    this.camera.position.set(
      o.target.x + o.radius * cosE * Math.sin(o.azimuth),
      o.target.y + o.radius * Math.sin(o.elev),
      o.target.z + o.radius * cosE * Math.cos(o.azimuth),
    );
    this.camera.lookAt(o.target);
  }

  /** Where the tram is (or goes next), for getting off; set by the engine. */
  tramStop: (() => number) | null = null;

  private ensureWalkSpawn(): void {
    if (this.walkReady) return;
    // Everybody starts in the middle of the works: the south overlook of the final assembly.
    const spot = arrivalSpot("w10");
    this.settle(spot.x, spot.y, spot.z, spot.yaw);
    this.here = "w10";
    this.walkReady = true;
  }

  private nearestWorkshop(): WorkshopId {
    const p = this.player.position;
    let best: WorkshopId = "w10";
    let bestD = Infinity;
    for (const id of WORKSHOP_IDS) {
      const spot = arrivalSpot(id);
      const d = (spot.x - p.x) ** 2 + (spot.z - p.z) ** 2 + 4 * (spot.y - p.y) ** 2;
      if (d < bestD) { bestD = d; best = id; }
    }
    return best;
  }

  private updateWalk(dt: number, still: boolean, externalInput?: MoveInput): void {
    this.ensureWalkSpawn();
    this.player.update(dt, externalInput ?? this.readMoveInput(dt), this.walk, this.tramAdapter, still);
    this.player.applyCamera(this.camera, still, (x, y, z) => this.walk.footing(x, y, z, 2.5)?.y ?? null);
    this.here = this.nearestWorkshop();
  }

  private initTramView(): void {
    this.tramView.yaw = sampleTramSeat(this.tram, this.tmpA);
    this.tramView.prevHeading = this.tram.heading();
    this.tramView.pitch = -0.08;
    this.tramView.ready = true;
  }

  private updateTram(dt: number, externalInput?: MoveInput): void {
    if (!this.tramView.ready) this.initTramView();
    const heading = this.tram.heading();
    this.tramView.yaw += shortestAngle(heading - this.tramView.prevHeading);
    this.tramView.prevHeading = heading;
    const move = externalInput ?? this.readMoveInput(dt);
    this.tramView.yaw -= move.lookYaw;
    this.tramView.pitch = MathUtils.clamp(this.tramView.pitch - move.lookPitch, -1.1, 1.1);
    sampleTramSeat(this.tram, this.tmpA);
    this.camera.rotation.order = "YXZ";
    this.camera.position.set(this.tmpA.x, this.tmpA.y + TRAM_EYE_Y, this.tmpA.z);
    this.camera.rotation.set(this.tramView.pitch, this.tramView.yaw, 0);
    this.setFov(54, 0.2);
  }

  private updateFollow(dt: number, still: boolean): void {
    const f = this.follow;
    if (this.ptr.dragX !== 0 || this.ptr.dragY !== 0) {
      f.yaw -= this.ptr.dragX * LOOK_RAD_PER_PX;
      f.pitch = MathUtils.clamp(f.pitch + this.ptr.dragY * LOOK_RAD_PER_PX, 0.06, 1.05);
    }
    if (this.ptr.wheel !== 0) f.dist = MathUtils.clamp(f.dist * Math.exp(this.ptr.wheel * 0.0012), 5.0, 22.0);

    const pos = this.tmpA;
    const dir = this.tmpB;
    if (f.sessionId === null || !this.orderFlow.getDeliverablePose(f.sessionId, pos, dir)) {
      const fb = AUDIT_CAMERA_PRESETS.follow_deliverable;
      this.tmpC.set(fb.position[0], fb.position[1], fb.position[2]);
      this.tmpD.set(fb.target[0], fb.target[1], fb.target[2]);
    } else {
      const az = Math.atan2(-dir.x, -dir.z) + f.yaw;
      const horiz = Math.cos(f.pitch) * f.dist;
      const vert = Math.sin(f.pitch) * f.dist + 1.6;
      this.tmpC.set(pos.x + Math.sin(az) * horiz, pos.y + vert, pos.z + Math.cos(az) * horiz);
      this.tmpD.copy(pos).addScaledVector(dir, 2.2);
      this.tmpD.y += 0.35;
    }

    if (!f.ready || still) { f.pos.copy(this.tmpC); f.target.copy(this.tmpD); f.ready = true; }
    else { const a = 1 - Math.exp(-7.5 * dt); f.pos.lerp(this.tmpC, a); f.target.lerp(this.tmpD, a); }
    this.setFov(48, still ? 1 : 0.16);
    this.camera.position.copy(f.pos);
    this.camera.lookAt(f.target);
  }

  private applyAuditOverride(): void {
    const ov = this.auditOverride;
    if (!ov) return;
    if (Math.abs(this.camera.fov - ov.fov) > 0.01) { this.camera.fov = ov.fov; this.camera.updateProjectionMatrix(); }
    const dir = this.tmpA.subVectors(ov.baseTarget, ov.basePos);
    const dist = Math.max(0.01, dir.length());
    dir.divideScalar(dist);
    if (ov.nudgeYaw !== 0) dir.applyAxisAngle(WORLD_UP, ov.nudgeYaw);
    if (ov.nudgePitch !== 0) {
      const right = this.tmpB.crossVectors(dir, WORLD_UP);
      if (right.lengthSq() < 1e-6) right.set(1, 0, 0); else right.normalize();
      dir.applyAxisAngle(right, ov.nudgePitch);
    }
    this.camera.position.copy(ov.basePos);
    this.camera.lookAt(this.tmpC.copy(ov.basePos).addScaledVector(dir, dist));
  }

  private setFov(targetFov: number, alpha: number): void {
    if (Math.abs(this.camera.fov - targetFov) > 0.05) {
      this.camera.fov += (targetFov - this.camera.fov) * alpha;
      this.camera.updateProjectionMatrix();
    }
  }

  private readMoveInput(dt: number): MoveInput {
    const m = this.moveScratch;
    m.forward = (this.isHeld("KeyW") ? 1 : 0) - (this.isHeld("KeyS") ? 1 : 0);
    m.strafe = (this.isHeld("KeyD") ? 1 : 0) - (this.isHeld("KeyA") ? 1 : 0);
    m.run = this.isHeld("ShiftLeft", "ShiftRight");
    m.jump = this.isHeld("Space");
    m.lookYaw = this.ptr.dragX * LOOK_RAD_PER_PX + ((this.isHeld("ArrowRight") ? 1 : 0) - (this.isHeld("ArrowLeft") ? 1 : 0)) * KEY_TURN_RAD_S * dt;
    m.lookPitch = this.ptr.dragY * LOOK_RAD_PER_PX + ((this.isHeld("ArrowDown") ? 1 : 0) - (this.isHeld("ArrowUp") ? 1 : 0)) * KEY_TURN_RAD_S * 0.65 * dt;
    return m;
  }

  private isHeld(...codes: string[]): boolean { return codes.some((code) => this.heldKeys.has(code)); }

  /** A key meant for the world: on the world, the page, or the Factory's own HUD, never in a field. */
  private ownsKey(e: KeyboardEvent): boolean {
    if (!this.enabled || isTextEntry(e.target) || e.ctrlKey || e.metaKey || e.altKey) return false;
    if (!this.host.isConnected || this.host.getClientRects().length === 0) return false;
    const el = e.target as HTMLElement | null;
    if (!el || el === document.body || el === document.documentElement) return true;
    if (typeof el.closest !== "function") return false;
    return this.host.contains(el) || el.closest(".factory-hud") !== null;
  }

  private readonly onKeyDown = (e: KeyboardEvent): void => {
    if (!this.ownsKey(e)) return;
    if (e.code === "KeyV" && !e.repeat && this.mode === "walk") { e.preventDefault(); this.toggleWalkView(); return; }
    if (MOVE_KEYS.has(e.code)) { this.heldKeys.add(e.code); e.preventDefault(); }
  };
  private readonly onKeyUp = (e: KeyboardEvent): void => { this.heldKeys.delete(e.code); };
  private readonly onLockChange = (): void => { this.onModeChange?.(this.mode); };
  private readonly onBlur = (): void => { this.heldKeys.clear(); this.ptr.button = null; };
  private readonly onPointerUp = (): void => { this.ptr.button = null; };
  private readonly onContextMenu = (e: Event): void => { e.preventDefault(); };

  private readonly onPointerDown = (e: PointerEvent): void => {
    if (!this.enabled || this.auditOverride) return;
    this.host.focus({ preventScroll: true });
    this.ptr.button = e.button; this.ptr.shift = e.shiftKey; this.ptr.lastX = e.clientX; this.ptr.lastY = e.clientY;
    // A click in the world captures the mouse for looking around, like a game; Esc gives it back.
    if (e.button === 0 && (this.mode === "walk" || this.mode === "tram") && !this.isLooking()) {
      try {
        const asked = this.canvas.requestPointerLock() as unknown;
        if (asked instanceof Promise) asked.catch(() => undefined); // Refused: dragging still looks around.
      } catch {
        // This shell gives no pointer capture: dragging still looks around.
      }
    }
  };

  private readonly onPointerMove = (e: PointerEvent): void => {
    if (!this.enabled || this.auditOverride) return;
    if (this.isLooking()) { this.ptr.dragX += e.movementX; this.ptr.dragY += e.movementY; return; }
    if (this.ptr.button === null) return;
    const dx = e.clientX - this.ptr.lastX;
    const dy = e.clientY - this.ptr.lastY;
    this.ptr.lastX = e.clientX; this.ptr.lastY = e.clientY;
    if (this.mode === "overview" && (this.ptr.button === 2 || this.ptr.button === 1 || this.ptr.shift)) {
      this.ptr.panX += dx; this.ptr.panY += dy;
    } else if (this.ptr.button === 0) {
      this.ptr.dragX += dx; this.ptr.dragY += dy;
    }
  };

  private readonly onWheel = (e: WheelEvent): void => {
    if (!this.enabled || this.auditOverride || this.mode === "tram") return;
    e.preventDefault();
    if (this.mode === "walk") { this.player.zoom(MathUtils.clamp(e.deltaY, -240, 240)); return; }
    this.ptr.wheel += MathUtils.clamp(e.deltaY, -240, 240);
  };
}
