import * as THREE from 'three';

export type WeldSiteKind = 'maintenance' | 'saw_mist' | 'torch' | 'qa_alert';

export interface WeldSiteConfig {
  id: string;
  position: THREE.Vector3;
  direction?: THREE.Vector3;
  kind: WeldSiteKind;
  active: boolean;
  intensity: number;
  flashScale: number;
  spread: number;
  speed: number;
  gravity: number;
  seed: number;
}

export interface WeldingSparksOptions {
  sparksPerSite?: number;
  extraSites?: WeldSiteConfig[];
}

const MAX_SITES = 14;
const DEFAULT_SPARKS_PER_SITE = 24;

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

const STAR_FLASH_VERT = /* glsl */ `
attribute vec2 aFlashMeta;
varying vec2 vUv;
varying float vIntensity, vSpin;
varying vec3 vColor;
void main() {
  vUv = uv;
  vIntensity = aFlashMeta.x;
  vSpin = aFlashMeta.y;
  #ifdef USE_INSTANCING_COLOR
    vColor = instanceColor;
  #else
    vColor = vec3(0.886, 0.973, 1.0);
  #endif
  vec3 center = vec3(instanceMatrix[3][0], instanceMatrix[3][1], instanceMatrix[3][2]);
  float scale = length(vec3(instanceMatrix[0][0], instanceMatrix[0][1], instanceMatrix[0][2]));
  vec4 mvCenter = modelViewMatrix * vec4(center, 1.0);
  mvCenter.xy += position.xy * scale;
  gl_Position = projectionMatrix * mvCenter;
}
`;

const STAR_FLASH_FRAG = /* glsl */ `
varying vec2 vUv;
varying float vIntensity, vSpin;
varying vec3 vColor;
void main() {
  if (vIntensity <= 0.002) discard;
  vec2 p = vUv * 2.0 - 1.0;
  float r = length(p);
  if (r > 1.0) discard;
  float c = cos(vSpin), s = sin(vSpin);
  vec2 q = vec2(c * p.x - s * p.y, s * p.x + c * p.y);
  float core = exp(-r * r * 26.0);
  float halo = exp(-r * r * 5.2) * 0.48;
  float rayCross = exp(-abs(q.y) * 28.0) * exp(-abs(q.x) * 2.6)
                 + exp(-abs(q.x) * 28.0) * exp(-abs(q.y) * 2.6);
  vec2 d1 = vec2(q.x * 0.7071 - q.y * 0.7071, q.x * 0.7071 + q.y * 0.7071);
  float diag = (exp(-abs(d1.y) * 34.0) + exp(-abs(d1.x) * 34.0)) * exp(-r * 3.4) * 0.55;
  float shape = (core * 1.45 + halo + rayCross * 0.75 + diag) * smoothstep(1.0, 0.2, r);
  gl_FragColor = vec4(vColor * shape * vIntensity * 4.0, clamp(shape * vIntensity, 0.0, 1.0));
}
`;

const SPARK_STREAK_VERT = /* glsl */ `
varying vec2 vUv;
varying vec3 vColor;
void main() {
  vUv = uv;
  #ifdef USE_INSTANCING_COLOR
    vColor = instanceColor;
  #else
    vColor = vec3(0.95, 0.98, 1.0);
  #endif
  gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position, 1.0);
}
`;

const SPARK_STREAK_FRAG = /* glsl */ `
varying vec2 vUv;
varying vec3 vColor;
void main() {
  float tip = smoothstep(0.0, 0.85, vUv.y);
  float env = sin(clamp(vUv.y, 0.0, 1.0) * 3.14159);
  gl_FragColor = vec4(vColor * (0.45 + 0.85 * tip) * (0.4 + 0.6 * env), clamp(env, 0.0, 1.0));
}
`;

function createDefaultSites(): WeldSiteConfig[] {
  // 8 maintenance-deck welding arcs around the subterranean shaft walls
  const shaftSpecs: ReadonlyArray<readonly [number, number, number, number]> = [
    [12, 66, 16.5, 1.1], [54, 62, 11.0, 2.3], [108, 68, 19.0, 3.7], [156, 60, -4.5, 4.9],
    [204, 65, 14.5, 6.1], [248, 63, -8.0, 7.4], [292, 67, 18.0, 8.8], [336, 61, 3.5, 9.9],
  ];
  const sites: WeldSiteConfig[] = shaftSpecs.map(([deg, r, y, seed], idx) => {
    const pos = polarPos(deg, r, y);
    return {
      id: `shaft_maint_${idx}`,
      position: pos,
      direction: new THREE.Vector3(-pos.x, 2.5, -pos.z).normalize(),
      kind: 'maintenance',
      active: true,
      intensity: 1.0,
      flashScale: 2.35,
      spread: 0.92,
      speed: 8.5,
      gravity: 13.5,
      seed,
    };
  });
  // Dynamic workshop sites: W04 diamond saw mist, W08 stag welding torch, W10 QA fail alert
  type WorkshopSpec = readonly [
    string, THREE.Vector3, [number, number, number], WeldSiteKind, boolean, number, number, number, number, number, number,
  ];
  const workshopSpecs: readonly WorkshopSpec[] = [
    ['w04_saw', polarPos(140, 46, 11.4), [0.4, 0.55, -0.7], 'saw_mist', true, 0.85, 1.35, 0.52, 6.2, 9.2, 14.2],
    ['w08_stag', polarPos(300, 44, 10.1), [-0.35, 0.72, 0.58], 'torch', true, 1.15, 1.95, 0.88, 7.4, 12.8, 21.7],
    ['w10_qa_alert', new THREE.Vector3(0, 3.4, 4.4), [0, 0.85, 0.52], 'qa_alert', false, 1.25, 2.1, 1.05, 9.2, 14.0, 33.5],
  ];
  for (const [id, position, [dx, dy, dz], kind, active, intensity, flashScale, spread, speed, gravity, seed] of workshopSpecs) {
    sites.push({
      id, position, direction: new THREE.Vector3(dx, dy, dz).normalize(),
      kind, active, intensity, flashScale, spread, speed, gravity, seed,
    });
  }
  return sites;
}

export class WeldingSparksSystem {
  public readonly group: THREE.Group;
  public readonly coreFlashMesh: THREE.InstancedMesh;
  public readonly sparkStreakMesh: THREE.InstancedMesh;

  private readonly sites: WeldSiteConfig[];
  private readonly sparksPerSite: number;
  private readonly flashGeom: THREE.PlaneGeometry;
  private readonly flashMat: THREE.ShaderMaterial;
  private readonly flashMetaAttr: THREE.InstancedBufferAttribute;
  private readonly streakGeom: THREE.CylinderGeometry;
  private readonly streakMat: THREE.ShaderMaterial;

  private readonly mat4 = new THREE.Matrix4();
  private readonly pos = new THREE.Vector3();
  private readonly quat = new THREE.Quaternion();
  private readonly scaleVec = new THREE.Vector3();
  private readonly upAxis = new THREE.Vector3(0, 1, 0);
  private readonly vel = new THREE.Vector3();
  private readonly dir = new THREE.Vector3();
  private readonly tanA = new THREE.Vector3();
  private readonly tanB = new THREE.Vector3();
  private readonly col = new THREE.Color();

  constructor(options: WeldingSparksOptions = {}) {
    this.sparksPerSite = Math.max(8, options.sparksPerSite ?? DEFAULT_SPARKS_PER_SITE);
    this.sites = createDefaultSites();
    for (const s of options.extraSites ?? []) {
      if (this.sites.length < MAX_SITES) this.sites.push({ ...s, position: s.position.clone() });
    }

    this.group = new THREE.Group();
    this.group.name = 'WeldingSparksSystem';

    // Draw call 1: Core HDR blue-white star-flashes
    this.flashGeom = new THREE.PlaneGeometry(1, 1);
    this.flashMetaAttr = new THREE.InstancedBufferAttribute(new Float32Array(MAX_SITES * 2), 2);
    this.flashMetaAttr.setUsage(THREE.DynamicDrawUsage);
    this.flashGeom.setAttribute('aFlashMeta', this.flashMetaAttr);

    this.flashMat = new THREE.ShaderMaterial({
      name: 'WeldingCoreFlashShader',
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
      fog: false,
      toneMapped: false,
      vertexShader: STAR_FLASH_VERT,
      fragmentShader: STAR_FLASH_FRAG,
    });
    this.coreFlashMesh = new THREE.InstancedMesh(this.flashGeom, this.flashMat, MAX_SITES);
    this.coreFlashMesh.name = 'WeldingCoreFlashes';
    this.coreFlashMesh.frustumCulled = false;
    this.coreFlashMesh.renderOrder = 12;

    // Draw call 2: Ballistic spark streaks
    this.streakGeom = new THREE.CylinderGeometry(0.006, 0.022, 1.0, 4, 1, false);
    this.streakGeom.translate(0, 0.25, 0);
    this.streakMat = new THREE.ShaderMaterial({
      name: 'WeldingSparkStreakShader',
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.FrontSide,
      fog: false,
      toneMapped: false,
      vertexShader: SPARK_STREAK_VERT,
      fragmentShader: SPARK_STREAK_FRAG,
    });
    const maxSparks = MAX_SITES * this.sparksPerSite;
    this.sparkStreakMesh = new THREE.InstancedMesh(this.streakGeom, this.streakMat, maxSparks);
    this.sparkStreakMesh.name = 'WeldingBallisticSparks';
    this.sparkStreakMesh.frustumCulled = false;
    this.sparkStreakMesh.renderOrder = 13;

    // Pre-allocate instanceColor buffers before first draw to avoid shader recompile
    this.col.setRGB(0.886, 0.973, 1.0);
    for (let i = 0; i < MAX_SITES; i++) this.coreFlashMesh.setColorAt(i, this.col);
    for (let i = 0; i < maxSparks; i++) this.sparkStreakMesh.setColorAt(i, this.col);

    this.group.add(this.coreFlashMesh, this.sparkStreakMesh);
    this.update(0);
  }

  public setDynamicSite(id: string, patch: Partial<Omit<WeldSiteConfig, 'id'>>): void {
    const existing = this.sites.find((s) => s.id === id);
    if (existing) {
      if (patch.position) existing.position.copy(patch.position);
      if (patch.direction) existing.direction = patch.direction.clone().normalize();
      if (patch.kind !== undefined) existing.kind = patch.kind;
      if (patch.active !== undefined) existing.active = patch.active;
      if (patch.intensity !== undefined) existing.intensity = patch.intensity;
      if (patch.flashScale !== undefined) existing.flashScale = patch.flashScale;
      if (patch.spread !== undefined) existing.spread = patch.spread;
      if (patch.speed !== undefined) existing.speed = patch.speed;
      if (patch.gravity !== undefined) existing.gravity = patch.gravity;
      if (patch.seed !== undefined) existing.seed = patch.seed;
      return;
    }
    if (this.sites.length >= MAX_SITES) return;
    this.sites.push({
      id,
      position: patch.position ? patch.position.clone() : new THREE.Vector3(),
      direction: patch.direction ? patch.direction.clone().normalize() : new THREE.Vector3(0, 1, 0),
      kind: patch.kind ?? 'torch',
      active: patch.active ?? true,
      intensity: patch.intensity ?? 1.0,
      flashScale: patch.flashScale ?? 1.8,
      spread: patch.spread ?? 0.85,
      speed: patch.speed ?? 7.5,
      gravity: patch.gravity ?? 12.5,
      seed: patch.seed ?? (this.sites.length + 1) * 5.3,
    });
  }

  public setSiteActive(id: string, active: boolean, intensity?: number): void {
    const site = this.sites.find((s) => s.id === id);
    if (!site) return;
    site.active = active;
    if (intensity !== undefined) site.intensity = intensity;
  }

  public setSitePosition(id: string, position: THREE.Vector3): void {
    const site = this.sites.find((s) => s.id === id);
    if (site) site.position.copy(position);
  }

  /** 100% deterministic evaluation from `time` (zero Math.random(), staticRms === 0.000). */
  public update(time: number): void {
    const meta = this.flashMetaAttr.array as Float32Array;
    const totalSparks = MAX_SITES * this.sparksPerSite;

    for (let s = 0; s < MAX_SITES; s++) {
      const site = this.sites[s];
      if (!site || !site.active || site.intensity <= 0.001) {
        this.mat4.makeScale(0, 0, 0);
        this.coreFlashMesh.setMatrixAt(s, this.mat4);
        meta[s * 2] = 0;
        meta[s * 2 + 1] = 0;
        const base = s * this.sparksPerSite;
        for (let k = 0; k < this.sparksPerSite; k++) this.sparkStreakMesh.setMatrixAt(base + k, this.mat4);
        continue;
      }

      const duty = Math.sin(time * (0.9 + hash01(site.seed) * 0.55) + site.seed * 3.1);
      const bursting = site.kind === 'saw_mist' || site.kind === 'qa_alert' || duty > -0.22;
      const crackle =
        0.55 +
        0.45 * Math.abs(Math.sin(time * 31.0 + site.seed * 11.7) * Math.cos(time * 53.0 + site.seed * 7.3));
      const envelope = bursting ? site.intensity * crackle : 0.0;

      const fScale = site.flashScale * (0.68 + 0.52 * crackle) * Math.min(1.4, site.intensity);
      this.scaleVec.set(fScale, fScale, fScale);
      this.quat.identity();
      this.mat4.compose(site.position, this.quat, this.scaleVec);
      this.coreFlashMesh.setMatrixAt(s, this.mat4);
      meta[s * 2] = envelope;
      meta[s * 2 + 1] = time * 1.4 + site.seed;

      if (site.kind === 'qa_alert') this.col.setRGB(1.0, 0.38, 0.16);
      else if (site.kind === 'torch') this.col.setRGB(0.98, 0.96, 1.0);
      else this.col.setRGB(0.886, 0.973, 1.0);
      this.coreFlashMesh.setColorAt(s, this.col);

      this.dir.copy(site.direction ?? this.upAxis).normalize();
      if (Math.abs(this.dir.y) < 0.92) this.tanA.crossVectors(this.dir, this.upAxis).normalize();
      else this.tanA.set(1, 0, 0);
      this.tanB.crossVectors(this.dir, this.tanA).normalize();

      const base = s * this.sparksPerSite;
      for (let k = 0; k < this.sparksPerSite; k++) {
        const idx = base + k;
        if (idx >= totalSparks) break;
        const pSeed = site.seed * 97.3 + k * 13.7;
        const life = 0.34 + hash01(pSeed + 1.1) * 0.44;
        const ageNorm = fract(time / life + hash01(pSeed + 2.3));
        const ageSec = ageNorm * life;

        if (!bursting || ageNorm > 0.96) {
          this.mat4.makeScale(0, 0, 0);
          this.sparkStreakMesh.setMatrixAt(idx, this.mat4);
          continue;
        }

        const az = hash01(pSeed + 3.7) * Math.PI * 2;
        const cone = (0.18 + hash01(pSeed + 5.1) * 0.82) * site.spread;
        const spd = site.speed * (0.52 + hash01(pSeed + 7.9) * 0.78);
        const ca = Math.cos(az) * cone;
        const sa = Math.sin(az) * cone;
        const vx = (this.dir.x + ca * this.tanA.x + sa * this.tanB.x) * spd;
        const vy = (this.dir.y + ca * this.tanA.y + sa * this.tanB.y) * spd;
        const vz = (this.dir.z + ca * this.tanA.z + sa * this.tanB.z) * spd;

        this.pos.set(
          site.position.x + vx * ageSec,
          site.position.y + vy * ageSec - 0.5 * site.gravity * ageSec * ageSec,
          site.position.z + vz * ageSec,
        );
        this.vel.set(vx, vy - site.gravity * ageSec, vz);
        const vLen = Math.max(0.05, this.vel.length());
        this.vel.divideScalar(vLen);
        this.quat.setFromUnitVectors(this.upAxis, this.vel);
        const len = Math.max(0.08, Math.min(1.05, vLen * 0.075) * (1.0 - ageNorm * 0.55));
        const thick = (site.kind === 'saw_mist' ? 0.85 : 1.15) * (1.0 - ageNorm * 0.45);
        this.scaleVec.set(thick, len, thick);
        this.mat4.compose(this.pos, this.quat, this.scaleVec);
        this.sparkStreakMesh.setMatrixAt(idx, this.mat4);

        const fade = (1.0 - ageNorm) * (1.0 - ageNorm) * Math.min(1.5, site.intensity);
        if (site.kind === 'saw_mist') {
          this.col.setRGB(1.9 * fade, 2.8 * fade, 3.3 * fade);
        } else if (site.kind === 'qa_alert') {
          this.col.setRGB(3.6 * fade, 1.35 * fade, 0.42 * fade);
        } else {
          const cool = Math.min(1.0, ageNorm * 1.45);
          this.col.setRGB(
            (2.8 + 0.9 * cool) * fade,
            (3.4 * (1.0 - cool) + 1.55 * cool) * fade,
            (3.9 * (1.0 - cool) + 0.35 * cool) * fade,
          );
        }
        this.sparkStreakMesh.setColorAt(idx, this.col);
      }
    }

    this.flashMetaAttr.needsUpdate = true;
    this.coreFlashMesh.instanceMatrix.needsUpdate = true;
    if (this.coreFlashMesh.instanceColor) this.coreFlashMesh.instanceColor.needsUpdate = true;
    this.sparkStreakMesh.instanceMatrix.needsUpdate = true;
    if (this.sparkStreakMesh.instanceColor) this.sparkStreakMesh.instanceColor.needsUpdate = true;
  }

  public dispose(): void {
    this.flashGeom.dispose();
    this.flashMat.dispose();
    this.streakGeom.dispose();
    this.streakMat.dispose();
    this.coreFlashMesh.dispose();
    this.sparkStreakMesh.dispose();
  }
}
