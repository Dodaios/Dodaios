import {
  BoxGeometry, CanvasTexture, Color, CylinderGeometry, Group, InstancedMesh, LinearFilter,
  LinearMipmapLinearFilter, Matrix4, Mesh, MeshPhysicalMaterial, MeshStandardMaterial, Object3D,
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

/** Paint a vivid mountain-fjord coastal landscape with recessed metallic bezel + subtle live UI badge. */
function paintViewportCanvas(canvas: HTMLCanvasElement, data: ScreenBinding): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width: w, height: h } = canvas;
  const phase = (data.seed % 997) / 997;

  // 1. Crisp recessed metallic bezel frame around the entire display viewport
  const bezelGrad = ctx.createLinearGradient(0, 0, w, h);
  bezelGrad.addColorStop(0, "#5b646e");
  bezelGrad.addColorStop(0.35, "#323840");
  bezelGrad.addColorStop(0.7, "#1f242a");
  bezelGrad.addColorStop(1, "#484f58");
  ctx.fillStyle = bezelGrad;
  ctx.fillRect(0, 0, w, h);

  ctx.strokeStyle = "#9fb0be";
  ctx.lineWidth = 3;
  ctx.strokeRect(2, 2, w - 4, h - 4);
  ctx.strokeStyle = "#0e1116";
  ctx.lineWidth = 4;
  ctx.strokeRect(12, 12, w - 24, h - 24);

  const pad = 16;
  const ix = pad;
  const iy = pad;
  const iw = w - pad * 2;
  const ih = h - pad * 2;

  ctx.save();
  ctx.beginPath();
  ctx.rect(ix, iy, iw, ih);
  ctx.clip();

  // 2. Sunlit cerulean coastal sky gradient + warm golden alpine pass glow
  const sky = ctx.createLinearGradient(0, iy, 0, iy + ih * 0.64);
  sky.addColorStop(0, "#0b4c8a");
  sky.addColorStop(0.38, "#1b7fc6");
  sky.addColorStop(0.74, "#6fd0e0");
  sky.addColorStop(1, "#eaf5e2");
  ctx.fillStyle = sky;
  ctx.fillRect(ix, iy, iw, ih);

  const sunX = ix + iw * (0.48 + (phase - 0.5) * 0.06);
  const sunY = iy + ih * 0.49;
  const sunGlow = ctx.createRadialGradient(sunX, sunY, ih * 0.03, sunX, sunY, iw * 0.36);
  sunGlow.addColorStop(0, "rgba(255, 249, 218, 0.94)");
  sunGlow.addColorStop(0.38, "rgba(218, 246, 238, 0.52)");
  sunGlow.addColorStop(1, "rgba(180, 234, 240, 0.0)");
  ctx.fillStyle = sunGlow;
  ctx.fillRect(ix, iy, iw, ih * 0.72);

  // 3. Glowing layered cumulus clouds across sunlit cerulean sky
  const cloudSeeds: readonly [number, number, number, number][] = [
    [0.16, 0.22, 0.12, 0.055],
    [0.25, 0.27, 0.09, 0.042],
    [0.42, 0.18, 0.11, 0.048],
    [0.64, 0.21, 0.14, 0.058],
    [0.75, 0.26, 0.10, 0.044],
    [0.86, 0.19, 0.09, 0.040],
  ];
  for (let i = 0; i < cloudSeeds.length; i += 1) {
    const [u, v, ru, rv] = cloudSeeds[i];
    const cx = ix + iw * ((u + phase * 0.09) % 0.94 + 0.03);
    const cy = iy + ih * v;
    const rx = iw * ru;
    const ry = ih * rv;
    const shadeGrad = ctx.createRadialGradient(cx, cy + ry * 0.35, ry * 0.1, cx, cy + ry * 0.2, rx);
    shadeGrad.addColorStop(0, "rgba(74, 134, 182, 0.46)");
    shadeGrad.addColorStop(1, "rgba(74, 134, 182, 0.0)");
    ctx.fillStyle = shadeGrad;
    ctx.beginPath();
    ctx.ellipse(cx, cy + ry * 0.28, rx * 0.95, ry * 0.78, 0, 0, Math.PI * 2);
    ctx.fill();

    const puffGrad = ctx.createRadialGradient(cx - rx * 0.12, cy - ry * 0.32, ry * 0.12, cx, cy, rx);
    puffGrad.addColorStop(0, "rgba(255, 251, 236, 0.96)");
    puffGrad.addColorStop(0.55, "rgba(232, 246, 250, 0.72)");
    puffGrad.addColorStop(1, "rgba(220, 244, 248, 0.0)");
    ctx.fillStyle = puffGrad;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    ctx.fill();
  }

  // 4. Distant misty blue-teal alpine silhouettes in central fjord gap
  const horizonY = iy + ih * 0.56;
  const drawPoly = (pts: ReadonlyArray<readonly [number, number]>, fill: string | CanvasGradient): void => {
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.moveTo(ix + pts[0][0] * iw, iy + pts[0][1] * ih);
    for (let i = 1; i < pts.length; i += 1) ctx.lineTo(ix + pts[i][0] * iw, iy + pts[i][1] * ih);
    ctx.closePath();
    ctx.fill();
  };

  drawPoly(
    [[0.26, 0.58], [0.36, 0.40], [0.43, 0.47], [0.51, 0.36], [0.59, 0.48], [0.68, 0.39], [0.76, 0.58]],
    "#3f8b9c",
  );
  drawPoly(
    [[0.30, 0.58], [0.40, 0.44], [0.48, 0.51], [0.56, 0.42], [0.65, 0.50], [0.72, 0.58]],
    "#2a6c7b",
  );

  // 5. Winding turquoise-emerald fjord river valley base (craggy shores carve over it below)
  const riverGrad = ctx.createLinearGradient(0, horizonY, 0, iy + ih);
  riverGrad.addColorStop(0, "#9df5ea");
  riverGrad.addColorStop(0.24, "#24c6b8");
  riverGrad.addColorStop(0.62, "#118786");
  riverGrad.addColorStop(1, "#094b54");
  ctx.fillStyle = riverGrad;
  ctx.fillRect(ix, horizonY, iw, iy + ih - horizonY);

  // 6. Craggy green-slate coastal mountains flanking left & right framing the winding river
  // Left craggy mountain massif + sunlit emerald slopes & slate ridge highlights
  drawPoly(
    [[0, 1.0], [0, 0.34], [0.06, 0.25], [0.13, 0.36], [0.21, 0.22], [0.30, 0.40], [0.38, 0.52],
      [0.44, 0.59], [0.35, 0.68], [0.26, 0.78], [0.22, 0.90], [0.16, 1.0]],
    "#153a3b",
  );
  drawPoly(
    [[0.06, 0.25], [0.13, 0.36], [0.21, 0.22], [0.28, 0.44], [0.36, 0.57], [0.24, 0.65], [0.12, 0.52]],
    "#2a6b54",
  );
  drawPoly(
    [[0.21, 0.22], [0.25, 0.33], [0.30, 0.40], [0.38, 0.52], [0.43, 0.59], [0.33, 0.57], [0.24, 0.42]],
    "#479268",
  );
  drawPoly(
    [[0.06, 0.25], [0.09, 0.34], [0.13, 0.36], [0.11, 0.44], [0.03, 0.40]],
    "#7ca398",
  );
  drawPoly(
    [[0.21, 0.22], [0.24, 0.32], [0.28, 0.37], [0.22, 0.35]],
    "#a8ccc0",
  );
  // Left foreground wooded headland jutting toward river bend
  drawPoly(
    [[0, 0.64], [0.14, 0.62], [0.28, 0.72], [0.33, 0.77], [0.22, 0.87], [0.14, 1.0], [0, 1.0]],
    "#19473d",
  );
  drawPoly(
    [[0.04, 0.65], [0.16, 0.66], [0.28, 0.73], [0.18, 0.78], [0.06, 0.74]],
    "#3a7f56",
  );

  // Right dramatic craggy fjord peak + emerald alpine meadows + rocky shoreline
  drawPoly(
    [[1.0, 1.0], [0.84, 1.0], [0.78, 0.88], [0.72, 0.76], [0.60, 0.65], [0.55, 0.58],
      [0.64, 0.46], [0.72, 0.28], [0.79, 0.18], [0.86, 0.32], [0.93, 0.22], [1.0, 0.38]],
    "#133538",
  );
  drawPoly(
    [[0.79, 0.18], [0.72, 0.28], [0.64, 0.46], [0.56, 0.58], [0.68, 0.62], [0.80, 0.48], [0.86, 0.32]],
    "#286652",
  );
  drawPoly(
    [[0.79, 0.18], [0.75, 0.34], [0.67, 0.49], [0.58, 0.58], [0.64, 0.56], [0.74, 0.44]],
    "#4f9970",
  );
  drawPoly(
    [[0.79, 0.18], [0.76, 0.29], [0.81, 0.33], [0.83, 0.25]],
    "#b0d4c8",
  );
  drawPoly(
    [[0.93, 0.22], [0.89, 0.35], [0.95, 0.37], [0.98, 0.30]],
    "#82a99e",
  );
  // Right foreground promontory sculpting the sinuous river channel
  drawPoly(
    [[1.0, 0.64], [0.86, 0.66], [0.70, 0.74], [0.66, 0.80], [0.76, 0.90], [0.86, 1.0], [1.0, 1.0]],
    "#17443c",
  );
  drawPoly(
    [[0.96, 0.66], [0.84, 0.69], [0.71, 0.75], [0.79, 0.82], [0.92, 0.76]],
    "#3d845a",
  );

  // 7. Sunlit winding turquoise river shimmer & coastal reflection ripples
  ctx.strokeStyle = "rgba(198, 255, 248, 0.52)";
  ctx.lineWidth = 2.6;
  for (let r = 0; r < 14; r += 1) {
    const t = r / 13;
    const ry = horizonY + 8 + t * (iy + ih - horizonY - 16);
    const bendX = ix + iw * (0.49 + Math.sin(t * 3.9 + 0.4) * 0.065);
    const halfSpan = iw * (0.045 + t * 0.145) * (0.75 + 0.25 * Math.sin(r * 2.3 + phase * 6));
    ctx.strokeStyle = t < 0.35 ? "rgba(248, 255, 240, 0.64)" : "rgba(150, 250, 240, 0.36)";
    ctx.beginPath();
    ctx.moveTo(bendX - halfSpan, ry);
    ctx.lineTo(bendX + halfSpan, ry);
    ctx.stroke();
  }

  // Diagonal subtle cover-glass optical sheen sweep across the fjord landscape
  const glassSheen = ctx.createLinearGradient(ix, iy, ix + iw * 0.75, iy + ih);
  glassSheen.addColorStop(0, "rgba(225, 250, 255, 0.14)");
  glassSheen.addColorStop(0.32, "rgba(225, 250, 255, 0.0)");
  glassSheen.addColorStop(0.68, "rgba(255, 255, 255, 0.06)");
  glassSheen.addColorStop(1, "rgba(0, 0, 0, 0.0)");
  ctx.fillStyle = glassSheen;
  ctx.fillRect(ix, iy, iw, ih);

  // Deep recessed bezel shadow cast onto the top & left inner edges of the landscape
  const topShadow = ctx.createLinearGradient(0, iy, 0, iy + 20);
  topShadow.addColorStop(0, "rgba(4, 10, 14, 0.68)");
  topShadow.addColorStop(1, "rgba(4, 10, 14, 0.0)");
  ctx.fillStyle = topShadow;
  ctx.fillRect(ix, iy, iw, 20);

  const leftShadow = ctx.createLinearGradient(ix, 0, ix + 18, 0);
  leftShadow.addColorStop(0, "rgba(4, 10, 14, 0.56)");
  leftShadow.addColorStop(1, "rgba(4, 10, 14, 0.0)");
  ctx.fillStyle = leftShadow;
  ctx.fillRect(ix, iy, 18, ih);

  // 8. Sleek unobtrusive translucent glass UI micro-badges bound to active order (>88% landscape unobstructed)
  ctx.textBaseline = "middle";
  ctx.font = `700 18px ${MONO}`;
  const codeLabel = data.code ? `#${data.code}` : "W03";
  ctx.font = `600 17px ${SANS}`;
  const titleStr = clipText(ctx, data.title, 260);
  const pillW = Math.min(iw * 0.44, 86 + ctx.measureText(titleStr).width + 24);
  ctx.fillStyle = "rgba(8, 24, 30, 0.56)";
  ctx.fillRect(ix + 10, iy + 10, pillW, 30);
  ctx.fillStyle = data.active ? "#48e5d8" : "#d8a448";
  ctx.fillRect(ix + 10, iy + 10, 4, 30);
  ctx.font = `700 17px ${MONO}`;
  ctx.fillStyle = "#ffcf5c";
  ctx.fillText(codeLabel, ix + 20, iy + 25);
  ctx.font = `600 16px ${SANS}`;
  ctx.fillStyle = "#eefaf8";
  ctx.fillText(titleStr, ix + 28 + ctx.measureText(codeLabel).width + 10, iy + 25);

  ctx.font = `600 15px ${MONO}`;
  const rightTag = clipText(ctx, `${data.fileName} · ${data.status}`, iw * 0.46);
  const rightW = ctx.measureText(rightTag).width + 22;
  ctx.fillStyle = "rgba(8, 24, 30, 0.56)";
  ctx.fillRect(ix + iw - rightW - 10, iy + ih - 36, rightW, 26);
  ctx.fillStyle = data.active ? "#84fff4" : "#f1dcb4";
  ctx.fillText(rightTag, ix + iw - rightW + 1, iy + ih - 23);

  ctx.restore();
}

function createViewportTexture(initial: ScreenBinding): {
  canvas: HTMLCanvasElement | null;
  texture: CanvasTexture | null;
} {
  if (typeof document === "undefined") return { canvas: null, texture: null };
  const canvas = document.createElement("canvas");
  canvas.width = 1024;
  canvas.height = 428;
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
    emissiveIntensity: 0.66,
    roughness: 0.14,
    metalness: 0.04,
    toneMapped: true,
  }));
  const screenGeo = keepGeo(new PlaneGeometry(SCREEN_W, SCREEN_H));

  // Crystal-clear glossy optical cover glass & crisp beveled specular rim
  const gantryCoverGlassMat = keepMat(new MeshPhysicalMaterial({
    color: "#36505e",
    transparent: true,
    opacity: 0.16,
    roughness: 0.05,
    metalness: 0.14,
    clearcoat: 1.0,
    clearcoatRoughness: 0.03,
    reflectivity: 1.0,
    envMapIntensity: 1.9,
    depthWrite: false,
  }));
  const chassisGlassMat = keepMat(new MeshPhysicalMaterial({
    color: "#385260",
    transparent: true,
    opacity: 0.12,
    roughness: 0.05,
    metalness: 0.12,
    clearcoat: 1.0,
    clearcoatRoughness: 0.04,
    reflectivity: 1.0,
    envMapIntensity: 1.65,
    depthWrite: false,
  }));
  const glassSpecularRimMat = keepMat(new MeshPhysicalMaterial({
    color: "#ccefff",
    emissive: new Color("#84d4eb"),
    emissiveIntensity: 0.28,
    transparent: true,
    opacity: 0.44,
    roughness: 0.04,
    metalness: 0.65,
    clearcoat: 1.0,
    clearcoatRoughness: 0.02,
    envMapIntensity: 2.1,
    depthWrite: false,
  }));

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
  const tuneChassisMaterials = (root: Object3D, isSuctionGantry = false): void => {
    root.traverse((node) => {
      if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
      const lower = `${node.name} ${node.material.name}`.toLowerCase();
      if (lower.includes("amber_glow")) {
        const cloned = keepMat(node.material.clone());
        cloned.emissive.set("#ff8c18");
        cloned.emissiveIntensity = 1.25;
        node.material = cloned;
        amberMats.push(cloned);
      } else if (lower.includes("glass") || lower.includes("cover")) {
        node.material = isSuctionGantry ? gantryCoverGlassMat : chassisGlassMat;
        node.renderOrder = isSuctionGantry ? 7 : 6;
      }
    });
  };
  tuneChassisMaterials(heroChassis, false);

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
  tuneChassisMaterials(suctionGlb, true);
  // Crisp beveled specular perimeter edge highlight framing the floating cover glass (+0.018 m non-coplanar)
  const rimLongGeo = keepGeo(new BoxGeometry(3.09, 0.044, 0.020));
  const rimShortGeo = keepGeo(new BoxGeometry(0.020, 0.044, 1.98));
  for (const rz of [-1.006, 1.006]) {
    const rim = new Mesh(rimLongGeo, glassSpecularRimMat);
    rim.position.set(0, 0.068, rz);
    rim.renderOrder = 8;
    suctionGlb.add(rim);
  }
  for (const rx of [-1.556, 1.556]) {
    const rim = new Mesh(rimShortGeo, glassSpecularRimMat);
    rim.position.set(rx, 0.068, 0);
    rim.renderOrder = 8;
    suctionGlb.add(rim);
  }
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
