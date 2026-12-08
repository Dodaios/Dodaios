import {
  CapsuleGeometry, CylinderGeometry, Group, Mesh, MeshStandardMaterial, SphereGeometry, BoxGeometry,
  type BufferGeometry, type Material,
} from "three";

/**
 * The person's own figure in the Factory: a works engineer in a charcoal
 * suit, a gold safety vest with light stripes, a brass helmet with a lamp and
 * a tool pack. Built from a few rounded parts with real joints (hips, knees,
 * shoulders, elbows), so walking, running, standing and jumping are posed,
 * not faked by sliding a statue.
 *
 * The feet are at the group's origin and the figure faces -Z, the direction
 * a yaw of 0 looks in.
 */

export interface AvatarPose {
  /** Ground speed in m/s. */
  speed: number;
  /** Walking speed, so the stride is scaled to it. */
  walkSpeed: number;
  grounded: boolean;
  /** Upward speed in m/s while in the air. */
  vy: number;
  dt: number;
  still: boolean;
}

const SUIT = "#2c3038";
const VEST = "#e0a336";
const STRIPE = "#d9dde3";
const HELMET = "#c9973f";
const SKIN = "#c99a78";
const BOOT = "#2a1f18";
const GLOVE = "#1c1d21";
const PACK = "#3b3f47";

export class Avatar {
  readonly root = new Group();
  private readonly body = new Group();
  private readonly torso = new Group();
  private readonly head = new Group();
  private readonly hips: Group[] = [];
  private readonly knees: Group[] = [];
  private readonly shoulders: Group[] = [];
  private readonly elbows: Group[] = [];
  private readonly geometries: BufferGeometry[] = [];
  private readonly materials: Material[] = [];
  private phase = 0;
  private idle = 0;
  private lean = 0;
  private air = 0;

  constructor() {
    this.root.name = "person";
    const mat = (color: string, roughness: number, metalness = 0, emissive?: string): MeshStandardMaterial => {
      const m = new MeshStandardMaterial({ color, roughness, metalness });
      if (emissive) { m.emissive.set(emissive); m.emissiveIntensity = 2.2; m.toneMapped = false; }
      this.materials.push(m);
      return m;
    };
    const suit = mat(SUIT, 0.82);
    const vest = mat(VEST, 0.55, 0.05);
    const stripe = mat(STRIPE, 0.3, 0.2);
    const helmet = mat(HELMET, 0.35, 0.75);
    const skin = mat(SKIN, 0.7);
    const boot = mat(BOOT, 0.75);
    const glove = mat(GLOVE, 0.8);
    const pack = mat(PACK, 0.6, 0.4);
    const visor = mat("#10161d", 0.12, 0.6);
    const lamp = mat("#fff2cc", 0.3, 0, "#ffd88a");

    const part = (geometry: BufferGeometry, material: Material, parent: Group, x: number, y: number, z: number): Mesh => {
      this.geometries.push(geometry);
      const mesh = new Mesh(geometry, material);
      mesh.position.set(x, y, z);
      mesh.castShadow = false;
      parent.add(mesh);
      return mesh;
    };
    const joint = (parent: Group, x: number, y: number, z: number): Group => {
      const g = new Group();
      g.position.set(x, y, z);
      parent.add(g);
      return g;
    };

    this.root.add(this.body);
    // Pelvis at 0.95 m; everything above hangs from it so the whole body can bob and lean.
    this.body.position.y = 0.95;
    part(new CapsuleGeometry(0.17, 0.12, 4, 10), suit, this.body, 0, 0.02, 0).scale.set(1.15, 1, 0.8);
    part(new BoxGeometry(0.4, 0.06, 0.25), pack, this.body, 0, 0.1, 0); // belt
    part(new BoxGeometry(0.07, 0.05, 0.02), helmet, this.body, 0, 0.1, -0.13); // buckle

    this.body.add(this.torso);
    this.torso.position.y = 0.12;
    part(new CapsuleGeometry(0.2, 0.3, 4, 12), suit, this.torso, 0, 0.3, 0).scale.set(1.12, 1, 0.75);
    const vestMesh = part(new CapsuleGeometry(0.215, 0.24, 4, 12), vest, this.torso, 0, 0.29, 0);
    vestMesh.scale.set(1.12, 1, 0.78);
    for (const y of [0.2, 0.33]) part(new BoxGeometry(0.5, 0.035, 0.36), stripe, this.torso, 0, y, 0);
    // Tool pack on the back, with a lamp clip.
    part(new BoxGeometry(0.34, 0.4, 0.16), pack, this.torso, 0, 0.32, 0.2);
    part(new BoxGeometry(0.3, 0.06, 0.17), helmet, this.torso, 0, 0.5, 0.2);
    part(new CylinderGeometry(0.025, 0.025, 0.16, 8), helmet, this.torso, 0.13, 0.62, 0.22);

    this.torso.add(this.head);
    this.head.position.y = 0.66;
    part(new CylinderGeometry(0.06, 0.07, 0.1, 10), skin, this.head, 0, 0.02, 0);
    part(new SphereGeometry(0.115, 16, 12), skin, this.head, 0, 0.16, 0).scale.set(0.95, 1.05, 1);
    const shell = part(new SphereGeometry(0.135, 18, 10, 0, Math.PI * 2, 0, Math.PI / 2), helmet, this.head, 0, 0.19, 0);
    shell.scale.set(1, 0.95, 1.08);
    part(new CylinderGeometry(0.16, 0.16, 0.018, 20), helmet, this.head, 0, 0.19, -0.01);
    part(new BoxGeometry(0.2, 0.06, 0.03), visor, this.head, 0, 0.16, -0.105);
    part(new CylinderGeometry(0.035, 0.035, 0.04, 10), lamp, this.head, 0, 0.27, -0.12).rotation.x = Math.PI / 2;

    for (const side of [-1, 1]) {
      const shoulder = joint(this.torso, side * 0.27, 0.5, 0);
      part(new SphereGeometry(0.075, 10, 8), vest, shoulder, 0, 0, 0);
      part(new CapsuleGeometry(0.06, 0.2, 4, 8), suit, shoulder, 0, -0.16, 0);
      const elbow = joint(shoulder, 0, -0.3, 0);
      part(new CapsuleGeometry(0.052, 0.2, 4, 8), suit, elbow, 0, -0.13, 0);
      part(new SphereGeometry(0.062, 10, 8), glove, elbow, 0, -0.29, 0);
      this.shoulders.push(shoulder);
      this.elbows.push(elbow);

      const hip = joint(this.body, side * 0.1, -0.02, 0);
      part(new CapsuleGeometry(0.08, 0.3, 4, 8), suit, hip, 0, -0.22, 0);
      const knee = joint(hip, 0, -0.44, 0);
      part(new CapsuleGeometry(0.068, 0.3, 4, 8), suit, knee, 0, -0.2, 0);
      part(new BoxGeometry(0.13, 0.1, 0.25), boot, knee, 0, -0.44, -0.04);
      this.hips.push(hip);
      this.knees.push(knee);
    }
  }

  /** Pose the figure for this frame. */
  animate(pose: AvatarPose): void {
    const { dt } = pose;
    const gait = Math.min(1.6, pose.speed / Math.max(0.1, pose.walkSpeed));
    const running = Math.max(0, Math.min(1, (gait - 1) / 0.5));
    if (!pose.still) {
      this.phase += dt * (pose.grounded ? (4.2 + 3.6 * running) * Math.min(1, gait * 1.4) : 0);
      this.idle += dt;
    }
    const airTarget = pose.grounded ? 0 : 1;
    this.air += (airTarget - this.air) * Math.min(1, dt * 12);
    const leanTarget = pose.grounded ? 0.06 * gait + 0.12 * running : 0.05;
    this.lean += (leanTarget - this.lean) * Math.min(1, dt * 8);

    const walk = pose.grounded ? Math.min(1, gait) : 0;
    const s = Math.sin(this.phase);
    const c = Math.cos(this.phase);
    const swing = (0.55 + 0.35 * running) * walk;
    // Joint signs: +x turns a limb forward (towards -Z); a bent knee turns the shin back.
    for (let i = 0; i < 2; i += 1) {
      const sign = i === 0 ? 1 : -1;
      const side = i === 0 ? -1 : 1;
      const legSwing = s * sign * swing;
      // The knee bends while the leg comes forward, and stays a little bent at speed.
      const kneeBend = walk * (Math.max(0, c * sign) * (0.75 + 0.65 * running) + 0.1 * running);
      const airHip = 0.55 + (i === 0 ? 0.35 : -0.1);
      this.hips[i].rotation.x = lerp(legSwing, airHip, this.air);
      this.knees[i].rotation.x = lerp(-kneeBend, -0.95, this.air);
      this.shoulders[i].rotation.x = lerp(-legSwing * 0.85, 0.35, this.air);
      this.shoulders[i].rotation.z = side * lerp(0.08 + 0.02 * Math.sin(this.idle * 1.6), 0.4, this.air);
      this.elbows[i].rotation.x = lerp(0.2 + 0.15 * walk + 0.9 * running * walk, 0.6, this.air);
    }
    const bob = pose.grounded ? Math.abs(c) * 0.045 * walk * (1 + running) : 0;
    const breathe = pose.still ? 0 : Math.sin(this.idle * 1.8) * 0.006 * (1 - walk);
    this.body.position.y = 0.95 + bob - 0.03 * walk + breathe;
    this.body.rotation.x = -this.lean;
    this.torso.rotation.y = s * 0.12 * walk;
    this.torso.rotation.x = -0.04 * running;
    this.head.rotation.x = this.lean * 0.6;
  }

  dispose(): void {
    for (const g of this.geometries) g.dispose();
    for (const m of this.materials) m.dispose();
  }
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}
