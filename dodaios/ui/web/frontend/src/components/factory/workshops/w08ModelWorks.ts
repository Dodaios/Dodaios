import {
  AdditiveBlending, Box3, BoxGeometry, BufferAttribute, BufferGeometry, CanvasTexture, Color,
  CylinderGeometry, DoubleSide, Group, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial, MeshStandardMaterial,
  PlaneGeometry, PointLight, Quaternion, SphereGeometry, SRGBColorSpace, TorusGeometry, Vector3,
  type Material, type Object3D,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import type { GlbKit } from "../world/glbKit";
import { loadModel } from "../world/models";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";

const TURNTABLE_POS = new Vector3(0, 0, 0.2);
const TURNTABLE_ROT_Y = -1.78;
const STAG_DECK_Y = 1.62;
const STAG_BASE_ROT_Y = -0.35;
const FLYWHEEL_LOCAL = new Vector3(4.06, 1.82, 0);
const ARM_ANCHOR_POS = new Vector3(-0.13, 1.38, -2.02);
const ARM_ANCHOR_ROT_Y = -1.62;
const ARM_SHOULDER_LOCAL = new Vector3(0.52, 3.12, -0.02);
const WELD_TIP_ARM_OFFSET = new Vector3(1.06, -1.46, 0.40); // Exact torch tip (1.58, 1.66, 0.38) minus ARM_SHOULDER_LOCAL
const WELD_TIP_WORKSHOP = new Vector3(-0.59, 3.04, -0.46);
const ARM_MOVING_NODES = new Set<string>([
  "WeldingBronzeArm", "WeldingPolishedBrassTip", "WeldingIvoryPolygons", "WeldingArcFlash",
]);

function createPinpointGlintTexture(): CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 128;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const grad = ctx.createRadialGradient(64, 64, 1, 64, 64, 56);
  grad.addColorStop(0.0, "rgba(255,253,240,0.98)");
  grad.addColorStop(0.18, "rgba(255,222,138,0.84)");
  grad.addColorStop(0.46, "rgba(255,154,48,0.28)");
  grad.addColorStop(1.0, "rgba(0,0,0,0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 128, 128);

  // Crisp golden-white 6-point welding starburst rays
  ctx.strokeStyle = "rgba(255,244,210,0.88)";
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  ctx.moveTo(10, 64); ctx.lineTo(118, 64);
  ctx.moveTo(64, 10); ctx.lineTo(64, 118);
  ctx.stroke();
  ctx.strokeStyle = "rgba(255,212,126,0.58)";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(26, 26); ctx.lineTo(102, 102);
  ctx.moveTo(102, 26); ctx.lineTo(26, 102);
  ctx.stroke();

  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  return tex;
}

function buildSplitGeo(src: BufferGeometry, triIndices: readonly number[], pivot: Vector3): BufferGeometry {
  const pos = src.getAttribute("position");
  const norm = src.getAttribute("normal");
  const uv = src.getAttribute("uv");
  const count = triIndices.length;
  const positions = new Float32Array(count * 3);
  const normals = norm ? new Float32Array(count * 3) : null;
  const uvs = uv ? new Float32Array(count * 2) : null;
  for (let i = 0; i < count; i += 1) {
    const idx = triIndices[i];
    positions[i * 3] = pos.getX(idx) - pivot.x;
    positions[i * 3 + 1] = pos.getY(idx) - pivot.y;
    positions[i * 3 + 2] = pos.getZ(idx) - pivot.z;
    if (normals && norm) { normals[i * 3] = norm.getX(idx); normals[i * 3 + 1] = norm.getY(idx); normals[i * 3 + 2] = norm.getZ(idx); }
    if (uvs && uv) { uvs[i * 2] = uv.getX(idx); uvs[i * 2 + 1] = uv.getY(idx); }
  }
  const out = new BufferGeometry();
  out.setAttribute("position", new BufferAttribute(positions, 3));
  if (normals) out.setAttribute("normal", new BufferAttribute(normals, 3));
  else out.computeVertexNormals();
  if (uvs) out.setAttribute("uv", new BufferAttribute(uvs, 2));
  out.computeBoundingBox();
  out.computeBoundingSphere();
  return out;
}

function partitionMeshByCentroid(
  mesh: Mesh, classify: (cx: number, cy: number, cz: number) => number,
  targets: readonly { pivot: Group; offset: Vector3 }[], disposableGeos: BufferGeometry[],
): void {
  const geo = mesh.geometry;
  const pos = geo.getAttribute("position");
  if (!pos) return;
  const index = geo.getIndex();
  const triCount = index ? Math.floor(index.count / 3) : Math.floor(pos.count / 3);
  const buckets: number[][] = Array.from({ length: targets.length + 1 }, () => []);
  for (let t = 0; t < triCount; t += 1) {
    const i0 = index ? index.getX(t * 3) : t * 3;
    const i1 = index ? index.getX(t * 3 + 1) : t * 3 + 1;
    const i2 = index ? index.getX(t * 3 + 2) : t * 3 + 2;
    const cx = (pos.getX(i0) + pos.getX(i1) + pos.getX(i2)) / 3;
    const cy = (pos.getY(i0) + pos.getY(i1) + pos.getY(i2)) / 3;
    const cz = (pos.getZ(i0) + pos.getZ(i1) + pos.getZ(i2)) / 3;
    buckets[classify(cx, cy, cz)].push(i0, i1, i2);
  }
  let movedAny = false;
  for (let b = 1; b < buckets.length; b += 1) {
    if (buckets[b].length === 0) continue;
    movedAny = true;
    const subGeo = buildSplitGeo(geo, buckets[b], targets[b - 1].offset);
    disposableGeos.push(subGeo);
    const subMesh = new Mesh(subGeo, mesh.material);
    subMesh.name = `${mesh.name}_Part${b}`;
    subMesh.castShadow = mesh.castShadow;
    subMesh.receiveShadow = mesh.receiveShadow;
    targets[b - 1].pivot.add(subMesh);
  }
  if (!movedAny) return;
  if (buckets[0].length > 0) {
    const staticGeo = buildSplitGeo(geo, buckets[0], new Vector3());
    disposableGeos.push(staticGeo);
    mesh.geometry = staticGeo;
  } else mesh.visible = false;
}

function paintModelPlaque(canvas: HTMLCanvasElement, heading: string, label: string, hasLiveModel: boolean): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width: w, height: h } = canvas;
  ctx.fillStyle = "#161a1d"; ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = "#8e6830"; ctx.lineWidth = 6; ctx.strokeRect(5, 5, w - 10, h - 10);
  ctx.fillStyle = hasLiveModel ? "#36c6bb" : "#c89644"; ctx.fillRect(14, 14, w - 28, 8);
  ctx.fillStyle = "#e8dfc8"; ctx.font = '700 20px "JetBrains Mono", monospace'; ctx.fillText("W08 3D MODEL WORKS", 18, 50);
  ctx.fillStyle = "#5aa392"; ctx.font = '600 17px "JetBrains Mono", monospace'; ctx.fillText(heading.slice(0, 24), 18, 82);
  ctx.fillStyle = "#d8cbb0"; ctx.font = '500 15px "JetBrains Mono", monospace'; ctx.fillText(label.slice(0, 28), 18, 112);
  ctx.fillStyle = hasLiveModel ? "#74e39b" : "#c89644";
  ctx.fillText(hasLiveModel ? "LIVE GLB PREVIEW" : "VERDIGRIS STAG RIG", 18, 138);
}

function fitModelToPedestal(model: Object3D, maxExtent = 1.45): Group {
  const holder = new Group();
  holder.name = "w08_loaded_model_holder";
  holder.add(model);
  model.updateMatrixWorld(true);
  const box = new Box3().setFromObject(model);
  if (!box.isEmpty()) {
    const size = box.getSize(new Vector3());
    const center = box.getCenter(new Vector3());
    const scale = maxExtent / Math.max(size.x, size.y, size.z, 0.001);
    model.scale.multiplyScalar(scale);
    model.position.set(-center.x * scale, -box.min.y * scale, -center.z * scale);
  }
  return holder;
}

/** Instanced slim dark flanged steel H-beam stanchions tucked cleanly in the rear. */
function buildRearFlangedStanchions(
  coords: readonly (readonly [number, number])[],
  height: number,
  darkSteelMat: Material,
  brassMat: Material,
  geos: BufferGeometry[],
  instanced: InstancedMesh[],
  parent: Group,
): void {
  const n = coords.length;
  const webGeo = new BoxGeometry(0.22, height, 0.09);
  const flangeGeo = new BoxGeometry(0.045, height, 0.22);
  const baseGeo = new BoxGeometry(0.4, 0.12, 0.4);
  const collarGeo = new BoxGeometry(0.28, 0.14, 0.28);
  geos.push(webGeo, flangeGeo, baseGeo, collarGeo);

  const webs = new InstancedMesh(webGeo, darkSteelMat, n);
  const flanges = new InstancedMesh(flangeGeo, darkSteelMat, n * 2);
  const bases = new InstancedMesh(baseGeo, brassMat, n);
  const collars = new InstancedMesh(collarGeo, brassMat, n * 2);
  const m = new Matrix4();
  const midY = height * 0.5;
  for (let i = 0; i < n; i += 1) {
    const [sx, sz] = coords[i];
    webs.setMatrixAt(i, m.makeTranslation(sx, midY, sz));
    flanges.setMatrixAt(i * 2, m.makeTranslation(sx - 0.095, midY, sz));
    flanges.setMatrixAt(i * 2 + 1, m.makeTranslation(sx + 0.095, midY, sz));
    bases.setMatrixAt(i, m.makeTranslation(sx, 0.06, sz));
    collars.setMatrixAt(i * 2, m.makeTranslation(sx, height * 0.36, sz));
    collars.setMatrixAt(i * 2 + 1, m.makeTranslation(sx, height * 0.72, sz));
  }
  webs.instanceMatrix.needsUpdate = true;
  flanges.instanceMatrix.needsUpdate = true;
  bases.instanceMatrix.needsUpdate = true;
  collars.instanceMatrix.needsUpdate = true;
  instanced.push(webs, flanges, bases, collars);
  parent.add(webs, flanges, bases, collars);
}

export function buildW08ModelWorks(kit: GlbKit, site: WorkshopSite, detail: 0 | 1 | 2): WorkshopModule {
  const group = new Group();
  group.name = "workshop_w08_model_works";
  group.position.set(site.x, site.y, site.z);
  group.rotation.y = site.yaw;

  const disposableGeos: BufferGeometry[] = [];
  const disposableMats: Material[] = [];
  const disposableTextures: CanvasTexture[] = [];
  const localInstanced: InstancedMesh[] = [];
  const zeroVec = new Vector3();

  const metal = (color: string, metalness: number, roughness: number, envMapIntensity = 1.2): MeshStandardMaterial => {
    const mat = new MeshStandardMaterial({ color, metalness, roughness, envMapIntensity });
    disposableMats.push(mat);
    return mat;
  };
  const addGeoMesh = (geo: BufferGeometry, mat: Material, x: number, y: number, z: number, parent: Group = group): Mesh => {
    disposableGeos.push(geo);
    const mesh = new Mesh(geo, mat);
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  };

  const ironMat = metal("#1d2127", 0.8, 0.58, 1.1);
  const bronzeMat = metal("#7e5a2b", 0.85, 0.44, 1.2);
  const brassMat = metal("#be8d3c", 0.88, 0.34, 1.25);
  const tealRingMat = new MeshBasicMaterial({ color: new Color("#2eb2a6"), toneMapped: true });
  disposableMats.push(tealRingMat);

  // 1. Heavy geared rotary turntable pedestal at local (0, 0, 0.2) with spinning ring & flywheel
  const turntableRoot = kit.clone("w08_rotary_turntable");
  turntableRoot.position.copy(TURNTABLE_POS);
  turntableRoot.rotation.y = TURNTABLE_ROT_Y;
  const turntableTopPivot = new Group();
  turntableTopPivot.name = "w08_turntable_top_pivot";
  const flywheelPivot = new Group();
  flywheelPivot.name = "w08_flywheel_pivot";
  flywheelPivot.position.copy(FLYWHEEL_LOCAL);
  turntableRoot.add(turntableTopPivot, flywheelPivot);

  const ttMeshes: Mesh[] = [];
  turntableRoot.traverse((node) => { if (node instanceof Mesh) ttMeshes.push(node); });
  for (const mesh of ttMeshes) {
    partitionMeshByCentroid(
      mesh,
      (cx, cy, cz) => (cx > 3.74 && cx < 4.36 ? 2 : cy >= 1.24 && Math.hypot(cx, cz) <= 2.38 ? 1 : 0),
      [{ pivot: turntableTopPivot, offset: zeroVec }, { pivot: flywheelPivot, offset: FLYWHEEL_LOCAL }],
      disposableGeos,
    );
  }
  group.add(turntableRoot);

  // 2. Hero colossal bronze-wireframe & verdigris/ivory low-poly stag atop the turntable
  const stagMount = new Group();
  stagMount.name = "w08_hero_stag_mount";
  stagMount.position.set(0, STAG_DECK_Y, 0);
  stagMount.rotation.y = STAG_BASE_ROT_Y - TURNTABLE_ROT_Y;
  const heroStag = kit.clone("w08_lowpoly_stag");
  stagMount.add(heroStag);
  turntableTopPivot.add(stagMount);

  // 3. Articulated bronze welding arm + twin turquoise insulators + spare ivory tile rack
  const armAnchor = new Group();
  armAnchor.name = "w08_welding_arm_anchor";
  armAnchor.position.copy(ARM_ANCHOR_POS);
  armAnchor.rotation.y = ARM_ANCHOR_ROT_Y;
  addGeoMesh(new BoxGeometry(0.32, 1.42, 0.32), ironMat, -1.35, -0.71, -0.42, armAnchor);
  addGeoMesh(new BoxGeometry(0.28, 1.42, 0.28), ironMat, -1.35, -0.71, 0.58, armAnchor);
  addGeoMesh(new BoxGeometry(0.16, 0.16, 1.0), bronzeMat, -1.35, -0.55, 0.08, armAnchor);

  const armRoot = kit.clone("w08_welding_arm");
  armRoot.traverse((node) => {
    if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
    if (node.name === "WeldingArcFlash" || node.material.name === "M_WeldArc") {
      const tonedArc = node.material.clone();
      tonedArc.color.set("#fff8e4");
      tonedArc.emissive.set("#ffc462");
      tonedArc.emissiveIntensity = 1.55; // Crisp golden-white incandescent torch contact point
      node.material = tonedArc;
      disposableMats.push(tonedArc);
    }
  });

  const armOscPivot = new Group();
  armOscPivot.name = "w08_arm_osc_pivot";
  armOscPivot.position.copy(ARM_SHOULDER_LOCAL);
  armRoot.add(armOscPivot);

  const armMeshes: Mesh[] = [];
  armRoot.traverse((node) => { if (node instanceof Mesh && ARM_MOVING_NODES.has(node.name)) armMeshes.push(node); });
  for (const mesh of armMeshes) {
    partitionMeshByCentroid(
      mesh,
      (cx, cy) => (cx > 0.28 && cy < 3.38 ? 1 : 0),
      [{ pivot: armOscPivot, offset: ARM_SHOULDER_LOCAL }],
      disposableGeos,
    );
  }

  // Crisp pinpoint golden-white welding spark glow (radius = 0.075 m) locked to torch tip at ivory shoulder seam
  const weldGlintTex = createPinpointGlintTexture();
  if (weldGlintTex) disposableTextures.push(weldGlintTex);
  const weldCoreMat = new MeshBasicMaterial({ color: new Color("#fff8e2"), toneMapped: true });
  const weldGlintMat = new MeshBasicMaterial({
    map: weldGlintTex ?? undefined, color: new Color("#ffd482"), transparent: true,
    opacity: 0.64, depthWrite: false, blending: AdditiveBlending, side: DoubleSide, toneMapped: true, fog: false,
  });
  const coreGeo = new SphereGeometry(0.075, 14, 12);
  const glintGeo = new PlaneGeometry(0.48, 0.48);
  disposableMats.push(weldCoreMat, weldGlintMat);
  disposableGeos.push(coreGeo, glintGeo);

  const weldFlashGroup = new Group();
  weldFlashGroup.name = "w08_weld_tip_spark_glow";
  weldFlashGroup.position.copy(WELD_TIP_ARM_OFFSET);
  const weldGlintA = new Mesh(glintGeo, weldGlintMat);
  weldGlintA.rotation.y = 0.72;
  weldGlintA.renderOrder = 8;
  const weldGlintB = new Mesh(glintGeo, weldGlintMat);
  weldGlintB.rotation.set(0.45, -0.78, 0.78);
  weldGlintB.renderOrder = 8;
  weldFlashGroup.add(new Mesh(coreGeo, weldCoreMat), weldGlintA, weldGlintB);
  armOscPivot.add(weldFlashGroup);

  armAnchor.add(armRoot);
  group.add(armAnchor);

  // Warm bronze rim light sculpting the stag's weathered verdigris head facets & branching antlers
  const stagBronzeRimLight = new PointLight("#ffa248", 10.5, 13.5, 1.75);
  stagBronzeRimLight.position.set(1.85, 5.35, 2.45);
  group.add(stagBronzeRimLight);

  // 4. Rear overhead gantry beam, slim dark flanged rear stanchions & turquoise insulators
  const gantryBeam = kit.clone("gantry_beam");
  gantryBeam.position.set(3.7, 5.5, -0.6);
  gantryBeam.rotation.y = ARM_ANCHOR_ROT_Y;
  gantryBeam.scale.set(1.06, 0.84, 0.92);
  group.add(gantryBeam);
  buildRearFlangedStanchions([[3.85, -4.65], [3.55, 3.45]], 5.62, ironMat, brassMat, disposableGeos, localInstanced, group);

  const insQuat = new Quaternion();
  const insScale = new Vector3(0.84, 0.84, 0.84);
  const insPositions: readonly [number, number, number][] = [
    [3.82, 5.82, -3.7], [3.76, 5.82, -1.9], [3.7, 5.82, -0.1],
    [3.64, 5.82, 1.7], [3.58, 5.82, 3.1],
  ];
  const stampedInsulators: InstancedMesh[] = kit.stampInstanced(
    "insulator_turquoise",
    insPositions.map(([x, y, z]) => new Matrix4().compose(new Vector3(x, y, z), insQuat, insScale)),
    group,
    "w08_insulators",
  );

  // 5. Outbound elevated rail track & miniature completed stag (0.42x) on rail_sled
  const trackStart = new Vector3(1.6, 1.95, 5.4);
  const trackEnd = new Vector3(6.6, 1.25, 1.8);
  const trackDir = trackEnd.clone().sub(trackStart);
  const trackLen = trackDir.length();
  const trackYaw = Math.atan2(-trackDir.z, trackDir.x);

  const outboundTrack = new Group();
  outboundTrack.position.copy(trackStart).add(trackEnd).multiplyScalar(0.5);
  outboundTrack.rotation.y = trackYaw;
  outboundTrack.rotation.z = -Math.atan2(trackStart.y - trackEnd.y, Math.hypot(trackDir.x, trackDir.z));
  addGeoMesh(new BoxGeometry(trackLen + 0.6, 0.24, 1.72), ironMat, 0, 0, 0, outboundTrack);
  for (const rz of [-0.62, 0.62]) {
    addGeoMesh(new BoxGeometry(trackLen + 0.6, 0.08, 0.09), brassMat, 0, 0.16, rz, outboundTrack);
  }
  group.add(outboundTrack);
  for (const [px, py, pz] of [[2.1, 0.94, 5.05], [5.9, 0.66, 2.3]] as const) {
    const pier = addGeoMesh(new BoxGeometry(0.42, 2.02, 1.44), ironMat, px, py, pz);
    pier.rotation.y = trackYaw;
  }

  const miniCartGroup = new Group();
  miniCartGroup.name = "w08_outbound_mini_stag_cart";
  const miniSled = kit.clone("rail_sled");
  miniSled.scale.setScalar(0.56);
  const miniStag = kit.clone("w08_lowpoly_stag");
  miniStag.scale.setScalar(0.42);
  miniStag.position.set(0, 0.72, 0);
  miniStag.rotation.y = Math.PI * 0.5;
  miniCartGroup.add(miniSled, miniStag);
  miniCartGroup.rotation.y = trackYaw;
  group.add(miniCartGroup);

  // 6. Adjacent Real `ArtifactKind === "model"` Inspection Turntable Pedestal
  const inspectPedestal = new Group();
  inspectPedestal.name = "w08_model_preview_pedestal";
  inspectPedestal.position.set(-1.35, 0.0, -5.15);
  addGeoMesh(new CylinderGeometry(1.18, 1.32, 0.24, 24), ironMat, 0, 0.1, 0, inspectPedestal);
  addGeoMesh(new CylinderGeometry(0.98, 1.06, 0.92, 24), bronzeMat, 0, 0.66, 0, inspectPedestal);
  addGeoMesh(new CylinderGeometry(1.06, 1.02, 0.14, 24), ironMat, 0, 1.15, 0, inspectPedestal);
  const pedRingGeo = new TorusGeometry(1.04, 0.032, 8, 28);
  pedRingGeo.rotateX(Math.PI * 0.5);
  addGeoMesh(pedRingGeo, tealRingMat, 0, 1.24, 0, inspectPedestal);

  const inspectModelPivot = new Group();
  inspectModelPivot.name = "w08_model_preview_pivot";
  inspectModelPivot.position.y = 1.24;
  inspectPedestal.add(inspectModelPivot);

  const plaqueCanvas = typeof document !== "undefined" ? document.createElement("canvas") : null;
  let plaqueTex: CanvasTexture | null = null;
  if (plaqueCanvas) {
    plaqueCanvas.width = 320;
    plaqueCanvas.height = 160;
    paintModelPlaque(plaqueCanvas, "Low-Poly Stag", "Awaiting .glb export", false);
    plaqueTex = new CanvasTexture(plaqueCanvas);
    plaqueTex.colorSpace = SRGBColorSpace;
    disposableTextures.push(plaqueTex);
  }
  const plaqueMat = new MeshBasicMaterial({ map: plaqueTex ?? undefined, color: plaqueTex ? "#e6dac4" : "#2eb2a6", toneMapped: true });
  disposableMats.push(plaqueMat);
  const plaque = addGeoMesh(new PlaneGeometry(1.1, 0.54), plaqueMat, -0.78, 0.72, -0.82, inspectPedestal);
  plaque.rotation.y = -Math.PI * 0.75;
  group.add(inspectPedestal);

  if (detail >= 1) {
    const pipeKit = kit.clone("steam_pipe_kit");
    pipeKit.position.set(5.4, 0.0, -4.4);
    pipeKit.rotation.y = -0.75;
    group.add(pipeKit);
  }

  const pickables: Object3D[] = [turntableRoot, heroStag, inspectPedestal, miniCartGroup];
  for (const obj of pickables) obj.userData.workshopId = site.id;

  // Balanced elevated accent spots well off the stag surface so bronze/verdigris facets read crisply
  const lampSpots = [
    siteToWorld(site, -3.2, 4.6, 2.8),
    siteToWorld(site, 2.4, 4.4, -2.8),
  ];
  const sparkSpots = [siteToWorld(site, WELD_TIP_WORKSHOP.x, WELD_TIP_WORKSHOP.y, WELD_TIP_WORKSHOP.z)];
  const steamSpots = [siteToWorld(site, 5.4, 2.5, -4.4)];

  let loadedModelUrl: string | null = null;
  let loadedModelHolder: Group | null = null;
  let loadSeq = 0;
  let disposed = false;

  const clearLoadedModel = (): void => {
    if (loadedModelHolder) {
      loadedModelHolder.removeFromParent();
      loadedModelHolder = null;
    }
    loadedModelUrl = null;
  };

  return {
    id: site.id, group, lampSpots, pickables, sparkSpots, steamSpots,

    bindOrders(orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], say: Say): void {
      const primary = orders[0] ?? null;
      for (const obj of pickables) {
        obj.userData.workshopId = site.id;
        obj.userData.orderSessionId = primary?.session_id ?? null;
      }
      let modelUrl: string | null = null;
      let modelName = "model.glb";
      let modelSessionId: string | null = primary?.session_id ?? null;
      for (const routing of routings) {
        if (!routing.modelArtifactUrl) continue;
        modelUrl = routing.modelArtifactUrl;
        modelSessionId = routing.sessionId;
        const order = orders.find((entry) => entry.session_id === routing.sessionId);
        const artifact = order?.artifacts.find((item) => item.kind === "model");
        modelName = artifact?.name || modelUrl.split("/").pop() || "model.glb";
        break;
      }
      if (plaqueCanvas && plaqueTex) {
        const heading = primary?.title || say("factory.workshop.w08") || "3D Model Works";
        const label = modelUrl ? modelName : primary?.revision?.path?.split("/").pop() ?? "Stag Mesh";
        paintModelPlaque(plaqueCanvas, heading, label, modelUrl !== null);
        plaqueTex.needsUpdate = true;
      }
      if (modelUrl === loadedModelUrl) return;
      loadSeq += 1;
      const reqId = loadSeq;
      clearLoadedModel();
      if (!modelUrl) return;

      loadedModelUrl = modelUrl;
      void loadModel(modelUrl, modelName)
        .then((obj) => {
          if (disposed || reqId !== loadSeq) return;
          const holder = fitModelToPedestal(obj, 1.45);
          holder.userData.workshopId = site.id;
          holder.userData.orderSessionId = modelSessionId;
          inspectModelPivot.add(holder);
          loadedModelHolder = holder;
        })
        .catch((err) => { console.warn(`factory: W08 failed to load order model "${modelName}"`, err); });
    },

    update(ctx: WorkshopUpdateContext): void {
      const t = ctx.still ? 0 : ctx.time;
      const energy = Math.min(1, Math.max(0, ctx.activity));
      const drive = 0.45 + 0.75 * energy;

      flywheelPivot.rotation.x = t * 1.15 * drive;
      turntableTopPivot.rotation.y = ctx.still ? 0 : Math.sin(t * 0.28 * drive) * 0.16;
      armOscPivot.rotation.z = ctx.still ? 0 : Math.sin(t * 2.1 * drive) * 0.028;
      armOscPivot.rotation.y = ctx.still ? 0 : Math.cos(t * 1.5 * drive) * 0.024;

      // Gentle smooth pinpoint shimmer — zero high-frequency strobe/jitter
      const shimmer = ctx.still ? 1.0 : 0.9 + 0.1 * Math.sin(t * 3.0);
      weldFlashGroup.scale.setScalar(shimmer * (0.94 + 0.1 * energy));
      weldGlintMat.opacity = 0.54 + 0.14 * shimmer;

      const sledU = ctx.still ? 0.36 : 0.18 + 0.64 * (0.5 - 0.5 * Math.cos(t * 0.24 * drive));
      miniCartGroup.position.lerpVectors(trackStart, trackEnd, sledU);
      miniCartGroup.position.y += 0.22;
      inspectModelPivot.rotation.y = t * 0.52;
    },

    dispose(): void {
      disposed = true;
      loadSeq += 1;
      clearLoadedModel();
      for (const inst of stampedInsulators) inst.removeFromParent();
      for (const inst of localInstanced) inst.dispose();
      for (const geo of disposableGeos) geo.dispose();
      for (const mat of disposableMats) mat.dispose();
      for (const tex of disposableTextures) tex.dispose();
    },
  };
}
