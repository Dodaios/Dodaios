import {
  AdditiveBlending,
  BoxGeometry,
  BufferAttribute,
  BufferGeometry,
  Color,
  CylinderGeometry,
  DataTexture,
  Group,
  InstancedMesh,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Object3D,
  Quaternion,
  ShaderMaterial,
  SphereGeometry,
  SpotLight,
  Vector3,
  type Material,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { applyIndustrialSurfaceShader } from "../shaders/industrialPbrPatch";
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

function upgradeWaterfallAndAmberGlow(
  root: Object3D,
  waterfallMat: ShaderMaterial,
  trackMat: <T extends Material>(m: T) => T,
): void {
  root.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    if (Array.isArray(node.material)) {
      if (node.material.some((mat) => mat.name === "M_WaterfallTeal")) {
        node.material = node.material.map((mat) => (mat.name === "M_WaterfallTeal" ? waterfallMat : mat));
        node.renderOrder = 3;
      }
      return;
    }
    if (node.material.name === "M_WaterfallTeal") {
      node.material = waterfallMat;
      node.renderOrder = 3;
    } else if (node.material instanceof MeshStandardMaterial && node.material.name === "M_AmberGlow") {
      const warmGlow = trackMat(node.material.clone());
      warmGlow.color.set("#ffde80");
      warmGlow.emissive.set("#ffab24");
      warmGlow.emissiveIntensity = 1.62;
      node.material = warmGlow;
    }
  });
}

function terrainHash(x: number, y: number, z: number): number {
  const s = Math.sin(x * 19.3 + y * 41.7 + z * 27.1) * 43758.5453;
  return s - Math.floor(s);
}

/**
 * Extracts stone, moss, and pine triangles from merged diorama GLBs into a single
 * vertex-shaded mesh with deeper gorge/moss/stone crevice contrast.
 */
function enhanceDioramaTerrainContrast(
  root: Object3D,
  terrainMat: MeshStandardMaterial,
  trackGeo: <T extends BufferGeometry>(g: T) => T,
): void {
  const paletteMeshes: Mesh[] = [];
  root.traverse((node) => {
    if (node instanceof Mesh && node.material instanceof MeshStandardMaterial
      && node.material.name === "M_FactoryPbrPalette" && node.material.map instanceof DataTexture) {
      paletteMeshes.push(node);
    }
  });

  const cTmp = new Color();
  for (const mesh of paletteMeshes) {
    const mat = mesh.material as MeshStandardMaterial;
    const cImg = (mat.map as DataTexture).image as { data?: Uint8Array; width?: number } | undefined;
    const mrImg = mat.metalnessMap instanceof DataTexture
      ? (mat.metalnessMap.image as { data?: Uint8Array } | undefined)
      : undefined;
    const cData = cImg?.data;
    const pWidth = cImg?.width ?? 0;
    const posAttr = mesh.geometry.getAttribute("position") as BufferAttribute | undefined;
    const nrmAttr = mesh.geometry.getAttribute("normal") as BufferAttribute | undefined;
    const uvAttr = mesh.geometry.getAttribute("uv") as BufferAttribute | undefined;
    const colAttr = mesh.geometry.getAttribute("color") as BufferAttribute | undefined;
    if (!cData || pWidth <= 0 || !posAttr || !uvAttr) continue;

    const idx = mesh.geometry.getIndex();
    const tris = idx ? Math.floor(idx.count / 3) : Math.floor(posAttr.count / 3);
    const tPos: number[] = [];
    const tNrm: number[] = [];
    const tCol: number[] = [];
    const kPos: number[] = [];
    const kNrm: number[] = [];
    const kUv: number[] = [];
    const kCol: number[] = [];

    for (let t = 0; t < tris; t += 1) {
      const a = idx ? idx.getX(t * 3) : t * 3;
      const b = idx ? idx.getX(t * 3 + 1) : t * 3 + 1;
      const c = idx ? idx.getX(t * 3 + 2) : t * 3 + 2;
      const slot = Math.max(0, Math.min(pWidth - 1, Math.floor(uvAttr.getX(a) * pWidth)));
      const off = slot * 4;
      const sr = cData[off], sg = cData[off + 1], sb = cData[off + 2];
      const sm = mrImg?.data ? mrImg.data[off + 2] : 255;

      const isStone = sm < 42 && Math.abs(sr - 107) < 22 && Math.abs(sg - 102) < 22 && Math.abs(sb - 93) < 22;
      const isMoss = sm < 42 && sg > sr + 18 && sg > sb + 36 && sr > 52;
      const isPine = sm < 42 && sg > sr + 22 && sg > sb + 12 && sr <= 52;

      if (!isStone && !isMoss && !isPine) {
        for (const vi of [a, b, c]) {
          kPos.push(posAttr.getX(vi), posAttr.getY(vi), posAttr.getZ(vi));
          if (nrmAttr) kNrm.push(nrmAttr.getX(vi), nrmAttr.getY(vi), nrmAttr.getZ(vi));
          kUv.push(uvAttr.getX(vi), uvAttr.getY(vi));
          if (colAttr) kCol.push(colAttr.getX(vi), colAttr.getY(vi), colAttr.getZ(vi));
          else kCol.push(1, 1, 1);
        }
        continue;
      }

      const cx = (posAttr.getX(a) + posAttr.getX(b) + posAttr.getX(c)) / 3;
      const cy = (posAttr.getY(a) + posAttr.getY(b) + posAttr.getY(c)) / 3;
      const cz = (posAttr.getZ(a) + posAttr.getZ(b) + posAttr.getZ(c)) / 3;
      const ny = nrmAttr ? (nrmAttr.getY(a) + nrmAttr.getY(b) + nrmAttr.getY(c)) / 3 : 0.5;
      const jit = terrainHash(cx, cy, cz);

      if (isStone) {
        const gorgeDip = Math.exp(-Math.pow((cx + 0.25) / 0.85, 2)) * (cy < 2.0 ? 0.28 : 0.08);
        const shade = Math.max(0.42, Math.min(1.02, 0.56 + (cy - 1.1) * 0.16 + Math.max(0, ny) * 0.18 - gorgeDip + (jit - 0.5) * 0.14));
        const mossHint = ny > 0.72 && jit > 0.52 ? 0.08 : 0.0;
        cTmp.setRGB((0.36 - mossHint * 0.5) * shade, (0.34 + mossHint) * shade, (0.30 - mossHint * 0.6) * shade).convertSRGBToLinear();
      } else if (isMoss) {
        const lift = Math.max(0.54, Math.min(1.12, 0.68 + Math.max(0, ny) * 0.26 + (cy - 1.5) * 0.10 + (jit - 0.5) * 0.18));
        cTmp.setRGB(0.24 * lift, 0.44 * lift, 0.14 * lift).convertSRGBToLinear();
      } else {
        const crown = Math.max(0.52, Math.min(1.14, 0.64 + (cy - 1.8) * 0.16 + Math.max(0, ny) * 0.22 + (jit - 0.5) * 0.14));
        cTmp.setRGB(0.11 * crown, 0.29 * crown, 0.15 * crown).convertSRGBToLinear();
      }

      for (const vi of [a, b, c]) {
        tPos.push(posAttr.getX(vi), posAttr.getY(vi), posAttr.getZ(vi));
        if (nrmAttr) tNrm.push(nrmAttr.getX(vi), nrmAttr.getY(vi), nrmAttr.getZ(vi));
        const aoR = colAttr ? colAttr.getX(vi) : 1;
        const aoG = colAttr ? colAttr.getY(vi) : 1;
        const aoB = colAttr ? colAttr.getZ(vi) : 1;
        tCol.push(cTmp.r * aoR, cTmp.g * aoG, cTmp.b * aoB);
      }
    }

    if (tPos.length === 0) continue;
    const tGeo = trackGeo(new BufferGeometry());
    tGeo.setAttribute("position", new BufferAttribute(new Float32Array(tPos), 3));
    if (tNrm.length > 0) tGeo.setAttribute("normal", new BufferAttribute(new Float32Array(tNrm), 3));
    else tGeo.computeVertexNormals();
    tGeo.setAttribute("color", new BufferAttribute(new Float32Array(tCol), 3));
    tGeo.computeBoundingBox();
    tGeo.computeBoundingSphere();

    const terrainMesh = new Mesh(tGeo, terrainMat);
    terrainMesh.name = `${mesh.name}_ShadedTerrain`;
    terrainMesh.castShadow = mesh.castShadow;
    terrainMesh.receiveShadow = mesh.receiveShadow;
    mesh.parent?.add(terrainMesh);

    if (kPos.length > 0) {
      const kGeo = trackGeo(new BufferGeometry());
      kGeo.setAttribute("position", new BufferAttribute(new Float32Array(kPos), 3));
      if (kNrm.length > 0) kGeo.setAttribute("normal", new BufferAttribute(new Float32Array(kNrm), 3));
      else kGeo.computeVertexNormals();
      kGeo.setAttribute("uv", new BufferAttribute(new Float32Array(kUv), 2));
      kGeo.setAttribute("color", new BufferAttribute(new Float32Array(kCol), 3));
      kGeo.computeBoundingBox();
      kGeo.computeBoundingSphere();
      mesh.geometry = kGeo;
    } else {
      mesh.visible = false;
    }
  }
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
  const trailLampMat = trackMat(new MeshBasicMaterial({ color: "#ffd260", toneMapped: true }));
  const streetlampHaloMat = trackMat(
    new MeshBasicMaterial({
      color: "#ffbe48",
      transparent: true,
      opacity: 0.26,
      depthWrite: false,
      blending: AdditiveBlending,
      toneMapped: true,
    }),
  );
  const obsWindowHaloMat = trackMat(
    new MeshBasicMaterial({
      color: "#ffbe44",
      transparent: true,
      opacity: 0.36,
      depthWrite: false,
      blending: AdditiveBlending,
      toneMapped: true,
    }),
  );
  const terrainContrastMat = trackMat(
    applyIndustrialSurfaceShader(
      new MeshStandardMaterial({
        color: "#ffffff",
        vertexColors: true,
        roughness: 0.84,
        metalness: 0.03,
        envMapIntensity: 0.72,
      }),
      { grainStrength: 1.45, edgeWear: 0.65, normalBump: 1.55, abyssBounce: 0.40 },
    ),
  );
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

  // 2. Hero Diorama Platform + Cascading Waterfall + Deeper Moss/Stone Contrast + Golden Observatory Glow
  const heroDiorama = kit.clone("w09_diorama_base");
  heroDiorama.name = "w09_hero_diorama";
  heroDiorama.position.copy(DIORAMA_POS);
  upgradeWaterfallAndAmberGlow(heroDiorama, waterfallMat, trackMat);
  enhanceDioramaTerrainContrast(heroDiorama, terrainContrastMat, trackGeo);
  tagPickable(heroDiorama, "w09", "diorama_base");
  group.add(heroDiorama);

  // Tiny warm glowing streetlamp lanterns + subtle amber halo orbs along the cobblestone trail
  const miniLampGeo = trackGeo(new CylinderGeometry(0.056, 0.044, 0.11, 8));
  const streetlampCoords: readonly [number, number, number][] = [
    [-1.58, 2.26, 1.78],
    [-1.24, 2.38, 0.52],
    [0.76, 2.38, 0.45],
    [-0.34, 2.76, -0.96],
  ];
  const trailLampCoords: readonly [number, number, number][] = [
    ...streetlampCoords,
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

  // 4 subtle warm glowing amber halo orbs encircling the miniature cobblestone streetlamps
  const streetlampHalos = trackInst(
    new InstancedMesh(trackGeo(new SphereGeometry(0.075, 10, 8)), streetlampHaloMat, streetlampCoords.length),
  );
  streetlampHalos.name = "w09_streetlamp_halo_orbs";
  streetlampHalos.renderOrder = 6;
  for (let i = 0; i < streetlampCoords.length; i += 1) {
    const [lx, ly, lz] = streetlampCoords[i];
    tmpMat.makeTranslation(DIORAMA_POS.x + lx, DIORAMA_POS.y + ly + 0.02, DIORAMA_POS.z + lz);
    streetlampHalos.setMatrixAt(i, tmpMat);
  }
  streetlampHalos.instanceMatrix.needsUpdate = true;

  // Warm interior golden window glow halos around the 5 arched brass observatory windows (+0.03 m proud)
  const obsWindowHalos = trackInst(
    new InstancedMesh(trackGeo(new SphereGeometry(0.145, 10, 8)), obsWindowHaloMat, 6),
  );
  obsWindowHalos.name = "w09_observatory_window_glows";
  obsWindowHalos.renderOrder = 6;
  const obsCenterX = DIORAMA_POS.x - 0.82;
  const obsCenterY = DIORAMA_POS.y + 3.00;
  const obsCenterZ = DIORAMA_POS.z - 1.88;
  for (let wi = 0; wi < 5; wi += 1) {
    const wa = ((-145 + wi * 48) * Math.PI) / 180;
    const wx = obsCenterX + 0.615 * Math.cos(wa);
    const wz = obsCenterZ - 0.615 * Math.sin(wa);
    tmpMat.makeScale(0.92, 1.32, 0.92).setPosition(wx, obsCenterY, wz);
    obsWindowHalos.setMatrixAt(wi, tmpMat);
  }
  // Warm interior dome-slit golden glow tucked inside the upper brass observatory aperture
  tmpMat.makeScale(1.55, 1.25, 1.55).setPosition(obsCenterX + 0.16, obsCenterY + 0.54, obsCenterZ + 0.18);
  obsWindowHalos.setMatrixAt(5, tmpMat);
  obsWindowHalos.instanceMatrix.needsUpdate = true;
  group.add(miniLamps, streetlampHalos, obsWindowHalos);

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
  enhanceDioramaTerrainContrast(terrainChunk, terrainContrastMat, trackGeo);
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
  upgradeWaterfallAndAmberGlow(completedBase, waterfallMat, trackMat);
  enhanceDioramaTerrainContrast(completedBase, terrainContrastMat, trackGeo);
  completedDiorama.add(completedBase);

  const completedChunk = kit.clone("w09_terrain_chunk");
  completedChunk.position.copy(SOCKET_LOCAL);
  enhanceDioramaTerrainContrast(completedChunk, terrainContrastMat, trackGeo);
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

  // Warm overhead key spotlight illuminating the sculpted stone-arch bridge, pines, waterfall & observatory
  const dioramaKeySpot = new SpotLight("#ffdfb4", 16, 15, 0.72, 0.68, 1.5);
  dioramaKeySpot.position.set(DIORAMA_POS.x - 2.4, DIORAMA_POS.y + 6.4, DIORAMA_POS.z + 3.2);
  dioramaKeySpot.target.position.set(DIORAMA_POS.x - 0.1, DIORAMA_POS.y + 1.8, DIORAMA_POS.z - 0.2);
  group.add(dioramaKeySpot, dioramaKeySpot.target);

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

    // 4. Subtle deterministic warm lamp & observatory glow (strictly zero variation when still)
    const lampBoost = ctx.still ? 1.0 : 0.96 + 0.08 * Math.sin(t * 3.1);
    trailLampMat.color.set("#ffd260").multiplyScalar(lampBoost);
    streetlampHaloMat.opacity = 0.34 * lampBoost;
    obsWindowHaloMat.opacity = 0.42 * (ctx.still ? 1.0 : 0.97 + 0.06 * Math.sin(t * 2.2));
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
