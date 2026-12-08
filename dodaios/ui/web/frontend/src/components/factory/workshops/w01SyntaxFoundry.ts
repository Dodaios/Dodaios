import {
  BoxGeometry, CanvasTexture, CircleGeometry, Color, CylinderGeometry, Euler, Group, InstancedMesh,
  LinearFilter, Matrix4, Mesh, MeshBasicMaterial, MeshStandardMaterial, PlaneGeometry, PointLight,
  Quaternion, SRGBColorSpace, SpotLight, Vector3, type BufferGeometry, type Material, type Object3D,
  type ShaderMaterial, type Texture,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { createMoltenPoolMaterial } from "../shaders/abyssShaders";
import { createMoltenEdgeMaterial } from "../shaders/industrialShaders";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";

const CLAMSHELL_POS = new Vector3(-2.2, 0, -0.8);
const CLAMSHELL_YAW = -0.52;
const MOLTEN_POOL_Y = 1.06;
const MOLTEN_POOL_RADIUS = 1.26;

// Overhead gantry spanning directly from clamshell pit (-2.2, -0.8) toward conveyor (+3.8, +1.0).
const GANTRY_CENTER = new Vector3(0.8, 0, 0.1);
const GANTRY_YAW = -0.2915;
const GANTRY_Y = 6.2;
const GANTRY_SCALE_X = 1.42;
const CRANE_RAIL_Y = 4.03; // Locks pincer crane rail stub (local Y=2.50) onto gantry monorail (Y=6.53).
const CRANE_PIT_S = -3.13; // Gantry-local X centered directly over the clamshell molten pit.
const CRANE_CONVEYOR_S = 1.15;
const BRACE_BASE_Y = 1.56; // Top hook (local Y~2.65) sits firmly inside pincer jaws (Y=4.03..4.35).

const CONVEYOR_POS = new Vector3(2.8, 0, 1.85);
const CONVEYOR_YAW = 0.34;
const EXTENSION_ROLLER_Y = 0.90;
const EXTENSION_CROWN_Y = 1.03; // +0.015 m clean clearance above roller crown (1.015 m).

const HOIST_CYCLE_FREQ = 0.075;
const TOKEN_TRAVEL_SPEED = 0.24;

function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0)));
  return t * t * (3 - 2 * t);
}

function tagPickable(root: Object3D, sessionId: string | null): void {
  root.userData.workshopId = "w01";
  root.userData.orderSessionId = sessionId;
  root.traverse((node) => {
    node.userData.workshopId = "w01";
    node.userData.orderSessionId = sessionId;
  });
}

function matAt(x: number, y: number, z: number, rotY = 0, scale = 1): Matrix4 {
  return new Matrix4().compose(
    new Vector3(x, y, z),
    new Quaternion().setFromEuler(new Euler(0, rotY, 0)),
    new Vector3(scale, scale, scale),
  );
}

function paintBrassOrderTag(
  canvas: HTMLCanvasElement,
  order: FactoryOrder | null,
  activeCount: number,
  say: Say,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width, height } = canvas;
  const grad = ctx.createLinearGradient(0, 0, 0, height);
  grad.addColorStop(0, "#7c5826");
  grad.addColorStop(0.5, "#9e7334");
  grad.addColorStop(1, "#5c3f18");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, width, height);

  ctx.strokeStyle = "#2b1c0c";
  ctx.lineWidth = 8;
  ctx.strokeRect(4, 4, width - 8, height - 8);
  ctx.strokeStyle = "#d9a954";
  ctx.lineWidth = 2;
  ctx.strokeRect(12, 12, width - 24, height - 24);

  ctx.fillStyle = "#2b1c0c";
  for (const rx of [24, width - 24]) {
    for (const ry of [24, height - 24]) {
      ctx.beginPath();
      ctx.arc(rx, ry, 5, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = "#1d1208";
  ctx.font = '700 22px "JetBrains Mono", ui-monospace, monospace';
  ctx.fillText(order ? `W01 · SYNTAX FOUNDRY · #${order.code}` : "W01 · SYNTAX FOUNDRY", 42, 46);

  ctx.fillStyle = order ? "#ffe1a6" : "#d8be8a";
  ctx.font = '700 30px "Inter Variable", "Inter", system-ui, sans-serif';
  const headline = order
    ? `${order.agent_label} · ${order.revisions} rev · ${order.files} files`
    : say("stop.idle");
  ctx.fillText(headline.slice(0, 34), 42, 86);

  ctx.fillStyle = "#2c1b0a";
  ctx.font = '600 18px "JetBrains Mono", ui-monospace, monospace';
  const sub = order
    ? `${order.title.slice(0, 38)} (${activeCount} active)`
    : "CRUCIBLE WARM · AWAITING SYNTAX POUR";
  ctx.fillText(sub, 42, 112);
}

/**
 * Workshop 01 — Syntax Foundry (`01-Syntaxgiesserei.png`).
 *
 * Composes the splayed riveted clamshell mold with animated Voronoi molten pool,
 * overhead gantry + bronze twin-jaw pincer crane hoisting a thermal-glowing `{`
 * brace, steel roller conveyor angled toward the inner `+X` output bay with
 * gliding cast tokens, flanking steam risers, turquoise insulators, and warm
 * amber forge work lamps.
 */
export function buildW01SyntaxFoundry(
  kit: GlbKit,
  site: WorkshopSite,
  detail: 0 | 1 | 2,
): WorkshopModule {
  const group = new Group();
  group.name = "workshop_w01_syntax_foundry";
  group.position.set(site.x, site.y, site.z);
  group.rotation.y = site.yaw;

  const ownedGeos: BufferGeometry[] = [];
  const ownedMats: Material[] = [];
  const ownedTexs: Texture[] = [];
  const pickables: Object3D[] = [];

  const trackGeo = <T extends BufferGeometry>(geo: T): T => { ownedGeos.push(geo); return geo; };
  const trackMat = <T extends Material>(mat: T): T => { ownedMats.push(mat); return mat; };

  const ironMat = trackMat(new MeshStandardMaterial({ color: "#1e2228", metalness: 0.8, roughness: 0.58, envMapIntensity: 0.9 }));
  const darkSteelMat = trackMat(new MeshStandardMaterial({ color: "#181c22", metalness: 0.84, roughness: 0.44, envMapIntensity: 0.92 }));
  const machinedSteelMat = trackMat(new MeshStandardMaterial({ color: "#9ba8b8", metalness: 0.88, roughness: 0.24, envMapIntensity: 1.38 }));
  const bronzeMat = trackMat(new MeshStandardMaterial({ color: "#745228", metalness: 0.84, roughness: 0.44, envMapIntensity: 0.95 }));
  const amberBulbMat = trackMat(new MeshBasicMaterial({ color: new Color(1.55, 0.96, 0.36), toneMapped: false }));
  const coolWorkBulbMat = trackMat(new MeshBasicMaterial({ color: new Color(1.22, 1.36, 1.52), toneMapped: false }));

  // 1. Hero Clamshell Mold grounded at (-2.2, 0, -0.8) facing the W01 audit camera
  const clamshell = kit.clone("w01_clamshell_mold");
  clamshell.position.copy(CLAMSHELL_POS);
  clamshell.rotation.y = CLAMSHELL_YAW;
  group.add(clamshell);
  pickables.push(clamshell);

  // Animated Voronoi molten pool cleanly recessed inside crucible collar (Y=1.06 > GLB 1.00)
  const moltenPoolMat: ShaderMaterial = trackMat(createMoltenPoolMaterial({
    intensity: 0.95, scale: 4.6, crustColor: "#521004", magmaColor: "#cc3d0a", coreColor: "#ff9d28",
  }));
  const moltenPool = new Mesh(trackGeo(new CircleGeometry(MOLTEN_POOL_RADIUS, detail === 0 ? 20 : 36)), moltenPoolMat);
  moltenPool.name = "w01_molten_pool_disc";
  moltenPool.rotation.x = -Math.PI * 0.5;
  moltenPool.position.set(CLAMSHELL_POS.x, MOLTEN_POOL_Y, CLAMSHELL_POS.z);
  group.add(moltenPool);

  // 2. Overhead Gantry Frame (beam + grounded end stanchions + instanced turquoise insulators)
  const gantryFrame = new Group();
  gantryFrame.name = "w01_gantry_frame";
  gantryFrame.position.copy(GANTRY_CENTER);
  gantryFrame.rotation.y = GANTRY_YAW;
  group.add(gantryFrame);

  const gantryBeam = kit.clone("gantry_beam");
  gantryBeam.position.set(0, GANTRY_Y, 0);
  gantryBeam.scale.set(GANTRY_SCALE_X, 1, 1);
  gantryFrame.add(gantryBeam);

  const halfSpan = 4.0 * GANTRY_SCALE_X - 0.12;
  const colH = GANTRY_Y + 0.95;
  const rearZ = -1.68; // Rear-cantilevered flanged H-beam stanchions clear of hero camera sightlines
  const webInst = new InstancedMesh(trackGeo(new BoxGeometry(0.11, colH, 0.32)), darkSteelMat, 2);
  const flangeInst = new InstancedMesh(trackGeo(new BoxGeometry(0.32, colH, 0.06)), ironMat, 4);
  const footInst = new InstancedMesh(trackGeo(new BoxGeometry(0.68, 0.14, 0.72)), darkSteelMat, 2);
  const collarInst = new InstancedMesh(trackGeo(new BoxGeometry(0.42, 0.12, 0.44)), bronzeMat, 6);
  const armInst = new InstancedMesh(trackGeo(new BoxGeometry(0.28, 0.24, Math.abs(rearZ) + 0.58)), bronzeMat, 2);
  webInst.name = "w01_gantry_hbeam_webs";
  flangeInst.name = "w01_gantry_hbeam_flanges";
  footInst.name = "w01_gantry_feet";
  collarInst.name = "w01_gantry_stiffener_collars";
  armInst.name = "w01_gantry_cantilever_arms";
  for (let i = 0; i < 2; i += 1) {
    const sx = i === 0 ? -halfSpan : halfSpan;
    webInst.setMatrixAt(i, matAt(sx, colH * 0.5, rearZ));
    flangeInst.setMatrixAt(i * 2, matAt(sx, colH * 0.5, rearZ - 0.16));
    flangeInst.setMatrixAt(i * 2 + 1, matAt(sx, colH * 0.5, rearZ + 0.16));
    footInst.setMatrixAt(i, matAt(sx, 0.07, rearZ));
    armInst.setMatrixAt(i, matAt(sx, GANTRY_Y + 1.04, rearZ * 0.5 + 0.08));
    for (let c = 0; c < 3; c += 1) collarInst.setMatrixAt(i * 3 + c, matAt(sx, 1.3 + c * 2.25, rearZ));
  }
  webInst.instanceMatrix.needsUpdate = true;
  flangeInst.instanceMatrix.needsUpdate = true;
  footInst.instanceMatrix.needsUpdate = true;
  collarInst.instanceMatrix.needsUpdate = true;
  armInst.instanceMatrix.needsUpdate = true;
  gantryFrame.add(webInst, flangeInst, footInst, collarInst, armInst);

  kit.stampInstanced("insulator_turquoise", [
    matAt(-halfSpan, GANTRY_Y + 1.18, rearZ, 0, 1.05),
    matAt(halfSpan, GANTRY_Y + 1.18, rearZ, 0, 1.05),
    matAt(-1.85, GANTRY_Y + 1.62, 0.26, 0, 0.9),
    matAt(1.85, GANTRY_Y + 1.62, 0.26, 0, 0.9),
  ], gantryFrame, "w01_gantry_insulators");

  // 3. Pincer Crane + Suspended Hero `{` Curly Brace with dynamic thermal edge shader
  const trolleyGroup = new Group();
  trolleyGroup.name = "w01_pincer_trolley";
  trolleyGroup.position.set(CRANE_PIT_S, 0, 0);
  gantryFrame.add(trolleyGroup);

  const pincerCrane = kit.clone("w01_pincer_crane");
  pincerCrane.position.set(0, CRANE_RAIL_Y, 0);
  trolleyGroup.add(pincerCrane);

  const bracePivot = new Group();
  bracePivot.name = "w01_curly_brace_pivot";
  bracePivot.position.set(0, BRACE_BASE_Y, 0);
  bracePivot.rotation.y = -0.18;
  trolleyGroup.add(bracePivot);

  const curlyBrace = kit.clone("w01_curly_brace");
  const moltenEdgeMat: ShaderMaterial = trackMat(createMoltenEdgeMaterial({
    heat: 0.88, baseColor: "#242326", moltenLow: "#ff5a0e", moltenHigh: "#ffc83a",
    emissiveBoost: 1.75, minY: 0.04, maxY: 2.76,
  }));
  const braceHotMats: MeshStandardMaterial[] = [];
  curlyBrace.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    if (node.name.includes("CurlyBrace_Iron") || node.name.includes("CurlyBrace_DarkRim")) {
      node.material = moltenEdgeMat;
    } else if (node.material instanceof MeshStandardMaterial) {
      const cloned = trackMat(node.material.clone());
      const isHotTip = node.name.includes("AmberHot") || cloned.name.includes("AmberGlow");
      cloned.emissive.set(isHotTip ? "#ffb828" : "#ff6212");
      cloned.roughness = Math.max(cloned.roughness, 0.38);
      node.material = cloned;
      braceHotMats.push(cloned);
    }
  });
  bracePivot.add(curlyBrace);

  // 5 fine molten-iron strands dripping from the lower serif tip of `{` straight into the molten pit
  const dripGroup = new Group();
  dripGroup.name = "w01_molten_drip_group";
  const dripGeo = trackGeo(new CylinderGeometry(0.016, 0.008, 0.72, 6));
  dripGeo.translate(0, -0.36, 0); // Anchor top of strand right inside lower serif underside
  const moltenDripMat = trackMat(new MeshStandardMaterial({
    name: "M_MoltenEdge",
    color: "#ff6e14",
    emissive: new Color("#ff9e26"),
    emissiveIntensity: 1.75,
    roughness: 0.24,
    metalness: 0.12,
  }));
  const dripOffsets: readonly [number, number, number, number][] = [
    [0.14, 0.05, -0.05, 0.96],
    [0.24, 0.04, 0.06, 1.04],
    [0.34, 0.04, -0.02, 1.08],
    [0.44, 0.05, 0.05, 1.00],
    [0.53, 0.06, -0.04, 0.94],
  ];
  const dripStrands = new InstancedMesh(dripGeo, moltenDripMat, dripOffsets.length);
  dripStrands.name = "w01_molten_drip_strands";
  dripStrands.renderOrder = 1;
  const dripMat4 = new Matrix4();
  const dripQuat = new Quaternion();
  for (let i = 0; i < dripOffsets.length; i += 1) {
    const [dx, dy, dz, lenScale] = dripOffsets[i];
    dripMat4.compose(new Vector3(dx, dy, dz), dripQuat, new Vector3(1, lenScale, 1));
    dripStrands.setMatrixAt(i, dripMat4);
  }
  dripStrands.instanceMatrix.needsUpdate = true;
  dripGroup.add(dripStrands);
  bracePivot.add(dripGroup);

  // Forged steel hoist shackle stem connecting pincer jaws cleanly to brace crown during dip/lift
  const hoistStem = new Mesh(trackGeo(new CylinderGeometry(0.045, 0.045, 0.42, 8)), darkSteelMat);
  hoistStem.name = "w01_hoist_shackle_stem";
  hoistStem.position.set(0, 4.12, 0);
  trolleyGroup.add(hoistStem);
  pickables.push(trolleyGroup);

  // Diegetic brass order tag mounted cleanly +0.46..0.51 m proud of gantry beam (zero coplanar overlap)
  let tagCanvas: HTMLCanvasElement | null = null;
  let tagTexture: CanvasTexture | null = null;
  if (typeof document !== "undefined") {
    tagCanvas = document.createElement("canvas");
    tagCanvas.width = 512;
    tagCanvas.height = 128;
    tagTexture = new CanvasTexture(tagCanvas);
    tagTexture.colorSpace = SRGBColorSpace;
    tagTexture.minFilter = LinearFilter;
    tagTexture.magFilter = LinearFilter;
    ownedTexs.push(tagTexture);
  }
  const tagBack = new Mesh(trackGeo(new BoxGeometry(2.86, 0.76, 0.06)), bronzeMat);
  tagBack.name = "w01_gantry_order_tag_frame";
  tagBack.position.set(1.65, GANTRY_Y + 1.08, 0.46);
  const tagFace = new Mesh(
    trackGeo(new PlaneGeometry(2.74, 0.66)),
    trackMat(new MeshStandardMaterial({
      map: tagTexture, color: tagTexture ? "#ffffff" : "#b5863a",
      metalness: 0.52, roughness: 0.48, envMapIntensity: 0.85,
    })),
  );
  tagFace.name = "w01_gantry_order_tag_plate";
  tagFace.position.set(1.65, GANTRY_Y + 1.08, 0.51); // +0.02 m proud of tagBack front face (0.49)
  gantryFrame.add(tagBack, tagFace);
  pickables.push(tagBack);

  // 4. Steel Roller Conveyor angled toward output bay (+X) + gliding cast syntax tokens
  const conveyorGroup = new Group();
  conveyorGroup.name = "w01_conveyor_assembly";
  conveyorGroup.position.copy(CONVEYOR_POS);
  conveyorGroup.rotation.y = CONVEYOR_YAW;
  group.add(conveyorGroup);

  const syntaxConveyor = kit.clone("w01_syntax_tokens");
  syntaxConveyor.traverse((node) => {
    if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
    const brightMat = trackMat(node.material.clone());
    brightMat.color.multiply(new Color(1.16, 1.22, 1.30));
    brightMat.envMapIntensity = 1.55;
    node.material = brightMat;
  });
  conveyorGroup.add(syntaxConveyor);
  pickables.push(syntaxConveyor);

  const extFrameInst = new InstancedMesh(trackGeo(new BoxGeometry(1.56, 0.22, 0.14)), ironMat, 2);
  const extLegInst = new InstancedMesh(trackGeo(new BoxGeometry(0.18, 0.82, 0.18)), darkSteelMat, 2);
  const extRollerGeo = trackGeo(new CylinderGeometry(0.105, 0.105, 1.62, detail === 0 ? 8 : 12));
  extRollerGeo.rotateX(Math.PI * 0.5);
  const extRollers = new InstancedMesh(extRollerGeo, machinedSteelMat, 4);
  for (let i = 0; i < 2; i += 1) {
    const sz = i === 0 ? -0.88 : 0.88;
    extFrameInst.setMatrixAt(i, matAt(4.32, EXTENSION_ROLLER_Y - 0.04, sz));
    extLegInst.setMatrixAt(i, matAt(4.92, 0.41, sz));
  }
  for (let i = 0; i < 4; i += 1) extRollers.setMatrixAt(i, matAt(3.78 + i * 0.36, EXTENSION_ROLLER_Y, 0));
  extFrameInst.instanceMatrix.needsUpdate = true;
  extLegInst.instanceMatrix.needsUpdate = true;
  extRollers.instanceMatrix.needsUpdate = true;
  conveyorGroup.add(extFrameInst, extLegInst, extRollers);

  const glidingTokens: Group[] = [];
  const tokenCount = detail === 0 ? 1 : 2;
  const cooledTokenMat = trackMat(new MeshStandardMaterial({
    color: "#9aa8b8", metalness: 0.88, roughness: 0.22, envMapIntensity: 1.42,
  }));
  for (let i = 0; i < tokenCount; i += 1) {
    const token = kit.clone("w01_curly_brace");
    token.name = `w01_gliding_token_${i}`;
    token.scale.setScalar(0.28);
    token.rotation.set(-Math.PI * 0.5, 0, i === 0 ? 0.14 : Math.PI - 0.12);
    token.traverse((node) => { if (node instanceof Mesh) node.material = cooledTokenMat; });
    token.position.set(3.85 + i * 0.72, EXTENSION_CROWN_Y + 0.065, i === 0 ? -0.18 : 0.18);
    conveyorGroup.add(token);
    glidingTokens.push(token);
  }

  // Cool overhead industrial work-lamp rig mounted to gantry beam illuminating the steel rollers & cast syntax tokens
  const conveyorWorkSpot = new SpotLight("#d4eaff", 46, 15, 0.82, 0.56, 1.4);
  conveyorWorkSpot.position.set(5.2, 4.35, 0.25);
  conveyorWorkSpot.target.position.set(2.55, 0.95, 1.85);
  const conveyorFillLight = new PointLight("#c4e2ff", 18, 11, 1.55);
  conveyorFillLight.position.set(2.45, 3.15, 2.25);
  group.add(conveyorWorkSpot, conveyorWorkSpot.target, conveyorFillLight);

  const coolLampStem = new Mesh(trackGeo(new CylinderGeometry(0.032, 0.032, 0.34, 8)), darkSteelMat);
  coolLampStem.position.set(3.55, GANTRY_Y - 0.06, 0.38);
  const coolLampHood = new Mesh(trackGeo(new CylinderGeometry(0.11, 0.28, 0.22, 10)), ironMat);
  coolLampHood.position.set(3.55, GANTRY_Y - 0.24, 0.38);
  const coolLampBulb = new Mesh(trackGeo(new CylinderGeometry(0.08, 0.10, 0.16, 10)), coolWorkBulbMat);
  coolLampBulb.position.set(3.55, GANTRY_Y - 0.38, 0.38);
  gantryFrame.add(coolLampStem, coolLampHood, coolLampBulb);

  // 5. Flanking Steam Pipe Risers + Warm Amber Forge Work Lamps
  const pipeLeft = kit.clone("steam_pipe_kit");
  pipeLeft.position.set(-5.4, 0, -4.6);
  pipeLeft.rotation.y = -0.35;
  pipeLeft.scale.setScalar(1.15);
  const pipeRight = kit.clone("steam_pipe_kit");
  pipeRight.position.set(1.2, 0, -5.2);
  pipeRight.rotation.y = -1.9;
  pipeRight.scale.setScalar(1.25);
  group.add(pipeLeft, pipeRight);

  const lampLocals: [number, number, number][] = [
    [-2.1, GANTRY_Y - 0.22, -0.35],
    [1.1, GANTRY_Y - 0.22, 0.35],
    [4.1, GANTRY_Y - 0.22, 0.95],
  ];
  const shadeInst = new InstancedMesh(trackGeo(new CylinderGeometry(0.12, 0.28, 0.24, 10)), bronzeMat, lampLocals.length);
  const bulbInst = new InstancedMesh(trackGeo(new CylinderGeometry(0.08, 0.1, 0.18, 10)), amberBulbMat, lampLocals.length);
  shadeInst.name = "w01_forge_lamp_shades";
  bulbInst.name = "w01_forge_lamp_bulbs";
  lampLocals.forEach(([lx, ly, lz], i) => {
    shadeInst.setMatrixAt(i, matAt(lx, ly, lz));
    bulbInst.setMatrixAt(i, matAt(lx, ly - 0.14, lz));
  });
  shadeInst.instanceMatrix.needsUpdate = true;
  bulbInst.instanceMatrix.needsUpdate = true;
  gantryFrame.add(shadeInst, bulbInst);

  const lampSpots: Vector3[] = [
    siteToWorld(site, CLAMSHELL_POS.x + 0.2, 3.3, CLAMSHELL_POS.z + 1.0),
    siteToWorld(site, 1.2, 5.2, 0.4),
    siteToWorld(site, 4.2, 3.4, 1.6),
  ];
  const steamSpots: Vector3[] = [
    siteToWorld(site, CLAMSHELL_POS.x, 1.32, CLAMSHELL_POS.z),
    siteToWorld(site, CLAMSHELL_POS.x - 0.95, 1.58, CLAMSHELL_POS.z + 0.65),
    siteToWorld(site, 1.2, 5.4, -5.2),
  ];

  let boundActivity = 0.25;
  let lastTagSignature = "";

  const applyPose = (time: number, still: boolean, activity: number): void => {
    const forgePower = Math.max(0.2, Math.min(1, Math.max(boundActivity, activity)));
    const shaderTime = still ? 0 : time;
    moltenPoolMat.uniforms.uTime.value = shaderTime;
    moltenPoolMat.uniforms.uIntensity.value = 0.85 + 0.22 * forgePower;

    let craneS = CRANE_PIT_S;
    let hoistLift = 0;
    let heat = 0.78;
    if (!still) {
      const cycle = ((time * HOIST_CYCLE_FREQ) % 1 + 1) % 1;
      if (cycle < 0.28) {
        hoistLift = -0.22 * (1 - smoothstep(0.0, 0.28, cycle));
        heat = 0.84;
      } else if (cycle < 0.62) {
        const u = smoothstep(0.28, 0.62, cycle);
        craneS = CRANE_PIT_S + (CRANE_CONVEYOR_S - CRANE_PIT_S) * u;
        heat = 0.84 - 0.46 * u;
      } else if (cycle < 0.78) {
        const dip = Math.sin(smoothstep(0.62, 0.78, cycle) * Math.PI);
        craneS = CRANE_CONVEYOR_S;
        hoistLift = -0.24 * dip;
        heat = 0.38 - 0.08 * dip;
      } else {
        const u = smoothstep(0.78, 1.0, cycle);
        craneS = CRANE_CONVEYOR_S + (CRANE_PIT_S - CRANE_CONVEYOR_S) * u;
        hoistLift = -0.22 * u;
        heat = 0.32 + 0.52 * u;
      }
    }

    trolleyGroup.position.x = craneS;
    bracePivot.position.y = BRACE_BASE_Y + hoistLift;
    hoistStem.position.y = 4.12 + hoistLift * 0.5;
    moltenEdgeMat.uniforms.uTime.value = shaderTime;
    moltenEdgeMat.uniforms.uHeat.value = Math.min(1, heat * (0.94 + 0.14 * forgePower));

    const overPit = still ? 1 : 1 - smoothstep(0.15, 1.15, Math.abs(craneS - CRANE_PIT_S));
    dripGroup.scale.set(1, Math.max(0.01, overPit), 1);
    dripGroup.visible = overPit > 0.02;
    moltenDripMat.emissiveIntensity = 1.25 + heat * 0.65;

    const rimIntensity = 0.82 + heat * (0.68 + 0.25 * forgePower);
    for (const mat of braceHotMats) mat.emissiveIntensity = rimIntensity;

    for (let i = 0; i < glidingTokens.length; i += 1) {
      const baseU = i / Math.max(1, glidingTokens.length);
      const u = still ? baseU : (baseU + time * TOKEN_TRAVEL_SPEED) % 1;
      glidingTokens[i].position.x = 3.65 + u * 1.42;
    }
  };

  for (const item of pickables) tagPickable(item, null);
  if (tagCanvas && tagTexture) {
    paintBrassOrderTag(tagCanvas, null, 0, (key) => key);
    tagTexture.needsUpdate = true;
  }
  applyPose(0, true, 0.25);

  const bindOrders = (
    orders: readonly FactoryOrder[],
    _routings: readonly OrderWorkshopRouting[],
    say: Say,
  ): void => {
    const lead = orders.find((o) => o.state === "working") ?? orders[0] ?? null;
    for (const item of pickables) tagPickable(item, lead ? lead.session_id : null);
    const working = orders.filter((o) => o.state === "working").length;
    boundActivity = orders.length === 0 ? 0.2 : Math.min(1, 0.35 + working * 0.35 + orders.length * 0.12);

    const sig = lead ? `${lead.session_id}|${lead.revisions}|${lead.files}|${orders.length}` : "idle";
    if (sig !== lastTagSignature && tagCanvas && tagTexture) {
      lastTagSignature = sig;
      paintBrassOrderTag(tagCanvas, lead, orders.length, say);
      tagTexture.needsUpdate = true;
    }
  };

  const update = (ctx: WorkshopUpdateContext): void => { applyPose(ctx.time, ctx.still, ctx.activity); };

  const dispose = (): void => {
    conveyorWorkSpot.dispose();
    conveyorFillLight.dispose();
    dripStrands.dispose();
    webInst.dispose();
    flangeInst.dispose();
    footInst.dispose();
    collarInst.dispose();
    armInst.dispose();
    extFrameInst.dispose();
    extLegInst.dispose();
    extRollers.dispose();
    shadeInst.dispose();
    bulbInst.dispose();
    for (const tex of ownedTexs) tex.dispose();
    for (const mat of ownedMats) mat.dispose();
    for (const geo of ownedGeos) geo.dispose();
  };

  return { id: "w01", group, lampSpots, pickables, steamSpots, bindOrders, update, dispose };
}
