import { MathUtils, Vector3, type Group, type PerspectiveCamera } from "three";

import { Avatar } from "./avatar";
import { BODY_RADIUS_M, boxBlocks, type CollisionGrid, type MovingBox } from "./collision";
import type { FactoryMaterials } from "./materials";
import type { Tram } from "./tram";
import type { Patch, Walk } from "./walk";

/**
 * The person in the Factory: their own figure, walking the decks and riding
 * the tram, seen from behind (the default) or through their own eyes.
 *
 * Two things hold them: `Walk` says where there is floor, and the collision
 * grid says where something is in the way at body height. A step that would
 * leave the floor or run into a machine, a railing or a wall becomes a slide
 * along it. The mouse turns the view; the figure turns to where it walks.
 */

export type ViewMode = "first" | "third";

export interface MoveInput {
  /** -1..1 each: forward/back and right/left. */
  forward: number;
  strafe: number;
  run: boolean;
  jump: boolean;
  /** Look movement since the last frame, in radians. */
  lookYaw: number;
  lookPitch: number;
}

const EYE_M = 1.66;
const WALK_M_S = 4.2;
const RUN_M_S = 7.4;
const GRAVITY_M_S2 = 22;
const JUMP_SPEED_M_S = 6.4;
const COYOTE_S = 0.12;
const JUMP_BUFFER_S = 0.12;
const GROUND_ACCEL = 16;
const GROUND_DECEL = 18;
const AIR_ACCEL = 5;
const TURN_RATE = 12;
const BASE_FOV = 62;
const SPRINT_FOV = 67;
const FALL_RECOVERY_DROP_M = 7;
/** The camera behind the person: distance range, default, and its point over the shoulder. */
const CAMERA_MIN_M = 1.6;
const CAMERA_MAX_M = 9;
const CAMERA_DEFAULT_M = 4.2;
const PIVOT_M = 1.5;
const SHOULDER_M = 0.42;

export class Player {
  /** The feet. */
  readonly position = new Vector3();
  /** Where the view looks (the camera's turn). */
  yaw = 0;
  pitch = -0.18;
  /** Where the figure faces. */
  facing = 0;
  view: ViewMode = "third";
  /** Riding the tram: the car carries the person. */
  aboard = false;
  readonly figure: Group;
  /** The patch stood on, for telling where the person is. */
  footing: Patch | null = null;
  /** True while the person's feet rest on a walkable patch. */
  grounded = true;
  /** Vertical velocity in m/s (positive upwards). */
  vy = 0;
  /** Distance of the camera behind the person; the mouse wheel changes it. */
  cameraDistance = CAMERA_DEFAULT_M;
  /** What the person bumps into; null until the world is built. */
  collision: CollisionGrid | null = null;
  /** What moves through the works this frame (sleds); a person cannot walk into one. */
  movers: () => readonly MovingBox[] = () => [];

  private readonly avatar = new Avatar();
  private vx = 0;
  private vz = 0;
  private coyote = COYOTE_S;
  private jumpBuffer = 0;
  private jumpHeld = false;
  private smoothY = 0;
  private smoothReady = false;
  private landDip = 0;
  private sprinting = false;
  private shownDistance = CAMERA_DEFAULT_M;
  private readonly lastSafe = new Vector3();
  private lastSafePatch: Patch | null = null;
  private carYaw = 0;
  private readonly seat = new Vector3();
  private readonly pivot = new Vector3();
  private readonly look = new Vector3();
  private readonly side = new Vector3();
  private readonly back = new Vector3();

  constructor(_materials?: FactoryMaterials) {
    this.figure = this.avatar.root;
    this.figure.visible = false;
  }

  /** Stand somewhere, looking a given way. */
  place(x: number, y: number, z: number, yaw: number): void {
    this.position.set(x, y, z);
    this.lastSafe.set(x, y, z);
    this.yaw = yaw;
    this.facing = yaw;
    this.pitch = -0.18;
    this.aboard = false;
    this.grounded = true;
    this.vy = 0;
    this.vx = 0;
    this.vz = 0;
    this.coyote = COYOTE_S;
    this.jumpBuffer = 0;
    this.smoothY = y;
    this.smoothReady = true;
    this.landDip = 0;
  }

  board(tram: Tram): void {
    this.aboard = true;
    this.footing = null;
    this.grounded = true;
    this.vy = 0;
    this.vx = 0;
    this.vz = 0;
    this.carYaw = tram.heading();
  }

  /** Get off onto the given place. */
  alight(x: number, y: number, z: number): void {
    this.place(x, y, z, this.yaw);
  }

  /** Whether a person with feet at `y` fits at (x, z): nothing solid at body height. */
  private fits(x: number, y: number, z: number): boolean {
    for (const box of this.movers()) if (boxBlocks(box, x, y, z, BODY_RADIUS_M)) return false;
    return this.collision ? this.collision.fits(x, y, z, BODY_RADIUS_M) : true;
  }

  /** One step on the floor towards (toX, toZ), refused when something is in the way. */
  private tryStep(walk: Walk, toX: number, toZ: number, stuck: boolean): boolean {
    const moved = walk.step(this.position.x, this.position.y, this.position.z, toX, toZ, this.footing);
    if (!moved) return false;
    // Inside something already (a spawn, a moving part): any step out is allowed.
    if (!stuck && !this.fits(moved.x, moved.footing.y, moved.z)) return false;
    this.position.set(moved.x, moved.footing.y, moved.z);
    this.footing = moved.footing.patch;
    return true;
  }

  update(dt: number, input: MoveInput, walk: Walk, tram: Tram, still: boolean): void {
    this.yaw -= input.lookYaw;
    this.pitch = MathUtils.clamp(this.pitch - input.lookPitch, this.view === "first" ? -1.35 : -1.2, this.view === "first" ? 1.35 : 0.75);
    if (this.aboard) {
      // The car turns as it winds round the shaft; the view turns with it.
      const yaw = tram.heading();
      this.yaw += Math.atan2(Math.sin(yaw - this.carYaw), Math.cos(yaw - this.carYaw));
      this.carYaw = yaw;
      tram.seat(this.seat);
      this.position.copy(this.seat);
      this.smoothY = this.position.y;
      this.smoothReady = true;
      this.sprinting = false;
      this.grounded = true;
      this.vy = 0;
      this.jumpHeld = input.jump;
      this.poseFigure(dt, still, 0);
      return;
    }

    // Edge-triggered jump with a short buffer, so Space just before landing still jumps.
    if (input.jump && !this.jumpHeld) this.jumpBuffer = JUMP_BUFFER_S;
    else this.jumpBuffer = Math.max(0, this.jumpBuffer - dt);
    this.jumpHeld = input.jump;

    // Movement is relative to where the view looks.
    const sin = Math.sin(this.yaw);
    const cos = Math.cos(this.yaw);
    const rawMag = Math.hypot(input.forward, input.strafe);
    const scale = rawMag > 1 ? 1 / rawMag : 1;
    const nf = input.forward * scale;
    const ns = input.strafe * scale;
    const speed = input.run ? RUN_M_S : WALK_M_S;
    const targetVx = (-sin * nf + cos * ns) * speed;
    const targetVz = (-cos * nf - sin * ns) * speed;
    const rate = this.grounded ? (rawMag > 0.01 ? GROUND_ACCEL : GROUND_DECEL) : AIR_ACCEL;
    const blend = 1 - Math.exp(-rate * dt);
    this.vx += (targetVx - this.vx) * blend;
    this.vz += (targetVz - this.vz) * blend;
    if (rawMag <= 0.01 && Math.hypot(this.vx, this.vz) < 0.05) {
      this.vx = 0;
      this.vz = 0;
    }

    const stuck = !this.fits(this.position.x, this.position.y, this.position.z);
    if (this.grounded) {
      this.coyote = COYOTE_S;
      if (Math.hypot(this.vx, this.vz) > 0.01) {
        const toX = this.position.x + this.vx * dt;
        const toZ = this.position.z + this.vz * dt;
        if (!this.tryStep(walk, toX, toZ, stuck)) {
          // Slide along what is in the way: keep the part of the step that is free.
          const alongX = this.tryStep(walk, toX, this.position.z, stuck);
          if (!alongX) this.vx *= 0.2;
          const alongZ = this.tryStep(walk, this.position.x, toZ, stuck);
          if (!alongZ) this.vz *= 0.2;
        }
      }
      // A lift under the feet carries the person.
      const under = walk.footing(this.position.x, this.position.y, this.position.z);
      if (under) {
        this.position.y = under.y;
        this.footing = under.patch;
        this.lastSafe.copy(this.position);
        this.lastSafePatch = under.patch;
      } else {
        // The floor went away (a lift moved off, a tram door closed): fall.
        this.grounded = false;
      }
    } else {
      this.coyote = Math.max(0, this.coyote - dt);
      const prevY = this.position.y;
      this.vy -= GRAVITY_M_S2 * dt;
      let nextX = this.position.x + this.vx * dt;
      let nextZ = this.position.z + this.vz * dt;
      const nextY = prevY + this.vy * dt;
      // Even in the air nobody passes through a machine.
      if (!stuck && !this.fits(nextX, nextY, nextZ)) {
        if (this.fits(nextX, nextY, this.position.z)) { nextZ = this.position.z; this.vz = 0; }
        else if (this.fits(this.position.x, nextY, nextZ)) { nextX = this.position.x; this.vx = 0; }
        else { nextX = this.position.x; nextZ = this.position.z; this.vx = 0; this.vz = 0; }
      }
      this.position.set(nextX, nextY, nextZ);

      // Land on any deck, stair or lift swept under the feet while coming down.
      if (this.vy <= 0) {
        const drop = Math.max(0.55, prevY - nextY + 0.35);
        const ground = walk.groundBelow(nextX, prevY, nextZ, drop);
        if (ground && nextY <= ground.y + 0.06) {
          const impact = Math.abs(this.vy);
          this.position.y = ground.y;
          this.vy = 0;
          this.grounded = true;
          this.coyote = COYOTE_S;
          this.footing = ground.patch;
          this.lastSafe.copy(this.position);
          this.lastSafePatch = ground.patch;
          if (!still) this.landDip = Math.min(0.16, impact * 0.016);
        }
      }

      // Off into the shaft: back to the last place the person stood.
      if (!this.grounded && this.position.y < this.lastSafe.y - FALL_RECOVERY_DROP_M) {
        this.position.copy(this.lastSafe);
        this.footing = this.lastSafePatch;
        this.vy = 0;
        this.vx = 0;
        this.vz = 0;
        this.grounded = true;
        this.coyote = COYOTE_S;
        this.smoothY = this.position.y;
      }
    }

    if (this.jumpBuffer > 0 && this.coyote > 0) {
      this.vy = JUMP_SPEED_M_S;
      this.grounded = false;
      this.coyote = 0;
      this.jumpBuffer = 0;
    }

    if (!this.smoothReady) {
      this.smoothY = this.position.y;
      this.smoothReady = true;
    } else if (this.grounded) {
      this.smoothY += (this.position.y - this.smoothY) * (1 - Math.exp(-18 * dt));
    } else {
      this.smoothY = this.position.y;
    }
    this.landDip *= Math.exp(-14 * dt);

    const horizSpeed = Math.hypot(this.vx, this.vz);
    this.sprinting = input.run && horizSpeed > WALK_M_S * 0.8;
    // The figure turns to where it goes; in first person it faces the view.
    if (this.view === "first") this.facing = this.yaw;
    else if (horizSpeed > 0.3) {
      const want = Math.atan2(-this.vx, -this.vz);
      const delta = Math.atan2(Math.sin(want - this.facing), Math.cos(want - this.facing));
      this.facing += delta * Math.min(1, dt * TURN_RATE);
    }
    this.poseFigure(dt, still, horizSpeed);
  }

  /** Ground speed, for checks. */
  speed(): number {
    return Math.hypot(this.vx, this.vz);
  }

  private poseFigure(dt: number, still: boolean, speed: number): void {
    this.figure.visible = this.view === "third";
    if (!this.figure.visible) return;
    this.figure.position.set(this.position.x, this.smoothReady ? this.smoothY : this.position.y, this.position.z);
    this.figure.rotation.y = this.facing;
    this.avatar.animate({ speed, walkSpeed: WALK_M_S, grounded: this.grounded || this.aboard, vy: this.vy, dt, still });
  }

  /** Zoom the camera behind the person in or out (wheel). */
  zoom(delta: number): void {
    this.cameraDistance = MathUtils.clamp(this.cameraDistance * Math.exp(delta * 0.0012), CAMERA_MIN_M, CAMERA_MAX_M);
  }

  /** Put the camera where the person's eyes are, or behind them, never inside a wall. */
  applyCamera(camera: PerspectiveCamera, calm: boolean, floor: (x: number, y: number, z: number) => number | null): void {
    const dip = calm ? 0 : this.landDip;
    const baseY = this.smoothReady ? this.smoothY : this.position.y;

    const wantFov = !calm && this.sprinting ? SPRINT_FOV : BASE_FOV;
    if (Math.abs(camera.fov - wantFov) > 0.05) {
      camera.fov += (wantFov - camera.fov) * 0.14;
      camera.updateProjectionMatrix();
    }

    camera.rotation.order = "YXZ";
    camera.rotation.set(this.pitch, this.yaw, 0);
    if (this.view === "first") {
      camera.position.set(this.position.x, baseY + EYE_M - dip, this.position.z);
      return;
    }
    const cosPitch = Math.cos(this.pitch);
    this.look.set(-Math.sin(this.yaw) * cosPitch, Math.sin(this.pitch), -Math.cos(this.yaw) * cosPitch);
    this.pivot.set(this.position.x, baseY + PIVOT_M - dip, this.position.z);
    // Over the right shoulder, as far as the space beside the person allows.
    this.side.set(Math.cos(this.yaw), 0, -Math.sin(this.yaw));
    const grid = this.collision;
    const shoulder = grid ? grid.clearDistance(this.pivot, this.side, SHOULDER_M, 0.15) : SHOULDER_M;
    this.pivot.addScaledVector(this.side, Math.min(SHOULDER_M, shoulder));
    this.back.copy(this.look).negate();
    const clear = grid ? grid.clearDistance(this.pivot, this.back, this.cameraDistance) : this.cameraDistance;
    // Come in at once when a wall is behind; ease back out when it is gone.
    if (clear < this.shownDistance) this.shownDistance = clear;
    else this.shownDistance += (clear - this.shownDistance) * (calm ? 1 : 0.08);
    camera.position.copy(this.pivot).addScaledVector(this.back, this.shownDistance);
    // Keep the camera above the deck it hangs over, when there is one.
    const ground = floor(camera.position.x, this.position.y, camera.position.z);
    if (ground !== null && camera.position.y < ground + 0.35) camera.position.y = ground + 0.35;
  }

  dispose(): void {
    this.avatar.dispose();
  }
}
