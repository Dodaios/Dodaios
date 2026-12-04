import * as THREE from 'three';
import { createSteamPlumeMaterial } from '../shaders/abyssShaders';

export interface SteamVentConfig {
  id: string;
  position: THREE.Vector3;
  spreadRadius: number;
  riseHeight: number;
  baseScale: number;
  speed: number;
  intensity: number;
  puffCount: number;
  seed: number;
}

export interface FactoryParticleOptions {
  tileCount?: number;
  steamOpacity?: number;
  w06Origin?: THREE.Vector3;
  w06Yaw?: number;
}

export const MOSAIC_TILE_PALETTE = {
  crimson: 0xd63624,
  amber: 0xf29a1e,
  ivory: 0xece3cf,
  cobalt: 0x245ad6,
  turquoise: 0x22b8ad,
} as const;

const PALETTE_LIST: readonly number[] = [
  MOSAIC_TILE_PALETTE.crimson,
  MOSAIC_TILE_PALETTE.amber,
  MOSAIC_TILE_PALETTE.ivory,
  MOSAIC_TILE_PALETTE.cobalt,
  MOSAIC_TILE_PALETTE.turquoise,
];

const DEFAULT_TILE_COUNT = 72;
const NOZZLE_COUNT = 12;

function polarPos(deg: number, r: number, y: number): THREE.Vector3 {
  const rad = (deg * Math.PI) / 180;
  return new THREE.Vector3(Math.cos(rad) * r, y, Math.sin(rad) * r);
}

/** Deterministic [0, 1) hash — zero Math.random() anywhere in VFX. */
function hash01(n: number): number {
  const x = Math.sin(n * 127.1 + 311.7) * 43758.5453123;
  return x - Math.floor(x);
}

function fract(x: number): number {
  return x - Math.floor(x);
}

function smoothstep01(x: number): number {
  const t = Math.max(0, Math.min(1, x));
  return t * t * (3 - 2 * t);
}

type VentTuple = readonly [string, THREE.Vector3, number, number, number, number, number, number, number];

function createDefaultSteamVents(): SteamVentConfig[] {
  // W01 casting pit, W04 crucibles, W05 wave stamper, W10 under-hub, and 6 deep chasm vents
  const specs: readonly VentTuple[] = [
    ['w01_casting_pit', polarPos(20, 44, 6.2), 1.35, 4.8, 2.55, 0.16, 1.35, 18, 1.3],
    ['w04_crucibles', polarPos(140, 46, 9.2), 2.2, 6.4, 2.95, 0.14, 1.15, 14, 2.7],
    ['w05_wave_stamper', polarPos(180, 44, 5.2), 1.55, 6.0, 2.8, 0.17, 1.05, 12, 4.1],
    ['w10_under_hub', new THREE.Vector3(0, -6.2, 0), 13.5, 16.5, 7.4, 0.075, 1.12, 20, 6.4],
    ['chasm_vent_0', polarPos(35, 34, -17.0), 5.6, 26.0, 9.6, 0.06, 1.02, 9, 11.2],
    ['chasm_vent_1', polarPos(95, 56, -15.5), 6.2, 28.0, 10.4, 0.056, 0.98, 9, 13.8],
    ['chasm_vent_2', polarPos(155, 32, -18.0), 5.5, 25.0, 9.4, 0.064, 1.04, 9, 16.5],
    ['chasm_vent_3', polarPos(215, 58, -14.5), 6.4, 27.0, 10.2, 0.055, 0.96, 9, 19.1],
    ['chasm_vent_4', polarPos(275, 36, -17.5), 5.8, 26.0, 9.8, 0.06, 1.0, 9, 22.4],
    ['chasm_vent_5', polarPos(330, 54, -16.0), 6.2, 29.0, 10.6, 0.058, 0.98, 9, 25.9],
  ];
  return specs.map(
    ([id, position, spreadRadius, riseHeight, baseScale, speed, intensity, puffCount, seed]) => ({
      id,
      position,
      spreadRadius,
      riseHeight,
      baseScale,
      speed,
      intensity,
      puffCount,
      seed,
    }),
  );
}

export class FactoryParticleSystem {
  public readonly group: THREE.Group;
  public readonly steamMesh: THREE.InstancedMesh;
  public readonly tileMesh: THREE.InstancedMesh;

  private readonly vents: SteamVentConfig[];
  private readonly totalPuffs: number;
  private readonly tileCount: number;

  private readonly steamGeom: THREE.PlaneGeometry;
  private readonly steamMat: THREE.ShaderMaterial;
  private readonly steamMetaAttr: THREE.InstancedBufferAttribute;
  private readonly tileGeom: THREE.BoxGeometry;
  private readonly tileMat: THREE.MeshStandardMaterial;

  private readonly w06Origin: THREE.Vector3;
  private w06Yaw: number;
  private w06Active = true;
  private w06Rate = 1.0;

  private readonly mat4 = new THREE.Matrix4();
  private readonly pos = new THREE.Vector3();
  private readonly quat = new THREE.Quaternion();
  private readonly euler = new THREE.Euler();
  private readonly scaleVec = new THREE.Vector3();
  private readonly tempColor = new THREE.Color();

  constructor(options: FactoryParticleOptions = {}) {
    this.vents = createDefaultSteamVents();
    this.totalPuffs = this.vents.reduce((sum, v) => sum + v.puffCount, 0);
    this.tileCount = Math.max(16, options.tileCount ?? DEFAULT_TILE_COUNT);

    this.w06Origin = options.w06Origin ? options.w06Origin.clone() : polarPos(220, 45, 7.5);
    this.w06Yaw = options.w06Yaw ?? ((220 + 180) * Math.PI) / 180;

    this.group = new THREE.Group();
    this.group.name = 'FactoryParticleSystem';

    // Draw call 1: Rising translucent warm-lit steam clouds (GPU billboarded)
    this.steamGeom = new THREE.PlaneGeometry(1, 1);
    this.steamMetaAttr = new THREE.InstancedBufferAttribute(new Float32Array(this.totalPuffs * 2), 2);
    this.steamMetaAttr.setUsage(THREE.DynamicDrawUsage);
    this.steamGeom.setAttribute('aSteamMeta', this.steamMetaAttr);

    this.steamMat = createSteamPlumeMaterial({
      opacity: options.steamOpacity ?? 0.42,
      billboard: true,
      useInstancedPhase: true,
      smokeColor: '#724c3d',
      underGlowColor: '#ff6c1e',
      coolRimColor: '#90a6bd',
    });
    this.steamMesh = new THREE.InstancedMesh(this.steamGeom, this.steamMat, this.totalPuffs);
    this.steamMesh.name = 'FactorySteamClouds';
    this.steamMesh.frustumCulled = false;
    this.steamMesh.renderOrder = 6;

    // Draw call 2: Falling colored ceramic pixel tiles cascading from W06 Muse nozzles
    this.tileGeom = new THREE.BoxGeometry(0.13, 0.05, 0.13);
    this.tileMat = new THREE.MeshStandardMaterial({
      name: 'W06FallingCeramicTileMat',
      color: 0xffffff,
      roughness: 0.24,
      metalness: 0.06,
    });
    this.tileMesh = new THREE.InstancedMesh(this.tileGeom, this.tileMat, this.tileCount);
    this.tileMesh.name = 'W06FallingMosaicTiles';
    this.tileMesh.frustumCulled = false;
    this.tileMesh.castShadow = false;
    this.tileMesh.receiveShadow = false;

    for (let i = 0; i < this.tileCount; i++) {
      const nozzleIdx = i % NOZZLE_COUNT;
      const paletteIdx =
        Math.floor((nozzleIdx / NOZZLE_COUNT) * PALETTE_LIST.length + hash01(i * 7.1) * 0.45) %
        PALETTE_LIST.length;
      this.tempColor.setHex(PALETTE_LIST[paletteIdx]);
      this.tileMesh.setColorAt(i, this.tempColor);
    }
    if (this.tileMesh.instanceColor) this.tileMesh.instanceColor.needsUpdate = true;

    this.group.add(this.steamMesh, this.tileMesh);
    this.update(0);
  }

  public setSteamVent(id: string, position?: THREE.Vector3, intensity?: number): void {
    const vent = this.vents.find((v) => v.id === id);
    if (!vent) return;
    if (position) vent.position.copy(position);
    if (intensity !== undefined) vent.intensity = Math.max(0, intensity);
  }

  public setW06Origin(position: THREE.Vector3, yawRad?: number): void {
    this.w06Origin.copy(position);
    if (yawRad !== undefined) this.w06Yaw = yawRad;
  }

  public setW06Active(active: boolean, rate = 1.0): void {
    this.w06Active = active;
    this.w06Rate = Math.max(0, rate);
  }

  /** 100% deterministic evaluation from `time` (zero Math.random(), staticRms === 0.000). */
  public update(time: number): void {
    this.steamMat.uniforms.uTime.value = time;
    this.updateSteam(time);
    this.updateMosaicTiles(time);
  }

  private updateSteam(time: number): void {
    const meta = this.steamMetaAttr.array as Float32Array;
    let idx = 0;

    for (let v = 0; v < this.vents.length; v++) {
      const vent = this.vents[v];
      for (let p = 0; p < vent.puffCount; p++) {
        const seed = vent.seed * 31.7 + p * 7.13;
        if (vent.intensity <= 0.001) {
          this.mat4.makeScale(0, 0, 0);
          this.steamMesh.setMatrixAt(idx, this.mat4);
          meta[idx * 2] = seed;
          meta[idx * 2 + 1] = 0;
          idx++;
          continue;
        }

        const phase = p / vent.puffCount + hash01(seed + 1.9) * (0.65 / vent.puffCount);
        const age = fract(time * vent.speed + phase);
        const driftAngle = hash01(seed + 3.1) * Math.PI * 2 + age * 1.15;
        const radial = Math.sqrt(hash01(seed + 4.7)) * vent.spreadRadius * (0.52 + age * 0.85);

        this.pos.set(
          vent.position.x + Math.cos(driftAngle) * radial,
          vent.position.y - 0.12 + age * vent.riseHeight,
          vent.position.z + Math.sin(driftAngle) * radial,
        );
        const size = vent.baseScale * (0.62 + age * 1.24) * (0.84 + hash01(seed + 6.3) * 0.36);
        this.quat.identity();
        this.scaleVec.set(size, size * 1.12, 1);
        this.mat4.compose(this.pos, this.quat, this.scaleVec);
        this.steamMesh.setMatrixAt(idx, this.mat4);

        const fadeIn = smoothstep01(age / 0.14);
        const fadeOut = smoothstep01((1.0 - age) / 0.56);
        meta[idx * 2] = hash01(seed + 9.2);
        meta[idx * 2 + 1] = fadeIn * fadeOut * vent.intensity;
        idx++;
      }
    }

    this.steamMetaAttr.needsUpdate = true;
    this.steamMesh.instanceMatrix.needsUpdate = true;
  }

  private updateMosaicTiles(time: number): void {
    const cosY = Math.cos(this.w06Yaw);
    const sinY = Math.sin(this.w06Yaw);
    const nozzleHeight = 1.18;
    const bedHeight = -0.18;
    const gravity = 5.8;
    const fallDuration = Math.sqrt((2 * (nozzleHeight - bedHeight)) / gravity);
    const cycleLen = fallDuration + 0.34;

    for (let i = 0; i < this.tileCount; i++) {
      if (!this.w06Active || this.w06Rate <= 0.001) {
        this.mat4.makeScale(0, 0, 0);
        this.tileMesh.setMatrixAt(i, this.mat4);
        continue;
      }

      const nozzleIdx = i % NOZZLE_COUNT;
      const seed = i * 19.37 + nozzleIdx * 5.11;
      const cycleT = fract((time * this.w06Rate) / cycleLen + hash01(seed + 0.7)) * cycleLen;
      const uNozzle = (nozzleIdx / (NOZZLE_COUNT - 1)) * 2 - 1;
      const lx = uNozzle * 0.88 + (hash01(seed + 2.1) - 0.5) * 0.10;
      const lz = 0.08 + Math.cos(uNozzle * 1.25) * 0.28 + (hash01(seed + 3.4) - 0.5) * 0.12;

      let ly: number;
      let rx = 0;
      const ry = hash01(seed + 4.9) * Math.PI * 2;
      let rz = 0;
      let scale = 0.58;

      if (cycleT < fallDuration) {
        ly = nozzleHeight - 0.5 * gravity * cycleT * cycleT;
        const settle = Math.max(0, 1.0 - Math.pow(cycleT / fallDuration, 3.0));
        rx = (cycleT * 4.2 + hash01(seed + 5.7) * 6.28) * settle;
        rz = (cycleT * 3.1 + hash01(seed + 6.9) * 6.28) * settle;
        scale = 0.58 * Math.min(1.0, cycleT * 8.0);
      } else {
        const restNorm = (cycleT - fallDuration) / 0.34;
        ly = bedHeight;
        scale = 0.58 * (1.0 - Math.max(0, (restNorm - 0.65) / 0.35));
      }

      this.pos.set(
        this.w06Origin.x + lx * cosY - lz * sinY,
        this.w06Origin.y + ly,
        this.w06Origin.z + lx * sinY + lz * cosY,
      );
      this.euler.set(rx, ry, rz);
      this.quat.setFromEuler(this.euler);
      this.scaleVec.setScalar(scale);
      this.mat4.compose(this.pos, this.quat, this.scaleVec);
      this.tileMesh.setMatrixAt(i, this.mat4);
    }

    this.tileMesh.instanceMatrix.needsUpdate = true;
  }

  public dispose(): void {
    this.steamGeom.dispose();
    this.steamMat.dispose();
    this.tileGeom.dispose();
    this.tileMat.dispose();
    this.steamMesh.dispose();
    this.tileMesh.dispose();
  }
}
