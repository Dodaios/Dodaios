import {
  BoxGeometry, Color, CylinderGeometry, Group, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial,
  MeshStandardMaterial, Object3D, PointLight, SphereGeometry, TorusGeometry, Vector3,
  type Material,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { CheckGateState, CheckKind, OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import type { GlbKit } from "../world/glbKit";
import { TRUNK_ANGLES_DEG, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";
import { createWorkshopTracker } from "./workshopHelpers";

/**
 * Workshop 10 — Final Assembly Hub (10-Endmontage.png).
 *
 * Central rotary convergence hub at `(0, 0, 0)`, crystal-clear riveted brass-and-glass
 * Final Product Containment Cube with 4 hero deliverables inside, 3 articulated bronze
 * convergence gantry cranes, 4 staged docking-apron rail carts, 5-channel QA
 * Verification Gate Arch (`OrderCheck`), South Overlook Human-Approval Overseer
 * Console with pulsing caged-dome amber beacon, and internal brass/emerald delivery ring.
 */

export interface W10FinalAssemblyModule extends WorkshopModule {
  getQaState(): Record<CheckKind, CheckGateState>;
  hasPendingApproval(): boolean;
}

const DEG_TO_RAD = Math.PI / 180;
const CUBE_BASE_Y = 0.35;
const CRANE_RADIUS = 9.8;
const CRANE_SCALE = 0.62;
// Positioned cleanly between the 4 radial trunks [45, 135, 225, 315]; Crane 0 hoists diorama on right
const CRANE_ANGLES_DEG: readonly [number, number, number] = [335, 105, 200];
const CONSOLE_POS = new Vector3(0, 0, 14.6);
const APRON_CART_RADIUS = 13.0;
const APRON_RAIL_Y = 0.22;
const RING_MIN_Y = 0.88;
const RING_MAX_Y = 4.35;
const RING_STILL_Y = 1.15;

const QA_CHANNELS: readonly CheckKind[] = ["test", "types", "lint", "build", "gate"];
const QA_LANTERN_XS: readonly number[] = [-1.38, -0.69, 0.0, 0.69, 1.38];
const QA_LANTERN_Y = 3.76;
const QA_LANTERN_Z = -0.48;

const QA_PRIORITY: Readonly<Record<CheckGateState, number>> = {
  none: 0,
  pass: 1,
  stale: 2,
  fail: 3,
};

function mergeCheckState(current: CheckGateState, next: CheckGateState): CheckGateState {
  return QA_PRIORITY[next] > QA_PRIORITY[current] ? next : current;
}

function emptyQaState(): Record<CheckKind, CheckGateState> {
  return { test: "none", types: "none", lint: "none", build: "none", gate: "none" };
}

function tagPickable(root: Object3D, role: string, action?: string): void {
  root.userData.workshopId = "w10";
  root.userData.role = role;
  if (action) root.userData.action = action;
  root.traverse((node) => {
    node.userData.workshopId = "w10";
    if (action) node.userData.action = action;
  });
}

function createCurlyBracePair(kit: GlbKit, scale: number): Group {
  const pair = new Group();
  pair.name = "w10_curly_brace_pair";
  const left = kit.clone("w01_curly_brace");
  left.position.set(-0.56 * scale, 0, 0);
  left.scale.setScalar(scale);
  const right = kit.clone("w01_curly_brace");
  right.position.set(0.56 * scale, 0, 0);
  right.rotation.y = Math.PI;
  right.scale.setScalar(scale);
  pair.add(left, right);
  return pair;
}

/** Clones & tones down high-emissive or foggy glass materials on W10 hero GLBs cleanly. */
function tuneHubMaterials(
  root: Object3D,
  trackMat: <T extends Material>(mat: T) => T,
  clearGlass = false,
): void {
  root.traverse((node) => {
    if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
    const name = node.material.name;
    if (clearGlass && name === "M_CoverGlass") {
      const glass = node.material.clone();
      glass.opacity = 0.13;
      glass.roughness = 0.05;
      glass.transparent = true;
      glass.depthWrite = false;
      glass.envMapIntensity = 1.15;
      node.material = glass;
      node.renderOrder = 5;
      trackMat(glass);
    } else if (name === "M_AmberGlow") {
      const amber = node.material.clone();
      amber.emissiveIntensity = 0.92;
      node.material = amber;
      trackMat(amber);
    } else if (name === "M_TealGlow") {
      const teal = node.material.clone();
      teal.emissiveIntensity = 0.82;
      node.material = teal;
      trackMat(teal);
    }
  });
}

/** Brightens a showcase deliverable inside W10's glass containment cube with warm rim lift. */
function brightenInteriorDeliverable(
  root: Object3D,
  trackMat: <T extends Material>(mat: T) => T,
  rimEmissiveHex: string,
  rimEmissiveIntensity: number,
  envBoost: number,
): void {
  root.traverse((node) => {
    if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
    const cloned = trackMat(node.material.clone());
    const name = cloned.name;
    cloned.envMapIntensity = envBoost;
    if (name === "M_TealGlow") {
      cloned.color.set("#52f6e8");
      cloned.emissive.set("#28dfd0");
      cloned.emissiveIntensity = 1.28;
    } else if (name === "M_EmeraldGlass") {
      cloned.emissive.set("#26d8ca");
      cloned.emissiveIntensity = 0.78;
      cloned.opacity = Math.max(cloned.opacity, 0.56);
    } else if (name === "M_MoltenEdge") {
      cloned.emissiveIntensity = 1.98;
    } else if (name === "M_AmberGlow") {
      cloned.emissiveIntensity = 1.25;
    } else {
      cloned.emissive = new Color(rimEmissiveHex);
      cloned.emissiveIntensity = rimEmissiveIntensity;
    }
    node.material = cloned;
  });
}

export function buildW10FinalAssembly(
  kit: GlbKit,
  site: WorkshopSite,
  detail: 0 | 1 | 2,
): W10FinalAssemblyModule {
  const {
    group,
    trackGeo,
    trackMat,
    trackInstanced: trackInst,
    disposeAll,
  } = createWorkshopTracker(site, "workshop_w10_final_assembly");
  const tmpMat = new Matrix4();

  const ironMat = trackMat(
    new MeshStandardMaterial({ color: "#1d2128", metalness: 0.8, roughness: 0.56, envMapIntensity: 1.1 }),
  );
  const brassMat = trackMat(
    new MeshStandardMaterial({ color: "#b6863a", metalness: 0.88, roughness: 0.34, envMapIntensity: 1.25 }),
  );
  const steelCableMat = trackMat(
    new MeshStandardMaterial({ color: "#5e6670", metalness: 0.88, roughness: 0.3, envMapIntensity: 1.2 }),
  );
  const deliveryRingGlowMat = trackMat(
    new MeshStandardMaterial({
      color: "#38d8c8",
      emissive: new Color("#1eb0a2"),
      emissiveIntensity: 0.72,
      metalness: 0.15,
      roughness: 0.16,
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
    }),
  );
  const approvalBulbMat = trackMat(new MeshBasicMaterial({ color: "#e89828", toneMapped: true }));
  const approvalHaloMat = trackMat(
    new MeshBasicMaterial({
      color: "#ffb444",
      transparent: true,
      opacity: 0.28,
      depthWrite: false,
      toneMapped: true,
    }),
  );

  // 1. Colossal Central Rotary Convergence Hub (R = 13 m) + Cube Corner Mounting Pads
  const rotaryHub = kit.clone("w10_rotary_hub");
  rotaryHub.name = "w10_rotary_hub_hero";
  tuneHubMaterials(rotaryHub, trackMat, false);
  tagPickable(rotaryHub, "rotary_hub");
  group.add(rotaryHub);

  const cubePads = trackInst(new InstancedMesh(trackGeo(new BoxGeometry(0.96, 0.38, 0.96)), ironMat, 4));
  cubePads.name = "w10_cube_corner_pads";
  let padIdx = 0;
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      cubePads.setMatrixAt(padIdx, tmpMat.makeTranslation(sx * 3.02, 0.16, sz * 3.02));
      padIdx += 1;
    }
  }
  cubePads.instanceMatrix.needsUpdate = true;
  group.add(cubePads);

  // 2. Crystal-Clear Brass-and-Glass Containment Cube + 4 Iconic Interior Deliverables
  const productCube = kit.clone("w10_product_cube");
  productCube.name = "w10_product_cube_hero";
  productCube.position.set(0, CUBE_BASE_Y, 0);
  tuneHubMaterials(productCube, trackMat, true);
  tagPickable(productCube, "product_cube");
  group.add(productCube);

  const interiorGroup = new Group();
  interiorGroup.name = "w10_cube_interior_deliverables";
  interiorGroup.position.set(0, CUBE_BASE_Y, 0);
  group.add(interiorGroup);

  // Pedestals arranged Left (+Z/-X), Center, Right (-Z/+X) so all 4 deliverables shine from BOTH w10 & catwalk_hub
  const pedSpecs: readonly [number, number, number, number][] = [
    [-1.08, 0.68, 1.26, Math.PI * 0.28],
    [0.28, 0.64, 0.08, Math.PI * 0.34],
    [0.82, 0.68, -1.36, Math.PI * 0.36],
  ];
  const interiorPedestals = trackInst(new InstancedMesh(trackGeo(new BoxGeometry(1.18, 0.34, 1.54)), ironMat, 3));
  const interiorTrims = trackInst(new InstancedMesh(trackGeo(new BoxGeometry(1.24, 0.08, 1.60)), brassMat, 3));
  for (let i = 0; i < pedSpecs.length; i += 1) {
    const [px, py, pz, ry] = pedSpecs[i];
    interiorPedestals.setMatrixAt(i, tmpMat.makeRotationY(ry).setPosition(px, py, pz));
    interiorTrims.setMatrixAt(i, tmpMat.makeRotationY(ry).setPosition(px, py + 0.21, pz));
  }
  interiorPedestals.instanceMatrix.needsUpdate = true;
  interiorTrims.instanceMatrix.needsUpdate = true;
  interiorGroup.add(interiorPedestals, interiorTrims);

  // Left pedestal: gleaming sculpted cast-iron `{}` curly brace pair (+12% fuller)
  const interiorBraces = createCurlyBracePair(kit, 0.88);
  interiorBraces.position.set(-1.08, 0.93, 1.26);
  interiorBraces.rotation.y = Math.PI * 0.28;
  brightenInteriorDeliverable(interiorBraces, trackMat, "#4c5666", 0.36, 1.52);
  interiorGroup.add(interiorBraces);

  // Center pedestal: luminous emerald-teal beveled UI panel (+12% fuller)
  const interiorUiPanel = kit.clone("w03_teal_ui_panel");
  interiorUiPanel.name = "w10_interior_ui_panel";
  interiorUiPanel.position.set(0.28, 0.89, 0.08);
  interiorUiPanel.rotation.y = Math.PI * 0.34;
  interiorUiPanel.scale.setScalar(1.10);
  brightenInteriorDeliverable(interiorUiPanel, trackMat, "#2c464a", 0.26, 1.42);
  interiorGroup.add(interiorUiPanel);

  // Right pedestal: gleaming sculpted 3D copper audio waveform (+12% fuller)
  const interiorWaveform = kit.clone("w05_copper_waveform");
  interiorWaveform.name = "w10_interior_copper_waveform";
  interiorWaveform.position.set(0.82, 0.93, -1.36);
  interiorWaveform.rotation.y = Math.PI * 0.36;
  interiorWaveform.scale.set(0.38, 0.81, 0.62);
  brightenInteriorDeliverable(interiorWaveform, trackMat, "#b2521e", 0.38, 1.55);
  interiorGroup.add(interiorWaveform);

  // Upper-right hoist bay: miniature pine/waterfall `w09_terrain_chunk` (+12% fuller) suspended on taut cables
  const interiorHoistSlot = new Group();
  interiorHoistSlot.name = "w10_interior_diorama_hoist";
  interiorHoistSlot.position.set(0.96, 2.86, -0.96);
  const interiorDioramaChunk = kit.clone("w09_terrain_chunk");
  interiorDioramaChunk.scale.setScalar(0.61);
  brightenInteriorDeliverable(interiorDioramaChunk, trackMat, "#34442a", 0.34, 1.38);
  const slotCables = trackInst(new InstancedMesh(trackGeo(new CylinderGeometry(0.018, 0.018, 2.25, 6)), steelCableMat, 4));
  let scIdx = 0;
  for (const cx of [-0.54, 0.54]) {
    for (const cz of [-0.54, 0.54]) {
      slotCables.setMatrixAt(scIdx, tmpMat.makeTranslation(cx, 1.44, cz));
      scIdx += 1;
    }
  }
  slotCables.instanceMatrix.needsUpdate = true;
  interiorHoistSlot.add(interiorDioramaChunk, slotCables);
  interiorGroup.add(interiorHoistSlot);

  // Warm interior rim light bathing all 4 deliverables inside the glass containment cube
  const cubeInteriorRimLight = new PointLight("#ffb85c", 11.5, 9.5, 1.65);
  cubeInteriorRimLight.position.set(-1.25, 3.65, -0.65);
  interiorGroup.add(cubeInteriorRimLight);

  // Sleek internal warm brass & emerald-teal delivery energy ring (STRICTLY inside the cube frame)
  const deliveryRingGroup = new Group();
  deliveryRingGroup.name = "w10_delivery_energy_ring";
  deliveryRingGroup.position.set(0, RING_STILL_Y, 0);
  deliveryRingGroup.visible = false;
  const ringCollarGeo = trackGeo(new TorusGeometry(1.74, 0.042, 10, 48));
  ringCollarGeo.rotateX(Math.PI * 0.5);
  const ringHaloGeo = trackGeo(new TorusGeometry(1.62, 0.026, 8, 48));
  ringHaloGeo.rotateX(Math.PI * 0.5);
  const ringHaloMesh = new Mesh(ringHaloGeo, deliveryRingGlowMat);
  ringHaloMesh.renderOrder = 6;
  deliveryRingGroup.add(new Mesh(ringCollarGeo, brassMat), ringHaloMesh);
  interiorGroup.add(deliveryRingGroup);

  // 3. 3 Articulated Heavy Bronze Convergence Gantry Cranes (clear of all 4 radial docking trunks)
  interface CraneRig {
    pivot: Group;
    baseYaw: number;
    phaseOffset: number;
    sweepAmp: number;
  }
  const craneRigs: CraneRig[] = [];
  for (let i = 0; i < CRANE_ANGLES_DEG.length; i += 1) {
    const angleRad = CRANE_ANGLES_DEG[i] * DEG_TO_RAD;
    const pivot = new Group();
    pivot.name = `w10_convergence_crane_${i}`;
    pivot.position.set(Math.cos(angleRad) * CRANE_RADIUS, 0, Math.sin(angleRad) * CRANE_RADIUS);
    const restOffset = i === 0 ? -0.14 : i === 1 ? 0.22 : -0.18;
    const baseYaw = Math.PI - angleRad + restOffset;
    pivot.rotation.y = baseYaw;

    const craneMesh = kit.clone("w10_hub_crane");
    craneMesh.scale.setScalar(CRANE_SCALE);
    pivot.add(craneMesh);

    const clampX = 8.95 * CRANE_SCALE;
    const clampY = 1.98 * CRANE_SCALE;
    if (i === 0) {
      // Hero right-side crane hoisting miniature pine/waterfall terrain chunk into the glass cube (+12% fuller)
      const grippedDiorama = kit.clone("w09_terrain_chunk");
      grippedDiorama.position.set(clampX, clampY + 0.15, 0);
      grippedDiorama.scale.setScalar(0.70);
      brightenInteriorDeliverable(grippedDiorama, trackMat, "#34442a", 0.30, 1.35);
      pivot.add(grippedDiorama);
    } else if (i === 1) {
      const grippedPanel = kit.clone("w03_teal_ui_panel");
      grippedPanel.position.set(clampX, clampY, 0);
      grippedPanel.rotation.y = Math.PI * 0.5;
      grippedPanel.scale.setScalar(0.56);
      pivot.add(grippedPanel);
    } else {
      const grippedBrace = createCurlyBracePair(kit, 0.48);
      grippedBrace.position.set(clampX, clampY, 0);
      grippedBrace.rotation.y = Math.PI * 0.5;
      pivot.add(grippedBrace);
    }

    tagPickable(pivot, `crane_${i}`);
    group.add(pivot);
    craneRigs.push({ pivot, baseYaw, phaseOffset: i * 2.094, sweepAmp: 0.2 });
  }

  // 4. 4 Immediate Docking-Apron Showcase Carts (45={}, 135=UI, 225=Diorama, 315=Waveform)
  interface ApronCart {
    root: Group;
    dirX: number;
    dirZ: number;
    phaseOffset: number;
  }
  const apronCarts: ApronCart[] = [];
  for (let i = 0; i < TRUNK_ANGLES_DEG.length; i += 1) {
    const angleRad = TRUNK_ANGLES_DEG[i] * DEG_TO_RAD;
    const dirX = Math.cos(angleRad);
    const dirZ = Math.sin(angleRad);
    const cart = new Group();
    cart.name = `w10_apron_showcase_cart_${i}`;
    cart.position.set(dirX * APRON_CART_RADIUS, APRON_RAIL_Y, dirZ * APRON_CART_RADIUS);
    cart.rotation.y = -angleRad;

    const sled = kit.clone("rail_sled");
    sled.scale.set(0.84, 0.84, 0.88);
    cart.add(sled);

    const bedY = 0.92;
    if (i === 0) {
      // Front-left apron (45 deg): crisp sculpted cast-iron `{}` curly brace pair
      const payload = createCurlyBracePair(kit, 0.74);
      payload.position.set(0, bedY, 0);
      payload.rotation.y = Math.PI * 0.5;
      cart.add(payload);
    } else if (i === 1) {
      // Rear-left apron (135 deg): glowing emerald-teal beveled UI panel
      const payload = kit.clone("w03_teal_ui_panel");
      payload.position.set(0, bedY, 0);
      payload.rotation.y = Math.PI * 0.5;
      payload.scale.setScalar(0.94);
      cart.add(payload);
    } else if (i === 2) {
      // Rear-right apron (225 deg): miniature pine-forest & waterfall diorama chunk
      const payload = kit.clone("w09_terrain_chunk");
      payload.position.set(0, bedY, 0);
      payload.scale.setScalar(0.78);
      cart.add(payload);
    } else {
      // Front-right apron (315 deg): sculpted 3D copper audio waveform
      const payload = kit.clone("w05_copper_waveform");
      payload.position.set(0, bedY, 0);
      payload.scale.set(0.38, 0.64, 0.52);
      cart.add(payload);
    }
    group.add(cart);
    apronCarts.push({ root: cart, dirX, dirZ, phaseOffset: i * 1.57 });
  }

  // 5. South Overlook Human-Approval Overseer Console & 5-Channel QA Verification Gate Arch
  const consoleRoot = new Group();
  consoleRoot.name = "w10_approval_overseer_console";
  consoleRoot.position.copy(CONSOLE_POS);
  group.add(consoleRoot);

  // Non-coplanar South Overlook plinth (top at y = -0.06) + brass coping deck (top at y = 0.0)
  const overlookPlinth = new Mesh(trackGeo(new BoxGeometry(5.2, 0.46, 3.6)), ironMat);
  overlookPlinth.position.set(0, -0.29, -0.2);
  const overlookRim = new Mesh(trackGeo(new BoxGeometry(5.36, 0.08, 3.74)), brassMat);
  overlookRim.position.set(0, -0.04, -0.2);
  const consoleModel = kit.clone("w10_overseer_console");
  tuneHubMaterials(consoleModel, trackMat, false);
  consoleRoot.add(overlookPlinth, overlookRim, consoleModel);

  const qaMaterials: Record<CheckKind, MeshBasicMaterial> = {
    test: trackMat(new MeshBasicMaterial({ color: "#4a381e", toneMapped: true })),
    types: trackMat(new MeshBasicMaterial({ color: "#4a381e", toneMapped: true })),
    lint: trackMat(new MeshBasicMaterial({ color: "#4a381e", toneMapped: true })),
    build: trackMat(new MeshBasicMaterial({ color: "#4a381e", toneMapped: true })),
    gate: trackMat(new MeshBasicMaterial({ color: "#4a381e", toneMapped: true })),
  };
  const qaLanternGeo = trackGeo(new BoxGeometry(0.32, 0.32, 0.86));
  const qaLanternWorldSpots = {} as Record<CheckKind, Vector3>;
  for (let i = 0; i < QA_CHANNELS.length; i += 1) {
    const channel = QA_CHANNELS[i];
    const lx = QA_LANTERN_XS[i];
    const lantern = new Mesh(qaLanternGeo, qaMaterials[channel]);
    lantern.name = `w10_qa_lantern_${channel}`;
    lantern.position.set(lx, QA_LANTERN_Y, QA_LANTERN_Z);
    consoleRoot.add(lantern);
    qaLanternWorldSpots[channel] = new Vector3(
      site.x + CONSOLE_POS.x + lx,
      site.y + CONSOLE_POS.y + QA_LANTERN_Y,
      site.z + CONSOLE_POS.z + QA_LANTERN_Z,
    );
  }

  // Tasteful pulsing amber beacon bulb housed neatly inside the console's caged glass dome (radius <= 0.14 m)
  const approvalBeaconRig = new Group();
  approvalBeaconRig.name = "w10_approval_beacon_bulb";
  approvalBeaconRig.position.set(0, 1.78, -0.3);
  const beaconCoreBulb = new Mesh(trackGeo(new SphereGeometry(0.088, 12, 10)), approvalBulbMat);
  const beaconHaloShell = new Mesh(trackGeo(new SphereGeometry(0.14, 14, 12)), approvalHaloMat);
  beaconHaloShell.renderOrder = 6;
  beaconHaloShell.visible = false;
  approvalBeaconRig.add(beaconCoreBulb, beaconHaloShell);
  consoleRoot.add(approvalBeaconRig);
  tagPickable(consoleRoot, "approval_console", "approval");

  // 6. Slim Vertical Delivery Hoist Cables anchored cleanly to the top corners of w10_product_cube
  const hoistCables = trackInst(new InstancedMesh(trackGeo(new CylinderGeometry(0.028, 0.028, 18.0, 8)), steelCableMat, 4));
  hoistCables.name = "w10_delivery_hoist_cables";
  let hcIdx = 0;
  for (const cx of [-2.05, 2.05]) {
    for (const cz of [-2.05, 2.05]) {
      hoistCables.setMatrixAt(hcIdx, tmpMat.makeTranslation(cx, 15.0, cz));
      hcIdx += 1;
    }
  }
  hoistCables.instanceMatrix.needsUpdate = true;
  group.add(hoistCables);

  // 7. World-Space Lamp, Spark & Steam Anchors (upper front-right cube showcase key + perimeter rim)
  const lampSpots: Vector3[] = [
    new Vector3(site.x + 1.5, site.y + 4.4, site.z + 1.4),
    new Vector3(site.x - 7.5, site.y + 5.6, site.z - 7.5),
  ];
  const baseWeldSparkSpot = new Vector3(site.x - 5.4, site.y + 8.6, site.z + 6.4);
  const sparkSpots: Vector3[] = detail >= 1 ? [baseWeldSparkSpot] : [];
  const steamSpots: Vector3[] = [
    new Vector3(site.x + 11.2, site.y - 1.2, site.z - 6.4),
    new Vector3(site.x - 10.8, site.y - 1.2, site.z + 7.2),
  ];
  const pickables: Object3D[] = [consoleRoot, productCube, rotaryHub, ...craneRigs.map((r) => r.pivot)];

  let qaState: Record<CheckKind, CheckGateState> = emptyQaState();
  let pendingApproval = false;
  let hasDelivered = false;

  function applyQaMaterial(channel: CheckKind, state: CheckGateState, pulse: number): void {
    const mat = qaMaterials[channel];
    if (state === "pass") mat.color.set("#28d884");
    else if (state === "fail") mat.color.set("#e8343c").multiplyScalar(pulse);
    else if (state === "stale") mat.color.set("#e49c24");
    else mat.color.set("#4a381e");
  }

  function refreshSparkSpots(): void {
    sparkSpots.length = 0;
    if (detail >= 1) sparkSpots.push(baseWeldSparkSpot);
    for (const channel of QA_CHANNELS) {
      if (qaState[channel] === "fail") sparkSpots.push(qaLanternWorldSpots[channel]);
    }
  }

  function bindOrders(
    orders: readonly FactoryOrder[],
    routings: readonly OrderWorkshopRouting[],
    _say: Say,
  ): void {
    const nextQa = emptyQaState();
    let anyApproval = false;
    let anyDelivered = false;

    for (const routing of routings) {
      for (const channel of QA_CHANNELS) {
        nextQa[channel] = mergeCheckState(nextQa[channel], routing.checkStates[channel]);
      }
      if (routing.needsApproval) anyApproval = true;
      if (routing.delivered) anyDelivered = true;
    }

    for (const order of orders) {
      if (order.state === "question" || order.question !== null) anyApproval = true;
      if (order.state === "delivered") anyDelivered = true;
      if (order.check) {
        const current = order.check.current ?? order.check.revision >= order.revisions;
        const derived: CheckGateState = !current
          ? "stale"
          : order.check.passed === true
            ? "pass"
            : order.check.passed === false
              ? "fail"
              : "stale";
        nextQa[order.check.kind] = mergeCheckState(nextQa[order.check.kind], derived);
      }
    }

    qaState = nextQa;
    pendingApproval = anyApproval;
    hasDelivered = anyDelivered;

    const approvalOrder = orders.find((o) => o.state === "question" || o.question !== null) ?? orders[0] ?? null;
    consoleRoot.userData.orderSessionId = approvalOrder?.session_id ?? null;
    productCube.userData.orderSessionId = orders[0]?.session_id ?? null;

    for (const channel of QA_CHANNELS) applyQaMaterial(channel, qaState[channel], 1.12);
    beaconHaloShell.visible = pendingApproval;
    deliveryRingGroup.visible = hasDelivered;
    refreshSparkSpots();
  }

  function update(ctx: WorkshopUpdateContext): void {
    const t = ctx.still ? 0 : ctx.time;
    const speed = 0.65 + Math.max(0, Math.min(1, ctx.activity)) * 0.85;

    for (const rig of craneRigs) {
      const slew = ctx.still ? 0 : Math.sin(t * 0.42 * speed + rig.phaseOffset) * rig.sweepAmp;
      rig.pivot.rotation.y = rig.baseYaw + slew;
    }

    interiorHoistSlot.position.y = ctx.still ? 2.86 : 2.86 + Math.sin(t * 0.7 * speed) * 0.28;

    for (const cart of apronCarts) {
      const r = APRON_CART_RADIUS + (ctx.still ? 0 : Math.sin(t * 0.35 * speed + cart.phaseOffset) * 0.36);
      cart.root.position.set(cart.dirX * r, APRON_RAIL_Y, cart.dirZ * r);
    }

    const failPulse = ctx.still ? 1.12 : 0.92 + 0.24 * (0.5 + 0.5 * Math.sin(t * 4.2));
    for (const channel of QA_CHANNELS) {
      if (qaState[channel] === "fail") applyQaMaterial(channel, "fail", failPulse);
    }

    if (pendingApproval) {
      const wave = ctx.still ? 0.65 : 0.5 + 0.5 * Math.sin(t * 4.0);
      approvalBulbMat.color.set("#ffae32").multiplyScalar(0.88 + 0.26 * wave);
      approvalHaloMat.opacity = 0.18 + 0.2 * wave;
      beaconHaloShell.scale.setScalar(0.92 + 0.08 * wave);
      beaconHaloShell.visible = true;
    } else {
      approvalBulbMat.color.set("#9e6c24");
      beaconHaloShell.visible = false;
    }

    if (hasDelivered) {
      deliveryRingGroup.visible = true;
      if (ctx.still) {
        deliveryRingGroup.position.y = RING_STILL_Y;
        deliveryRingGroup.rotation.y = 0;
        deliveryRingGlowMat.opacity = 0.38;
      } else {
        const u = 0.5 - 0.5 * Math.cos(t * 0.55);
        deliveryRingGroup.position.y = RING_MIN_Y + u * (RING_MAX_Y - RING_MIN_Y);
        deliveryRingGroup.rotation.y = t * 0.38;
        deliveryRingGlowMat.opacity = 0.28 + 0.18 * Math.sin(u * Math.PI);
      }
    } else {
      deliveryRingGroup.visible = false;
    }
  }

  function dispose(): void {
    disposeAll();
  }

  return {
    id: "w10",
    group,
    lampSpots,
    pickables,
    sparkSpots,
    steamSpots,
    bindOrders,
    update,
    dispose,
    getQaState: () => ({ ...qaState }),
    hasPendingApproval: () => pendingApproval,
  };
}
