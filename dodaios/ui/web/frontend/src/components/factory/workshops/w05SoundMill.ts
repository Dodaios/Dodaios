import {
  AdditiveBlending, BoxGeometry, CanvasTexture, Color, ConeGeometry, CylinderGeometry,
  DoubleSide, Group, InstancedMesh, LinearFilter, Matrix4, Mesh, MeshBasicMaterial,
  MeshStandardMaterial, Object3D, PlaneGeometry, PointLight, Quaternion, SRGBColorSpace,
  ShaderMaterial, SphereGeometry, SpotLight, Vector3, type BufferGeometry, type Material,
  type Texture,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { createMoltenEdgeMaterial } from "../shaders/industrialShaders";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";

const SPINE_Y = 1.62;
const RAIL_Z = -0.4;
const RAIL_CROWN_Y = 0.14;
const WAVE_BASE_X = 2.35;
const WAVE_GLIDE_SPAN = 1.15;
const MILL_SCALE = 1.15;
const MILL_PLINTH_H = 0.194;
const STAMPER_PEDESTAL_H = 0.9;
const INSPECT_X = 3.6;
const INSPECT_Z = 3.8;
const INSPECT_DECK_Y = 0.34;
const STILL_TIME = 1.4;

/** Paint a warm furnace-lit riveted lower iron viaduct deck with the iconic crisp 3-lobe waveform shadow. */
function paintWaveformShadowTexture(): CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = 1024;
  canvas.height = 320;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  const { width: w, height: h } = canvas;
  const cxMid = w * 0.5;
  const midY = h * 0.5;
  ctx.clearRect(0, 0, w, h);

  // 1. Warm furnace-lit lower iron viaduct deck plating catching amber chasm illumination
  const deckGrad = ctx.createRadialGradient(cxMid, midY * 0.92, 40, cxMid, midY, w * 0.48);
  deckGrad.addColorStop(0.0, "#a8612c");
  deckGrad.addColorStop(0.38, "#7e4620");
  deckGrad.addColorStop(0.72, "#4a2714");
  deckGrad.addColorStop(1.0, "#24130b");
  ctx.fillStyle = deckGrad;
  ctx.fillRect(0, 0, w, h);

  // Riveted iron viaduct floor plate seams & subtle bolted cross-ribs
  ctx.strokeStyle = "rgba(20, 10, 6, 0.42)";
  ctx.lineWidth = 2;
  for (let px = 64; px < w; px += 96) {
    ctx.beginPath();
    ctx.moveTo(px, 0);
    ctx.lineTo(px, h);
    ctx.stroke();
  }
  for (let py = 64; py < h; py += 96) {
    ctx.beginPath();
    ctx.moveTo(0, py);
    ctx.lineTo(w, py);
    ctx.stroke();
  }
  ctx.fillStyle = "rgba(255, 198, 132, 0.16)";
  for (let px = 68; px < w - 20; px += 96) {
    for (let py = 24; py < h - 20; py += 48) ctx.fillRect(px, py, 3, 3);
  }

  // 2. Crisp projected dark shadow silhouette of the 3-envelope copper audio waveform
  const lobes: readonly [number, number, number][] = [
    [0.24, 0.082, 108],
    [0.52, 0.074, 86],
    [0.78, 0.078, 98],
  ];
  // Soft warm-dark penumbra halo beneath the sharp silhouette
  ctx.fillStyle = "rgba(12, 5, 3, 0.36)";
  ctx.fillRect(68, midY - 9, w - 136, 18);
  for (let i = 0; i < 84; i += 1) {
    const u = 0.08 + (i / 83) * 0.84;
    let env = 0;
    for (const [cx, sigma, amp] of lobes) {
      const d = (u - cx) / sigma;
      env += amp * Math.exp(-0.5 * d * d);
    }
    const barH = Math.max(8, env * (0.56 + 0.44 * Math.abs(Math.cos(i * 0.94 + 0.35))));
    ctx.fillRect(u * w - 5.2, midY - barH - 4, 10.4, (barH + 4) * 2);
  }

  // Sharp core shadow of the 3 waveform envelopes + central spine rod
  ctx.fillStyle = "rgba(9, 4, 3, 0.86)";
  ctx.fillRect(72, midY - 4.5, w - 144, 9);
  for (let i = 0; i < 84; i += 1) {
    const u = 0.08 + (i / 83) * 0.84;
    let env = 0;
    for (const [cx, sigma, amp] of lobes) {
      const d = (u - cx) / sigma;
      env += amp * Math.exp(-0.5 * d * d);
    }
    const barH = Math.max(5, env * (0.56 + 0.44 * Math.abs(Math.cos(i * 0.94 + 0.35))));
    ctx.fillRect(u * w - 3.2, midY - barH, 6.4, barH * 2);
  }

  // 3. Elliptical alpha feather mask so zero rectangular decal boundary ever appears
  ctx.globalCompositeOperation = "destination-in";
  ctx.save();
  ctx.translate(cxMid, midY);
  ctx.scale(1.0, h / w);
  const maskGrad = ctx.createRadialGradient(0, 0, w * 0.28, 0, 0, w * 0.48);
  maskGrad.addColorStop(0.0, "rgba(255, 255, 255, 1.0)");
  maskGrad.addColorStop(0.76, "rgba(255, 255, 255, 0.84)");
  maskGrad.addColorStop(1.0, "rgba(255, 255, 255, 0.0)");
  ctx.fillStyle = maskGrad;
  ctx.beginPath();
  ctx.arc(0, 0, w * 0.48, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
  ctx.globalCompositeOperation = "source-over";

  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  tex.minFilter = LinearFilter;
  tex.magFilter = LinearFilter;
  return tex;
}

/** Paint a matte dark oiled riveted steel deck texture (multiplied by #1e232a) for zero flat specular glare. */
function paintRivetedSteelDeckTexture(): CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  const { width: w, height: h } = canvas;
  ctx.fillStyle = "#c8d0da";
  ctx.fillRect(0, 0, w, h);

  // Subtle brushed dark steel plate patina & oil-grain variation
  for (let i = 0; i < 420; i += 1) {
    const s = Math.sin(i * 17.31 + 3.7) * 43758.5453;
    const u = s - Math.floor(s);
    const s2 = Math.sin(i * 31.17 + 9.2) * 43758.5453;
    const v = s2 - Math.floor(s2);
    ctx.fillStyle = i % 2 === 0 ? "rgba(255, 255, 255, 0.09)" : "rgba(32, 38, 46, 0.16)";
    ctx.fillRect(u * w, v * h, 36 + (i % 5) * 14, 2);
  }

  // Welded steel floor plate panel seams (4 x 2 grid)
  ctx.strokeStyle = "#48505c";
  ctx.lineWidth = 3;
  for (let x = 128; x < w; x += 128) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }
  ctx.beginPath();
  ctx.moveTo(0, 128);
  ctx.lineTo(w, 128);
  ctx.stroke();

  // Rivet rows along every steel plate perimeter
  for (let px = 0; px < w; px += 128) {
    for (let py = 0; py < h; py += 128) {
      for (let rx = 14; rx <= 114; rx += 20) {
        for (const ry of [12, 116]) {
          ctx.fillStyle = "#343b44";
          ctx.beginPath();
          ctx.arc(px + rx + 1, py + ry + 1, 3.2, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = "#eef4fc";
          ctx.beginPath();
          ctx.arc(px + rx, py + ry, 2.2, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
  }

  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  tex.minFilter = LinearFilter;
  tex.magFilter = LinearFilter;
  return tex;
}

/** Soft vertically feathered beam texture so the inspection spotlight glow has zero hard edges. */
function paintSoftSpotlightBeamTexture(): CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = 64;
  canvas.height = 128;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const grad = ctx.createLinearGradient(0, 0, 0, canvas.height);
  grad.addColorStop(0.0, "rgba(255, 255, 255, 0.0)");
  grad.addColorStop(0.12, "rgba(230, 240, 250, 0.92)");
  grad.addColorStop(0.45, "rgba(220, 232, 245, 0.36)");
  grad.addColorStop(0.78, "rgba(220, 232, 245, 0.08)");
  grad.addColorStop(1.0, "rgba(220, 232, 245, 0.0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  return tex;
}

function paintInspectPlate(
  canvas: HTMLCanvasElement,
  title: string,
  subtitle: string,
  bars: readonly number[],
  active: boolean,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width: w, height: h } = canvas;
  ctx.fillStyle = "#191512";
  ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = active ? "#d9824c" : "#7e5e32";
  ctx.lineWidth = 4;
  ctx.strokeRect(4, 4, w - 8, h - 8);

  ctx.fillStyle = active ? "#ffcf5c" : "#c89644";
  ctx.font = 'bold 20px "JetBrains Mono", monospace';
  ctx.fillText(title.slice(0, 26), 16, 30);
  ctx.fillStyle = "#b8a894";
  ctx.font = '14px "JetBrains Mono", monospace';
  ctx.fillText(subtitle.slice(0, 34), 16, 52);

  const count = Math.min(28, bars.length);
  ctx.fillStyle = active ? "#e89252" : "#7b5336";
  for (let i = 0; i < count; i += 1) {
    const bh = Math.max(6, (bars[i] ?? 0.25) * 26);
    const bx = 16 + (i / Math.max(1, count - 1)) * (w - 38);
    ctx.fillRect(bx, 92 - bh, 5, bh * 2);
  }
}

function buildFallbackMill(
  ironMat: Material,
  tealMat: Material,
  brassMat: Material,
  geoms: BufferGeometry[],
): Group {
  const g = new Group();
  const frameG = new BoxGeometry(1.9, 2.5, 1.7);
  const rollerG = new CylinderGeometry(0.48, 0.48, 1.15, 16);
  const capG = new BoxGeometry(2.0, 0.2, 1.8);
  geoms.push(frameG, rollerG, capG);

  const frame = new Mesh(frameG, ironMat);
  frame.position.set(0, 1.25, 0);
  g.add(frame);
  for (const ry of [0.73, 1.75]) {
    const roller = new Mesh(rollerG, tealMat);
    roller.rotation.x = Math.PI * 0.5;
    roller.position.set(0, ry, 0);
    g.add(roller);
  }
  const cap = new Mesh(capG, brassMat);
  cap.position.set(0, 2.58, 0);
  g.add(cap);
  return g;
}

function buildPulleyTrolley(
  ironMat: Material,
  brassMat: Material,
  tealMat: Material,
  geoms: BufferGeometry[],
): Group {
  const trolley = new Group();
  const yokeG = new BoxGeometry(0.48, 0.34, 0.56);
  const wheelG = new CylinderGeometry(0.14, 0.14, 0.42, 14);
  const rimG = new CylinderGeometry(0.17, 0.17, 0.08, 14);
  const hookG = new CylinderGeometry(0.032, 0.032, 0.34, 8);
  geoms.push(yokeG, wheelG, rimG, hookG);

  const yoke = new Mesh(yokeG, ironMat);
  yoke.position.set(0, 0.08, 0);
  const drum = new Mesh(wheelG, brassMat);
  drum.rotation.x = Math.PI * 0.5;
  drum.position.set(0, -0.14, 0);
  const stem = new Mesh(hookG, brassMat);
  stem.position.set(0, -0.36, 0);
  trolley.add(yoke, drum, stem);

  for (const sz of [-0.18, 0.18]) {
    const rim = new Mesh(rimG, tealMat);
    rim.rotation.x = Math.PI * 0.5;
    rim.position.set(0, -0.14, sz);
    trolley.add(rim);
  }
  return trolley;
}

/**
 * Workshop 05 — Sound Rolling Mill (`05-Klangwalzwerk.png`, F069 & F070).
 * Heavy riveted teal-rimmed twin rollers extrude a glowing incandescent copper
 * rod through a vertical wave-stamping press into a dramatic 3-envelope copper
 * waveform gliding along the central iron rail track, flanked by a spotlighted
 * riveted brass inspection deck and an overhead turquoise-accented pulley gantry.
 */
export function buildW05SoundMill(
  kit: GlbKit,
  site: WorkshopSite,
  detail: 0 | 1 | 2,
): WorkshopModule {
  const group = new Group();
  group.name = "workshop_w05";
  group.position.set(site.x, site.y, site.z);
  group.rotation.y = site.yaw;

  const localGeoms: BufferGeometry[] = [];
  const localMats: Material[] = [];
  const localTextures: Texture[] = [];
  const localInstanced: InstancedMesh[] = [];
  const pickables: Object3D[] = [];

  const trackGeom = <T extends BufferGeometry>(g: T): T => { localGeoms.push(g); return g; };
  const trackMat = <T extends Material>(m: T): T => { localMats.push(m); return m; };
  const addBox = (
    parent: Object3D, w: number, h: number, d: number, x: number, y: number, z: number, mat: Material,
  ): Mesh => {
    const m = new Mesh(trackGeom(new BoxGeometry(w, h, d)), mat);
    m.position.set(x, y, z);
    parent.add(m);
    return m;
  };

  // Core industrial PBR materials matching STYLE_BIBLE.md (restrained envMap/emissive for zero blowout)
  const ironMat = trackMat(new MeshStandardMaterial({ color: "#1c2026", metalness: 0.78, roughness: 0.56, envMapIntensity: 0.85 }));
  const deckIronMat = trackMat(new MeshStandardMaterial({ color: "#1a1e24", metalness: 0.72, roughness: 0.66, envMapIntensity: 0.78 }));
  const darkSteelMat = trackMat(new MeshStandardMaterial({ color: "#161a20", metalness: 0.84, roughness: 0.44, envMapIntensity: 0.88 }));
  const wornRailMat = trackMat(new MeshStandardMaterial({ color: "#454c56", metalness: 0.88, roughness: 0.30, envMapIntensity: 0.95 }));
  const brassMat = trackMat(new MeshStandardMaterial({ color: "#8e6c38", metalness: 0.86, roughness: 0.38, envMapIntensity: 0.90 }));
  const bronzeMat = trackMat(new MeshStandardMaterial({ color: "#5f4627", metalness: 0.82, roughness: 0.46, envMapIntensity: 0.86 }));
  const railBronzeMat = trackMat(new MeshStandardMaterial({ color: "#5a4224", metalness: 0.80, roughness: 0.48, envMapIntensity: 0.78 }));
  const copperMat = trackMat(new MeshStandardMaterial({ color: "#9e5530", metalness: 0.88, roughness: 0.30, envMapIntensity: 0.95 }));
  const tealMat = trackMat(new MeshStandardMaterial({ color: "#1fa89e", metalness: 0.08, roughness: 0.20, envMapIntensity: 0.95 }));
  const moltenRodMat: ShaderMaterial = trackMat(createMoltenEdgeMaterial({
    heat: 0.88, coreHeat: 0.44, baseColor: "#783214", moltenLow: "#e84a0c", moltenHigh: "#ffc23c",
    emissiveBoost: 1.65, minY: -0.08, maxY: 0.08,
  }));
  const inspectSteelTex = paintRivetedSteelDeckTexture();
  if (inspectSteelTex) localTextures.push(inspectSteelTex);
  const inspectSteelMat = trackMat(new MeshStandardMaterial({
    color: "#1e232a", map: inspectSteelTex, roughness: 0.74, metalness: 0.48, envMapIntensity: 0.62,
  }));
  const stampGlowMat = trackMat(new MeshBasicMaterial({ color: new Color(1.65, 0.85, 0.25), toneMapped: false }));
  const coolSpotBulbMat = trackMat(new MeshBasicMaterial({ color: new Color(1.24, 1.34, 1.44), toneMapped: false }));
  const spotBeamTex = paintSoftSpotlightBeamTexture();
  if (spotBeamTex) localTextures.push(spotBeamTex);
  const spotConeMat = trackMat(new MeshBasicMaterial({
    color: "#dce8f5", map: spotBeamTex, transparent: true, opacity: 0.045, depthWrite: false,
    blending: AdditiveBlending, side: DoubleSide, toneMapped: true,
  }));

  // 1. Grounded dark oiled cast-iron workshop deck (top y = 0.0) & warm-lit lower iron viaduct deck + 3-envelope shadow
  const deckSlab = addBox(group, 15.0, 0.38, 14.0, 0, -0.19, 0, deckIronMat);
  deckSlab.receiveShadow = true;
  for (const sz of [-6.92, 6.92]) addBox(group, 15.0, 0.08, 0.16, 0, 0.04, sz, brassMat);

  let shadowBay: Mesh | null = null;
  const shadowTex = paintWaveformShadowTexture();
  if (shadowTex) {
    localTextures.push(shadowTex);
    const shadowBayMat = trackMat(new MeshStandardMaterial({
      map: shadowTex,
      emissive: new Color("#c97e42"),
      emissiveMap: shadowTex,
      emissiveIntensity: 0.28,
      roughness: 0.76,
      metalness: 0.28,
      transparent: true,
      opacity: 0.92,
      depthWrite: false,
    }));
    shadowBay = new Mesh(trackGeom(new PlaneGeometry(9.4, 2.34)), shadowBayMat);
    shadowBay.name = "w05_waveform_shadow_decal";
    shadowBay.rotation.x = -Math.PI * 0.5;
    shadowBay.position.set(WAVE_BASE_X + 0.06, 0.026, 1.39); // Cleanly between rail (+0.19) & inspectDeck (+2.60)
    shadowBay.renderOrder = 2;
    group.add(shadowBay);
  }

  // 2. Central elevated riveted iron waveform rail track (z = -0.4, x = -5.4..+7.5)
  addBox(group, 12.9, 0.1, 1.18, 1.05, 0.05, RAIL_Z, darkSteelMat);
  for (const rz of [RAIL_Z - 0.38, RAIL_Z + 0.38]) {
    addBox(group, 12.9, 0.04, 0.08, 1.05, RAIL_CROWN_Y - 0.02, rz, wornRailMat);
  }
  const boltCount = detail === 0 ? 12 : 24;
  const boltInst = new InstancedMesh(trackGeom(new CylinderGeometry(0.028, 0.028, 0.036, 6)), brassMat, boltCount * 2);
  const tmpMat = new Matrix4();
  let bIdx = 0;
  for (let i = 0; i < boltCount; i += 1) {
    const bx = -4.8 + (i / Math.max(1, boltCount - 1)) * 11.8;
    for (const sz of [-0.52, 0.52]) {
      tmpMat.makeTranslation(bx, 0.115, RAIL_Z + sz);
      boltInst.setMatrixAt(bIdx, tmpMat);
      bIdx += 1;
    }
  }
  boltInst.instanceMatrix.needsUpdate = true;
  localInstanced.push(boltInst);
  group.add(boltInst);

  // 3. Hero Rolling Mill (`w05_rolling_mill`) at local (-4.6, 0, -0.4)
  const rollingMillRoot = new Group();
  rollingMillRoot.name = "w05_rolling_mill_root";
  rollingMillRoot.position.set(-4.6, 0, RAIL_Z);
  rollingMillRoot.userData = { workshopId: "w05" };
  addBox(rollingMillRoot, 2.65, MILL_PLINTH_H, 2.55, 0, MILL_PLINTH_H * 0.5, 0, ironMat);
  const millModel = kit.has("w05_rolling_mill")
    ? kit.clone("w05_rolling_mill")
    : buildFallbackMill(ironMat, tealMat, brassMat, localGeoms);
  millModel.position.set(0, MILL_PLINTH_H, 0);
  millModel.scale.setScalar(MILL_SCALE);
  rollingMillRoot.add(millModel);
  group.add(rollingMillRoot);
  pickables.push(rollingMillRoot);

  // 4. Glowing Incandescent Extruded Copper Rod feeding horizontally into the Wave Stamper
  const moltenRod = new Mesh(trackGeom(new CylinderGeometry(0.066, 0.062, 2.75, 16)), moltenRodMat);
  moltenRod.rotation.z = Math.PI * 0.5;
  moltenRod.position.set(-2.62, SPINE_Y, RAIL_Z);
  group.add(moltenRod);

  // 5. Wave Stamper Press (`w05_wave_stamper`) at local (-2.2, 0, -0.4)
  const stamperRoot = new Group();
  stamperRoot.name = "w05_wave_stamper_root";
  stamperRoot.position.set(-2.2, 0, RAIL_Z);
  stamperRoot.userData = { workshopId: "w05" };
  addBox(stamperRoot, 1.36, STAMPER_PEDESTAL_H, 1.12, 0, STAMPER_PEDESTAL_H * 0.5, 0, ironMat);
  addBox(stamperRoot, 1.42, 0.07, 1.18, 0, STAMPER_PEDESTAL_H - 0.035, 0, brassMat);
  const stamperModel = kit.clone("w05_wave_stamper");
  stamperModel.position.set(0, STAMPER_PEDESTAL_H, 0);
  stamperRoot.add(stamperModel);

  const stampPinNodes: Object3D[] = [];
  stamperModel.traverse((node) => {
    if (node.name.includes("steel_bright") || node.name.includes("copper")) stampPinNodes.push(node);
  });
  const stampPinBaseY = stampPinNodes.map((n) => n.position.y);
  const stampGlowCore = addBox(stamperRoot, 0.09, 0.32, 0.14, 0.6, SPINE_Y, 0, stampGlowMat);
  group.add(stamperRoot);
  pickables.push(stamperRoot);

  // 6. Hero Sculpted Copper Waveform (`w05_copper_waveform`) gliding along central rail track
  const heroWaveform = kit.clone("w05_copper_waveform");
  heroWaveform.name = "w05_hero_copper_waveform";
  heroWaveform.position.set(WAVE_BASE_X, RAIL_CROWN_Y, RAIL_Z);
  heroWaveform.userData = { workshopId: "w05" };
  heroWaveform.traverse((n) => {
    if (!(n instanceof Mesh)) return;
    n.castShadow = detail > 0;
    if (n.material instanceof MeshStandardMaterial) {
      const brightCopper = trackMat(n.material.clone());
      brightCopper.color.multiply(new Color(1.06, 1.02, 0.98));
      brightCopper.envMapIntensity = 1.05;
      n.material = brightCopper;
    }
  });
  group.add(heroWaveform);
  pickables.push(heroWaveform);

  // Restrained warm tungsten rim accent lighting along the main 7.2 m sculpted 3D copper audio waveform
  const waveRimSpot = new SpotLight("#ffd29c", 22, 16, 0.82, 0.62, 1.55);
  waveRimSpot.position.set(0.6, 4.45, -2.45);
  waveRimSpot.target.position.set(2.45, 1.65, RAIL_Z);
  const waveAccentLight = new PointLight("#ffc486", 10, 11.0, 1.8);
  waveAccentLight.position.set(3.85, 2.85, 1.05);
  group.add(waveRimSpot, waveRimSpot.target, waveAccentLight);

  // 7. Lower-Right Dark Oiled Riveted Steel Inspection Deck + Secondary Waveform + Cool-White Spotlight
  const inspectDeck = new Group();
  inspectDeck.name = "w05_inspection_deck";
  inspectDeck.position.set(INSPECT_X, 0, INSPECT_Z);
  inspectDeck.userData = { workshopId: "w05" };
  const inspectSubH = INSPECT_DECK_Y - 0.025;
  addBox(inspectDeck, 4.80, inspectSubH, 2.40, 0, inspectSubH * 0.5, 0, ironMat);
  // Dark oiled riveted steel floor surface cleanly seated above substructure (zero coplanar sheen)
  const inspectTop = addBox(inspectDeck, 4.76, 0.025, 2.36, 0, INSPECT_DECK_Y - 0.0125, 0, inspectSteelMat);
  inspectTop.name = "w05_inspection_riveted_steel_floor";
  inspectTop.receiveShadow = true;
  // Dark oiled steel perimeter curb borders (matching 05-Klangwalzwerk.png — zero glowing orange rim)
  for (const cz of [-1.215, 1.215]) addBox(inspectDeck, 4.92, 0.06, 0.07, 0, INSPECT_DECK_Y - 0.008, cz, darkSteelMat);
  for (const cx of [-2.425, 2.425]) addBox(inspectDeck, 0.07, 0.06, 2.36, cx, INSPECT_DECK_Y - 0.008, 0, darkSteelMat);

  // Dark oiled cast-iron stanchions with subtle muted antique-bronze base flanges & top rail
  const postPos: readonly [number, number][] = [
    [-2.25, -1.08], [-0.75, -1.08], [0.75, -1.08], [2.25, -1.08],
    [-2.25, 1.08], [-0.75, 1.08], [0.75, 1.08], [2.25, 1.08], [-2.25, 0], [2.25, 0],
  ];
  const postInst = new InstancedMesh(trackGeom(new CylinderGeometry(0.028, 0.036, 0.72, 8)), ironMat, postPos.length);
  postInst.name = "w05_inspect_iron_stanchions";
  const collarInstDeck = new InstancedMesh(trackGeom(new CylinderGeometry(0.044, 0.052, 0.06, 8)), railBronzeMat, postPos.length * 2);
  collarInstDeck.name = "w05_inspect_stanchion_collars";
  for (let i = 0; i < postPos.length; i += 1) {
    tmpMat.makeTranslation(postPos[i][0], INSPECT_DECK_Y + 0.36, postPos[i][1]);
    postInst.setMatrixAt(i, tmpMat);
    tmpMat.makeTranslation(postPos[i][0], INSPECT_DECK_Y + 0.03, postPos[i][1]);
    collarInstDeck.setMatrixAt(i * 2, tmpMat);
    tmpMat.makeTranslation(postPos[i][0], INSPECT_DECK_Y + 0.71, postPos[i][1]);
    collarInstDeck.setMatrixAt(i * 2 + 1, tmpMat);
  }
  postInst.instanceMatrix.needsUpdate = true;
  collarInstDeck.instanceMatrix.needsUpdate = true;
  localInstanced.push(postInst, collarInstDeck);
  inspectDeck.add(postInst, collarInstDeck);

  // Muted antique-bronze top handrails + dark oiled cast-iron mid-rails around deck perimeter
  const longTopRailGeo = trackGeom(new CylinderGeometry(0.022, 0.022, 4.54, 8));
  const longMidRailGeo = trackGeom(new CylinderGeometry(0.015, 0.015, 4.52, 8));
  for (const rz of [-1.08, 1.08]) {
    const topBar = new Mesh(longTopRailGeo, railBronzeMat);
    topBar.rotation.z = Math.PI * 0.5;
    topBar.position.set(0, INSPECT_DECK_Y + 0.71, rz);
    const midBar = new Mesh(longMidRailGeo, ironMat);
    midBar.rotation.z = Math.PI * 0.5;
    midBar.position.set(0, INSPECT_DECK_Y + 0.38, rz);
    inspectDeck.add(topBar, midBar);
  }
  const endTopRailGeo = trackGeom(new CylinderGeometry(0.022, 0.022, 2.20, 8));
  const endMidRailGeo = trackGeom(new CylinderGeometry(0.015, 0.015, 2.18, 8));
  for (const rx of [-2.25, 2.25]) {
    const endTop = new Mesh(endTopRailGeo, railBronzeMat);
    endTop.rotation.x = Math.PI * 0.5;
    endTop.position.set(rx, INSPECT_DECK_Y + 0.71, 0);
    const endMid = new Mesh(endMidRailGeo, ironMat);
    endMid.rotation.x = Math.PI * 0.5;
    endMid.position.set(rx, INSPECT_DECK_Y + 0.38, 0);
    inspectDeck.add(endTop, endMid);
  }

  const secondaryWave = kit.clone("w05_copper_waveform");
  secondaryWave.position.set(-0.2, INSPECT_DECK_Y, 0);
  secondaryWave.scale.setScalar(0.44);
  secondaryWave.traverse((n) => {
    if (n instanceof Mesh && n.material instanceof MeshStandardMaterial) {
      const secCopper = trackMat(n.material.clone());
      secCopper.color.multiply(new Color(1.06, 1.02, 0.98));
      secCopper.envMapIntensity = 1.02;
      n.material = secCopper;
    }
  });
  inspectDeck.add(secondaryWave);

  let plateCanvas: HTMLCanvasElement | null = null;
  let plateTex: CanvasTexture | null = null;
  if (typeof document !== "undefined") {
    plateCanvas = document.createElement("canvas");
    plateCanvas.width = 384;
    plateCanvas.height = 128;
    paintInspectPlate(plateCanvas, "W05 SOUND MILL", "STANDBY // COPPER LINE", [], false);
    plateTex = new CanvasTexture(plateCanvas);
    plateTex.colorSpace = SRGBColorSpace;
    localTextures.push(plateTex);
  }
  const plateMat = trackMat(new MeshStandardMaterial({
    color: plateTex ? "#ffffff" : "#241d15", map: plateTex, roughness: 0.38, metalness: 0.4,
  }));
  const plateMesh = new Mesh(trackGeom(new PlaneGeometry(1.65, 0.52)), plateMat);
  plateMesh.position.set(0, INSPECT_DECK_Y + 0.38, 1.12);
  inspectDeck.add(plateMesh);

  // Industrial goose-neck cool-white work spotlight illuminating the secondary copper waveform cleanly
  const lampPost = new Mesh(trackGeom(new CylinderGeometry(0.05, 0.065, 1.95, 10)), ironMat);
  lampPost.position.set(1.95, INSPECT_DECK_Y + 0.975, -0.35);
  addBox(inspectDeck, 0.75, 0.09, 0.09, 1.62, INSPECT_DECK_Y + 1.92, -0.35, brassMat);
  const lampHood = new Mesh(trackGeom(new ConeGeometry(0.24, 0.28, 14)), ironMat);
  lampHood.position.set(1.32, INSPECT_DECK_Y + 1.78, -0.35);
  lampHood.rotation.z = -0.25;
  const lampBulb = new Mesh(trackGeom(new SphereGeometry(0.095, 12, 10)), coolSpotBulbMat);
  lampBulb.position.set(1.29, INSPECT_DECK_Y + 1.66, -0.35);
  const lightCone = new Mesh(trackGeom(new ConeGeometry(0.56, 1.18, 16, 1, true)), spotConeMat);
  lightCone.position.set(1.12, INSPECT_DECK_Y + 1.12, -0.28);
  lightCone.rotation.z = -0.22;
  lightCone.renderOrder = 7;
  const inspectSpot = new SpotLight("#dcecff", 11.5, 7.8, 0.56, 0.68, 1.75);
  inspectSpot.position.set(1.26, INSPECT_DECK_Y + 1.62, -0.32);
  inspectSpot.target.position.set(-0.2, INSPECT_DECK_Y + 0.45, 0.0);
  inspectDeck.add(lampPost, lampHood, lampBulb, lightCone, inspectSpot, inspectSpot.target);
  group.add(inspectDeck);
  pickables.push(inspectDeck);

  // 8. Rear-cantilevered flanged H-beam gantry stanchions, pulley trolleys & turquoise insulators
  const gantryH = 5.15;
  const rearZ = -2.35;
  const braceZ = -3.45;
  const webInst = new InstancedMesh(trackGeom(new BoxGeometry(0.10, gantryH, 0.26)), darkSteelMat, 4);
  const flangeInst = new InstancedMesh(trackGeom(new BoxGeometry(0.26, gantryH, 0.05)), ironMat, 8);
  const footInst = new InstancedMesh(trackGeom(new BoxGeometry(0.54, 0.12, 0.54)), brassMat, 4);
  const collarInst = new InstancedMesh(trackGeom(new BoxGeometry(0.34, 0.10, 0.34)), bronzeMat, 6);
  const armInst = new InstancedMesh(trackGeom(new BoxGeometry(0.26, 0.24, 3.65)), bronzeMat, 2);
  webInst.name = "w05_gantry_hbeam_webs";
  flangeInst.name = "w05_gantry_hbeam_flanges";
  footInst.name = "w05_gantry_feet";
  collarInst.name = "w05_gantry_stiffener_collars";
  armInst.name = "w05_gantry_cantilever_arms";
  const gantryXs: readonly [number, number] = [-5.8, 5.4];
  let colIdx = 0;
  let flgIdx = 0;
  for (let i = 0; i < gantryXs.length; i += 1) {
    const gx = gantryXs[i];
    for (const gz of [rearZ, braceZ]) {
      tmpMat.makeTranslation(gx, gantryH * 0.5, gz);
      webInst.setMatrixAt(colIdx, tmpMat);
      tmpMat.makeTranslation(gx, 0.06, gz);
      footInst.setMatrixAt(colIdx, tmpMat);
      tmpMat.makeTranslation(gx, gantryH * 0.5, gz - 0.13);
      flangeInst.setMatrixAt(flgIdx++, tmpMat);
      tmpMat.makeTranslation(gx, gantryH * 0.5, gz + 0.13);
      flangeInst.setMatrixAt(flgIdx++, tmpMat);
      colIdx += 1;
    }
    tmpMat.makeTranslation(gx, 5.05, -1.78);
    armInst.setMatrixAt(i, tmpMat);
    for (let c = 0; c < 3; c += 1) {
      tmpMat.makeTranslation(gx, 1.1 + c * 1.65, rearZ);
      collarInst.setMatrixAt(i * 3 + c, tmpMat);
    }
  }
  webInst.instanceMatrix.needsUpdate = true;
  flangeInst.instanceMatrix.needsUpdate = true;
  footInst.instanceMatrix.needsUpdate = true;
  collarInst.instanceMatrix.needsUpdate = true;
  armInst.instanceMatrix.needsUpdate = true;
  group.add(webInst, flangeInst, footInst, collarInst, armInst);
  localInstanced.push(webInst, flangeInst, footInst, collarInst, armInst);

  for (const bx of [-2.4, 2.2]) {
    const beam = kit.clone("gantry_beam");
    beam.position.set(bx, 4.78, RAIL_Z);
    beam.scale.set(0.75, 0.72, 0.9);
    group.add(beam);
  }

  const trolleyBaseX = [-3.0, 0.2, 3.2];
  const trolleys = trolleyBaseX.map((tx) => {
    const t = buildPulleyTrolley(ironMat, brassMat, tealMat, localGeoms);
    t.position.set(tx, 4.72, RAIL_Z);
    group.add(t);
    return t;
  });

  const qId = new Quaternion();
  const sIns = new Vector3(0.95, 0.95, 0.95);
  const insMats: Matrix4[] = [
    ...[-5.8, -1.8, 2.2, 5.4].map((ix) => new Matrix4().compose(new Vector3(ix, 6.4, RAIL_Z), qId, sIns)),
    ...[-5.4, -0.8, 3.8, 6.8].map((ix) => new Matrix4().compose(new Vector3(ix, 0.08, -6.5), qId, sIns)),
  ];
  kit.stampInstanced("insulator_turquoise", insMats, group, "w05_insulators");

  if (detail > 0) {
    const pipes = kit.clone("steam_pipe_kit");
    pipes.position.set(-5.6, 0, -4.8);
    pipes.rotation.y = Math.PI * 0.25;
    group.add(pipes);
  }

  // Live copper telemetry harmonic resonator pins along the front rail flange (1 InstancedMesh)
  const resCount = 16;
  const resInst = new InstancedMesh(trackGeom(new CylinderGeometry(0.022, 0.012, 1.0, 6)), copperMat, resCount);
  localInstanced.push(resInst);
  group.add(resInst);

  let activeBars: number[] = Array.from({ length: 28 }, (_, i) => 0.22 + 0.55 * Math.abs(Math.sin(i * 0.48 + 0.5)));
  const updateResonators = (bars: readonly number[], energy: number): void => {
    const sc = new Vector3();
    const pos = new Vector3();
    for (let i = 0; i < resCount; i += 1) {
      const h = 0.16 + (bars[Math.floor((i / resCount) * bars.length)] ?? 0.3) * (0.28 + energy * 0.22);
      pos.set(-0.4 + i * 0.36, 0.12 + h * 0.5, RAIL_Z + 0.55);
      sc.set(1, h, 1);
      tmpMat.compose(pos, qId, sc);
      resInst.setMatrixAt(i, tmpMat);
    }
    resInst.instanceMatrix.needsUpdate = true;
  };
  updateResonators(activeBars, 0.4);

  return {
    id: "w05",
    group,
    lampSpots: [
      siteToWorld(site, -3.4, 3.8, 0.4),
      siteToWorld(site, 2.2, 4.3, 0.4),
      siteToWorld(site, INSPECT_X + 1.15, INSPECT_DECK_Y + 2.45, INSPECT_Z - 0.15),
    ],
    pickables,
    steamSpots: [siteToWorld(site, -1.75, 2.15, RAIL_Z), siteToWorld(site, -5.2, 3.6, -4.4)],
    sparkSpots: [siteToWorld(site, -1.55, SPINE_Y, RAIL_Z)],

    bindOrders(orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], say: Say): void {
      const leadOrder = orders[0] ?? null;
      const leadRouting = routings[0] ?? null;
      const sessionId = leadOrder?.session_id ?? null;
      for (const p of pickables) p.userData.orderSessionId = sessionId;
      if (leadRouting && leadRouting.waveformBars.length > 0) activeBars = leadRouting.waveformBars;
      updateResonators(activeBars, leadOrder ? 0.9 : 0.35);

      if (plateCanvas && plateTex) {
        const title = leadOrder
          ? `${leadOrder.code} // ${leadOrder.title}`
          : say("factory.workshop.w05") || "W05 SOUND MILL";
        const audioPath =
          leadOrder?.changed.find((c) => /\.(wav|mp3|ogg|flac)$/i.test(c.path))?.path ??
          leadOrder?.revision?.path ??
          "COPPER WAVEFORM EXTRUSION";
        paintInspectPlate(plateCanvas, title, audioPath, activeBars, leadOrder !== null);
        plateTex.needsUpdate = true;
      }
    },

    update(ctx: WorkshopUpdateContext): void {
      const t = ctx.still ? STILL_TIME : ctx.time;
      const act = ctx.still ? 0.5 : Math.max(0.15, ctx.activity);

      moltenRodMat.uniforms.uTime.value = t;
      moltenRodMat.uniforms.uHeat.value = 0.68 + 0.18 * act;

      const stampPhase = t * (4.2 + act * 3.8);
      for (let i = 0; i < stampPinNodes.length; i += 1) {
        const stroke = -0.055 * Math.pow(0.5 + 0.5 * Math.sin(stampPhase + i * 1.15), 2);
        stampPinNodes[i].position.y = stampPinBaseY[i] + stroke;
      }
      stampGlowCore.scale.set(1, 0.88 + 0.24 * (0.85 + 0.3 * Math.sin(stampPhase * 2.0)), 1);

      const glideU = ctx.still ? 0.22 : 0.5 - 0.5 * Math.cos(t * (0.28 + act * 0.22));
      heroWaveform.position.x = WAVE_BASE_X + glideU * WAVE_GLIDE_SPAN;
      if (shadowBay) shadowBay.position.x = heroWaveform.position.x + 0.06;

      for (let i = 0; i < trolleys.length; i += 1) {
        trolleys[i].position.x = trolleyBaseX[i] + Math.sin(t * (0.42 + i * 0.11) + i * 2.1) * 0.55;
      }
    },

    dispose(): void {
      waveRimSpot.dispose();
      waveAccentLight.dispose();
      inspectSpot.dispose();
      for (const inst of localInstanced) inst.dispose();
      for (const g of localGeoms) g.dispose();
      for (const m of localMats) m.dispose();
      for (const tex of localTextures) tex.dispose();
    },
  };
}
