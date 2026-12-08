import {
  BoxGeometry, CanvasTexture, Color, CylinderGeometry, Euler, Group, InstancedMesh, LinearFilter,
  Matrix4, Mesh, MeshBasicMaterial, MeshStandardMaterial, PlaneGeometry, PointLight, Quaternion,
  SpotLight, SRGBColorSpace, TorusGeometry, Vector3, type BufferGeometry, type Material,
  type Object3D, type Texture,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";

const CHASE_POS = new Vector3(0.4, 0, 0.5);
const CHASE_YAW = -2.38;
const CHASE_BED_Y = 1.24;
const CHASE_TILT_RAD = (18 * Math.PI) / 180;
const CHASE_ROW_ZS: readonly [number, number, number] = [-0.905, 0.0, 0.905];
const LINOTYPE_POS = new Vector3(1.6, 0, -4.2);
const LINOTYPE_YAW = -2.12;
const SLUGS_POS = new Vector3(-2.5, 0, 4.1);
const SLUGS_YAW = -2.38;

const GANTRY_Y = 4.65;
const GANTRY_SCALE_X = 1.26;
const GRIPPER_RAIL_Y = 1.82; // Locks gripper rail stub (local Y=3.16) onto gantry monorail (Y=4.98).
const GRIPPER_HERO_S = 0.55; // Poised above row 1 '{' slot matching 02-Code-Montage.png.
const DEFAULT_SNIPPETS: readonly [string, string, string] = ["if (ok) {", "run();", "}"];
const MONO_FONT = '"JetBrains Mono", ui-monospace, Menlo, monospace';
const SANS_FONT = '"Inter Variable", "Inter", system-ui, sans-serif';

function tagPickable(root: Object3D, sessionId: string | null): void {
  root.userData.workshopId = "w02";
  root.userData.orderSessionId = sessionId;
  root.traverse((n) => { n.userData.workshopId = "w02"; n.userData.orderSessionId = sessionId; });
}

function matAt(x: number, y: number, z: number, euler = new Euler(0, 0, 0), scale = 1): Matrix4 {
  return new Matrix4().compose(new Vector3(x, y, z), new Quaternion().setFromEuler(euler), new Vector3(scale, scale, scale));
}

function clipText(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let out = text;
  while (out.length > 1 && ctx.measureText(`${out}…`).width > maxWidth) out = out.slice(0, -1);
  return `${out}…`;
}

function makeCanvasTex(w: number, h: number, ownedTexs: Texture[]): { canvas: HTMLCanvasElement | null; tex: CanvasTexture | null } {
  if (typeof document === "undefined") return { canvas: null, tex: null };
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  tex.minFilter = LinearFilter;
  tex.magFilter = LinearFilter;
  ownedTexs.push(tex);
  return { canvas, tex };
}

function seededUnit(seed: number): number {
  const x = Math.sin(seed * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
}

/** Paint one raised metallic brass-and-steel letterpress slug row for the tilted chase bed. */
function paintSlugRowCanvas(canvas: HTMLCanvasElement, snippet: string, rowIndex: number, active: boolean): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width, height } = canvas;

  // 1. Dark stippled cast-iron chase-bed texture visible in empty slots & rail margins
  const bedGrad = ctx.createLinearGradient(0, 0, 0, height);
  bedGrad.addColorStop(0, "#0b0d11");
  bedGrad.addColorStop(0.14, "#171a20");
  bedGrad.addColorStop(0.5, "#1f232b");
  bedGrad.addColorStop(0.86, "#16191f");
  bedGrad.addColorStop(1, "#090b0f");
  ctx.fillStyle = bedGrad;
  ctx.fillRect(0, 0, width, height);

  // Deterministic sand-cast iron stipple micro-pits across the chase bed
  const stippleCount = 1800;
  for (let s = 0; s < stippleCount; s += 1) {
    const base = rowIndex * 9137 + s * 3.17;
    const sx = seededUnit(base) * width;
    const sy = seededUnit(base + 1.31) * height;
    const bright = seededUnit(base + 2.73);
    const sz = bright > 0.78 ? 2.4 : 1.5;
    ctx.fillStyle = bright > 0.56 ? "rgba(118, 128, 144, 0.19)" : "rgba(5, 6, 8, 0.44)";
    ctx.fillRect(sx, sy, sz, sz);
  }
  // Recessed chase guide-rail grooves along top and bottom
  ctx.fillStyle = "rgba(0, 0, 0, 0.55)";
  ctx.fillRect(0, 0, width, 11);
  ctx.fillRect(0, height - 11, width, 11);
  ctx.fillStyle = "rgba(148, 134, 108, 0.22)";
  ctx.fillRect(0, 11, width, 2);
  ctx.fillRect(0, height - 13, width, 2);

  const chars = Array.from((snippet.trim() || DEFAULT_SNIPPETS[rowIndex]).slice(0, 22));
  const padX = 28;
  const blockW = Math.max(48, Math.min(96, Math.floor((width - padX * 2) / Math.max(chars.length, 6))));
  const blockH = height - 26;
  const topY = 13;
  let cursorX = padX;

  for (let i = 0; i < chars.length; i += 1) {
    const ch = chars[i];
    const w = ch === " " ? Math.round(blockW * 0.56) : blockW;
    if (cursorX + w > width - padX) break;

    const shadeShift = (seededUnit(rowIndex * 311 + i * 19.7) - 0.5) * 0.12;
    const bx = cursorX + 2;
    const bw = w - 4;

    // 2. Patinated brass backing block with brushed horizontal brass grain
    const grad = ctx.createLinearGradient(bx, topY, bx, topY + blockH);
    grad.addColorStop(0, shadeShift > 0 ? "#c2923c" : "#b38332");
    grad.addColorStop(0.28, shadeShift > 0 ? "#9c6f27" : "#8e6321");
    grad.addColorStop(0.68, shadeShift > 0 ? "#6f4c17" : "#644314");
    grad.addColorStop(1, "#432b0a");
    ctx.fillStyle = grad;
    ctx.fillRect(bx, topY, bw, blockH);

    // Brushed horizontal brass machining grain streaks across the slug block
    const grainLines = 22;
    for (let g = 0; g < grainLines; g += 1) {
      const seed = rowIndex * 2131 + i * 97 + g * 7.3;
      const gy = topY + 4 + seededUnit(seed) * (blockH - 8);
      const isHighlight = seededUnit(seed + 1.9) > 0.45;
      const alpha = 0.08 + seededUnit(seed + 3.1) * 0.14;
      ctx.fillStyle = isHighlight ? `rgba(255, 226, 150, ${alpha.toFixed(2)})` : `rgba(24, 13, 4, ${alpha.toFixed(2)})`;
      ctx.fillRect(bx + 2, gy, bw - 4, g % 4 === 0 ? 1.8 : 1.0);
    }

    // Chamfered top-left golden specular highlight bevel & deep oil-dark right/bottom groove
    ctx.strokeStyle = "#e8be66";
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.moveTo(bx + 1, topY + blockH - 2);
    ctx.lineTo(bx + 1, topY + 1);
    ctx.lineTo(bx + bw - 2, topY + 1);
    ctx.stroke();

    ctx.strokeStyle = "#160d04";
    ctx.lineWidth = 3.2;
    ctx.beginPath();
    ctx.moveTo(bx + 1, topY + blockH - 1);
    ctx.lineTo(bx + bw - 1, topY + blockH - 1);
    ctx.lineTo(bx + bw - 1, topY + 1);
    ctx.stroke();

    // 3. Raised machined-steel glyph with physical embossed 3D drop-shadow + metallic vertical gradient
    if (ch !== " ") {
      const fontSize = Math.round(Math.min(138, w * 1.48));
      ctx.font = `900 ${fontSize}px ${MONO_FONT}`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const cx = cursorX + w * 0.5;
      const cy = topY + blockH * 0.53;

      // Soft cast ambient occlusion shadow onto the brass block
      ctx.fillStyle = "rgba(10, 5, 2, 0.55)";
      ctx.fillText(ch, cx + 8, cy + 10);
      ctx.fillStyle = "rgba(14, 8, 3, 0.42)";
      ctx.fillText(ch, cx + 6, cy + 8);

      // Physical 3D extruded machined-steel side wall steps
      const steps = 5;
      for (let d = steps; d >= 1; d -= 1) {
        const shade = Math.round(24 + (steps - d) * 14);
        ctx.fillStyle = `rgb(${shade}, ${shade + 4}, ${shade + 10})`;
        ctx.fillText(ch, cx + d * 1.15, cy + d * 1.35);
      }

      // Metallic vertical steel face gradient (#d8e2ec top -> #7b8591 bottom)
      const steelGrad = ctx.createLinearGradient(cx, cy - fontSize * 0.46, cx, cy + fontSize * 0.46);
      steelGrad.addColorStop(0, active ? "#e2ebf4" : "#d8e2ec");
      steelGrad.addColorStop(0.45, active ? "#b8c4d0" : "#a8b4c0");
      steelGrad.addColorStop(1, "#7b8591");

      // Crisp bright top-left specular bevel lip
      ctx.fillStyle = "rgba(242, 248, 255, 0.72)";
      ctx.fillText(ch, cx - 1.0, cy - 1.2);

      ctx.fillStyle = steelGrad;
      ctx.fillText(ch, cx, cy);
      ctx.strokeStyle = "#313944";
      ctx.lineWidth = 1.6;
      ctx.strokeText(ch, cx, cy);
    }
    cursorX += w;
  }

  // Dark recessed iron shadow lip right after the last brass slug in the empty chase slot
  if (cursorX < width - padX) {
    const lipGrad = ctx.createLinearGradient(cursorX, 0, cursorX + 26, 0);
    lipGrad.addColorStop(0, "rgba(0, 0, 0, 0.72)");
    lipGrad.addColorStop(1, "rgba(0, 0, 0, 0.0)");
    ctx.fillStyle = lipGrad;
    ctx.fillRect(cursorX, topY, 26, blockH);
  }
  ctx.textAlign = "left";
}

function paintAssemblyPlaque(canvas: HTMLCanvasElement, order: FactoryOrder | null, say: Say): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width, height } = canvas;
  const grad = ctx.createLinearGradient(0, 0, 0, height);
  grad.addColorStop(0, "#8c6429");
  grad.addColorStop(0.5, "#ad7e38");
  grad.addColorStop(1, "#624319");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, width, height);
  ctx.strokeStyle = "#2a1b0a"; ctx.lineWidth = 8; ctx.strokeRect(4, 4, width - 8, height - 8);
  ctx.strokeStyle = "#e3b65d"; ctx.lineWidth = 2; ctx.strokeRect(12, 12, width - 24, height - 24);
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = "#1b1106"; ctx.font = `700 22px ${MONO_FONT}`;
  ctx.fillText(order ? `W02 · CODE ASSEMBLY · #${order.code}` : "W02 · CODE ASSEMBLY", 32, 44);
  ctx.fillStyle = order ? "#fff0c8" : "#dfcaa0"; ctx.font = `700 28px ${SANS_FONT}`;
  ctx.fillText(clipText(ctx, order ? `${order.agent_label} · ${order.revisions} rev` : say("stop.idle"), width - 64), 32, 84);
  ctx.fillStyle = "#281908"; ctx.font = `600 18px ${MONO_FONT}`;
  ctx.fillText(clipText(ctx, order?.revision?.path ?? "LINOTYPE CHASE LOCKED · READY", width - 64), 32, 112);
}

function buildGearAccent(
  radius: number, thickness: number, teeth: number, brassMat: Material, steelMat: Material,
  trackGeo: <T extends BufferGeometry>(geo: T) => T,
): Group {
  const gear = new Group();
  const rimGeo = trackGeo(new CylinderGeometry(radius, radius, thickness, 20));
  rimGeo.rotateZ(Math.PI * 0.5);
  const hubGeo = trackGeo(new CylinderGeometry(radius * 0.34, radius * 0.34, thickness * 1.45, 12));
  hubGeo.rotateZ(Math.PI * 0.5);
  gear.add(new Mesh(rimGeo, brassMat), new Mesh(hubGeo, steelMat));
  const teethInst = new InstancedMesh(trackGeo(new BoxGeometry(thickness * 0.9, radius * 0.24, radius * 0.22)), brassMat, teeth);
  for (let i = 0; i < teeth; i += 1) {
    const a = (i / teeth) * Math.PI * 2;
    const r = radius + radius * 0.08;
    teethInst.setMatrixAt(i, matAt(0, Math.cos(a) * r, Math.sin(a) * r, new Euler(a, 0, 0)));
  }
  teethInst.instanceMatrix.needsUpdate = true;
  gear.add(teethInst);
  return gear;
}

/**
 * Workshop 02 — Code Assembly (`02-Code-Montage.png`).
 *
 * Composes the monumental Linotype typesetting press with rotating brass drive
 * gears, front-and-center tilted 3-row brass chase bed displaying real live
 * order `diffSnippets` as metallic brass-and-steel slugs, 3D code slugs galley
 * + overhead cartridge + curled brass shavings, overhead gantry with oscillating
 * turquoise-insulated gripper arm, flanking steam pipes, and warm tungsten lamps.
 */
export function buildW02CodeAssembly(
  kit: GlbKit,
  site: WorkshopSite,
  detail: 0 | 1 | 2,
): WorkshopModule {
  const group = new Group();
  group.name = "workshop_w02_code_assembly";
  group.position.set(site.x, site.y, site.z);
  group.rotation.y = site.yaw;

  const ownedGeos: BufferGeometry[] = [];
  const ownedMats: Material[] = [];
  const ownedTexs: Texture[] = [];
  const pickables: Object3D[] = [];
  const trackGeo = <T extends BufferGeometry>(geo: T): T => { ownedGeos.push(geo); return geo; };
  const trackMat = <T extends Material>(mat: T): T => { ownedMats.push(mat); return mat; };

  const ironMat = trackMat(new MeshStandardMaterial({ color: "#1c2026", metalness: 0.80, roughness: 0.50, envMapIntensity: 0.88 }));
  const darkSteelMat = trackMat(new MeshStandardMaterial({ color: "#181c22", metalness: 0.84, roughness: 0.42, envMapIntensity: 0.90 }));
  const brightSteelMat = trackMat(new MeshStandardMaterial({ color: "#7c8694", metalness: 0.88, roughness: 0.30, envMapIntensity: 0.95 }));
  const brassMat = trackMat(new MeshStandardMaterial({ color: "#8e6c38", metalness: 0.86, roughness: 0.38, envMapIntensity: 0.92 }));
  const polishedBrassMat = trackMat(new MeshStandardMaterial({ color: "#b28a46", metalness: 0.90, roughness: 0.28, envMapIntensity: 0.95 }));
  const shavingsBrassMat = trackMat(new MeshStandardMaterial({ color: "#8e6c38", metalness: 0.84, roughness: 0.42, envMapIntensity: 0.82 }));
  const bronzeMat = trackMat(new MeshStandardMaterial({ color: "#5f4627", metalness: 0.82, roughness: 0.46, envMapIntensity: 0.88 }));
  const tungstenBulbMat = trackMat(new MeshBasicMaterial({ color: new Color(1.55, 1.08, 0.52), toneMapped: false }));

  // 1. Monumental Linotype Press (screen-left behind chase) + rotating brass drive gears
  const pressGroup = new Group();
  pressGroup.name = "w02_linotype_press_assembly";
  pressGroup.position.copy(LINOTYPE_POS);
  pressGroup.rotation.y = LINOTYPE_YAW;
  pressGroup.add(kit.clone("w02_linotype_press"));
  const mainGear = buildGearAccent(0.48, 0.08, 14, polishedBrassMat, brightSteelMat, trackGeo);
  mainGear.name = "w02_linotype_main_gear";
  mainGear.position.set(-1.66, 3.02, -0.02); // +0.22 m clear of static side gear
  const lowerCamGear = buildGearAccent(0.32, 0.08, 10, polishedBrassMat, brightSteelMat, trackGeo);
  lowerCamGear.name = "w02_linotype_cam_gear";
  lowerCamGear.position.set(-1.66, 2.12, 0.62);
  pressGroup.add(mainGear, lowerCamGear);
  group.add(pressGroup);
  pickables.push(pressGroup);

  // 2. Front-and-Center Tilted 3-Row Heavy Brass Chase Bed + Dynamic Diff Slug Plate
  const chaseGroup = new Group();
  chaseGroup.name = "w02_chase_assembly";
  chaseGroup.position.copy(CHASE_POS);
  chaseGroup.rotation.y = CHASE_YAW;
  chaseGroup.add(kit.clone("w02_chase_rails"));
  group.add(chaseGroup);
  pickables.push(chaseGroup);

  const chaseBedGroup = new Group();
  chaseBedGroup.name = "w02_chase_dynamic_bed";
  chaseBedGroup.position.set(0, CHASE_BED_Y, 0);
  chaseBedGroup.rotation.x = CHASE_TILT_RAD;
  chaseGroup.add(chaseBedGroup);

  const carrierInst = new InstancedMesh(trackGeo(new BoxGeometry(3.78, 0.14, 0.66)), brassMat, 3);
  carrierInst.name = "w02_chase_slug_carriers";
  for (let r = 0; r < 3; r += 1) carrierInst.setMatrixAt(r, matAt(0, 0.18, CHASE_ROW_ZS[r]));
  carrierInst.instanceMatrix.needsUpdate = true;
  chaseBedGroup.add(carrierInst);

  const rowPlates: { canvas: HTMLCanvasElement | null; tex: CanvasTexture | null }[] = [];
  const rowPlaneGeo = trackGeo(new PlaneGeometry(3.74, 0.64));
  rowPlaneGeo.rotateX(-Math.PI * 0.5);
  for (let r = 0; r < 3; r += 1) {
    const entry = makeCanvasTex(1280, 220, ownedTexs);
    rowPlates.push(entry);
    const rowPlate = new Mesh(
      rowPlaneGeo,
      trackMat(new MeshStandardMaterial({
        map: entry.tex, color: entry.tex ? "#ffffff" : "#a87e34",
        metalness: 0.44, roughness: 0.38, envMapIntensity: 0.92,
      })),
    );
    rowPlate.name = `w02_diff_slug_row_${r}`;
    rowPlate.position.set(0, 0.275, CHASE_ROW_ZS[r]); // +0.025 m proud of carrier top (0.25) — zero Z-fighting
    chaseBedGroup.add(rowPlate);
  }

  // 3. 3D Code Slugs Galley + Hanging Brass Cartridge + Curled Brass Shavings Mound
  const codeSlugs = kit.clone("w02_code_slugs");
  codeSlugs.position.copy(SLUGS_POS);
  codeSlugs.rotation.y = SLUGS_YAW;
  group.add(codeSlugs);
  pickables.push(codeSlugs);

  let curlInst: InstancedMesh | null = null;
  if (detail > 0) {
    // Grounded dark oiled cast-iron catch tray beside lower-left chase corner holding compact antique-brass shavings
    const trayGroup = new Group();
    trayGroup.name = "w02_brass_shavings_tray";
    trayGroup.position.set(1.02, 0, -2.85);
    trayGroup.rotation.y = CHASE_YAW;

    const trayFloor = new Mesh(trackGeo(new BoxGeometry(0.98, 0.06, 0.72)), ironMat);
    trayFloor.position.set(0, 0.03, 0);
    const frontWall = new Mesh(trackGeo(new BoxGeometry(0.94, 0.12, 0.05)), darkSteelMat);
    frontWall.position.set(0, 0.12, 0.315);
    const backWall = new Mesh(trackGeo(new BoxGeometry(0.94, 0.12, 0.05)), darkSteelMat);
    backWall.position.set(0, 0.12, -0.315);
    const leftWall = new Mesh(trackGeo(new BoxGeometry(0.05, 0.12, 0.58)), darkSteelMat);
    leftWall.position.set(-0.445, 0.12, 0);
    const rightWall = new Mesh(trackGeo(new BoxGeometry(0.05, 0.12, 0.58)), darkSteelMat);
    rightWall.position.set(0.445, 0.12, 0);
    trayGroup.add(trayFloor, frontWall, backWall, leftWall, rightWall);

    const curlCount = detail === 2 ? 32 : 16;
    curlInst = new InstancedMesh(
      trackGeo(new TorusGeometry(0.085, 0.015, 5, 10, Math.PI * 1.45)),
      shavingsBrassMat,
      curlCount,
    );
    curlInst.name = "w02_foreground_brass_shavings";
    for (let i = 0; i < curlCount; i += 1) {
      const a = i * 2.39996;
      const frac = i / curlCount;
      const rx = Math.cos(a) * Math.sqrt(frac) * 0.34;
      const rz = Math.sin(a) * Math.sqrt(frac) * 0.21;
      const moundY = 0.095 + (1 - Math.sqrt(frac)) * 0.075 + (i % 3) * 0.014;
      const curlScale = 0.31 + (i % 4) * 0.028; // Compact ~0.35 scale realistic lathe curls
      curlInst.setMatrixAt(
        i,
        matAt(rx, moundY, rz, new Euler(0.45 + (i % 5) * 0.42, a, 0.37 * i), curlScale),
      );
    }
    curlInst.instanceMatrix.needsUpdate = true;
    trayGroup.add(curlInst);
    group.add(trayGroup);
  }

  // Restrained tungsten rim accent lighting on the Linotype gear train & catch tray (zero orange blowout)
  const linoRimSpot = new SpotLight("#ffd8a6", 10.5, 12, 0.74, 0.65, 1.75);
  linoRimSpot.position.set(-0.6, 3.65, -3.55);
  linoRimSpot.target.position.set(1.05, 1.35, -2.95);
  const shavingsRimLight = new PointLight("#ffcf96", 2.2, 6.0, 2.0);
  shavingsRimLight.position.set(0.85, 1.48, -2.45);
  group.add(linoRimSpot, linoRimSpot.target, shavingsRimLight);

  // 4. Overhead Gantry Beam + Grounded Stanchions + Oscillating Turquoise-Insulated Gripper Arm
  const gantryOffset = new Vector3(0, 0, -0.35).applyAxisAngle(new Vector3(0, 1, 0), CHASE_YAW);
  const gantryFrame = new Group();
  gantryFrame.name = "w02_gantry_frame";
  gantryFrame.position.copy(CHASE_POS).add(gantryOffset);
  gantryFrame.rotation.y = CHASE_YAW;
  group.add(gantryFrame);

  const gantryBeam = kit.clone("gantry_beam");
  gantryBeam.position.set(0, GANTRY_Y, 0);
  gantryBeam.scale.set(GANTRY_SCALE_X, 1, 1);
  gantryFrame.add(gantryBeam);

  const halfSpan = 4.0 * GANTRY_SCALE_X - 0.12;
  const colH = GANTRY_Y + 0.95;
  const rearZ = -0.85; // Slim rear-offset flanged H-beam stanchions clear of hero camera
  const webInst = new InstancedMesh(trackGeo(new BoxGeometry(0.11, colH, 0.30)), darkSteelMat, 2);
  const flangeInst = new InstancedMesh(trackGeo(new BoxGeometry(0.30, colH, 0.055)), ironMat, 4);
  const footInst = new InstancedMesh(trackGeo(new BoxGeometry(0.66, 0.14, 0.68)), darkSteelMat, 2);
  const collarInst = new InstancedMesh(trackGeo(new BoxGeometry(0.38, 0.11, 0.40)), bronzeMat, 6);
  const armInst = new InstancedMesh(trackGeo(new BoxGeometry(0.26, 0.22, Math.abs(rearZ) + 0.56)), bronzeMat, 2);
  webInst.name = "w02_gantry_hbeam_webs";
  flangeInst.name = "w02_gantry_hbeam_flanges";
  footInst.name = "w02_gantry_feet";
  collarInst.name = "w02_gantry_stiffener_collars";
  armInst.name = "w02_gantry_cantilever_arms";
  for (let i = 0; i < 2; i += 1) {
    const sx = i === 0 ? -halfSpan : halfSpan;
    webInst.setMatrixAt(i, matAt(sx, colH * 0.5, rearZ));
    flangeInst.setMatrixAt(i * 2, matAt(sx, colH * 0.5, rearZ - 0.15));
    flangeInst.setMatrixAt(i * 2 + 1, matAt(sx, colH * 0.5, rearZ + 0.15));
    footInst.setMatrixAt(i, matAt(sx, 0.07, rearZ));
    armInst.setMatrixAt(i, matAt(sx, GANTRY_Y + 0.98, rearZ * 0.5 + 0.06));
    for (let c = 0; c < 3; c += 1) collarInst.setMatrixAt(i * 3 + c, matAt(sx, 1.1 + c * 1.85, rearZ));
  }
  webInst.instanceMatrix.needsUpdate = true;
  flangeInst.instanceMatrix.needsUpdate = true;
  footInst.instanceMatrix.needsUpdate = true;
  collarInst.instanceMatrix.needsUpdate = true;
  armInst.instanceMatrix.needsUpdate = true;
  gantryFrame.add(webInst, flangeInst, footInst, collarInst, armInst);

  // Gripper carriage locked rigidly onto gantry monorail (Z=0, Y=GRIPPER_RAIL_Y)
  const gripperPivot = new Group();
  gripperPivot.name = "w02_gripper_carriage";
  gripperPivot.position.set(GRIPPER_HERO_S, GRIPPER_RAIL_Y, 0);
  gripperPivot.add(kit.clone("w02_gripper_arm"));
  gantryFrame.add(gripperPivot);

  const heldSlugGroup = new Group();
  heldSlugGroup.name = "w02_gripped_slug_carrier";
  const plungerRod = new Mesh(trackGeo(new CylinderGeometry(0.032, 0.032, 0.42, 8)), brightSteelMat);
  plungerRod.position.set(0, 0.34, 0);
  const heldBlock = new Mesh(trackGeo(new BoxGeometry(0.24, 0.22, 0.34)), brassMat);
  heldBlock.name = "w02_gripped_slug_block";
  heldBlock.position.set(0, 0.14, 0);
  const heldCap = new Mesh(trackGeo(new BoxGeometry(0.14, 0.06, 0.22)), brightSteelMat);
  heldCap.position.set(0, 0.28, 0);
  heldSlugGroup.add(plungerRod, heldBlock, heldCap);
  gripperPivot.add(heldSlugGroup);
  pickables.push(gripperPivot);

  const plaque = makeCanvasTex(512, 128, ownedTexs);
  const plaqueBack = new Mesh(trackGeo(new BoxGeometry(2.64, 0.72, 0.06)), bronzeMat);
  plaqueBack.position.set(-1.95, GANTRY_Y + 1.06, 0.46);
  const plaqueFace = new Mesh(
    trackGeo(new PlaneGeometry(2.52, 0.62)),
    trackMat(new MeshStandardMaterial({
      map: plaque.tex, color: plaque.tex ? "#ffffff" : "#b5863a",
      metalness: 0.45, roughness: 0.48, envMapIntensity: 0.8,
    })),
  );
  plaqueFace.position.set(-1.95, GANTRY_Y + 1.06, 0.51);
  gantryFrame.add(plaqueBack, plaqueFace);

  // 5. Flanking Steam Pipes + Mounted Turquoise Insulators + Warm Tungsten Work Lamps
  const pipeRight = kit.clone("steam_pipe_kit");
  pipeRight.position.set(-5.4, 0, 2.6); pipeRight.rotation.y = 0.85; pipeRight.scale.setScalar(1.15);
  const pipeBackLeft = kit.clone("steam_pipe_kit");
  pipeBackLeft.position.set(4.6, 0, -4.8); pipeBackLeft.rotation.y = -2.4; pipeBackLeft.scale.setScalar(1.2);
  group.add(pipeRight, pipeBackLeft);

  kit.stampInstanced("insulator_turquoise", [
    matAt(-halfSpan, GANTRY_Y + 1.12, rearZ), matAt(halfSpan, GANTRY_Y + 1.12, rearZ),
  ], gantryFrame, "w02_gantry_insulators");
  kit.stampInstanced("insulator_turquoise", [
    matAt(-5.05, 2.35, 2.28, new Euler(0, 0.85, 0), 0.95),
    matAt(-5.05, 3.35, 2.28, new Euler(0, 0.85, 0), 0.95),
    matAt(4.25, 2.55, -4.45, new Euler(0, -2.4, 0), 0.95),
  ], group, "w02_pipe_insulators");

  const lampLocals: [number, number, number][] = [[-2.6, GANTRY_Y - 0.18, 0.35], [0, GANTRY_Y - 0.18, 0.35], [2.6, GANTRY_Y - 0.18, 0.35]];
  const shadeInst = new InstancedMesh(trackGeo(new CylinderGeometry(0.12, 0.28, 0.22, 10)), bronzeMat, lampLocals.length);
  const bulbInst = new InstancedMesh(trackGeo(new CylinderGeometry(0.08, 0.1, 0.18, 10)), tungstenBulbMat, lampLocals.length);
  shadeInst.name = "w02_tungsten_lamp_shades";
  bulbInst.name = "w02_tungsten_lamp_bulbs";
  lampLocals.forEach(([lx, ly, lz], i) => { shadeInst.setMatrixAt(i, matAt(lx, ly, lz)); bulbInst.setMatrixAt(i, matAt(lx, ly - 0.14, lz)); });
  shadeInst.instanceMatrix.needsUpdate = true;
  bulbInst.instanceMatrix.needsUpdate = true;
  gantryFrame.add(shadeInst, bulbInst);

  const lampSpots: Vector3[] = [
    siteToWorld(site, CHASE_POS.x, 4.65, CHASE_POS.z + 1.35),
    siteToWorld(site, LINOTYPE_POS.x, 4.25, LINOTYPE_POS.z + 0.6),
    siteToWorld(site, SLUGS_POS.x, 3.1, SLUGS_POS.z),
  ];
  const steamSpots: Vector3[] = [siteToWorld(site, 4.6, 5.2, -4.8), siteToWorld(site, -5.4, 4.95, 2.6)];

  let boundActivity = 0.25;
  let lastSnippetSig = "";
  let lastPlaqueSig = "";

  const updateSlugsCanvas = (snippets: readonly string[], active: boolean): void => {
    const lines: [string, string, string] = [snippets[0] ?? DEFAULT_SNIPPETS[0], snippets[1] ?? DEFAULT_SNIPPETS[1], snippets[2] ?? DEFAULT_SNIPPETS[2]];
    const sig = `${active ? "1" : "0"}|${lines.join("|")}`;
    if (sig === lastSnippetSig) return;
    lastSnippetSig = sig;
    for (let r = 0; r < 3; r += 1) {
      const { canvas, tex } = rowPlates[r];
      if (canvas && tex) { paintSlugRowCanvas(canvas, lines[r], r, active); tex.needsUpdate = true; }
    }
  };

  const applyPose = (time: number, still: boolean, activity: number): void => {
    const speed = 0.45 + 0.55 * Math.max(boundActivity, activity);
    if (still) {
      gripperPivot.position.set(GRIPPER_HERO_S, GRIPPER_RAIL_Y, 0);
      heldSlugGroup.position.y = 0;
      mainGear.rotation.x = 0;
      lowerCamGear.rotation.x = 0;
      return;
    }
    const sweep = Math.sin(time * 0.72 * speed);
    const slotDip = Math.max(0, Math.cos(time * 1.44 * speed));
    gripperPivot.position.set(GRIPPER_HERO_S * 0.25 + sweep * 1.35, GRIPPER_RAIL_Y, 0);
    heldSlugGroup.position.y = -slotDip * 0.14;
    mainGear.rotation.x = time * 0.85 * speed;
    lowerCamGear.rotation.x = -time * 1.19 * speed;
  };

  for (const item of pickables) tagPickable(item, null);
  updateSlugsCanvas(DEFAULT_SNIPPETS, false);
  if (plaque.canvas && plaque.tex) { paintAssemblyPlaque(plaque.canvas, null, (k) => k); plaque.tex.needsUpdate = true; }
  applyPose(0, true, 0.25);

  const bindOrders = (orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], say: Say): void => {
    const leadIndex = orders.findIndex((o) => o.state === "working");
    const idx = leadIndex >= 0 ? leadIndex : 0;
    const leadOrder = orders[idx] ?? null;
    const leadRouting = routings[idx] ?? null;

    for (const item of pickables) tagPickable(item, leadOrder ? leadOrder.session_id : null);
    const working = orders.filter((o) => o.state === "working").length;
    boundActivity = orders.length === 0 ? 0.2 : Math.min(1, 0.35 + working * 0.35 + orders.length * 0.12);
    updateSlugsCanvas(leadRouting && leadRouting.diffSnippets.length > 0 ? leadRouting.diffSnippets : DEFAULT_SNIPPETS, leadOrder !== null);

    const plaqueSig = leadOrder ? `${leadOrder.session_id}|${leadOrder.revisions}|${leadOrder.revision?.path ?? ""}` : "idle";
    if (plaqueSig !== lastPlaqueSig && plaque.canvas && plaque.tex) {
      lastPlaqueSig = plaqueSig;
      paintAssemblyPlaque(plaque.canvas, leadOrder, say);
      plaque.tex.needsUpdate = true;
    }
  };

  const update = (ctx: WorkshopUpdateContext): void => { applyPose(ctx.time, ctx.still, ctx.activity); };
  const dispose = (): void => {
    linoRimSpot.dispose();
    shavingsRimLight.dispose();
    curlInst?.dispose();
    carrierInst.dispose();
    webInst.dispose();
    flangeInst.dispose();
    footInst.dispose();
    collarInst.dispose();
    armInst.dispose();
    shadeInst.dispose();
    bulbInst.dispose();
    for (const tex of ownedTexs) tex.dispose();
    for (const mat of ownedMats) mat.dispose();
    for (const geo of ownedGeos) geo.dispose();
  };

  return { id: "w02", group, lampSpots, pickables, steamSpots, bindOrders, update, dispose };
}
