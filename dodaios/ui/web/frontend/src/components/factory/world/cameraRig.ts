import { MathUtils, PerspectiveCamera, Vector3 } from "three";

import { CollisionWorld, PLAYER_EYE_Y, PLAYER_RADIUS } from "../physics/collisionWorld";
import { BAY_ZS, HALL_CAMERA_PRESETS, HALL_HALF_X, HALL_HALF_Z, LINE_X, PLAYER_SPAWN, stationWorldCenter } from "../sim/hallLayout";
import type { StationId, Vec3 } from "../sim/types";

/**
 * Multi-Mode AAA Factory Camera Rig & Collision-Safe Character Controller.
 *
 * - `"walk"` (default): Third-person Factory Director walking freely across the
 *   hall with exact capsule-vs-AABB collision sliding, jump/gravity, and a
 *   spring-arm camera raycast that never clips through walls or machines.
 *   Scroll wheel zooms smoothly into first-person inspection.
 * - `"overview"`: Tactical RTS/Drone camera orbiting and panning seamlessly from
 *   full-hall panorama down to a 1 m close-up on individual printed code slabs.
 * - `"tram"`: Smooth overhead sky-rail inspection tour gliding at Y = 6.2 m
 *   around the entire Gigafactory perimeter with mouse-look.
 * - `"follow"`: Smooth action chase camera following an active order's newest
 *   printed code slab / assembly arm / showcase product through the chain.
 */

export type CameraMode = "overview" | "walk" | "tram" | "follow";

export interface DirectorState {
  readonly x: number;
  readonly y: number;
  readonly z: number;
  readonly yaw: number;
  readonly stride: number;
  readonly moving01: number;
  readonly grounded: boolean;
  readonly showAvatar: boolean;
}

export interface CameraRigOptions {
  readonly camera: PerspectiveCamera;
  readonly host: HTMLElement;
  readonly canvas: HTMLCanvasElement;
  readonly collision: CollisionWorld;
  readonly initialMode?: CameraMode;
  readonly onModeChange?: (mode: CameraMode) => void;
}

const WALK_SPEED = 5.2;
const RUN_SPEED = 8.6;
const GRAVITY = 20.0;
const JUMP_SPEED = 6.6;
const LOOK_SENS = 0.0044;
const MOVE_KEYS = new Set(["KeyW", "KeyA", "KeyS", "KeyD", "Space", "ShiftLeft", "ShiftRight", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"]);

function isTextInput(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return Boolean(el && typeof el.closest === "function" && el.closest("input, textarea, select, [contenteditable]"));
}

export class FactoryCameraRig {
  private readonly camera: PerspectiveCamera;
  private readonly host: HTMLElement;
  private readonly canvas: HTMLCanvasElement;
  private readonly collision: CollisionWorld;
  private readonly onModeChange?: (mode: CameraMode) => void;

  private mode: CameraMode;
  private enabled = true;
  private disposed = false;

  // Director character state (for walk mode)
  private px = PLAYER_SPAWN.x;
  private py = PLAYER_SPAWN.y;
  private pz = PLAYER_SPAWN.z;
  private vx = 0;
  private vy = 0;
  private vz = 0;
  private yaw = PLAYER_SPAWN.yaw;
  private pitch = -0.14;
  private grounded = true;
  private stride = 0;
  private moving01 = 0;
  private thirdDist = 4.2;

  // Overview tactical drone orbit state
  private readonly orbitTarget = new Vector3(0.5, 1.3, 0.0);
  private readonly orbitGoalTarget = new Vector3(0.5, 1.3, 0.0);
  private orbitRadius = 26.0;
  private orbitGoalRadius = 26.0;
  private orbitAzimuth = -0.26;
  private orbitGoalAzimuth = -0.26;
  private orbitElev = 0.44;
  private orbitGoalElev = 0.44;

  // Overhead sky-rail tour progress
  private tourAngle = 0.3;

  // Follow-piece smoothed position
  private readonly followPos = new Vector3(-6, 3.2, 4.5);
  private readonly followLook = new Vector3(-6, 1.1, 0);

  // Explicit preset lock (for visual verification / audit angles)
  private presetOverride: { pos: Vector3; target: Vector3; fov: number } | null = null;

  private readonly keys = new Set<string>();
  private dragBtn: number | null = null;
  private lastX = 0;
  private lastY = 0;

  constructor(options: CameraRigOptions) {
    this.camera = options.camera;
    this.host = options.host;
    this.canvas = options.canvas;
    this.collision = options.collision;
    this.onModeChange = options.onModeChange;
    this.mode = options.initialMode ?? "walk";

    this.host.addEventListener("keydown", this.onKeyDown);
    this.host.addEventListener("keyup", this.onKeyUp);
    this.host.addEventListener("blur", this.onBlur);
    this.canvas.addEventListener("pointerdown", this.onPointerDown);
    window.addEventListener("pointermove", this.onPointerMove);
    window.addEventListener("pointerup", this.onPointerUp);
    this.canvas.addEventListener("wheel", this.onWheel, { passive: false });
    this.canvas.addEventListener("contextmenu", this.onContextMenu);
  }

  getMode(): CameraMode { return this.mode; }

  setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    if (!enabled) {
      this.keys.clear();
      this.dragBtn = null;
    }
  }

  setMode(next: CameraMode): void {
    if (this.disposed) return;
    const changed = next !== this.mode;
    this.mode = next;
    this.presetOverride = null;
    this.dragBtn = null;
    if (changed) this.onModeChange?.(next);
  }

  toggleFirstPerson(): void {
    this.thirdDist = this.thirdDist < 0.8 ? 4.2 : 0.0;
  }

  focusStation(bayIndex: number, station: StationId): void {
    this.presetOverride = null;
    const c = stationWorldCenter(bayIndex, station);
    this.orbitGoalTarget.set(c.x, c.y, c.z);
    this.orbitGoalRadius = station === "printer" || station === "assembly" ? 6.2 : 8.5;
    this.orbitGoalElev = 0.42;
    this.orbitGoalAzimuth = station === "showcase" ? -0.55 : 0.25;
    if (this.mode !== "overview") this.setMode("overview");
  }

  setAuditPreset(id: string): boolean {
    const preset = HALL_CAMERA_PRESETS[id];
    if (!preset) return false;
    this.presetOverride = {
      pos: new Vector3(...preset.pos),
      target: new Vector3(...preset.target),
      fov: preset.fov,
    };
    this.applyPreset();
    return true;
  }

  getDirectorState(): DirectorState {
    return {
      x: this.px,
      y: this.py,
      z: this.pz,
      yaw: this.yaw,
      stride: this.stride,
      moving01: this.moving01,
      grounded: this.grounded,
      showAvatar: this.mode === "walk" && this.thirdDist >= 0.8 && this.presetOverride === null,
    };
  }

  getPlayerPosition(): Vec3 {
    return { x: this.px, y: this.py, z: this.pz };
  }

  update(dt: number, still: boolean, followTarget: Readonly<Vec3> | null): void {
    if (this.presetOverride) {
      this.applyPreset();
      return;
    }

    const safeDt = Math.min(0.05, Math.max(0, dt));
    if (this.mode === "walk") {
      this.stepWalk(safeDt, still);
    } else if (this.mode === "overview") {
      this.stepOverview(safeDt);
    } else if (this.mode === "tram") {
      this.stepSkyRailTour(safeDt, still);
    } else if (this.mode === "follow") {
      this.stepFollow(safeDt, followTarget);
    }
  }

  private applyPreset(): void {
    if (!this.presetOverride) return;
    this.camera.fov = this.presetOverride.fov;
    this.camera.updateProjectionMatrix();
    this.camera.position.copy(this.presetOverride.pos);
    this.camera.lookAt(this.presetOverride.target);
  }

  private stepWalk(dt: number, still: boolean): void {
    const fwd = (this.keys.has("KeyW") ? 1 : 0) - (this.keys.has("KeyS") ? 1 : 0);
    const strafe = (this.keys.has("KeyD") ? 1 : 0) - (this.keys.has("KeyA") ? 1 : 0);
    const turn = (this.keys.has("ArrowLeft") ? 1 : 0) - (this.keys.has("ArrowRight") ? 1 : 0);
    const pitchKey = (this.keys.has("ArrowUp") ? 1 : 0) - (this.keys.has("ArrowDown") ? 1 : 0);
    const run = this.keys.has("ShiftLeft") || this.keys.has("ShiftRight");

    this.yaw += turn * 1.9 * dt;
    this.pitch = MathUtils.clamp(this.pitch + pitchKey * 1.3 * dt, -1.2, 1.15);

    const mag = Math.hypot(fwd, strafe);
    const nf = mag > 1 ? fwd / mag : fwd;
    const ns = mag > 1 ? strafe / mag : strafe;
    const speed = run ? RUN_SPEED : WALK_SPEED;
    const sin = Math.sin(this.yaw);
    const cos = Math.cos(this.yaw);
    const tvx = (-sin * nf + cos * ns) * speed;
    const tvz = (-cos * nf - sin * ns) * speed;

    const blend = 1 - Math.exp(-16 * dt);
    this.vx += (tvx - this.vx) * blend;
    this.vz += (tvz - this.vz) * blend;

    if (this.grounded && this.keys.has("Space")) {
      this.vy = JUMP_SPEED;
      this.grounded = false;
    }
    if (!this.grounded) {
      this.vy -= GRAVITY * dt;
      this.py += this.vy * dt;
      if (this.py <= 0) {
        this.py = 0;
        this.vy = 0;
        this.grounded = true;
      }
    }

    const nextX = this.px + this.vx * dt;
    const nextZ = this.pz + this.vz * dt;
    const resolved = this.collision.resolveCapsule(nextX, this.py, nextZ, PLAYER_RADIUS);
    this.px = resolved.x;
    this.pz = resolved.z;

    const horiz = Math.hypot(this.vx, this.vz);
    this.moving01 = Math.min(1.4, horiz / WALK_SPEED);
    if (this.grounded) this.stride += dt * this.moving01 * 8.2;

    const bob = still || !this.grounded ? 0 : Math.abs(Math.sin(this.stride)) * 0.03 * Math.min(1, this.moving01);
    const anchor: Vec3 = { x: this.px, y: this.py + PLAYER_EYE_Y + bob, z: this.pz };
    const cosP = Math.cos(this.pitch);
    const lookDir: Vec3 = { x: -Math.sin(this.yaw) * cosP, y: Math.sin(this.pitch), z: -Math.cos(this.yaw) * cosP };

    this.camera.fov = 56;
    this.camera.updateProjectionMatrix();
    if (this.thirdDist < 0.8) {
      this.camera.position.set(anchor.x, anchor.y, anchor.z);
      this.camera.lookAt(anchor.x + lookDir.x * 4, anchor.y + lookDir.y * 4, anchor.z + lookDir.z * 4);
    } else {
      const desired: Vec3 = {
        x: anchor.x - lookDir.x * this.thirdDist,
        y: anchor.y - lookDir.y * this.thirdDist + 0.55,
        z: anchor.z - lookDir.z * this.thirdDist,
      };
      const safeCam = this.collision.clipCameraRay(anchor, desired);
      this.camera.position.set(safeCam.x, safeCam.y, safeCam.z);
      this.camera.lookAt(anchor.x + lookDir.x * 2.5, anchor.y + lookDir.y * 1.4, anchor.z + lookDir.z * 2.5);
    }
  }

  private stepOverview(dt: number): void {
    const panSpeed = Math.max(5, this.orbitRadius * 0.65) * dt;
    const fwd = (this.keys.has("KeyW") ? 1 : 0) - (this.keys.has("KeyS") ? 1 : 0);
    const right = (this.keys.has("KeyD") ? 1 : 0) - (this.keys.has("KeyA") ? 1 : 0);
    if (fwd !== 0 || right !== 0) {
      const sin = Math.sin(this.orbitGoalAzimuth);
      const cos = Math.cos(this.orbitGoalAzimuth);
      this.orbitGoalTarget.x = MathUtils.clamp(this.orbitGoalTarget.x + (-sin * fwd + cos * right) * panSpeed, -HALL_HALF_X + 3, HALL_HALF_X - 3);
      this.orbitGoalTarget.z = MathUtils.clamp(this.orbitGoalTarget.z + (-cos * fwd - sin * right) * panSpeed, -HALL_HALF_Z + 3, HALL_HALF_Z - 3);
    }

    const k = 1 - Math.exp(-9 * dt);
    this.orbitTarget.lerp(this.orbitGoalTarget, k);
    this.orbitRadius += (this.orbitGoalRadius - this.orbitRadius) * k;
    this.orbitAzimuth += (this.orbitGoalAzimuth - this.orbitAzimuth) * k;
    this.orbitElev += (this.orbitGoalElev - this.orbitElev) * k;

    const rHoriz = Math.cos(this.orbitElev) * this.orbitRadius;
    const camX = MathUtils.clamp(this.orbitTarget.x + Math.sin(this.orbitAzimuth) * rHoriz, -HALL_HALF_X + 0.8, HALL_HALF_X - 0.8);
    const camY = MathUtils.clamp(this.orbitTarget.y + Math.sin(this.orbitElev) * this.orbitRadius, 1.0, 11.8);
    const camZ = MathUtils.clamp(this.orbitTarget.z + Math.cos(this.orbitAzimuth) * rHoriz, -HALL_HALF_Z + 0.8, HALL_HALF_Z - 0.8);

    this.camera.fov = 46;
    this.camera.updateProjectionMatrix();
    this.camera.position.set(camX, camY, camZ);
    this.camera.lookAt(this.orbitTarget);
  }

  private stepSkyRailTour(dt: number, still: boolean): void {
    if (!still) this.tourAngle = (this.tourAngle + dt * 0.14) % (Math.PI * 2);
    const rx = 22.0;
    const rz = 13.0;
    const x = Math.cos(this.tourAngle) * rx;
    const z = Math.sin(this.tourAngle) * rz;
    this.camera.fov = 48;
    this.camera.updateProjectionMatrix();
    this.camera.position.set(x, 6.2, z);
    this.camera.lookAt(2.0, 1.4, 0.0);
  }

  private stepFollow(dt: number, target: Readonly<Vec3> | null): void {
    const focus = target ?? { x: LINE_X.printerCenter + 4.0, y: 1.1, z: BAY_ZS[1] };
    const wantPos = new Vector3(
      MathUtils.clamp(focus.x + 2.8, -HALL_HALF_X + 1.2, HALL_HALF_X - 1.2),
      MathUtils.clamp(focus.y + 2.2, 1.6, 8.0),
      MathUtils.clamp(focus.z + 4.2, -HALL_HALF_Z + 1.2, HALL_HALF_Z - 1.2),
    );
    const k = 1 - Math.exp(-5.5 * dt);
    this.followPos.lerp(wantPos, k);
    this.followLook.lerp(new Vector3(focus.x, focus.y + 0.15, focus.z), k);
    this.camera.fov = 44;
    this.camera.updateProjectionMatrix();
    this.camera.position.copy(this.followPos);
    this.camera.lookAt(this.followLook);
  }

  private readonly onKeyDown = (e: KeyboardEvent): void => {
    if (!this.enabled || isTextInput(e.target)) return;
    if (MOVE_KEYS.has(e.code)) {
      this.keys.add(e.code);
      this.presetOverride = null;
      if (e.code === "Space" || e.code.startsWith("Arrow")) e.preventDefault();
    }
  };

  private readonly onKeyUp = (e: KeyboardEvent): void => { this.keys.delete(e.code); };
  private readonly onBlur = (): void => { this.keys.clear(); this.dragBtn = null; };
  private readonly onContextMenu = (e: MouseEvent): void => { e.preventDefault(); };

  private readonly onPointerDown = (e: PointerEvent): void => {
    if (!this.enabled) return;
    this.dragBtn = e.button;
    this.lastX = e.clientX;
    this.lastY = e.clientY;
    this.presetOverride = null;
  };

  private readonly onPointerMove = (e: PointerEvent): void => {
    if (!this.enabled || this.dragBtn === null) return;
    const dx = e.clientX - this.lastX;
    const dy = e.clientY - this.lastY;
    this.lastX = e.clientX;
    this.lastY = e.clientY;

    if (this.mode === "walk") {
      this.yaw -= dx * LOOK_SENS;
      this.pitch = MathUtils.clamp(this.pitch - dy * LOOK_SENS, -1.2, 1.15);
    } else if (this.mode === "overview") {
      if (this.dragBtn === 2 || e.shiftKey) {
        const scale = this.orbitRadius * 0.0018;
        const sin = Math.sin(this.orbitGoalAzimuth);
        const cos = Math.cos(this.orbitGoalAzimuth);
        this.orbitGoalTarget.x = MathUtils.clamp(this.orbitGoalTarget.x + (-cos * dx - sin * dy) * scale, -HALL_HALF_X + 3, HALL_HALF_X - 3);
        this.orbitGoalTarget.z = MathUtils.clamp(this.orbitGoalTarget.z + (sin * dx - cos * dy) * scale, -HALL_HALF_Z + 3, HALL_HALF_Z - 3);
      } else {
        this.orbitGoalAzimuth -= dx * 0.0052;
        this.orbitGoalElev = MathUtils.clamp(this.orbitGoalElev + dy * 0.0046, 0.14, 1.38);
      }
    }
  };

  private readonly onPointerUp = (): void => { this.dragBtn = null; };

  private readonly onWheel = (e: WheelEvent): void => {
    if (!this.enabled) return;
    e.preventDefault();
    this.presetOverride = null;
    if (this.mode === "walk") {
      this.thirdDist = MathUtils.clamp(this.thirdDist + e.deltaY * 0.004, 0, 8.5);
    } else if (this.mode === "overview") {
      this.orbitGoalRadius = MathUtils.clamp(this.orbitGoalRadius * (1 + e.deltaY * 0.0012), 3.2, 38.0);
    }
  };

  dispose(): void {
    this.disposed = true;
    this.host.removeEventListener("keydown", this.onKeyDown);
    this.host.removeEventListener("keyup", this.onKeyUp);
    this.host.removeEventListener("blur", this.onBlur);
    this.canvas.removeEventListener("pointerdown", this.onPointerDown);
    window.removeEventListener("pointermove", this.onPointerMove);
    window.removeEventListener("pointerup", this.onPointerUp);
    this.canvas.removeEventListener("wheel", this.onWheel);
    this.canvas.removeEventListener("contextmenu", this.onContextMenu);
  }
}
