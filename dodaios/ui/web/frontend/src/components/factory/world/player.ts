import { Group, MathUtils, Mesh, MeshStandardMaterial, Vector3, type PerspectiveCamera } from "three";

import { Batch } from "./batch";
import type { FactoryMaterials } from "./materials";
import type { Tram } from "./tram";
import type { Patch, Walk } from "./walk";

/**
 * The person in the Factory: walking the decks, riding the tram, seen through
 * their own eyes or from behind.
 *
 * Movement is a step along the look direction that `Walk` either allows or
 * turns into a slide along an edge. The figure is drawn only in the view from
 * behind; in first person there is just the camera.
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

const EYE_M = 1.68;
const WALK_M_S = 4.6;
const RUN_M_S = 7.8;
const THIRD_BACK_M = 4.8;
const GRAVITY_M_S2 = 20;
const JUMP_SPEED_M_S = 6.6;
const COYOTE_S = 0.12;
const JUMP_BUFFER_S = 0.12;
const GROUND_ACCEL = 28;
const GROUND_DECEL = 22;
const AIR_ACCEL = 14;
const BASE_FOV = 66;
const SPRINT_FOV = 71;
const FALL_RECOVERY_DROP_M = 7;

/** A works inspector: coat, helmet with a lamp, a pack. Built from plain parts. */
function buildFigure(materials: FactoryMaterials): { figure: Group; legs: Group[]; arms: Group[]; owned: MeshStandardMaterial[] } {
  const coat = new MeshStandardMaterial({ color: "#3a2c22", roughness: 0.85, metalness: 0.05 });
  const cloth = new MeshStandardMaterial({ color: "#1d1917", roughness: 0.9 });
  const figure = new Group();
  figure.name = "person";
  const part = (build: (batch: Batch) => void, material?: MeshStandardMaterial): Group => {
    const batch = new Batch();
    build(batch);
    const group = batch.build(materials, "person-part");
    if (material) group.traverse((node) => { const mesh = node as Mesh; if (mesh.isMesh && mesh.name.endsWith(":iron")) mesh.material = material; });
    return group;
  };
  // Torso and coat tails: "iron" stands for cloth here and is repainted.
  const torso = part((batch) => {
    batch.box("iron", 0.46, 0.62, 0.27, 0, 1.2, 0);
    batch.box("iron", 0.5, 0.36, 0.3, 0, 0.78, 0);
    batch.box("bronzeDark", 0.5, 0.07, 0.31, 0, 0.93, 0);
    batch.box("brass", 0.09, 0.08, 0.02, 0, 0.93, -0.16);
    batch.box("bronze", 0.32, 0.42, 0.14, 0, 1.24, 0.2);
    batch.cyl("steel", 0.04, 0.34, 0.12, 1.26, 0.28, "y", 8);
  }, coat);
  figure.add(torso);
  const head = part((batch) => {
    batch.sphere("iron", 0.115, 0, 1.64, 0, 10);
    batch.lathe("brass", [[0.02, 0.2], [0.13, 0.13], [0.15, 0.02], [0.2, 0], [0.2, -0.015]], 0, 1.66, 0, 14);
    batch.cyl("bronzeDark", 0.035, 0.05, 0, 1.76, -0.14, "z", 8);
    batch.cyl("lamp", 0.028, 0.012, 0, 1.76, -0.168, "z", 8);
  }, cloth);
  figure.add(head);
  const limb = (x: number, top: number, length: number, width: number, material: MeshStandardMaterial): Group => {
    const group = part((batch) => {
      batch.box("iron", width, length, width, 0, -length / 2, 0);
      batch.box("bronzeDark", width + 0.03, 0.1, width + 0.08, 0, -length + 0.04, -0.02);
    }, material);
    group.position.set(x, top, 0);
    figure.add(group);
    return group;
  };
  const legs = [limb(-0.12, 0.62, 0.62, 0.16, cloth), limb(0.12, 0.62, 0.62, 0.16, cloth)];
  const arms = [limb(-0.3, 1.46, 0.56, 0.12, coat), limb(0.3, 1.46, 0.56, 0.12, coat)];
  return { figure, legs, arms, owned: [coat, cloth] };
}

export class Player {
  /** The feet. */
  readonly position = new Vector3();
  yaw = 0;
  pitch = 0;
  view: ViewMode = "first";
  /** Riding the tram: the car carries the person. */
  aboard = false;
  readonly figure: Group;
  /** The patch stood on, for telling where the person is. */
  footing: Patch | null = null;
  /** True while the person's feet rest on a walkable patch. */
  grounded = true;
  /** Vertical velocity in m/s (positive upwards). */
  vy = 0;

  private readonly legs: Group[];
  private readonly arms: Group[];
  private readonly owned: MeshStandardMaterial[];
  private stride = 0;
  private moving = 0;
  private vx = 0;
  private vz = 0;
  private coyote = COYOTE_S;
  private jumpBuffer = 0;
  private jumpHeld = false;
  private smoothY = 0;
  private smoothReady = false;
  private landDip = 0;
  private sprinting = false;
  private readonly lastSafe = new Vector3();
  private lastSafePatch: Patch | null = null;
  private carYaw = 0;
  private readonly seat = new Vector3();
  private readonly eye = new Vector3();
  private readonly look = new Vector3();

  constructor(materials: FactoryMaterials) {
    const built = buildFigure(materials);
    this.figure = built.figure;
    this.legs = built.legs;
    this.arms = built.arms;
    this.owned = built.owned;
    this.figure.visible = false;
  }

  /** Stand somewhere, looking a given way. */
  place(x: number, y: number, z: number, yaw: number): void {
    this.position.set(x, y, z);
    this.lastSafe.set(x, y, z);
    this.yaw = yaw;
    this.pitch = 0;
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
    this.aboard = false;
    this.position.set(x, y, z);
    this.lastSafe.set(x, y, z);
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

  update(dt: number, input: MoveInput, walk: Walk, tram: Tram, still: boolean): void {
    this.yaw -= input.lookYaw;
    this.pitch = MathUtils.clamp(this.pitch - input.lookPitch, -1.35, 1.35);
    if (this.aboard) {
      // The car turns as it winds down the shaft; the view turns with it.
      const yaw = tram.heading();
      this.yaw += Math.atan2(Math.sin(yaw - this.carYaw), Math.cos(yaw - this.carYaw));
      this.carYaw = yaw;
      tram.seat(this.seat);
      this.position.copy(this.seat);
      this.smoothY = this.position.y;
      this.smoothReady = true;
      this.moving = 0;
      this.sprinting = false;
      this.grounded = true;
      this.vy = 0;
      this.jumpHeld = input.jump;
    } else {
      // Edge-trigger jump with a short input buffer so pressing Space just before landing jumps smoothly.
      if (input.jump && !this.jumpHeld) this.jumpBuffer = JUMP_BUFFER_S;
      else this.jumpBuffer = Math.max(0, this.jumpBuffer - dt);
      this.jumpHeld = input.jump;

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
      if (rawMag <= 0.01 && Math.hypot(this.vx, this.vz) < 0.04) {
        this.vx = 0;
        this.vz = 0;
      }

      if (this.grounded) {
        this.coyote = COYOTE_S;
        if (Math.hypot(this.vx, this.vz) > 0.01) {
          const moved = walk.step(
            this.position.x, this.position.y, this.position.z,
            this.position.x + this.vx * dt, this.position.z + this.vz * dt,
            this.footing,
          );
          if (moved) {
            this.position.set(moved.x, moved.footing.y, moved.z);
            this.footing = moved.footing.patch;
          } else {
            this.vx *= 0.25;
            this.vz *= 0.25;
          }
        }
        // A lift under the feet carries the person.
        const under = walk.footing(this.position.x, this.position.y, this.position.z);
        if (under) {
          this.position.y = under.y;
          this.footing = under.patch;
          this.lastSafe.copy(this.position);
          this.lastSafePatch = under.patch;
        }
      } else {
        this.coyote = Math.max(0, this.coyote - dt);
        const prevY = this.position.y;
        this.vy -= GRAVITY_M_S2 * dt;
        const nextX = this.position.x + this.vx * dt;
        const nextZ = this.position.z + this.vz * dt;
        const nextY = prevY + this.vy * dt;

        this.position.set(nextX, nextY, nextZ);

        // Land cleanly on any deck, stair, or lift swept under the feet while descending.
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
            if (!still) this.landDip = Math.min(0.14, impact * 0.014);
          }
        }

        // Safety net: if a jump carries the person off into the deep shaft, return to the last safe footing.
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

      // Execute jump if requested and allowed (grounded or within coyote time).
      if (this.jumpBuffer > 0 && this.coyote > 0) {
        this.vy = JUMP_SPEED_M_S;
        this.grounded = false;
        this.coyote = 0;
        this.jumpBuffer = 0;
      }

      // Smooth vertical camera tracking and landing dip recovery.
      if (!this.smoothReady) {
        this.smoothY = this.position.y;
        this.smoothReady = true;
      } else if (this.grounded) {
        const yBlend = 1 - Math.exp(-18 * dt);
        this.smoothY += (this.position.y - this.smoothY) * yBlend;
      } else {
        this.smoothY = this.position.y;
      }
      this.landDip *= Math.exp(-14 * dt);

      const horizSpeed = Math.hypot(this.vx, this.vz);
      const normSpeed = Math.min(1.5, horizSpeed / WALK_M_S);
      this.moving = this.grounded ? normSpeed : normSpeed * 0.35;
      this.sprinting = input.run && horizSpeed > WALK_M_S * 0.8;
      if (this.grounded) this.stride += dt * this.moving * 8.5;
    }
    this.poseFigure(still);
  }

  private poseFigure(still: boolean): void {
    this.figure.visible = this.view === "third";
    if (!this.figure.visible) return;
    this.figure.position.copy(this.position);
    this.figure.rotation.y = this.yaw;
    if (!this.grounded && !this.aboard) {
      this.legs[0].rotation.x = 0.32;
      this.legs[1].rotation.x = -0.24;
      this.arms[0].rotation.x = -0.35;
      this.arms[1].rotation.x = -0.35;
      return;
    }
    const swing = still ? 0 : Math.sin(this.stride) * 0.6 * Math.min(1, this.moving);
    this.legs[0].rotation.x = swing;
    this.legs[1].rotation.x = -swing;
    this.arms[0].rotation.x = -swing * 0.7;
    this.arms[1].rotation.x = swing * 0.7;
  }

  /** Put the camera where the person's eyes are, or behind them. */
  applyCamera(camera: PerspectiveCamera, calm: boolean, floor: (x: number, y: number, z: number) => number | null): void {
    const bob = calm || this.aboard || !this.grounded ? 0 : Math.abs(Math.sin(this.stride)) * 0.032 * Math.min(1, this.moving);
    const dip = calm ? 0 : this.landDip;
    const baseY = this.smoothReady ? this.smoothY : this.position.y;
    this.eye.set(this.position.x, baseY + EYE_M + bob - dip, this.position.z);

    // Subtle dynamic FOV when sprinting for a crisp sense of speed.
    const wantFov = !calm && this.sprinting ? SPRINT_FOV : BASE_FOV;
    if (Math.abs(camera.fov - wantFov) > 0.05) {
      camera.fov += (wantFov - camera.fov) * 0.14;
      camera.updateProjectionMatrix();
    }

    camera.rotation.order = "YXZ";
    if (this.view === "first") {
      camera.position.copy(this.eye);
      camera.rotation.set(this.pitch, this.yaw, 0);
      return;
    }
    const cosPitch = Math.cos(this.pitch);
    this.look.set(-Math.sin(this.yaw) * cosPitch, Math.sin(this.pitch), -Math.cos(this.yaw) * cosPitch);
    camera.position.copy(this.eye).addScaledVector(this.look, -THIRD_BACK_M);
    camera.position.y += 0.5;
    // Keep the camera above the deck it hangs over, when there is one.
    const ground = floor(camera.position.x, this.position.y, camera.position.z);
    if (ground !== null && camera.position.y < ground + 0.4) camera.position.y = ground + 0.4;
    camera.lookAt(this.eye.x + this.look.x * 2, this.eye.y + this.look.y * 2, this.eye.z + this.look.z * 2);
  }

  dispose(): void {
    for (const material of this.owned) material.dispose();
    this.figure.traverse((node) => {
      const mesh = node as Mesh;
      if (mesh.geometry) mesh.geometry.dispose();
    });
  }
}
