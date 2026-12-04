import {
  BoxGeometry, CanvasTexture, Color, CylinderGeometry, Group, InstancedMesh, LinearFilter,
  LinearMipmapLinearFilter, Matrix4, Mesh, MeshStandardMaterial, Object3D,
  PlaneGeometry, Quaternion, SRGBColorSpace, Vector3,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";
import { createWorkshopTracker } from "./workshopHelpers";

/**
 * Workshop 03 — App Surface Works (Ref: 03-App-Oberflaeche.png).
 *
 * Heavy riveted rail viaduct spanning the crimson chasm, central armored rail
 * sled carrying a machined steel-and-brass App UI tablet chassis with glowing
 * amber tactile buttons and a live scenic/UI CanvasTexture viewport, overhead
 * articulated bronze 4-suction-cup glass gantry lowering the beveled cover
 * glass plate, downstream upright finished tablet + glowing teal UI panel on
 * a rolling dispatch sled, framed by steam risers and turquoise insulators.
 */

const RAIL_CROWN_Y = 0.352;
const VIADUCT_Y = RAIL_CROWN_Y - 1.462;
const HERO_SLED_X = -1.1;
const CHASSIS_SCALE = 0.86;
const GANTRY_SCALE = 0.88;
const CHASSIS_LOCAL_Y = 0.96;
const CHASSIS_TOP_Y = RAIL_CROWN_Y + CHASSIS_LOCAL_Y + 0.562 * CHASSIS_SCALE;
const GANTRY_PRESS_Y = CHASSIS_TOP_Y + 0.028;
const GANTRY_STROKE_H = 0.86;
const GANTRY_BEAM_Y = 5.15;
const DOWNSTREAM_BASE_X = 4.25;
const SCREEN_W = 1.34;
const SCREEN_H = 0.56;
const SCREEN_LOCAL_Y = 0.526; // +0.025 m cleanly above chassis cover_glass max Y (0.501)

const MONO = '"JetBrains Mono", ui-monospace, Menlo, monospace';
const SANS = '"Inter Variable", "Inter", system-ui, sans-serif';

interface ScreenBinding {
  code: string;
  title: string;
  fileName: string;
  status: string;
  seed: number;
  active: boolean;
}

function hashText(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function composeMat(px: number, py: number, pz: number, ry = 0, sx = 1, sy = 1, sz = 1): Matrix4 {
  return new Matrix4().compose(
    new Vector3(px, py, pz),
    new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), ry),
    new Vector3(sx, sy, sz),
  );
}

function clipText(ctx: CanvasRenderingContext2D, text: string, maxW: number): string {
  if (ctx.measureText(text).width <= maxW) return text;
  let cut = text;
  while (cut.length > 1 && ctx.measureText(`${cut}...`).width > maxW) cut = cut.slice(0, -1);
  return `${cut}...`;
}

/** Paint a luminous fjord-landscape + live App UI header onto the tablet screen canvas. */
function paintViewportCanvas(canvas: HTMLCanvasElement, data: ScreenBinding): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width: w, height: h } = canvas;
  const phase = (data.seed % 997) / 997;

  // 1. Vibrant cerulean-to-turquoise sky gradient echoing 03-App-Oberflaeche.png
  const sky = ctx.createLinearGradient(0, 0, 0, h * 0.68);
  sky.addColorStop(0, "#0b5c78");
  sky.addColorStop(0.45, "#1fa3ab");
  sky.addColorStop(1, "#a7ece2");
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, w, h);

  // 2. Warm sunlit cumulus clouds positioned deterministically by order seed
  for (let i = 0; i < 6; i += 1) {
    const cx = w * (0.14 + ((i * 0.17 + phase * 0.4) % 0.78));
    const cy = h * (0.24 + (i % 3) * 0.08);
    const rx = w * (0.075 + (i % 2) * 0.035);
    const ry = h * (0.036 + (i % 3) * 0.012);
    const grad = ctx.createRadialGradient(cx, cy - ry * 0.25, ry * 0.2, cx, cy, rx);
    grad.addColorStop(0, "rgba(255, 248, 224, 0.92)");
    grad.addColorStop(0.6, "rgba(210, 240, 236, 0.55)");
    grad.addColorStop(1, "rgba(210, 240, 236, 0.0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    ctx.fill();
  }

  // 3. Distant turquoise mountain ridge + foreground fjord crags
  const horizonY = h * 0.62;
  ctx.fillStyle = "#1d7a78";
  ctx.beginPath();
  ctx.moveTo(0, horizonY);
  for (let i = 0; i <= 16; i += 1) {
    const u = i / 16;
    const ridge = Math.abs(Math.sin(u * 5.2 + phase * 6.28)) * h * 0.14 + Math.sin(u * 13 + 1.1) * h * 0.035;
    ctx.lineTo(u * w, horizonY - ridge - h * 0.03);
  }
  ctx.lineTo(w, horizonY);
  ctx.closePath();
  ctx.fill();

  const drawPeak = (pts: ReadonlyArray<readonly [number, number]>, fill: string): void => {
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.moveTo(pts[0][0] * w, pts[0][1] * h);
    for (let i = 1; i < pts.length; i += 1) ctx.lineTo(pts[i][0] * w, pts[i][1] * h);
    ctx.closePath();
    ctx.fill();
  };
  drawPeak([[0, 0.66], [0.06, 0.36], [0.16, 0.45], [0.24, 0.30], [0.34, 0.54], [0.43, 0.66]], "#154f4b");
  drawPeak([[0.06, 0.36], [0.12, 0.44], [0.24, 0.30], [0.29, 0.48], [0.17, 0.58]], "#2c7f69");
  drawPeak([[0.58, 0.66], [0.68, 0.46], [0.76, 0.24], [0.85, 0.38], [0.93, 0.28], [1.0, 0.48], [1.0, 0.66]], "#124744");
  drawPeak([[0.76, 0.24], [0.81, 0.36], [0.93, 0.28], [0.96, 0.48], [0.78, 0.56]], "#32866b");

  // 4. Reflective emerald-teal fjord water with sunlit ripples
  const water = ctx.createLinearGradient(0, horizonY, 0, h);
  water.addColorStop(0, "#7de2d8");
  water.addColorStop(0.45, "#1f8e8c");
  water.addColorStop(1, "#0d474c");
  ctx.fillStyle = water;
  ctx.fillRect(0, horizonY, w, h - horizonY);

  ctx.fillStyle = "rgba(235, 255, 248, 0.32)";
  for (let r = 0; r < 10; r += 1) {
    const ry = horizonY + 8 + r * ((h - horizonY - 14) / 10);
    const rw = w * (0.34 - r * 0.018);
    ctx.fillRect(w * 0.5 - rw * 0.5 + Math.sin(r * 1.9 + phase * 6) * 24, ry, rw, 2.5);
  }

  // 5. Crisp App UI HUD top chrome & bottom status strip bound to active order
  ctx.fillStyle = "rgba(8, 26, 32, 0.72)";
  ctx.fillRect(0, 0, w, 54);
  ctx.fillStyle = data.active ? "#36c6bb" : "#c89644";
  ctx.fillRect(0, 52, w, 3);

  ctx.textBaseline = "middle";
  ctx.font = `700 22px ${MONO}`;
  ctx.fillStyle = "#ffcf5c";
  const codeLabel = data.code ? `#${data.code}` : "W03-UI";
  ctx.fillText(codeLabel, 18, 27);

  ctx.font = `600 21px ${SANS}`;
  ctx.fillStyle = "#eefaf8";
  const codeW = ctx.measureText(codeLabel).width;
  ctx.fillText(clipText(ctx, data.title, w - codeW - 220), 32 + codeW, 27);

  ctx.font = `600 18px ${MONO}`;
  ctx.fillStyle = "#86fff2";
  const badge = clipText(ctx, data.fileName, 175);
  ctx.fillText(badge, w - 18 - ctx.measureText(badge).width, 27);

  ctx.fillStyle = "rgba(8, 26, 32, 0.68)";
  ctx.fillRect(0, h - 40, w, 40);
  ctx.font = `600 17px ${MONO}`;
  ctx.fillStyle = data.active ? "#74e39b" : "#f1dcb4";
  ctx.fillText(clipText(ctx, data.status, w - 36), 18, h - 20);
}

function createViewportTexture(initial: ScreenBinding): {
  canvas: HTMLCanvasElement | null;
  texture: CanvasTexture | null;
} {
  if (typeof document === "undefined") return { canvas: null, texture: null };
  const canvas = document.createElement("canvas");
  canvas.width = 768;
  canvas.height = 320;
  paintViewportCanvas(canvas, initial);
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  texture.minFilter = LinearMipmapLinearFilter;
  texture.magFilter = LinearFilter;
  texture.anisotropy = 4;
  texture.needsUpdate = true;
  return { canvas, texture };
}

function extractScreenBinding(
  orders: readonly FactoryOrder[],
  routings: readonly OrderWorkshopRouting[],
  say: Say,
): ScreenBinding {
  const order = orders[0] ?? null;
  if (!order) {
    return {
      code: "",
      title: "App Surface Works",
      fileName: "AppSurface.tsx",
      status: `${say("stop.idle")} · GLASS LAMINATION READY`,
      seed: 303,
      active: false,
    };
  }
  const routing = routings[0];
  const uiRev = order.changed.find((rev) => /\.(tsx|jsx|css|scss|html)$/i.test(rev.path)) ?? order.revision;
  const pageArt = order.artifacts.find((a) => a.kind === "page");
  const rawPath = pageArt?.name ?? uiRev?.path ?? routing?.pageArtifactUrl ?? "AppView.tsx";
  const fileName = rawPath.replace(/\\/g, "/").split("/").pop() || "AppView.tsx";
  return {
    code: order.code,
    title: order.title || order.agent_label,
    fileName,
    status: `${order.agent_label} · ${say(`bench.state.${order.state}`)} · REV ${order.revisions}`,
    seed: hashText(`${order.code}|${order.title}|${fileName}`),
    active: order.state === "working" || order.state === "question",
  };
}

export function buildW03AppSurface(kit: GlbKit, site: WorkshopSite, detail: 0 | 1 | 2): WorkshopModule {
  const { group, trackGeo: keepGeo, trackMat: keepMat, trackInstanced, disposeAll } = createWorkshopTracker(site);

  const matIron = keepMat(new MeshStandardMaterial({ color: "#1c2026", metalness: 0.78, roughness: 0.62, envMapIntensity: 0.85 }));
  const matSteel = keepMat(new MeshStandardMaterial({ color: "#454c56", metalness: 0.86, roughness: 0.34, envMapIntensity: 0.95 }));
  const matBronze = keepMat(new MeshStandardMaterial({ color: "#765429", metalness: 0.84, roughness: 0.44, envMapIntensity: 0.95 }));
  const matBrass = keepMat(new MeshStandardMaterial({ color: "#b08338", metalness: 0.86, roughness: 0.34, envMapIntensity: 0.98 }));

  // 1. Flanking service deck pads leaving open abyssal chasm beneath the central rail viaduct
  const sideDeckGeo = keepGeo(new BoxGeometry(14.6, 0.24, 4.4));
  const curbGeo = keepGeo(new BoxGeometry(14.6, 0.08, 0.16));
  for (const s of [-1, 1]) {
    const deck = new Mesh(sideDeckGeo, matIron);
    deck.position.set(0, -0.12, s * 4.6);
    deck.receiveShadow = true;
    group.add(deck);
    const curb = new Mesh(curbGeo, matBrass);
    curb.position.set(0, 0.04, s * 2.45);
    group.add(curb);
  }

  // 2. Central riveted rail viaduct + non-overlapping entry/exit rail extensions to WORKSHOP_EXIT_LOCAL (7.5, 0.35, 0)
  const viaduct = kit.clone("rail_viaduct");
  viaduct.position.set(0, VIADUCT_Y, 0);
  group.add(viaduct);

  const extGirderGeo = keepGeo(new BoxGeometry(2.44, 0.32, 2.15));
  const extRailGeo = keepGeo(new BoxGeometry(2.48, 0.09, 0.08));
  for (const ex of [-6.24, 6.26]) {
    const girder = new Mesh(extGirderGeo, matIron);
    girder.position.set(ex, RAIL_CROWN_Y - 0.24, 0);
    group.add(girder);
    for (const rz of [-0.74, 0.74]) {
      const rail = new Mesh(extRailGeo, matSteel);
      rail.position.set(ex, RAIL_CROWN_Y - 0.045, rz);
      group.add(rail);
    }
  }

  // 3. Dynamic CanvasTexture viewport screen shared cleanly by hero & downstream tablets
  const { canvas: screenCanvas, texture: screenTex } = createViewportTexture({
    code: "", title: "App Surface Works", fileName: "AppSurface.tsx",
    status: "IDLE · GLASS LAMINATION READY", seed: 303, active: false,
  });
  const screenMat = keepMat(new MeshStandardMaterial({
    map: screenTex,
    color: "#ffffff",
    emissive: new Color("#ffffff"),
    emissiveMap: screenTex,
    emissiveIntensity: 0.35,
    roughness: 0.28,
    metalness: 0.05,
    toneMapped: true,
  }));
  const screenGeo = keepGeo(new PlaneGeometry(SCREEN_W, SCREEN_H));

  // 4. Hero center rail sled carrying w03_app_chassis + dynamic viewport screen
  const heroSled = kit.clone("rail_sled");
  heroSled.position.set(HERO_SLED_X, RAIL_CROWN_Y, 0);
  group.add(heroSled);

  const bolster = new Mesh(keepGeo(new BoxGeometry(2.48, 0.12, 1.54)), matIron);
  bolster.position.set(0, 0.90, 0);
  heroSled.add(bolster);

  const heroChassis = kit.clone("w03_app_chassis");
  heroChassis.position.set(0, CHASSIS_LOCAL_Y, 0);
  heroChassis.scale.setScalar(CHASSIS_SCALE);
  heroSled.add(heroChassis);

  const amberMats: MeshStandardMaterial[] = [];
  const tuneChassisMaterials = (root: Object3D): void => {
    root.traverse((node) => {
      if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
      const lower = `${node.name} ${node.material.name}`.toLowerCase();
      if (lower.includes("amber_glow")) {
        const cloned = keepMat(node.material.clone());
        cloned.emissive.set("#ff8c18");
        cloned.emissiveIntensity = 1.2;
        node.material = cloned;
        amberMats.push(cloned);
      } else if (lower.includes("glass") || lower.includes("cover")) {
        const cloned = keepMat(node.material.clone());
        cloned.transparent = true;
        cloned.opacity = 0.24;
        cloned.roughness = 0.08;
        cloned.metalness = 0.04;
        cloned.depthWrite = false;
        cloned.emissiveIntensity = 0;
        node.material = cloned;
        node.renderOrder = 6;
      }
    });
  };
  tuneChassisMaterials(heroChassis);

  const heroScreen = new Mesh(screenGeo, screenMat);
  heroScreen.name = "w03_hero_viewport_screen";
  heroScreen.rotation.x = -Math.PI * 0.5;
  heroScreen.position.set(0.46, SCREEN_LOCAL_Y, -0.30);
  heroChassis.add(heroScreen);

  // 5. Rear-cantilevered flanged structural iron H-beam stanchions + gantry_beam + w03_suction_gantry
  const colH = GANTRY_BEAM_Y + 0.35;
  const stanchionXs: readonly [number, number] = [HERO_SLED_X - 3.6, HERO_SLED_X + 3.6];
  const rearZ = -2.85;
  const braceZ = -4.05;
  const webInst = new InstancedMesh(keepGeo(new BoxGeometry(0.10, colH, 0.28)), matSteel, 4);
  const flangeInst = new InstancedMesh(keepGeo(new BoxGeometry(0.28, colH, 0.055)), matIron, 8);
  const footInst = new InstancedMesh(keepGeo(new BoxGeometry(0.62, 0.16, 0.62)), matBronze, 4);
  const collarInst = new InstancedMesh(keepGeo(new BoxGeometry(0.36, 0.11, 0.36)), matBronze, 6);
  const armInst = new InstancedMesh(keepGeo(new BoxGeometry(0.28, 0.26, Math.abs(braceZ) + 0.55)), matBronze, 2);
  webInst.name = "w03_gantry_hbeam_webs";
  flangeInst.name = "w03_gantry_hbeam_flanges";
  footInst.name = "w03_gantry_feet";
  collarInst.name = "w03_gantry_stiffener_collars";
  armInst.name = "w03_gantry_cantilever_arms";
  let colIdx = 0;
  let flgIdx = 0;
  for (let i = 0; i < stanchionXs.length; i += 1) {
    const cx = stanchionXs[i];
    for (const cz of [rearZ, braceZ]) {
      webInst.setMatrixAt(colIdx, composeMat(cx, colH * 0.5, cz));
      footInst.setMatrixAt(colIdx, composeMat(cx, 0.08, cz));
      flangeInst.setMatrixAt(flgIdx++, composeMat(cx, colH * 0.5, cz - 0.14));
      flangeInst.setMatrixAt(flgIdx++, composeMat(cx, colH * 0.5, cz + 0.14));
      colIdx += 1;
    }
    armInst.setMatrixAt(i, composeMat(cx, GANTRY_BEAM_Y + 0.18, (braceZ + 0.45) * 0.5));
    for (let c = 0; c < 3; c += 1) collarInst.setMatrixAt(i * 3 + c, composeMat(cx, 1.15 + c * 1.75, rearZ));
  }
  webInst.instanceMatrix.needsUpdate = true;
  flangeInst.instanceMatrix.needsUpdate = true;
  footInst.instanceMatrix.needsUpdate = true;
  collarInst.instanceMatrix.needsUpdate = true;
  armInst.instanceMatrix.needsUpdate = true;
  group.add(webInst, flangeInst, footInst, collarInst, armInst);
  trackInstanced(webInst, flangeInst, footInst, collarInst, armInst);

  const gantryBeam = kit.clone("gantry_beam");
  gantryBeam.position.set(HERO_SLED_X, GANTRY_BEAM_Y, 0);
  group.add(gantryBeam);

  const suctionRig = new Group();
  suctionRig.name = "w03_suction_rig_animated";
  const initialHoverY = GANTRY_PRESS_Y + GANTRY_STROKE_H * 0.62;
  suctionRig.position.set(HERO_SLED_X, initialHoverY, 0);
  group.add(suctionRig);

  const suctionGlb = kit.clone("w03_suction_gantry");
  suctionGlb.scale.setScalar(GANTRY_SCALE);
  tuneChassisMaterials(suctionGlb);
  suctionRig.add(suctionGlb);

  const mastH = 1.65;
  const mastMesh = new Mesh(keepGeo(new CylinderGeometry(0.14, 0.14, mastH, 12)), matSteel);
  mastMesh.position.set(HERO_SLED_X, GANTRY_BEAM_Y - mastH * 0.5 + 0.18, 0);
  group.add(mastMesh);
  const mastCollar = new Mesh(keepGeo(new CylinderGeometry(0.24, 0.26, 0.32, 12)), matBrass);
  mastCollar.position.set(HERO_SLED_X, GANTRY_BEAM_Y - 0.14, 0);
  group.add(mastCollar);

  // 6. Downstream finished tablet (w03_app_chassis upright + w03_teal_ui_panel) on rolling rail_sled
  const downstreamSled = kit.clone("rail_sled");
  downstreamSled.position.set(DOWNSTREAM_BASE_X, RAIL_CROWN_Y, 0);
  group.add(downstreamSled);

  const easelBase = new Mesh(keepGeo(new BoxGeometry(1.95, 0.14, 1.38)), matBronze);
  easelBase.position.set(0, 0.91, 0);
  downstreamSled.add(easelBase);
  const easelStrutGeo = keepGeo(new BoxGeometry(0.16, 1.25, 0.18));
  for (const sx of [-0.68, 0.68]) {
    const strut = new Mesh(easelStrutGeo, matBronze);
    strut.position.set(sx, 1.52, -0.08);
    strut.rotation.x = -0.18;
    downstreamSled.add(strut);
  }

  const uprightChassis = kit.clone("w03_app_chassis");
  uprightChassis.position.set(0, 1.66, 0.24);
  uprightChassis.scale.setScalar(0.68);
  uprightChassis.rotation.x = Math.PI * 0.44;
  tuneChassisMaterials(uprightChassis);
  downstreamSled.add(uprightChassis);

  const uprightScreen = new Mesh(screenGeo, screenMat);
  uprightScreen.name = "w03_downstream_viewport_screen";
  uprightScreen.rotation.x = -Math.PI * 0.5;
  uprightScreen.position.set(0.46, SCREEN_LOCAL_Y, -0.30);
  uprightChassis.add(uprightScreen);

  const tealPanel = kit.clone("w03_teal_ui_panel");
  tealPanel.position.set(0, 0.98, -0.44);
  tealPanel.scale.setScalar(0.84);
  downstreamSled.add(tealPanel);

  // 7. Framing steam pipes & batched signature turquoise ceramic insulators
  const pipeLeft = kit.clone("steam_pipe_kit");
  pipeLeft.position.set(-5.8, 0, -4.5);
  pipeLeft.rotation.y = Math.PI * 0.25;
  group.add(pipeLeft);

  if (detail >= 1) {
    const pipeRight = kit.clone("steam_pipe_kit");
    pipeRight.position.set(5.1, 0, 4.6);
    pipeRight.rotation.y = -Math.PI * 0.72;
    group.add(pipeRight);
  }

  const insMats: Matrix4[] = [
    composeMat(HERO_SLED_X - 3.6, GANTRY_BEAM_Y + 0.35, rearZ, 0, 1.05, 1.05, 1.05),
    composeMat(HERO_SLED_X - 3.6, GANTRY_BEAM_Y + 0.35, braceZ, 0, 1.05, 1.05, 1.05),
    composeMat(HERO_SLED_X + 3.6, GANTRY_BEAM_Y + 0.35, rearZ, 0, 1.05, 1.05, 1.05),
    composeMat(HERO_SLED_X + 3.6, GANTRY_BEAM_Y + 0.35, braceZ, 0, 1.05, 1.05, 1.05),
  ];
  const floorPosts: ReadonlyArray<readonly [number, number]> =
    detail >= 1 ? [[-6.0, -3.2], [6.0, -3.2], [6.2, 3.4]] : [[-6.0, -3.2], [6.0, -3.2]];
  const pedestalInst = new InstancedMesh(keepGeo(new CylinderGeometry(0.20, 0.24, 1.25, 10)), matBronze, floorPosts.length);
  for (let i = 0; i < floorPosts.length; i += 1) {
    const [px, pz] = floorPosts[i];
    pedestalInst.setMatrixAt(i, composeMat(px, 0.625, pz));
    insMats.push(composeMat(px, 1.25, pz, 0, 1.15, 1.15, 1.15));
  }
  pedestalInst.instanceMatrix.needsUpdate = true;
  group.add(pedestalInst);
  trackInstanced(pedestalInst);
  kit.stampInstanced("insulator_turquoise", insMats, group, `${site.id}_insulators`);

  // 8. Pickables, light anchors, steam vents & background catwalk welding spark
  const pickables: Object3D[] = [heroSled, suctionRig, downstreamSled];
  const tagPickables = (sessionId: string | null): void => {
    for (const root of pickables) {
      root.userData.workshopId = site.id;
      root.userData.orderSessionId = sessionId;
    }
  };
  tagPickables(null);

  const lampSpots: Vector3[] = [
    siteToWorld(site, HERO_SLED_X, 4.1, 1.2),
    siteToWorld(site, DOWNSTREAM_BASE_X, 3.8, 1.0),
    siteToWorld(site, -5.2, 4.2, -3.6),
  ];
  const steamSpots: Vector3[] = [
    siteToWorld(site, -5.2, 1.8, -4.0),
    siteToWorld(site, 4.6, 1.4, 4.2),
  ];
  const sparkSpots: Vector3[] = [siteToWorld(site, -5.4, 4.1, -4.2)];

  let lastBindingKey = "";

  const bindOrders = (orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], say: Say): void => {
    tagPickables(orders[0]?.session_id ?? null);
    const binding = extractScreenBinding(orders, routings, say);
    const key = `${binding.code}|${binding.title}|${binding.fileName}|${binding.status}`;
    if (key === lastBindingKey) return;
    lastBindingKey = key;
    if (screenCanvas && screenTex) {
      paintViewportCanvas(screenCanvas, binding);
      screenTex.needsUpdate = true;
    }
  };

  const update = (ctx: WorkshopUpdateContext): void => {
    if (ctx.still) {
      suctionRig.position.y = initialHoverY;
      downstreamSled.position.x = DOWNSTREAM_BASE_X;
      for (const mat of amberMats) mat.emissiveIntensity = 1.2;
      return;
    }
    const speed = 0.55 + ctx.activity * 0.65;
    const wave = 0.5 + 0.5 * Math.sin(ctx.time * speed - Math.PI * 0.2);
    const eased = wave * wave * (3 - 2 * wave);
    suctionRig.position.y = GANTRY_PRESS_Y + eased * GANTRY_STROKE_H;
    downstreamSled.position.x = DOWNSTREAM_BASE_X + Math.sin(ctx.time * (0.28 + ctx.activity * 0.25)) * 0.65;
    const pulse = 1.05 + 0.27 * (0.5 + 0.5 * Math.sin(ctx.time * 2.4)) * (0.5 + 0.5 * ctx.activity);
    for (const mat of amberMats) mat.emissiveIntensity = pulse;
  };

  const dispose = (): void => {
    if (screenTex) screenTex.dispose();
    disposeAll();
  };

  return { id: site.id, group, lampSpots, pickables, sparkSpots, steamSpots, bindOrders, update, dispose };
}
