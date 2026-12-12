import {
  AdditiveBlending,
  BoxGeometry,
  Color,
  Group,
  InstancedMesh,
  Matrix4,
  MeshBasicMaterial,
  PointLight,
  Quaternion,
  Vector3,
} from "three";

import type { Vec3 } from "../sim/types";

/**
 * Physics-Simulated Welding & Laser-Etching Sparks + Dynamic Station Work-Lights.
 *
 * Sparks launch from exact 6-axis robot welding tips and CNC laser heads,
 * obey real gravity (`-9.81 m/s^2`), bounce off the `Y = 0.02` epoxy hall floor,
 * and stretch along their velocity vector like real hot metal streaks.
 */

const MAX_SPARKS = 180;
const GRAVITY = -9.81;

interface Spark {
  alive: boolean;
  x: number;
  y: number;
  z: number;
  vx: number;
  vy: number;
  vz: number;
  life: number;
  maxLife: number;
  isCyan: boolean;
}

export class FactoryVfxSystem {
  readonly group = new Group();
  private readonly sparks: Spark[] = [];
  private readonly amberMesh: InstancedMesh;
  private readonly cyanMesh: InstancedMesh;
  private readonly geo: BoxGeometry;
  private readonly amberMat: MeshBasicMaterial;
  private readonly cyanMat: MeshBasicMaterial;
  private readonly workLights: PointLight[] = [];
  private readonly mat = new Matrix4();
  private readonly pos = new Vector3();
  private readonly vel = new Vector3();
  private readonly quat = new Quaternion();
  private readonly scale = new Vector3();
  private readonly up = new Vector3(0, 1, 0);
  private rng = 1337;

  constructor(maxLights: number) {
    this.group.name = "factory-vfx";
    this.geo = new BoxGeometry(0.018, 0.14, 0.018);
    this.amberMat = new MeshBasicMaterial({
      color: new Color(3.2, 1.65, 0.35),
      transparent: true,
      opacity: 0.95,
      blending: AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    });
    this.cyanMat = new MeshBasicMaterial({
      color: new Color(0.25, 2.5, 3.0),
      transparent: true,
      opacity: 0.95,
      blending: AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    });
    this.amberMesh = new InstancedMesh(this.geo, this.amberMat, MAX_SPARKS);
    this.cyanMesh = new InstancedMesh(this.geo, this.cyanMat, MAX_SPARKS);
    this.amberMesh.count = 0;
    this.cyanMesh.count = 0;
    this.amberMesh.frustumCulled = false;
    this.cyanMesh.frustumCulled = false;
    this.group.add(this.amberMesh, this.cyanMesh);

    for (let i = 0; i < MAX_SPARKS; i += 1) {
      this.sparks.push({ alive: false, x: 0, y: 0, z: 0, vx: 0, vy: 0, vz: 0, life: 0, maxLife: 0.5, isCyan: false });
    }
    for (let i = 0; i < maxLights; i += 1) {
      const l = new PointLight("#ffffff", 0, 10, 1.8);
      this.workLights.push(l);
      this.group.add(l);
    }
  }

  private nextRand(): number {
    this.rng = (Math.imul(this.rng, 1664525) + 1013904223) >>> 0;
    return this.rng / 4294967295;
  }

  /** Emit hot sparks at an exact 3D world position (`cyan` for laser printer, `amber` for welder). */
  emitBurst(origin: Readonly<Vec3>, count: number, isCyan: boolean): void {
    let spawned = 0;
    for (const s of this.sparks) {
      if (s.alive) continue;
      const theta = this.nextRand() * Math.PI * 2;
      const speed = (isCyan ? 1.2 : 2.1) + this.nextRand() * (isCyan ? 1.5 : 2.6);
      s.alive = true;
      s.x = origin.x;
      s.y = origin.y;
      s.z = origin.z;
      s.vx = Math.cos(theta) * speed;
      s.vy = (isCyan ? 0.9 : 1.5) + this.nextRand() * 2.2;
      s.vz = Math.sin(theta) * speed;
      s.life = 0;
      s.maxLife = 0.28 + this.nextRand() * 0.42;
      s.isCyan = isCyan;
      spawned += 1;
      if (spawned >= count) break;
    }
  }

  /** Position active dynamic station work-lights (laser flash, welding arc, showcase uplights). */
  setDynamicLights(lights: readonly { pos: Readonly<Vec3>; color: string; intensity: number; distance: number }[]): void {
    for (let i = 0; i < this.workLights.length; i += 1) {
      const l = this.workLights[i];
      const spec = lights[i];
      if (!spec || spec.intensity <= 0.01) {
        l.intensity = 0;
        continue;
      }
      l.position.set(spec.pos.x, spec.pos.y, spec.pos.z);
      l.color.set(spec.color);
      l.intensity = spec.intensity;
      l.distance = spec.distance;
    }
  }

  update(dt: number, still: boolean): void {
    let amberCount = 0;
    let cyanCount = 0;
    const stepDt = still ? 0 : Math.min(0.05, dt);

    for (const s of this.sparks) {
      if (!s.alive) continue;
      if (stepDt > 0) {
        s.life += stepDt;
        if (s.life >= s.maxLife) {
          s.alive = false;
          continue;
        }
        s.vy += GRAVITY * stepDt;
        s.x += s.vx * stepDt;
        s.y += s.vy * stepDt;
        s.z += s.vz * stepDt;
        if (s.y < 0.02) {
          s.y = 0.02;
          s.vy = Math.abs(s.vy) * 0.42;
          s.vx *= 0.72;
          s.vz *= 0.72;
        }
      }

      const fade = Math.max(0.05, 1 - s.life / s.maxLife);
      this.vel.set(s.vx, s.vy, s.vz);
      const speed = this.vel.length();
      if (speed > 1e-4) this.vel.divideScalar(speed);
      else this.vel.set(0, 1, 0);
      this.quat.setFromUnitVectors(this.up, this.vel);
      this.pos.set(s.x, s.y, s.z);
      this.scale.set(fade, fade * Math.min(2.4, 0.55 + speed * 0.35), fade);
      this.mat.compose(this.pos, this.quat, this.scale);

      if (s.isCyan) this.cyanMesh.setMatrixAt(cyanCount++, this.mat);
      else this.amberMesh.setMatrixAt(amberCount++, this.mat);
    }

    this.amberMesh.count = amberCount;
    this.amberMesh.visible = amberCount > 0;
    if (amberCount > 0) this.amberMesh.instanceMatrix.needsUpdate = true;

    this.cyanMesh.count = cyanCount;
    this.cyanMesh.visible = cyanCount > 0;
    if (cyanCount > 0) this.cyanMesh.instanceMatrix.needsUpdate = true;
  }

  dispose(): void {
    this.amberMesh.dispose();
    this.cyanMesh.dispose();
    this.geo.dispose();
    this.amberMat.dispose();
    this.cyanMat.dispose();
    for (const l of this.workLights) l.dispose();
  }
}
