import {
  BoxGeometry,
  CylinderGeometry,
  Group,
  InstancedMesh,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Object3D,
  Quaternion,
  ShaderMaterial,
  Vector3,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { createWaterfallShaderMaterial } from "../shaders/industrialShaders";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";
import { createWorkshopTracker } from "./workshopHelpers";

/**
 * Workshop 09 — Game World Works (09-Spielwelt.png).
 *
 * Composes the armored stone-bridge, waterfall & brass-observatory miniature
 * diorama on an elevated iron rail viaduct, an overhead gantry + 4-prong heavy
 * brass claw crane hoisting an interlocking terrain chunk into the open square
 * socket bay, and a completed 0.58x diorama gliding downstream toward W10.
 */

const DIORAMA_POS = new Vector3(-0.5, 0.5, 0.4);
const SOCKET_LOCAL = new Vector3(1.78, 1.15, 1.78);
const SOCKET_DECK_X = DIORAMA_POS.x + SOCKET_LOCAL.x;
const SOCKET_DECK_Z = DIORAMA_POS.z + SOCKET_LOCAL.z;
const CHUNK_SEATED_Y = DIORAMA_POS.y + SOCKET_LOCAL.y + 0.01;
const CHUNK_HOVER_OFFSET = 0.82;
const CLAW_SCALE = 1.15;
const CLAW_Y_ABOVE_CHUNK = 0.78;
const CLAW_TROLLEY_LOCAL_Y = 4.28 * CLAW_SCALE;
const GANTRY_BEAM_Y = 8.45;
const REAR_STANCHION_Z = -4.75; // Strictly far rear (z < -4.5), 100% clear of diorama sightline
const HOIST_ANCHOR_Y = GANTRY_BEAM_Y + 0.25;
const RAIL_TOP_Y = 0.5;
const VIADUCT_RAIL_LOCAL_Y = 1.46;
const CARRIER_START_X = 5.4;
const CARRIER_TRAVEL_X = 1.8;

function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0)));
  return t * t * (3 - 2 * t);
}

/** Deterministic hoist wave: 1 = hovering open (still frame 0), 0 = seated in socket. */
function hoistLiftFactor(phase: number): number {
  const p = ((phase % 1) + 1) % 1;
  if (p < 0.22) return 1.0;
  if (p < 0.48) return 1.0 - smoothstep(0.22, 0.48, p);
  if (p < 0.68) return 0.0;
  if (p < 0.92) return smoothstep(0.68, 0.92, p);
  return 1.0;
}

function tagPickable(root: Object3D, workshopId: "w09", role: string): void {
  root.userData.workshopId = workshopId;
  root.userData.role = role;
  root.traverse((node) => {
    node.userData.workshopId = workshopId;
  });
}

function upgradeWaterfallMeshes(root: Object3D, waterfallMat: ShaderMaterial): void {
  root.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    const materials = Array.isArray(node.material) ? node.material : [node.material];
    const hasWaterfall = materials.some((mat) => mat.name === "M_WaterfallTeal");
    if (!hasWaterfall) return;
    if (Array.isArray(node.material)) {
      node.material = node.material.map((mat) => (mat.name === "M_WaterfallTeal" ? waterfallMat : mat));
    } else {
      node.material = waterfallMat;
    }
    node.renderOrder = 3;
  });
}

function makeTransform(pos: Vector3, rotY = 0, scale = 1): Matrix4 {
  const q = new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), rotY);
  return new Matrix4().compose(pos, q, new Vector3(scale, scale, scale));
}

export function buildW09GameWorld(
  kit: GlbKit,
  site: WorkshopSite,
  detail: 0 | 1 | 2,
): WorkshopModule {
  const {
    group,
    trackGeo,
    trackMat,
    trackInstanced: trackInst,
    disposeAll,
  } = createWorkshopTracker(site, "workshop_w09_game_world");

  // Shared local structural materials (rich matte oiled iron & patinated brass, zero glare)
  const ironMat = trackMat(
    new MeshStandardMaterial({ color: "#1c2027", metalness: 0.8, roughness: 0.58, envMapIntensity: 1.1 }),
  );
  const brassMat = trackMat(
    new MeshStandardMaterial({ color: "#b28238", metalness: 0.86, roughness: 0.36, envMapIntensity: 1.2 }),
  );
  const steelMat = trackMat(
    new MeshStandardMaterial({ color: "#606874", metalness: 0.9, roughness: 0.28, envMapIntensity: 1.25 }),
  );
  const beaconMat = trackMat(new MeshBasicMaterial({ color: "#d89232", toneMapped: true }));
  const trailLampMat = trackMat(new MeshBasicMaterial({ color: "#f2be52", toneMapped: true }));
  const waterfallMat = trackMat(
    createWaterfallShaderMaterial({
      flowSpeed: 0.78,
      opacity: 0.88,
      deepColor: "#09545e",
      midColor: "#149892",
      brightColor: "#46e0d4",
      foamColor: "#d6f7f4",
    }),
  );

  // 1. Elevated Iron Rail Viaduct Deck (Two spans aligned cleanly under Y = 0.5)
  const viaductY = RAIL_TOP_Y - VIADUCT_RAIL_LOCAL_Y;
  const viaductLeft = kit.clone("rail_viaduct");
  viaductLeft.name = "w09_viaduct_west";
  viaductLeft.position.set(-3.82, viaductY, DIORAMA_POS.z);
  viaductLeft.scale.set(0.755, 1.0, 1.0);
  group.add(viaductLeft);

  const viaductRight = kit.clone("rail_viaduct");
  viaductRight.name = "w09_viaduct_east";
  viaductRight.position.set(3.82, viaductY, DIORAMA_POS.z);
  viaductRight.scale.set(0.755, 1.0, 1.0);
  group.add(viaductRight);

  const couplerMesh = new Mesh(trackGeo(new BoxGeometry(0.36, 0.38, 3.68)), brassMat);
  couplerMesh.name = "w09_viaduct_coupler";
  couplerMesh.position.set(0.0, 0.26, DIORAMA_POS.z);
  group.add(couplerMesh);

  // 2. Hero Diorama Platform + Luminous Cascading Waterfall Shader
  const heroDiorama = kit.clone("w09_diorama_base");
  heroDiorama.name = "w09_hero_diorama";
  heroDiorama.position.copy(DIORAMA_POS);
  upgradeWaterfallMeshes(heroDiorama, waterfallMat);
  tagPickable(heroDiorama, "w09", "diorama_base");
  group.add(heroDiorama);

  // Tiny warm glowing streetlamp orbs along the cobblestone trail & observatory dome
  const miniLampGeo = trackGeo(new CylinderGeometry(0.052, 0.042, 0.1, 8));
  const trailLampCoords: readonly [number, number, number][] = [
    [-1.58, 2.26, 1.78],
    [-1.24, 2.38, 0.52],
    [0.76, 2.38, 0.45],
    [-0.34, 2.76, -0.96],
    [-0.82, 3.66, -1.88],
  ];
  const miniLamps = trackInst(new InstancedMesh(miniLampGeo, trailLampMat, trailLampCoords.length));
  miniLamps.name = "w09_mini_trail_lamps";
  const tmpMat = new Matrix4();
  for (let i = 0; i < trailLampCoords.length; i += 1) {
    const [lx, ly, lz] = trailLampCoords[i];
    tmpMat.makeTranslation(DIORAMA_POS.x + lx, DIORAMA_POS.y + ly, DIORAMA_POS.z + lz);
    miniLamps.setMatrixAt(i, tmpMat);
  }
  miniLamps.instanceMatrix.needsUpdate = true;
  group.add(miniLamps);

  // 3. Overhead Gantry Beam, Far-Rear Slim Flanged H-Beam Stanchions (z < -4.5) & Claw Crane
  const gantryBeam = kit.clone("gantry_beam");
  gantryBeam.name = "w09_overhead_gantry_beam";
  gantryBeam.position.set(0.0, GANTRY_BEAM_Y, SOCKET_DECK_Z);
  gantryBeam.scale.set(1.56, 0.96, 1.0);
  group.add(gantryBeam);

  // Slim dark flanged steel H-beam stanchions relocated to far rear corners (x = +-5.9, z = -4.75)
  const stanchionH = 10.2;
  const stanchionMidY = 3.75;
  const stanchionXs = [-5.9, 5.9] as const;
  const webs = trackInst(new InstancedMesh(trackGeo(new BoxGeometry(0.11, stanchionH, 0.26)), ironMat, 2));
  const flanges = trackInst(new InstancedMesh(trackGeo(new BoxGeometry(0.26, stanchionH, 0.05)), ironMat, 4));
  const collars = trackInst(new InstancedMesh(trackGeo(new BoxGeometry(0.34, 0.16, 0.34)), brassMat, 6));
  webs.name = "w09_rear_gantry_webs";
  flanges.name = "w09_rear_gantry_flanges";
  collars.name = "w09_rear_gantry_collars";

  for (let i = 0; i < stanchionXs.length; i += 1) {
    const sx = stanchionXs[i];
    webs.setMatrixAt(i, tmpMat.makeTranslation(sx, stanchionMidY, REAR_STANCHION_Z));
    flanges.setMatrixAt(i * 2, tmpMat.makeTranslation(sx, stanchionMidY, REAR_STANCHION_Z - 0.11));
    flanges.setMatrixAt(i * 2 + 1, tmpMat.makeTranslation(sx, stanchionMidY, REAR_STANCHION_Z + 0.11));
    for (let c = 0; c < 3; c += 1) {
      collars.setMatrixAt(i * 3 + c, tmpMat.makeTranslation(sx, 0.3 + c * 3.8, REAR_STANCHION_Z));
    }
  }
  webs.instanceMatrix.needsUpdate = true;
  flanges.instanceMatrix.needsUpdate = true;
  collars.instanceMatrix.needsUpdate = true;
  group.add(webs, flanges, collars);

  // High overhead cantilever outrigger rails connecting far-rear stanchions forward to gantry_beam
  const cantileverSpan = SOCKET_DECK_Z - REAR_STANCHION_Z + 0.4;
  const cantileverMidZ = (REAR_STANCHION_Z + SOCKET_DECK_Z) * 0.5;
  const cantilevers = trackInst(new InstancedMesh(trackGeo(new BoxGeometry(0.28, 0.34, cantileverSpan)), ironMat, 2));
  cantilevers.name = "w09_gantry_cantilever_arms";
  for (let i = 0; i < stanchionXs.length; i += 1) {
    cantilevers.setMatrixAt(i, tmpMat.makeTranslation(stanchionXs[i], GANTRY_BEAM_Y + 0.35, cantileverMidZ));
  }
  cantilevers.instanceMatrix.needsUpdate = true;
  const rearHeader = new Mesh(trackGeo(new BoxGeometry(12.2, 0.34, 0.28)), ironMat);
  rearHeader.position.set(0, GANTRY_BEAM_Y + 0.35, REAR_STANCHION_Z);
  group.add(cantilevers, rearHeader);

  // Unit-height telescoping machined steel hoist rods updated cleanly to match crane trolley Y
  const hoistRods = trackInst(new InstancedMesh(trackGeo(new CylinderGeometry(0.1, 0.1, 1.0, 10)), steelMat, 2));
  hoistRods.name = "w09_claw_hoist_rods";
  const updateHoistRods = (chunkY: number): void => {
    const trolleyY = chunkY + CLAW_Y_ABOVE_CHUNK + CLAW_TROLLEY_LOCAL_Y;
    const span = Math.max(0.25, HOIST_ANCHOR_Y - trolleyY);
    const midY = trolleyY + span * 0.5;
    for (let i = 0; i < 2; i += 1) {
      const ox = i === 0 ? -1.45 : 1.45;
      tmpMat.makeScale(1, span, 1).setPosition(SOCKET_DECK_X + ox, midY, SOCKET_DECK_Z);
      hoistRods.setMatrixAt(i, tmpMat);
    }
    hoistRods.instanceMatrix.needsUpdate = true;
  };
  updateHoistRods(CHUNK_SEATED_Y + CHUNK_HOVER_OFFSET);
  group.add(hoistRods);

  // Heavy brass 4-prong claw crane + gripped modular terrain chunk
  const hoistAssembly = new Group();
  hoistAssembly.name = "w09_claw_hoist_assembly";
  hoistAssembly.position.set(SOCKET_DECK_X, CHUNK_SEATED_Y + CHUNK_HOVER_OFFSET, SOCKET_DECK_Z);

  const terrainChunk = kit.clone("w09_terrain_chunk");
  terrainChunk.name = "w09_active_terrain_chunk";
  terrainChunk.position.set(0, 0, 0);
  tagPickable(terrainChunk, "w09", "terrain_chunk");
  hoistAssembly.add(terrainChunk);

  const clawCrane = kit.clone("w09_claw_crane");
  clawCrane.name = "w09_claw_crane_rig";
  clawCrane.position.set(0, CLAW_Y_ABOVE_CHUNK, 0);
  clawCrane.scale.setScalar(CLAW_SCALE);
  tagPickable(clawCrane, "w09", "claw_crane");
  hoistAssembly.add(clawCrane);
  group.add(hoistAssembly);

  // ---------------------------------------------------------------------------
  // 4. Downstream Completed Diorama Carrier (0.58x complete assembly on rail sled)
  // ---------------------------------------------------------------------------
  const carrierGroup = new Group();
  carrierGroup.name = "w09_downstream_diorama_carrier";
  carrierGroup.position.set(CARRIER_START_X, RAIL_TOP_Y, DIORAMA_POS.z);

  const carrierSled = kit.clone("rail_sled");
  carrierSled.name = "w09_downstream_sled";
  carrierSled.scale.set(0.95, 0.85, 1.05);
  carrierGroup.add(carrierSled);

  const completedDiorama = new Group();
  completedDiorama.name = "w09_completed_diorama_assembly";
  completedDiorama.position.set(0, 0.92, 0);
  completedDiorama.scale.setScalar(0.58);

  const completedBase = kit.clone("w09_diorama_base");
  upgradeWaterfallMeshes(completedBase, waterfallMat);
  completedDiorama.add(completedBase);

  const completedChunk = kit.clone("w09_terrain_chunk");
  completedChunk.position.copy(SOCKET_LOCAL);
  completedDiorama.add(completedChunk);

  carrierGroup.add(completedDiorama);
  tagPickable(carrierGroup, "w09", "completed_carrier");
  group.add(carrierGroup);

  // ---------------------------------------------------------------------------
  // 5. Elevated Rear-Left Catwalk, Steam Pipe Stack & Turquoise Insulator Stanchions
  // ---------------------------------------------------------------------------
  if (detail >= 1) {
    const rearCatwalk = kit.clone("catwalk_module");
    rearCatwalk.name = "w09_rear_catwalk";
    rearCatwalk.position.set(-4.6, 3.8, -4.4);
    rearCatwalk.rotation.y = 0.14;
    group.add(rearCatwalk);

    const pipeStack = kit.clone("steam_pipe_kit");
    pipeStack.name = "w09_rear_steam_pipes";
    pipeStack.position.set(-6.3, 0.0, -5.2);
    pipeStack.rotation.y = Math.PI * 0.25;
    group.add(pipeStack);
  }

  // Signature turquoise ceramic insulator stanchions along gantry & viaduct rims
  const insulatorMatrices: Matrix4[] = [
    makeTransform(new Vector3(-5.1, GANTRY_BEAM_Y + 2.15, SOCKET_DECK_Z), 0, 0.96),
    makeTransform(new Vector3(-2.6, GANTRY_BEAM_Y + 2.15, SOCKET_DECK_Z), 0, 0.96),
    makeTransform(new Vector3(2.8, GANTRY_BEAM_Y + 2.15, SOCKET_DECK_Z), 0, 0.96),
    makeTransform(new Vector3(5.1, GANTRY_BEAM_Y + 2.15, SOCKET_DECK_Z), 0, 0.96),
    makeTransform(new Vector3(-5.8, 0.56, DIORAMA_POS.z + 1.88), 0, 0.92),
    makeTransform(new Vector3(5.8, 0.56, DIORAMA_POS.z + 1.88), 0, 0.92),
    makeTransform(new Vector3(-5.8, 0.56, DIORAMA_POS.z - 1.88), Math.PI, 0.92),
    makeTransform(new Vector3(5.8, 0.56, DIORAMA_POS.z - 1.88), Math.PI, 0.92),
  ];
  const stampedInsulators = kit.stampInstanced(
    "insulator_turquoise",
    detail === 0 ? insulatorMatrices.slice(0, 4) : insulatorMatrices,
    group,
    "w09_insulator_stanchions",
  );

  // Diegetic brass telemetry beacon on front-left viaduct shoulder
  const statusPost = new Mesh(trackGeo(new CylinderGeometry(0.11, 0.15, 0.85, 10)), ironMat);
  statusPost.position.set(-4.35, 0.88, DIORAMA_POS.z + 1.65);
  const statusBeacon = new Mesh(trackGeo(new CylinderGeometry(0.1, 0.1, 0.22, 10)), beaconMat);
  statusBeacon.name = "w09_order_status_beacon";
  statusBeacon.position.set(-4.35, 1.42, DIORAMA_POS.z + 1.65);
  group.add(statusPost, statusBeacon);

  // ---------------------------------------------------------------------------
  // 6. World-Space Lamp, Spark & Steam Anchors + Order Binding & Animation Loop
  // ---------------------------------------------------------------------------
  // 2 well-elevated key anchors so moss/pine greens, stone bridge & waterfall stay rich & un-bleached
  const lampSpots: Vector3[] = [
    siteToWorld(site, DIORAMA_POS.x - 2.0, DIORAMA_POS.y + 5.2, DIORAMA_POS.z + 2.8),
    siteToWorld(site, CARRIER_START_X + 0.6, 5.0, DIORAMA_POS.z - 2.0),
  ];
  const sparkSpots: Vector3[] = [
    siteToWorld(site, -4.4, 4.95, -4.2),
  ];
  const steamSpots: Vector3[] = [
    siteToWorld(site, -3.6, 2.6, -3.8),
    siteToWorld(site, 2.4, 1.4, -3.0),
  ];
  const pickables: Object3D[] = [heroDiorama, terrainChunk, clawCrane, carrierGroup];

  let activeOrderCount = 0;

  function bindOrders(
    orders: readonly FactoryOrder[],
    _routings: readonly OrderWorkshopRouting[],
    _say: Say,
  ): void {
    activeOrderCount = orders.length;
    const primarySessionId = orders[0]?.session_id ?? null;
    for (const root of pickables) {
      root.userData.orderSessionId = primarySessionId;
    }
    const isWorking = orders.some((order) => order.state === "working");
    const isQuestion = orders.some((order) => order.state === "question");
    if (isQuestion) {
      beaconMat.color.set("#e8a830");
    } else if (isWorking) {
      beaconMat.color.set("#36d4c4");
    } else if (activeOrderCount > 0) {
      beaconMat.color.set("#d88e2c");
    } else {
      beaconMat.color.set("#9e6a28");
    }
  }

  function update(ctx: WorkshopUpdateContext): void {
    const t = ctx.still ? 0 : ctx.time;
    const speedScale = 0.7 + Math.max(0, Math.min(1, ctx.activity)) * 0.75;

    // 1. Luminous turquoise waterfall cascade shader (strictly frozen when still)
    waterfallMat.uniforms.uTime.value = t * speedScale;

    // 2. Deterministic claw gantry crane lowering & hoisting terrain chunk into socket
    const lift = ctx.still ? 1.0 : hoistLiftFactor(t * 0.085 * speedScale);
    const chunkY = CHUNK_SEATED_Y + lift * CHUNK_HOVER_OFFSET;
    hoistAssembly.position.y = chunkY;
    updateHoistRods(chunkY);

    // 3. Downstream completed diorama gliding smoothly along rail toward convergence viaduct (+X)
    const glideU = ctx.still ? 0.25 : ((t * 0.055 * speedScale) % 1 + 1) % 1;
    carrierGroup.position.x = CARRIER_START_X + glideU * CARRIER_TRAVEL_X;

    // 4. Subtle deterministic warm lamp glow (strictly zero variation when still, non-bleaching)
    const lampBoost = ctx.still ? 1.0 : 0.96 + 0.08 * Math.sin(t * 3.1);
    trailLampMat.color.set("#f2be52").multiplyScalar(lampBoost);
  }

  function dispose(): void {
    for (const inst of stampedInsulators) inst.removeFromParent();
    disposeAll();
  }

  return {
    id: "w09",
    group,
    lampSpots,
    pickables,
    sparkSpots,
    steamSpots,
    bindOrders,
    update,
    dispose,
  };
}
