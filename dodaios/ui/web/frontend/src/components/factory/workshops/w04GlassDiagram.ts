import {
  BoxGeometry, CatmullRomCurve3, CircleGeometry, Color, CylinderGeometry, Group, InstancedMesh,
  Matrix4, Mesh, MeshStandardMaterial, Object3D, Quaternion, TubeGeometry, Vector3,
  type BufferAttribute, type BufferGeometry, type InterleavedBufferAttribute,
  type ShaderMaterial,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { createMoltenPoolMaterial } from "../shaders/abyssShaders";
import { createGlassChartShaderMaterial } from "../shaders/industrialShaders";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";
import { createWorkshopTracker } from "./workshopHelpers";

/**
 * Workshop 04 — Glass Diagram Works (Ref: 04-Glasdiagramm.png).
 *
 * Left molten crucible trio with 3 animated Voronoi magma dipping vats pulling
 * luminous emerald glass prisms upward; two parallel elevated iron rail tracks
 * carrying hero & staggered armored glass-chart sleds with 14 dynamically
 * scaled translucent emerald-teal glass bar prisms driven by real order
 * `metricBars` plus sculpted bent copper trend-line wires; overhead gantry
 * with translating spinning diamond trim saw emitting blue-white spark mist.
 */

const BAR_COUNT = 14;
const BAR_X_START = -2.18;
const BAR_X_END = 2.18;
const BAR_BASE_Y = 0.71;
const BAR_MIN_H = 0.34;
const BAR_MAX_H = 1.92;
const FINIAL_POST_H = 0.26;
const WIRE_EYELET_OFF = 0.145;

const CRUCIBLE_POS: readonly [number, number, number] = [-4.2, 0.0, -0.6];
const CRUCIBLE_XS: readonly [number, number, number] = [-1.62, 0.0, 1.62];
const CRUCIBLE_BASE_H: readonly [number, number, number] = [1.12, 1.46, 1.78];

const HERO_SLED_POS: readonly [number, number, number] = [1.2, 0.2, 1.2];
const REAR_SLED_POS: readonly [number, number, number] = [0.2, 0.2, -1.6];
const GANTRY_BEAM_Y = 4.28;
const SAW_REST_X = 0.55;
const SAW_ARBOR_Y = 0.49;
const SAW_ARBOR_Z = 0.16;

const DEFAULT_HERO_BARS: readonly number[] = [
  0.22, 0.30, 0.42, 0.56, 0.70, 0.80, 0.84, 0.76, 0.66, 0.60, 0.68, 0.80, 0.92, 1.0,
];
const DEFAULT_REAR_BARS: readonly number[] = [
  0.26, 0.34, 0.46, 0.54, 0.62, 0.74, 0.82, 0.68, 0.58, 0.70, 0.78, 0.86, 0.74, 0.88,
];

interface DynamicChartSled {
  root: Group;
  heights: number[];
  applyMetrics(metrics: readonly number[]): void;
  dispose(): void;
}

type PosAttr = BufferAttribute | InterleavedBufferAttribute;

function composeMat(px: number, py: number, pz: number, ry = 0, sx = 1, sy = 1, sz = 1): Matrix4 {
  return new Matrix4().compose(
    new Vector3(px, py, pz),
    new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), ry),
    new Vector3(sx, sy, sz),
  );
}

function filterTriangles(
  source: BufferGeometry,
  keep: (pos: PosAttr, i0: number, i1: number, i2: number) => boolean,
): BufferGeometry {
  const cloned = source.clone();
  const pos = cloned.getAttribute("position");
  if (!pos) return cloned;
  const index = cloned.getIndex();
  const kept: number[] = [];
  if (index) {
    const arr = index.array;
    for (let i = 0; i + 2 < arr.length; i += 3) {
      if (keep(pos, arr[i], arr[i + 1], arr[i + 2])) kept.push(arr[i], arr[i + 1], arr[i + 2]);
    }
  } else {
    for (let i = 0; i + 2 < pos.count; i += 3) {
      if (keep(pos, i, i + 1, i + 2)) kept.push(i, i + 1, i + 2);
    }
  }
  cloned.setIndex(kept);
  cloned.computeBoundingBox();
  cloned.computeBoundingSphere();
  return cloned;
}

function barHeightFromMetric(value: number): number {
  const clamped = Math.max(0.16, Math.min(1.0, value));
  return BAR_MIN_H + (BAR_MAX_H - BAR_MIN_H) * ((clamped - 0.16) / 0.84);
}

function buildTrendWireGeo(heights: readonly number[]): TubeGeometry {
  const pts: Vector3[] = [];
  for (let i = 0; i < BAR_COUNT; i += 1) {
    const bx = BAR_X_START + (BAR_X_END - BAR_X_START) * (i / (BAR_COUNT - 1));
    pts.push(new Vector3(bx, BAR_BASE_Y + heights[i] + WIRE_EYELET_OFF, 0));
  }
  const curve = new CatmullRomCurve3(
    [new Vector3(BAR_X_START - 0.22, pts[0].y - 0.10, 0), ...pts, new Vector3(BAR_X_END + 0.22, pts[pts.length - 1].y + 0.06, 0)],
    false, "centripetal", 0.5,
  );
  return new TubeGeometry(curve, 52, 0.038, 8, false);
}

function buildDynamicChartSled(
  kit: GlbKit,
  glassMat: ShaderMaterial,
  coreMat: MeshStandardMaterial,
  brassMat: MeshStandardMaterial,
  copperMat: MeshStandardMaterial,
  unitBarGeo: BoxGeometry,
  unitCoreGeo: BoxGeometry,
  finialGeo: CylinderGeometry,
  initialMetrics: readonly number[],
): DynamicChartSled {
  const root = kit.clone("w04_glass_chart");
  const ownedGeos: BufferGeometry[] = [];

  // Hide static baked bars & copper wire; strip static brass finials above sled deck (Y > 0.72)
  root.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    if (node.name.includes("emerald_glass") || node.name.includes("teal_glow") || node.name.includes("copper")) {
      node.visible = false;
      return;
    }
    if (node.name.includes("brass")) {
      const stripped = filterTriangles(node.geometry, (p, a, b, c) => p.getY(a) <= 0.72 && p.getY(b) <= 0.72 && p.getY(c) <= 0.72);
      ownedGeos.push(stripped);
      node.geometry = stripped;
    }
  });

  const glassBars = new InstancedMesh(unitBarGeo, glassMat, BAR_COUNT);
  glassBars.name = "w04_dynamic_glass_bars";
  glassBars.renderOrder = 5;
  const coreBars = new InstancedMesh(unitCoreGeo, coreMat, BAR_COUNT);
  coreBars.name = "w04_dynamic_core_bars";
  coreBars.renderOrder = 3;
  const finials = new InstancedMesh(finialGeo, brassMat, BAR_COUNT);
  finials.name = "w04_dynamic_finials";
  root.add(glassBars, coreBars, finials);

  const heights = new Array<number>(BAR_COUNT).fill(1.0);
  let wireGeo = buildTrendWireGeo(heights);
  const wireMesh = new Mesh(wireGeo, copperMat);
  wireMesh.name = "w04_copper_trend_wire";
  root.add(wireMesh);

  const applyMetrics = (metrics: readonly number[]): void => {
    for (let i = 0; i < BAR_COUNT; i += 1) {
      const h = barHeightFromMetric(metrics[i % metrics.length] ?? DEFAULT_HERO_BARS[i]);
      heights[i] = h;
      const bx = BAR_X_START + (BAR_X_END - BAR_X_START) * (i / (BAR_COUNT - 1));
      glassBars.setMatrixAt(i, composeMat(bx, BAR_BASE_Y + h * 0.5, 0, 0, 1, h, 1));
      coreBars.setMatrixAt(i, composeMat(bx, BAR_BASE_Y + h * 0.5, 0, 0, 1, Math.max(0.14, h - 0.14), 1));
      finials.setMatrixAt(i, composeMat(bx, BAR_BASE_Y + h + FINIAL_POST_H * 0.5, 0));
    }
    glassBars.instanceMatrix.needsUpdate = true;
    coreBars.instanceMatrix.needsUpdate = true;
    finials.instanceMatrix.needsUpdate = true;
    const nextWire = buildTrendWireGeo(heights);
    wireMesh.geometry = nextWire;
    wireGeo.dispose();
    wireGeo = nextWire;
  };
  applyMetrics(initialMetrics);

  return {
    root,
    heights,
    applyMetrics,
    dispose: () => {
      glassBars.dispose();
      coreBars.dispose();
      finials.dispose();
      wireGeo.dispose();
      for (const geo of ownedGeos) geo.dispose();
    },
  };
}

export function buildW04GlassDiagram(kit: GlbKit, site: WorkshopSite, detail: 0 | 1 | 2): WorkshopModule {
  const { group, trackGeo: keepGeo, trackMat: keepMat, trackInstanced, disposeAll } = createWorkshopTracker(site);

  const matIron = keepMat(new MeshStandardMaterial({ color: "#1c2026", metalness: 0.78, roughness: 0.62, envMapIntensity: 0.85 }));
  const matSteel = keepMat(new MeshStandardMaterial({ color: "#454c56", metalness: 0.86, roughness: 0.34, envMapIntensity: 0.95 }));
  const matBronze = keepMat(new MeshStandardMaterial({ color: "#765429", metalness: 0.84, roughness: 0.44, envMapIntensity: 0.95 }));
  const matBrass = keepMat(new MeshStandardMaterial({ color: "#b6883a", metalness: 0.86, roughness: 0.34, envMapIntensity: 0.98 }));
  const matCopper = keepMat(new MeshStandardMaterial({ color: "#d67840", metalness: 0.90, roughness: 0.24, envMapIntensity: 1.05 }));
  const matCore = keepMat(new MeshStandardMaterial({
    color: "#148f85", emissive: new Color("#20c8b8"), emissiveIntensity: 0.42, metalness: 0.06, roughness: 0.18,
  }));
  const glassChartMat = keepMat(createGlassChartShaderMaterial({
    opacity: 0.54, glowStrength: 0.52,
    deepColor: "#0a4f4a", bodyColor: "#20c8b8", rimColor: "#5ef2e2", sledReflectColor: "#c86a20",
  }));
  const moltenPoolMat = keepMat(createMoltenPoolMaterial({
    intensity: 1.05, scale: 4.8, crustColor: "#5c1205", magmaColor: "#d9460c", coreColor: "#ffa832",
  }));

  // 1. Left crucible foundation deck + two parallel elevated iron rail tracks (open chasm between them!)
  const crucibleDeck = new Mesh(keepGeo(new BoxGeometry(3.8, 0.28, 6.4)), matIron);
  crucibleDeck.position.set(-4.35, -0.14, -0.6);
  group.add(crucibleDeck);

  const trackGirderGeo = keepGeo(new BoxGeometry(10.6, 0.36, 1.56));
  const railBarGeo = keepGeo(new BoxGeometry(10.6, 0.09, 0.075));
  const tieMats: Matrix4[] = [];
  for (const tz of [HERO_SLED_POS[2], REAR_SLED_POS[2]]) {
    const girder = new Mesh(trackGirderGeo, matIron);
    girder.position.set(2.2, -0.07, tz);
    group.add(girder);
    for (const rz of [-0.58, 0.58]) {
      const rail = new Mesh(railBarGeo, matSteel);
      rail.position.set(2.2, 0.155, tz + rz);
      group.add(rail);
    }
    for (let x = -2.8; x <= 7.2; x += 0.68) tieMats.push(composeMat(x, 0.11, tz));
  }
  const tiesInst = new InstancedMesh(keepGeo(new BoxGeometry(0.16, 0.07, 1.48)), matBronze, tieMats.length);
  for (let i = 0; i < tieMats.length; i += 1) tiesInst.setMatrixAt(i, tieMats[i]);
  tiesInst.instanceMatrix.needsUpdate = true;
  group.add(tiesInst);
  trackInstanced(tiesInst);

  const exitApron = new Mesh(keepGeo(new BoxGeometry(1.15, 0.34, 4.4)), matIron);
  exitApron.position.set(7.02, 0.04, -0.2);
  group.add(exitApron);

  // 2. Molten Crucible Trio on the left (-4.2, 0, -0.6) with 3 animated molten vats + rising glass prisms
  const crucibleRoot = new Group();
  crucibleRoot.name = "w04_crucible_bay";
  crucibleRoot.position.set(CRUCIBLE_POS[0], CRUCIBLE_POS[1], CRUCIBLE_POS[2]);
  crucibleRoot.rotation.y = Math.PI * 0.5;
  group.add(crucibleRoot);

  const crucibleGlb = kit.clone("w04_crucible_trio");
  crucibleGlb.traverse((node) => {
    if (node instanceof Mesh && (node.name.includes("emerald_glass") || node.name.includes("teal_glow"))) {
      node.visible = false;
    }
  });
  crucibleRoot.add(crucibleGlb);

  const poolGeo = keepGeo(new CircleGeometry(0.41, 24));
  const pullPrismGeo = keepGeo(new BoxGeometry(0.23, 1.0, 0.23));
  const pullCoreGeo = keepGeo(new BoxGeometry(0.11, 1.0, 0.11));
  const pullCollarGeo = keepGeo(new BoxGeometry(0.30, 0.10, 0.30));
  const pulledPrisms: { glass: Mesh; core: Mesh; collar: Mesh; baseH: number }[] = [];

  for (let i = 0; i < CRUCIBLE_XS.length; i += 1) {
    const cx = CRUCIBLE_XS[i];
    // +0.025 m above static w04_crucible_trio_molten max Y (1.340) -> zero Z-fighting
    const pool = new Mesh(poolGeo, moltenPoolMat);
    pool.rotation.x = -Math.PI * 0.5;
    pool.position.set(cx, 1.365, 0);
    const glass = new Mesh(pullPrismGeo, glassChartMat);
    glass.renderOrder = 5;
    const core = new Mesh(pullCoreGeo, matCore);
    core.renderOrder = 3;
    const collar = new Mesh(pullCollarGeo, matBrass);
    crucibleRoot.add(pool, glass, core, collar);
    pulledPrisms.push({ glass, core, collar, baseH: CRUCIBLE_BASE_H[i] });
  }

  const updateCruciblePrisms = (time: number, activity: number, still: boolean): void => {
    for (let i = 0; i < pulledPrisms.length; i += 1) {
      const p = pulledPrisms[i];
      const cx = CRUCIBLE_XS[i];
      const lift = still ? 0 : Math.sin(time * (0.7 + activity * 0.5) + i * 1.6) * 0.22;
      const h = Math.max(0.78, p.baseH + lift);
      p.glass.scale.set(1, h, 1);
      p.glass.position.set(cx, 1.34 + h * 0.5, 0);
      p.core.scale.set(1, Math.max(0.45, h - 0.16), 1);
      p.core.position.set(cx, 1.34 + h * 0.5, 0);
      p.collar.position.set(cx, 1.28 + h, 0);
    }
  };
  updateCruciblePrisms(0, 0, true);

  // 3. Hero foreground glass-chart sled (1.2, 0.2, 1.2) + staggered rear sled (0.2, 0.2, -1.6)
  const unitBarGeo = keepGeo(new BoxGeometry(0.23, 1.0, 0.37));
  const unitCoreGeo = keepGeo(new BoxGeometry(0.11, 1.0, 0.21));
  const finialGeo = keepGeo(new CylinderGeometry(0.015, 0.022, FINIAL_POST_H, 8));

  const heroChart = buildDynamicChartSled(
    kit, glassChartMat, matCore, matBrass, matCopper, unitBarGeo, unitCoreGeo, finialGeo, DEFAULT_HERO_BARS,
  );
  heroChart.root.position.set(HERO_SLED_POS[0], HERO_SLED_POS[1], HERO_SLED_POS[2]);
  group.add(heroChart.root);

  const rearChart = buildDynamicChartSled(
    kit, glassChartMat, matCore, matBrass, matCopper, unitBarGeo, unitCoreGeo, finialGeo, DEFAULT_REAR_BARS,
  );
  rearChart.root.position.set(REAR_SLED_POS[0], REAR_SLED_POS[1], REAR_SLED_POS[2]);
  group.add(rearChart.root);

  // 4. Rear-cantilevered flanged H-beam gantry stanchions + translating w04_diamond_saw carriage
  const pierBeam = new Mesh(keepGeo(new BoxGeometry(0.56, 0.34, 5.1)), matIron);
  pierBeam.position.set(3.8, -0.22, -1.2);
  group.add(pierBeam);

  const gantryColH = GANTRY_BEAM_Y + 0.36;
  const rearZ = -2.95;
  const braceZ = -3.95;
  const webInst = new InstancedMesh(keepGeo(new BoxGeometry(0.10, gantryColH, 0.26)), matSteel, 4);
  const flangeInst = new InstancedMesh(keepGeo(new BoxGeometry(0.26, gantryColH, 0.05)), matIron, 8);
  const footInst = new InstancedMesh(keepGeo(new BoxGeometry(0.56, 0.16, 0.56)), matBronze, 4);
  const collarInst = new InstancedMesh(keepGeo(new BoxGeometry(0.34, 0.10, 0.34)), matBronze, 6);
  const armInst = new InstancedMesh(keepGeo(new BoxGeometry(0.26, 0.26, 2.95)), matBronze, 2);
  webInst.name = "w04_gantry_hbeam_webs";
  flangeInst.name = "w04_gantry_hbeam_flanges";
  footInst.name = "w04_gantry_feet";
  collarInst.name = "w04_gantry_stiffener_collars";
  armInst.name = "w04_gantry_cantilever_arms";
  const gantryXs: readonly [number, number] = [-3.4, 3.8];
  let colIdx = 0;
  let flgIdx = 0;
  for (let i = 0; i < gantryXs.length; i += 1) {
    const gx = gantryXs[i];
    for (const gz of [rearZ, braceZ]) {
      webInst.setMatrixAt(colIdx, composeMat(gx, gantryColH * 0.5 - 0.16, gz));
      footInst.setMatrixAt(colIdx, composeMat(gx, -0.08, gz));
      flangeInst.setMatrixAt(flgIdx++, composeMat(gx, gantryColH * 0.5 - 0.16, gz - 0.13));
      flangeInst.setMatrixAt(flgIdx++, composeMat(gx, gantryColH * 0.5 - 0.16, gz + 0.13));
      colIdx += 1;
    }
    armInst.setMatrixAt(i, composeMat(gx, GANTRY_BEAM_Y + 0.14, -2.72));
    for (let c = 0; c < 3; c += 1) collarInst.setMatrixAt(i * 3 + c, composeMat(gx, 0.9 + c * 1.45, rearZ));
  }
  webInst.instanceMatrix.needsUpdate = true;
  flangeInst.instanceMatrix.needsUpdate = true;
  footInst.instanceMatrix.needsUpdate = true;
  collarInst.instanceMatrix.needsUpdate = true;
  armInst.instanceMatrix.needsUpdate = true;
  group.add(webInst, flangeInst, footInst, collarInst, armInst);
  trackInstanced(webInst, flangeInst, footInst, collarInst, armInst);
  const gantryBeam = kit.clone("gantry_beam");
  gantryBeam.position.set(REAR_SLED_POS[0], GANTRY_BEAM_Y, REAR_SLED_POS[2]);
  group.add(gantryBeam);

  const sawTrolley = new Group();
  sawTrolley.name = "w04_saw_trolley_slider";
  sawTrolley.position.set(SAW_REST_X, GANTRY_BEAM_Y + 0.04, REAR_SLED_POS[2]);
  const trolleyHanger = new Mesh(keepGeo(new CylinderGeometry(0.11, 0.11, 0.95, 10)), matSteel);
  trolleyHanger.position.set(0, -0.44, -0.14);
  const trolleyClamp = new Mesh(keepGeo(new BoxGeometry(0.62, 0.24, 0.44)), matBronze);
  trolleyClamp.position.set(0, 0.04, -0.14);
  sawTrolley.add(trolleyHanger, trolleyClamp);
  group.add(sawTrolley);

  const sawCarriage = new Group();
  sawCarriage.name = "w04_diamond_saw_carriage";
  sawCarriage.position.set(SAW_REST_X, 2.02, REAR_SLED_POS[2]);
  group.add(sawCarriage);

  const sawGlb = kit.clone("w04_diamond_saw");
  const bladePivot = new Group();
  bladePivot.name = "w04_saw_blade_pivot";
  bladePivot.position.set(0, SAW_ARBOR_Y, SAW_ARBOR_Z);
  sawGlb.add(bladePivot);

  sawGlb.traverse((node) => {
    if (!(node instanceof Mesh) || !node.name.includes("steel_bright")) return;
    const isBlade = (p: PosAttr, a: number, b: number, c: number): boolean =>
      (p.getY(a) + p.getY(b) + p.getY(c)) / 3 < 0.99 && (p.getZ(a) + p.getZ(b) + p.getZ(c)) / 3 > 0.06;
    const staticGeo = keepGeo(filterTriangles(node.geometry, (p, a, b, c) => !isBlade(p, a, b, c)));
    const bladeGeo = keepGeo(filterTriangles(node.geometry, isBlade));
    bladeGeo.translate(0, -SAW_ARBOR_Y, -SAW_ARBOR_Z);
    node.geometry = staticGeo;
    const bladeMesh = new Mesh(bladeGeo, node.material);
    bladeMesh.name = "w04_spinning_diamond_blade";
    bladePivot.add(bladeMesh);
  });
  sawCarriage.add(sawGlb);

  // 5. Framing steam pipes (kept behind crucibles / clear of hero lens) & turquoise insulators
  const pipeA = kit.clone("steam_pipe_kit");
  pipeA.position.set(-6.2, 0, -3.6);
  pipeA.rotation.y = -Math.PI * 0.35;
  group.add(pipeA);
  if (detail >= 1) {
    const pipeB = kit.clone("steam_pipe_kit");
    pipeB.position.set(-6.4, 0, 3.8);
    pipeB.rotation.y = Math.PI * 0.45;
    group.add(pipeB);
  }

  const insMats: Matrix4[] = [
    composeMat(-3.4, GANTRY_BEAM_Y + 0.28, rearZ), composeMat(3.8, GANTRY_BEAM_Y + 0.28, rearZ),
    composeMat(-3.4, GANTRY_BEAM_Y + 0.28, braceZ), composeMat(3.8, GANTRY_BEAM_Y + 0.28, braceZ),
    composeMat(-2.4, 1.15, 1.94, 0, 1.12, 1.12, 1.12), composeMat(4.6, 1.15, 1.94, 0, 1.12, 1.12, 1.12),
  ];
  const postInst = new InstancedMesh(keepGeo(new CylinderGeometry(0.15, 0.19, 1.15, 10)), matBronze, 2);
  postInst.setMatrixAt(0, composeMat(-2.4, 0.575, 1.94));
  postInst.setMatrixAt(1, composeMat(4.6, 0.575, 1.94));
  postInst.instanceMatrix.needsUpdate = true;
  group.add(postInst);
  trackInstanced(postInst);
  kit.stampInstanced("insulator_turquoise", insMats, group, `${site.id}_insulators`);

  // 6. Pickables, light anchors, rising steam spots over crucibles & active saw trim sparkSpot
  const pickables: Object3D[] = [heroChart.root, rearChart.root, crucibleRoot, sawCarriage];
  const tagPickables = (sessionId: string | null): void => {
    for (const root of pickables) {
      root.userData.workshopId = site.id;
      root.userData.orderSessionId = sessionId;
    }
  };
  tagPickables(null);

  const lampSpots: Vector3[] = [
    siteToWorld(site, CRUCIBLE_POS[0] + 0.2, 3.0, CRUCIBLE_POS[2] + 0.2),
    siteToWorld(site, HERO_SLED_POS[0], 3.9, HERO_SLED_POS[2] + 0.4),
    siteToWorld(site, REAR_SLED_POS[0] + 0.2, 4.1, REAR_SLED_POS[2] + 0.2),
  ];
  const steamSpots: Vector3[] = CRUCIBLE_XS.map((cx) =>
    siteToWorld(site, CRUCIBLE_POS[0], 1.65, CRUCIBLE_POS[2] - cx),
  );
  const sparkSpot = siteToWorld(site, SAW_REST_X, 2.04, REAR_SLED_POS[2] + SAW_ARBOR_Z);
  const sparkSpots: Vector3[] = [sparkSpot];

  let lastMetricsKey = "";

  const bindOrders = (orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], _say: Say): void => {
    tagPickables(orders[0]?.session_id ?? null);
    const heroMetrics = routings[0]?.metricBars ?? DEFAULT_HERO_BARS;
    const rearMetrics =
      routings[1]?.metricBars ??
      (routings[0]?.metricBars
        ? routings[0].metricBars.map((v, idx) => Math.max(0.18, Math.min(1.0, v * 0.88 + (idx % 3) * 0.04)))
        : DEFAULT_REAR_BARS);
    const key = `${heroMetrics.join(",")}|${rearMetrics.join(",")}`;
    if (key === lastMetricsKey) return;
    lastMetricsKey = key;
    heroChart.applyMetrics(heroMetrics);
    rearChart.applyMetrics(rearMetrics);
  };

  const sampleRearBarTopY = (worldLocalX: number): number => {
    const u = Math.max(0, Math.min(1, (worldLocalX - REAR_SLED_POS[0] - BAR_X_START) / (BAR_X_END - BAR_X_START)));
    const idx = Math.min(BAR_COUNT - 1, Math.round(u * (BAR_COUNT - 1)));
    return REAR_SLED_POS[1] + BAR_BASE_Y + rearChart.heights[idx];
  };

  const update = (ctx: WorkshopUpdateContext): void => {
    if (ctx.still) {
      moltenPoolMat.uniforms.uTime.value = 0;
      glassChartMat.uniforms.uTime.value = 0;
      updateCruciblePrisms(0, 0, true);
      sawTrolley.position.x = SAW_REST_X;
      sawCarriage.position.x = SAW_REST_X;
      sawCarriage.position.y = Math.max(1.55, sampleRearBarTopY(SAW_REST_X) - 0.02);
      bladePivot.rotation.z = 0;
      sparkSpot.copy(siteToWorld(site, SAW_REST_X, sawCarriage.position.y + 0.04, REAR_SLED_POS[2] + SAW_ARBOR_Z));
      return;
    }
    moltenPoolMat.uniforms.uTime.value = ctx.time;
    glassChartMat.uniforms.uTime.value = ctx.time;
    updateCruciblePrisms(ctx.time, ctx.activity, false);

    const sawX = REAR_SLED_POS[0] + Math.sin(ctx.time * (0.42 + ctx.activity * 0.52)) * 1.92;
    const targetY = Math.max(1.55, Math.min(2.45, sampleRearBarTopY(sawX) - 0.02));
    sawTrolley.position.x = sawX;
    sawCarriage.position.x = sawX;
    sawCarriage.position.y = targetY;
    bladePivot.rotation.z = -ctx.time * (14.0 + ctx.activity * 12.0);
    sparkSpot.copy(siteToWorld(site, sawX, targetY + 0.04, REAR_SLED_POS[2] + SAW_ARBOR_Z));
  };

  const dispose = (): void => {
    heroChart.dispose();
    rearChart.dispose();
    disposeAll();
  };

  return { id: site.id, group, lampSpots, pickables, sparkSpots, steamSpots, bindOrders, update, dispose };
}
