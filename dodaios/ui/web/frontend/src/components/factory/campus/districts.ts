import {
  BoxGeometry,
  BufferGeometry,
  CircleGeometry,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DodecahedronGeometry,
  ExtrudeGeometry,
  Group,
  IcosahedronGeometry,
  InstancedMesh,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  RingGeometry,
  Shape,
  SphereGeometry,
  TorusGeometry,
  type Material,
} from "three";

import {
  DISTRICT_ORDER,
  DISTRICTS,
  MONORAIL_RADIUS,
  NEXUS_RADIUS,
  STRATA,
  type CampusSimState,
  type DistrictId,
  type PillarStatus,
} from "./contracts";
import { addBox, type BuildContext } from "./districtHelpers";
import {
  buildArenaDistrict,
  buildDockDistrict,
  buildSwarmDistrict,
} from "./districtsEast";
import {
  buildFoundryDistrict,
  buildSpireDistrict,
  buildStudioDistrict,
} from "./districtsWest";
import type { CampusMaterials } from "./materials";

export interface CampusWorldBuild {
  group: Group;
  interactiveMeshes: Mesh[];
  update: (time: number, sim: CampusSimState, still: boolean) => void;
  dispose: () => void;
}

function seededRand(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

function normalizeExtrudeUVs(geo: BufferGeometry, worldSpan: number): void {
  const uv = geo.getAttribute("uv");
  if (!uv) return;
  const inv = 1 / worldSpan;
  for (let i = 0; i < uv.count; i += 1) {
    uv.setXY(i, uv.getX(i) * inv, uv.getY(i) * inv);
  }
  uv.needsUpdate = true;
}

/**
 * Builds a vertical slab extruded from a 2D shape defined in world (x, z)
 * coordinates, with its bottom at `bottomY` and top face at exact `topY`.
 */
function makeWorldSlabGeometry(
  ctx: BuildContext,
  shape: Shape,
  bottomY: number,
  topY: number,
  uvScale = 24,
  curveSegments = 16,
): ExtrudeGeometry {
  const depth = Math.max(0.02, topY - bottomY);
  const geo = ctx.trackGeo(
    new ExtrudeGeometry(shape, {
      depth,
      bevelEnabled: false,
      curveSegments,
    }),
  );
  normalizeExtrudeUVs(geo, uvScale);
  geo.rotateX(-Math.PI / 2);
  geo.translate(0, bottomY, 0);
  geo.computeVertexNormals();
  return geo;
}

/**
 * Generates the coastal island perimeter radius at polar angle `theta` in world
 * XZ (`x = r*cos(theta), z = r*sin(theta)`). Carves a scenic harbor cove on the
 * southeastern coast directly adjacent to Release Dock (`+50.5 deg`).
 */
function islandRadiusAt(theta: number, offset = 0): number {
  const dockAngle = Math.atan2(DISTRICTS.dock.center.z, DISTRICTS.dock.center.x);
  let delta = theta - dockAngle;
  while (delta > Math.PI) delta -= Math.PI * 2;
  while (delta < -Math.PI) delta += Math.PI * 2;

  const base =
    80.5 +
    Math.sin(theta * 3 + 0.6) * 2.2 +
    Math.cos(theta * 5 - 1.1) * 1.3;

  // Smooth harbor cove indentation centered on Release Dock
  const coveHalfWidth = 0.42;
  const coveFactor = Math.exp(-Math.pow(delta / coveHalfWidth, 2) * 1.7);
  const coveDepth = 27.5 * coveFactor;

  return base - coveDepth + offset;
}

function buildIslandShape(offset: number, samples = 96): Shape {
  const shape = new Shape();
  for (let i = 0; i < samples; i += 1) {
    const theta = (i / samples) * Math.PI * 2;
    const r = islandRadiusAt(theta, offset);
    const wx = Math.cos(theta) * r;
    const wz = Math.sin(theta) * r;
    // Shape Y maps to -worldZ after rotateX(-PI/2)
    if (i === 0) shape.moveTo(wx, -wz);
    else shape.lineTo(wx, -wz);
  }
  shape.closePath();
  return shape;
}

/**
 * Builds a single seamless planar stone plaza + 5 flared radial causeway
 * avenues at `STRATA.plazaWalkY` so zero coplanar seams exist between the
 * central Nexus Plaza and outer boulevards.
 */
function buildUnifiedPlazaAndCausewaysShape(): Shape {
  const outerIds: DistrictId[] = ["studio", "foundry", "swarm", "arena", "dock"];
  const arms = outerIds
    .map((id) => {
      const spec = DISTRICTS[id];
      const dist = Math.hypot(spec.center.x, spec.center.z);
      // Angle in shape-space (sx = wx, sy = -wz)
      const shapeAngle = Math.atan2(-spec.center.z, spec.center.x);
      return {
        id,
        shapeAngle,
        // Extend slightly under the higher district plinth so there is no gap
        length: dist - spec.radius + 1.8,
        halfWidth: 2.75,
        flareAngle: 0.21,
      };
    })
    .sort((a, b) => a.shapeAngle - b.shapeAngle);

  const shape = new Shape();
  const R = NEXUS_RADIUS;
  let started = false;

  const moveOrLine = (x: number, y: number) => {
    if (!started) {
      shape.moveTo(x, y);
      started = true;
    } else {
      shape.lineTo(x, y);
    }
  };

  for (let i = 0; i < arms.length; i += 1) {
    const arm = arms[i];
    const nextArm = arms[(i + 1) % arms.length];

    const aStart = arm.shapeAngle - arm.flareAngle;
    const aEnd = arm.shapeAngle + arm.flareAngle;
    const cosA = Math.cos(arm.shapeAngle);
    const sinA = Math.sin(arm.shapeAngle);
    const perpX = -sinA;
    const perpY = cosA;

    // Right shoulder on Nexus circle -> flare -> arm right edge -> cap -> arm left edge -> left shoulder
    moveOrLine(Math.cos(aStart) * R, Math.sin(aStart) * R);

    const neckDist = R + 2.4;
    const rightNeckX = cosA * neckDist - perpX * arm.halfWidth;
    const rightNeckY = sinA * neckDist - perpY * arm.halfWidth;
    const rightTipX = cosA * arm.length - perpX * arm.halfWidth;
    const rightTipY = sinA * arm.length - perpY * arm.halfWidth;
    const leftTipX = cosA * arm.length + perpX * arm.halfWidth;
    const leftTipY = sinA * arm.length + perpY * arm.halfWidth;
    const leftNeckX = cosA * neckDist + perpX * arm.halfWidth;
    const leftNeckY = sinA * neckDist + perpY * arm.halfWidth;

    shape.lineTo(rightNeckX, rightNeckY);
    shape.lineTo(rightTipX, rightTipY);
    shape.lineTo(leftTipX, leftTipY);
    shape.lineTo(leftNeckX, leftNeckY);
    shape.lineTo(Math.cos(aEnd) * R, Math.sin(aEnd) * R);

    // Circular Nexus Plaza arc from this arm's left shoulder to the next arm's right shoulder
    let arcEnd = nextArm.shapeAngle - nextArm.flareAngle;
    if (arcEnd <= aEnd) arcEnd += Math.PI * 2;
    const arcSteps = 10;
    for (let s = 1; s < arcSteps; s += 1) {
      const t = aEnd + ((arcEnd - aEnd) * s) / arcSteps;
      shape.lineTo(Math.cos(t) * R, Math.sin(t) * R);
    }
  }

  shape.closePath();
  return shape;
}

function pointToSegmentDist2D(
  px: number,
  pz: number,
  ax: number,
  az: number,
  bx: number,
  bz: number,
): number {
  const vx = bx - ax;
  const vz = bz - az;
  const wx = px - ax;
  const wz = pz - az;
  const lenSq = vx * vx + vz * vz;
  const t = lenSq > 1e-6 ? Math.max(0, Math.min(1, (wx * vx + wz * vz) / lenSq)) : 0;
  const cx = ax + vx * t;
  const cz = az + vz * t;
  return Math.hypot(px - cx, pz - cz);
}

function buildCoastalEnvironmentAndGrounds(ctx: BuildContext, root: Group): void {
  const envGroup = new Group();
  envGroup.name = "campus-environment";

  // 1. Gleaming coastal water plane at STRATA.waterY (-1.8)
  const waterGeo = ctx.trackGeo(new CircleGeometry(245, 56));
  waterGeo.rotateX(-Math.PI / 2);
  const waterMesh = new Mesh(waterGeo, ctx.materials.water);
  waterMesh.name = "campus-water";
  waterMesh.position.y = STRATA.waterY;
  waterMesh.receiveShadow = true;
  waterMesh.userData.staticSlab = true;
  envGroup.add(waterMesh);

  // 2. Lower coastal rocky breakwater shelf (top at -1.15m)
  const breakwaterShape = buildIslandShape(5.2, 88);
  const breakwaterGeo = makeWorldSlabGeometry(ctx, breakwaterShape, -2.5, -1.15, 36, 8);
  const breakwater = new Mesh(breakwaterGeo, ctx.materials.hillRock);
  breakwater.name = "campus-breakwater";
  breakwater.receiveShadow = true;
  breakwater.userData.staticSlab = true;
  envGroup.add(breakwater);

  // 3. Stepped coastal stone retaining seawall (top at -0.22m)
  const seawallShape = buildIslandShape(2.4, 96);
  const seawallGeo = makeWorldSlabGeometry(ctx, seawallShape, -2.4, -0.22, 28, 8);
  const seawall = new Mesh(seawallGeo, ctx.materials.deckConcrete);
  seawall.name = "campus-seawall";
  seawall.receiveShadow = true;
  seawall.userData.staticSlab = true;
  envGroup.add(seawall);

  // 4. Emerald grass campus island plateau (top at exact STRATA.terrainY = 0.0)
  const terrainShape = buildIslandShape(0, 96);
  const terrainGeo = makeWorldSlabGeometry(ctx, terrainShape, -2.2, STRATA.terrainY, 32, 8);
  const terrain = new Mesh(terrainGeo, ctx.materials.grass);
  terrain.name = "campus-terrain";
  terrain.receiveShadow = true;
  terrain.userData.staticSlab = true;
  envGroup.add(terrain);

  // 5. Unified Nexus Plaza + 5 flared radial causeways at STRATA.plazaWalkY (0.14)
  const plazaShape = buildUnifiedPlazaAndCausewaysShape();
  const plazaGeo = makeWorldSlabGeometry(ctx, plazaShape, -0.06, STRATA.plazaWalkY, 26, 12);
  const plaza = new Mesh(plazaGeo, ctx.materials.plazaTile);
  plaza.name = "plaza-and-causeways";
  plaza.receiveShadow = true;
  plaza.userData.staticSlab = true;
  envGroup.add(plaza);

  // 6. Glowing inlaid conduit guide rails on Nexus Plaza + 5 radial causeways
  const conduitY = STRATA.plazaWalkY + STRATA.decalOffsetY;
  const nexusConduitGeo = ctx.trackGeo(new RingGeometry(15.45, 15.72, 64));
  nexusConduitGeo.rotateX(-Math.PI / 2);
  const nexusConduit = new Mesh(nexusConduitGeo, ctx.materials.conduitCyan);
  nexusConduit.name = "nexus-conduit-ring";
  nexusConduit.position.y = conduitY;
  envGroup.add(nexusConduit);

  const conduitByDistrict: Record<Exclude<DistrictId, "spire">, Material> = {
    studio: ctx.materials.conduitCyan,
    foundry: ctx.materials.conduitAmber,
    swarm: ctx.materials.conduitCyan,
    arena: ctx.materials.conduitEmerald,
    dock: ctx.materials.conduitCrimson,
  };

  const outerIds: Exclude<DistrictId, "spire">[] = ["studio", "foundry", "swarm", "arena", "dock"];
  for (const id of outerIds) {
    const spec = DISTRICTS[id];
    const dist = Math.hypot(spec.center.x, spec.center.z);
    const dirX = spec.center.x / dist;
    const dirZ = spec.center.z / dist;
    const perpX = -dirZ;
    const perpZ = dirX;
    const startR = 16.2;
    const endR = dist - spec.radius - (id === "swarm" ? 5.6 : 1.7);
    const segLen = Math.max(2.0, endR - startR);
    const midR = (startR + endR) * 0.5;
    const yaw = Math.atan2(dirX, dirZ);

    const stripGeo = ctx.trackGeo(new BoxGeometry(0.16, 0.025, segLen));
    for (const side of [-0.95, 0.95]) {
      const strip = new Mesh(stripGeo, conduitByDistrict[id]);
      strip.name = `causeway-conduit-${id}-${side < 0 ? "l" : "r"}`;
      strip.position.set(
        dirX * midR + perpX * side,
        conduitY,
        dirZ * midR + perpZ * side,
      );
      strip.rotation.y = yaw;
      envGroup.add(strip);
    }
  }

  // 7. Distant sculpted low-poly coastal mountain ring (radius 132..202)
  const rand = seededRand(2026);
  const dockAngle = Math.atan2(DISTRICTS.dock.center.z, DISTRICTS.dock.center.x);
  const mountainCount = 26;
  const peakBaseGeo = ctx.trackGeo(new ConeGeometry(1, 1, 7));
  const peakCapGeo = ctx.trackGeo(new ConeGeometry(0.62, 0.45, 7));

  for (let i = 0; i < mountainCount; i += 1) {
    const theta = (i / mountainCount) * Math.PI * 2 + (rand() - 0.5) * 0.14;
    let delta = theta - dockAngle;
    while (delta > Math.PI) delta -= Math.PI * 2;
    while (delta < -Math.PI) delta += Math.PI * 2;
    // Leave an open ocean shipping channel looking southeast out from Release Dock
    if (Math.abs(delta) < 0.34) continue;

    const r = 136 + rand() * 58;
    const peakRadius = 18 + rand() * 24;
    const peakHeight = 16 + rand() * 32;
    const mx = Math.cos(theta) * r;
    const mz = Math.sin(theta) * r;

    const mtn = new Mesh(peakBaseGeo, ctx.materials.hillRock);
    mtn.name = `coastal-mountain-${i}`;
    mtn.position.set(mx, STRATA.waterY + peakHeight * 0.44, mz);
    mtn.scale.set(peakRadius, peakHeight, peakRadius * (0.75 + rand() * 0.5));
    mtn.rotation.y = rand() * Math.PI * 2;
    mtn.castShadow = false;
    mtn.receiveShadow = false;
    envGroup.add(mtn);

    // Sculpted emerald hillside shoulder on lower-to-mid peaks
    if (rand() > 0.25) {
      const cap = new Mesh(peakCapGeo, i % 2 === 0 ? ctx.materials.foliageDark : ctx.materials.grass);
      cap.position.set(mx, STRATA.waterY + peakHeight * 0.52, mz);
      cap.scale.set(peakRadius * 0.92, peakHeight * 0.65, peakRadius * 0.85);
      cap.rotation.y = mtn.rotation.y + 0.4;
      envGroup.add(cap);
    }
  }

  // 8. Stylized courtyard trees (instanced for ultra-low draw calls)
  const treePositions: Array<{ x: number; z: number; scale: number; yaw: number }> = [];
  const treeRand = seededRand(8421);

  const isTreeSpotValid = (x: number, z: number): boolean => {
    const r = Math.hypot(x, z);
    const theta = Math.atan2(z, x);
    if (r < NEXUS_RADIUS + 2.6) return false;
    if (r > islandRadiusAt(theta, -5.5)) return false;
    if (Math.abs(r - MONORAIL_RADIUS) < 3.4) return false;

    for (const id of DISTRICT_ORDER) {
      const d = DISTRICTS[id];
      if (Math.hypot(x - d.center.x, z - d.center.z) < d.radius + 3.4) return false;
    }

    // Clear all 5 radial causeway corridors
    for (const id of outerIds) {
      const d = DISTRICTS[id];
      if (pointToSegmentDist2D(x, z, 0, 0, d.center.x, d.center.z) < 5.0) return false;
    }

    // Keep spacing between trees
    for (const prev of treePositions) {
      if (Math.hypot(x - prev.x, z - prev.z) < 6.4) return false;
    }
    return true;
  };

  // Curated boulevard & park clusters around the campus island
  const candidateRings = [
    { r: 20.8, count: 14 },
    { r: 32.5, count: 16 },
    { r: 54.0, count: 18 },
    { r: 66.5, count: 18 },
  ];
  for (const ring of candidateRings) {
    for (let i = 0; i < ring.count && treePositions.length < 28; i += 1) {
      const a = (i / ring.count) * Math.PI * 2 + (treeRand() - 0.5) * 0.22;
      const rad = ring.r + (treeRand() - 0.5) * 3.8;
      const tx = Math.cos(a) * rad;
      const tz = Math.sin(a) * rad;
      if (isTreeSpotValid(tx, tz)) {
        treePositions.push({
          x: tx,
          z: tz,
          scale: 0.86 + treeRand() * 0.42,
          yaw: treeRand() * Math.PI * 2,
        });
      }
    }
  }

  if (treePositions.length > 0) {
    const count = treePositions.length;
    const planterGeo = ctx.trackGeo(new CylinderGeometry(1.12, 0.94, 0.58, 8));
    const trunkGeo = ctx.trackGeo(new CylinderGeometry(0.18, 0.3, 2.3, 7));
    const canopyLowGeo = ctx.trackGeo(new DodecahedronGeometry(1.55, 0));
    const canopyMidGeo = ctx.trackGeo(new IcosahedronGeometry(1.25, 0));
    const canopyTopGeo = ctx.trackGeo(new IcosahedronGeometry(0.9, 0));

    const planters = new InstancedMesh(planterGeo, ctx.materials.terracotta, count);
    const trunks = new InstancedMesh(trunkGeo, ctx.materials.copper, count);
    const canopyLow = new InstancedMesh(canopyLowGeo, ctx.materials.foliageDark, count);
    const canopyMid = new InstancedMesh(canopyMidGeo, ctx.materials.foliageLight, count);
    const canopyTop = new InstancedMesh(canopyTopGeo, ctx.materials.foliageLight, count);

    planters.name = "courtyard-tree-planters";
    trunks.name = "courtyard-tree-trunks";
    canopyLow.name = "courtyard-tree-canopy-low";
    canopyMid.name = "courtyard-tree-canopy-mid";
    canopyTop.name = "courtyard-tree-canopy-top";

    for (const im of [planters, trunks, canopyLow, canopyMid, canopyTop]) {
      im.castShadow = true;
      im.receiveShadow = true;
    }

    const m = new Matrix4();
    const rot = new Matrix4();
    const scl = new Matrix4();
    const pos = new Matrix4();

    treePositions.forEach((tp, idx) => {
      const s = tp.scale;

      pos.makeTranslation(tp.x, STRATA.terrainY + 0.29, tp.z);
      rot.makeRotationY(tp.yaw);
      scl.makeScale(s, 1, s);
      m.copy(pos).multiply(rot).multiply(scl);
      planters.setMatrixAt(idx, m);

      pos.makeTranslation(tp.x, STRATA.terrainY + 0.52 + 1.15 * s, tp.z);
      scl.makeScale(s, s, s);
      m.copy(pos).multiply(rot).multiply(scl);
      trunks.setMatrixAt(idx, m);

      pos.makeTranslation(tp.x + Math.cos(tp.yaw) * 0.22 * s, STRATA.terrainY + 2.85 * s, tp.z + Math.sin(tp.yaw) * 0.22 * s);
      scl.makeScale(s * 1.05, s * 0.85, s * 1.05);
      m.copy(pos).multiply(rot).multiply(scl);
      canopyLow.setMatrixAt(idx, m);

      pos.makeTranslation(tp.x - Math.sin(tp.yaw) * 0.26 * s, STRATA.terrainY + 3.95 * s, tp.z + Math.cos(tp.yaw) * 0.26 * s);
      rot.makeRotationY(tp.yaw + 1.1);
      scl.makeScale(s, s * 0.92, s);
      m.copy(pos).multiply(rot).multiply(scl);
      canopyMid.setMatrixAt(idx, m);

      pos.makeTranslation(tp.x, STRATA.terrainY + 4.95 * s, tp.z);
      rot.makeRotationY(tp.yaw + 2.2);
      scl.makeScale(s * 0.92, s * 0.88, s * 0.92);
      m.copy(pos).multiply(rot).multiply(scl);
      canopyTop.setMatrixAt(idx, m);
    });

    for (const im of [planters, trunks, canopyLow, canopyMid, canopyTop]) {
      im.instanceMatrix.needsUpdate = true;
      envGroup.add(im);
    }
  }

  root.add(envGroup);
}

/**
 * Elevated Monorail Ring Viaduct (MONORAIL_RADIUS = 25.5, y = STRATA.monorailDeckY)
 * supported by 12 sculpted piers in clear courtyard space + 2 sleek capsule trams.
 */
function buildMonorailSystem(ctx: BuildContext, root: Group): [Group, Group] {
  const monoGroup = new Group();
  monoGroup.name = "monorail-system";
  const deckY = STRATA.monorailDeckY; // 7.4

  // Smooth circular concrete-and-brass viaduct girder (top surface at exact deckY = 7.4)
  const girderShape = new Shape();
  girderShape.absarc(0, 0, MONORAIL_RADIUS + 0.92, 0, Math.PI * 2, false);
  const girderHole = new Shape();
  girderHole.absarc(0, 0, MONORAIL_RADIUS - 0.92, 0, Math.PI * 2, true);
  girderShape.holes.push(girderHole);

  const girderGeo = makeWorldSlabGeometry(ctx, girderShape, deckY - 0.85, deckY, 20, 64);
  const girder = new Mesh(girderGeo, ctx.materials.ceramicAccent);
  girder.name = "monorail-viaduct";
  girder.castShadow = true;
  girder.receiveShadow = true;
  girder.userData.staticSlab = true;
  monoGroup.add(girder);

  // Outer & inner brushed brass edge trim rails
  for (const r of [MONORAIL_RADIUS + 0.95, MONORAIL_RADIUS - 0.95]) {
    const rail = new Mesh(ctx.trackGeo(new TorusGeometry(r, 0.11, 8, 72)), ctx.materials.brass);
    rail.rotation.x = Math.PI / 2;
    rail.position.y = deckY - 0.12;
    monoGroup.add(rail);
  }

  // Glowing cyan magnetic guideway rail inlaid atop the viaduct
  const guideRail = new Mesh(ctx.trackGeo(new RingGeometry(MONORAIL_RADIUS - 0.14, MONORAIL_RADIUS + 0.14, 72)), ctx.materials.conduitCyan);
  guideRail.rotation.x = -Math.PI / 2;
  guideRail.position.y = deckY + STRATA.decalOffsetY;
  monoGroup.add(guideRail);

  // 12 Architectural Tapered Piers positioned strictly outside all 5 radial causeways
  const pierAnglesDeg = [15, 34, 72, 98, 122, 168, -170, -122, -105, -65, -42, -28];
  const pierPedestalGeo = ctx.trackGeo(new CylinderGeometry(0.78, 1.02, 0.95, 8));
  const pierShaftGeo = ctx.trackGeo(new CylinderGeometry(0.46, 0.66, deckY - 1.7, 8));
  const pierCapitalGeo = ctx.trackGeo(new BoxGeometry(1.15, 0.72, 2.35));

  for (let i = 0; i < pierAnglesDeg.length; i += 1) {
    const a = pierAnglesDeg[i] * (Math.PI / 180);
    const px = Math.cos(a) * MONORAIL_RADIUS;
    const pz = Math.sin(a) * MONORAIL_RADIUS;

    const pier = new Group();
    pier.position.set(px, STRATA.terrainY, pz);
    pier.rotation.y = -a + Math.PI * 0.5;

    const ped = new Mesh(pierPedestalGeo, ctx.materials.darkSlate);
    ped.position.y = 0.475;
    ped.castShadow = true;
    ped.receiveShadow = true;
    pier.add(ped);

    const col = new Mesh(pierShaftGeo, ctx.materials.deckConcrete);
    col.position.y = 0.95 + (deckY - 1.7) * 0.5;
    col.castShadow = true;
    col.receiveShadow = true;
    pier.add(col);

    const cap = new Mesh(pierCapitalGeo, ctx.materials.brass);
    cap.position.y = deckY - 0.95;
    cap.castShadow = true;
    pier.add(cap);

    monoGroup.add(pier);
  }

  // 2 Sleek Capsule Monorail Trams
  const buildTram = (idx: number): Group => {
    const tram = new Group();
    tram.name = `monorail-tram-${idx}`;

    // Sleek ceramic fuselage
    addBox(tram, ctx, 1.56, 1.32, 5.4, 0, 0.92, 0, ctx.materials.ceramic);

    // Aerodynamic rounded nose & tail cones
    const noseGeo = ctx.trackGeo(new SphereGeometry(0.76, 14, 10));
    for (const dir of [-1, 1]) {
      const nose = new Mesh(noseGeo, ctx.materials.ceramic);
      nose.position.set(0, 0.9, dir * 2.7);
      nose.scale.set(1.0, 0.85, 1.28);
      nose.castShadow = true;
      tram.add(nose);
    }

    // Wraparound tinted panoramic glass window band
    addBox(tram, ctx, 1.62, 0.52, 4.9, 0, 1.06, 0, ctx.materials.glass, {
      cast: false,
      receive: false,
    });
    // Dark gunmetal lower maglev bogie skirt
    addBox(tram, ctx, 1.32, 0.42, 4.6, 0, 0.24, 0, ctx.materials.gunmetal);
    // Brushed brass aerodynamic roof spine
    addBox(tram, ctx, 0.48, 0.16, 4.8, 0, 1.64, 0, ctx.materials.brass);

    // Glowing cyan headlights (+Z forward) & warm amber tail lamps (-Z rear)
    addBox(tram, ctx, 0.92, 0.2, 0.14, 0, 0.84, 3.62, ctx.materials.lampCyan, { cast: false });
    addBox(tram, ctx, 0.84, 0.16, 0.14, 0, 0.84, -3.62, ctx.materials.lampWarm, { cast: false });

    monoGroup.add(tram);
    return tram;
  };

  const tram0 = buildTram(0);
  const tram1 = buildTram(1);

  root.add(monoGroup);
  return [tram0, tram1];
}

const PILLAR_COLORS: Record<PillarStatus, number> = {
  idle: 0x2d4d5e,
  running: 0xffb538,
  passed: 0x39e596,
  failed: 0xff4742,
};

export function buildCampusWorld(materials: CampusMaterials): CampusWorldBuild {
  const geometries: BufferGeometry[] = [];
  const ownedMaterials: Material[] = [];

  const ctx: BuildContext = {
    materials,
    trackGeo: <T extends BufferGeometry>(g: T): T => {
      geometries.push(g);
      return g;
    },
    trackMat: <T extends Material>(m: T): T => {
      ownedMaterials.push(m);
      return m;
    },
  };

  const group = new Group();
  group.name = "dodaios-campus-world";

  // 1. Coastal valley, water, island plateau, plaza, causeways, mountains & courtyard trees
  buildCoastalEnvironmentAndGrounds(ctx, group);

  // 2. All Six Unmistakable Architectural Districts
  const spire = buildSpireDistrict(ctx, group);
  const studio = buildStudioDistrict(ctx, group);
  const foundry = buildFoundryDistrict(ctx, group);
  const swarm = buildSwarmDistrict(ctx, group);
  const arena = buildArenaDistrict(ctx, group);
  const dock = buildDockDistrict(ctx, group);

  // 3. Elevated Monorail Ring Viaduct & 2 Capsule Trams
  const trams = buildMonorailSystem(ctx, group);

  // 4. Dedicated clickable collider volumes covering every district cleanly
  const interactiveMeshes: Mesh[] = [
    spire.plinth,
    studio.plinth,
    foundry.plinth,
    swarm.plinth,
    arena.plinth,
    dock.plinth,
  ];

  const hitMaterial = ctx.trackMat(
    new MeshBasicMaterial({
      transparent: true,
      opacity: 0,
      depthWrite: false,
      colorWrite: false,
    }),
  );

  for (const id of DISTRICT_ORDER) {
    const spec = DISTRICTS[id];
    const hitHeight = id === "spire" ? 24.5 : id === "dock" ? 19.0 : 12.0;
    const hitGeo = ctx.trackGeo(new CylinderGeometry(spec.radius, spec.radius, hitHeight, 20));
    const hitMesh = new Mesh(hitGeo, hitMaterial);
    hitMesh.name = `district-collider-${id}`;
    hitMesh.position.set(spec.center.x, spec.deckY + hitHeight * 0.5, spec.center.z);
    hitMesh.userData.districtId = id;
    group.add(hitMesh);
    interactiveMeshes.push(hitMesh);
  }

  // Reusable scratch color objects so update() allocates zero garbage per frame
  const scratchColor = new Color();
  const calmBeaconColor = new Color(0xffd27a);
  const alertBeaconColor = new Color(0xff4742);

  const update = (time: number, sim: CampusSimState, still: boolean): void => {
    const animTime = still ? 0 : time;

    // 1. Elevated Monorail Trams gliding along sim.tramAngles
    for (let i = 0; i < 2; i += 1) {
      const angle = sim.tramAngles[i] ?? i * Math.PI;
      const tram = trams[i];
      tram.position.set(
        Math.cos(angle) * MONORAIL_RADIUS,
        STRATA.monorailDeckY + 0.04,
        Math.sin(angle) * MONORAIL_RADIUS,
      );
      // Tangent for increasing angle is (-sin(a), +cos(a)); +Z forward matches atan2(dx, dz)
      tram.rotation.y = Math.atan2(-Math.sin(angle), Math.cos(angle));
    }

    // 2. Mission Control Spire holographic rings
    const spireSpeed = sim.districts.spire?.active ? 0.42 : 0.18;
    spire.handles.holoOuterRing.rotation.y = animTime * spireSpeed;
    spire.handles.holoOuterRing.rotation.x = Math.sin(animTime * 0.6) * 0.05;
    spire.handles.holoInnerRing.rotation.y = -animTime * (spireSpeed * 1.45);

    // 3. Blueprint Studio floating wireframe holograms
    for (let i = 0; i < studio.handles.holoModels.length; i += 1) {
      const holo = studio.handles.holoModels[i];
      const phase = i * 1.7;
      holo.rotation.y = animTime * 0.55 + phase;
      holo.position.y = 2.7 + Math.sin(animTime * 1.6 + phase) * 0.14;
    }

    // 4. Code Foundry overhead safety-yellow bridge gantry cranes
    const craneTravelRange = 5.4;
    for (let i = 0; i < 2; i += 1) {
      const raw = sim.foundryCraneProgress[i] ?? (i === 0 ? 0.25 : 0.75);
      const p = Math.max(0, Math.min(1, raw));
      // Keep Crane 0 in rear half (-6.0..-0.6) and Crane 1 in front half (+0.6..+6.0) so they never collide
      const zPos = i === 0 ? -6.0 + p * craneTravelRange : 0.6 + p * craneTravelRange;
      foundry.handles.craneBridges[i].position.z = zPos;
      foundry.handles.craneTrolleys[i].position.x =
        Math.sin(animTime * (0.7 + i * 0.25) + i * 2.1) * 4.4;
    }

    // 5. Sub-Agent Swarm Hangar launch pads & central holo
    swarm.handles.commandHolo.rotation.y = animTime * 0.35;
    const swarmPulse = sim.districts.swarm?.active
      ? 0.8 + Math.sin(animTime * 4.2) * 0.2
      : 0.72;
    swarm.handles.podRingMat.color.setRGB(
      0.24 * swarmPulse,
      0.88 * swarmPulse,
      1.0 * swarmPulse,
    );

    // 6. Verification & QA Arena turntable, robotic laser arms, beams & 4 status monolith pillars
    const scanSpeed = sim.qaScanning ? 0.85 : 0.16;
    arena.handles.turntable.rotation.y = animTime * scanSpeed;
    arena.handles.containmentCore.rotation.y = -animTime * (scanSpeed * 1.6);
    arena.handles.containmentCore.rotation.x = Math.sin(animTime * 0.9) * 0.18;
    arena.handles.containmentCore.position.y =
      DISTRICTS.arena.deckY + 2.75 + Math.sin(animTime * 2.1) * 0.16;

    arena.handles.laserMat.color.setHex(sim.qaLaserColor || 0x39e596);
    const beamOpacity = sim.qaScanning
      ? 0.56 + Math.sin(animTime * 8.5) * 0.18
      : 0.12;
    arena.handles.laserMat.opacity = beamOpacity;

    for (let i = 0; i < arena.handles.laserArms.length; i += 1) {
      const arm = arena.handles.laserArms[i];
      arm.rotation.x = sim.qaScanning ? Math.sin(animTime * 2.4 + i * 2.1) * 0.06 : 0;
      arena.handles.laserBeams[i].visible = sim.qaScanning || beamOpacity > 0.08;
    }

    for (const pillar of sim.qaPillars) {
      const pMat = arena.handles.pillarMats[pillar.kind];
      if (!pMat) continue;
      scratchColor.setHex(PILLAR_COLORS[pillar.status] ?? PILLAR_COLORS.idle);
      if (pillar.status === "running") {
        const pulse = 0.72 + Math.sin(animTime * 6.0) * 0.28;
        scratchColor.multiplyScalar(pulse);
      } else if (pillar.status === "failed") {
        const flash = 0.6 + Math.abs(Math.sin(animTime * 9.0)) * 0.45;
        scratchColor.multiplyScalar(flash);
      }
      pMat.color.copy(scratchColor);
    }

    // 7. Release Dock harbor cranes & Approval Beacon Lighthouse Tower
    const dockActive = Boolean(sim.districts.dock?.active);
    for (let i = 0; i < dock.handles.harborCranes.length; i += 1) {
      const baseYaw = i === 0 ? 0.55 : -0.65;
      dock.handles.harborCranes[i].rotation.y =
        baseYaw + (dockActive ? Math.sin(animTime * 0.55 + i * 1.9) * 0.28 : 0);
    }

    const intensity = Math.max(0, Math.min(1, sim.approvalBeaconIntensity));
    const lanternSpeed = 0.35 + intensity * 2.8;
    dock.handles.lanternCage.rotation.y = animTime * lanternSpeed;

    dock.handles.beaconCoreMat.color.copy(calmBeaconColor).lerp(alertBeaconColor, intensity);

    if (intensity <= 0.01) {
      dock.handles.beaconBeamMat.opacity = 0.04;
      dock.handles.beaconBeam.scale.set(0.65, 0.45, 0.65);
      dock.handles.beaconHaloInner.scale.setScalar(0.85);
      dock.handles.beaconHaloOuter.scale.setScalar(0.85);
    } else {
      const pulse = 0.65 + Math.sin(animTime * 6.5) * 0.35;
      dock.handles.beaconBeamMat.opacity = (0.24 + intensity * 0.42) * pulse;
      const beamRadiusScale = 0.85 + intensity * 0.45 + Math.sin(animTime * 5.0) * 0.1;
      dock.handles.beaconBeam.scale.set(beamRadiusScale, 0.75 + intensity * 0.45, beamRadiusScale);

      const waveA = 0.85 + ((animTime * 1.2) % 1) * 0.75 * intensity;
      const waveB = 0.85 + (((animTime * 1.2) + 0.5) % 1) * 0.9 * intensity;
      dock.handles.beaconHaloInner.scale.setScalar(waveA);
      dock.handles.beaconHaloOuter.scale.setScalar(waveB);
    }
  };

  const dispose = (): void => {
    for (const g of geometries) g.dispose();
    for (const m of ownedMaterials) m.dispose();
  };

  return {
    group,
    interactiveMeshes,
    update,
    dispose,
  };
}
