import {
  AdditiveBlending,
  BoxGeometry,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DoubleSide,
  ExtrudeGeometry,
  Group,
  Mesh,
  MeshBasicMaterial,
  OctahedronGeometry,
  RingGeometry,
  Shape,
  SphereGeometry,
  TorusGeometry,
  Vector3,
} from "three";

import { DISTRICTS, STRATA } from "./contracts";
import {
  addBox,
  addDistrictEntranceStairs,
  makeCylinderSlab,
  type BuildContext,
} from "./districtHelpers";

export interface ArenaHandles {
  turntable: Group;
  containmentCore: Group;
  laserArms: Group[];
  laserBeams: Mesh[];
  laserMat: MeshBasicMaterial;
  pillarMats: Record<"test" | "types" | "lint" | "build", MeshBasicMaterial>;
}

export interface DockHandles {
  lanternCage: Group;
  beaconCoreMat: MeshBasicMaterial;
  beaconBeam: Mesh;
  beaconHaloInner: Mesh;
  beaconHaloOuter: Mesh;
  beaconBeamMat: MeshBasicMaterial;
  harborCranes: Group[];
}

export interface SwarmHandles {
  podRingMat: MeshBasicMaterial;
  commandHolo: Group;
}

/**
 * District 4: Sub-Agent Swarm Hangar (2, 0, -42, deckY = STRATA.swarmDeckY = 1.18).
 */
export function buildSwarmDistrict(ctx: BuildContext, root: Group): { plinth: Mesh; handles: SwarmHandles } {
  const spec = DISTRICTS.swarm;
  const group = new Group();
  group.name = "district-swarm";
  group.position.set(spec.center.x, 0, spec.center.z);

  const deckY = spec.deckY; // 1.18

  // Lower concrete terraced foundation skirt (top at 0.52m, cleanly below 1.18m)
  const skirt = makeCylinderSlab(ctx, "swarm-skirt", spec.radius + 0.9, 0.02, 0.52, ctx.materials.deckConcrete, 44);
  group.add(skirt);

  // Elevated dark-slate aerospace launch terrace (top face at exact STRATA.swarmDeckY = 1.18)
  const plinth = makeCylinderSlab(ctx, "district-plinth-swarm", spec.radius, 0.52, deckY, ctx.materials.darkSlate, 44);
  plinth.userData.districtId = "swarm";
  group.add(plinth);

  // Brushed brass perimeter edge ring
  const brassRing = new Mesh(ctx.trackGeo(new TorusGeometry(spec.radius + 0.06, 0.15, 8, 48)), ctx.materials.brass);
  brassRing.rotation.x = Math.PI / 2;
  brassRing.position.y = deckY - 0.08;
  group.add(brassRing);

  // Smooth Sloped Aerospace Access Ramp facing Nexus Plaza (+Z) from y = 1.14 down to y = 0.14
  const rampShape = new Shape();
  // Profile in (z, y) extruded along X
  rampShape.moveTo(0, 0.06);
  rampShape.lineTo(6.0, 0.06);
  rampShape.lineTo(6.0, STRATA.plazaWalkY);
  rampShape.lineTo(0, deckY - 0.04);
  rampShape.closePath();

  const rampGeo = ctx.trackGeo(
    new ExtrudeGeometry(rampShape, { depth: 5.2, bevelEnabled: false }),
  );
  rampGeo.translate(0, 0, -2.6);
  rampGeo.rotateY(-Math.PI / 2);
  rampGeo.computeVertexNormals();
  const rampMesh = new Mesh(rampGeo, ctx.materials.darkSlate);
  rampMesh.name = "swarm-ramp";
  rampMesh.position.set(0, 0, spec.radius - 0.1);
  rampMesh.receiveShadow = true;
  rampMesh.castShadow = true;
  rampMesh.userData.staticSlab = true;
  group.add(rampMesh);

  // Ramp brass side rails + glowing cyan guide strips
  const rampPitch = Math.atan2(deckY - 0.04 - STRATA.plazaWalkY, 6.0);
  const rampHyp = Math.hypot(6.0, deckY - 0.04 - STRATA.plazaWalkY);
  for (const side of [-2.7, 2.7]) {
    addBox(group, ctx, 0.24, 0.34, rampHyp, side, (deckY + STRATA.plazaWalkY) * 0.5 + 0.12, spec.radius + 2.9, ctx.materials.brass, {
      rotX: rampPitch,
    });
  }
  for (const side of [-1.2, 1.2]) {
    addBox(group, ctx, 0.16, 0.04, rampHyp - 0.4, side, (deckY + STRATA.plazaWalkY) * 0.5 + 0.05, spec.radius + 2.9, ctx.materials.conduitCyan, {
      cast: false,
      receive: false,
      rotX: rampPitch,
    });
  }

  // Dedicated dynamic cyan launch-ring material for the 6 hexagonal pods
  const podRingMat = ctx.trackMat(new MeshBasicMaterial({ color: new Color(0x4be4ff) }));

  // 6 Hexagonal Honeycomb Drone Docking Pods arranged in a dramatic tiered northern semicircle
  const podArcRadius = 9.2;
  const podHeights = [0.36, 0.44, 0.52, 0.52, 0.44, 0.36] as const;
  const podRimGeo = ctx.trackGeo(new CylinderGeometry(1.76, 1.76, 0.09, 6, 1, true));
  const podGlowRingGeo = ctx.trackGeo(new RingGeometry(1.12, 1.38, 6));
  podGlowRingGeo.rotateX(-Math.PI / 2);

  for (let i = 0; i < 6; i += 1) {
    // Spanning -165 deg to -15 deg (northern semicircle facing Nexus Plaza)
    const angle = (-165 + i * 30) * (Math.PI / 180);
    const px = Math.cos(angle) * podArcRadius;
    const pz = Math.sin(angle) * podArcRadius;
    const yawToCenter = Math.atan2(-px, -pz);
    const podH = podHeights[i];

    const podGroup = new Group();
    podGroup.name = `swarm-pod-${i}`;
    podGroup.position.set(px, deckY, pz);
    podGroup.rotation.y = yawToCenter;

    // Beveled hexagonal docking platform (tiered heights eliminate coplanar overlap)
    const pad = new Mesh(
      ctx.trackGeo(new CylinderGeometry(1.68, 1.86, podH, 6)),
      ctx.materials.gunmetal,
    );
    pad.name = `swarm-pod-pad-${i}`;
    pad.position.y = podH * 0.5;
    pad.castShadow = true;
    pad.receiveShadow = true;
    pad.userData.staticSlab = true;
    podGroup.add(pad);

    // Brushed brass hexagonal collar
    const rim = new Mesh(podRimGeo, ctx.materials.brass);
    rim.position.y = podH - 0.03;
    podGroup.add(rim);

    // Glowing cyan hexagonal launch ring
    const ring = new Mesh(podGlowRingGeo, podRingMat);
    ring.position.y = podH + 0.025;
    podGroup.add(ring);

    // Angled aerospace blast deflector shield behind each pod
    addBox(podGroup, ctx, 2.35, 1.35, 0.22, 0, 1.02, -1.78, ctx.materials.ceramic, {
      rotX: -0.48,
    });
    addBox(podGroup, ctx, 2.48, 0.16, 0.28, 0, 1.6, -2.06, ctx.materials.brass, {
      rotX: -0.48,
    });
    // Twin copper hydraulic struts backing the blast deflector
    for (const sx of [-0.72, 0.72]) {
      addBox(podGroup, ctx, 0.14, 1.15, 0.14, sx, 0.65, -2.18, ctx.materials.copper, {
        rotX: 0.36,
      });
    }

    group.add(podGroup);
  }

  // Central Circular Lead Architect Command Pad (top at deckY + 0.28 = 1.46)
  const cmdPad = makeCylinderSlab(ctx, "swarm-command-pad", 3.35, deckY, deckY + 0.28, ctx.materials.ceramic, 32);
  cmdPad.position.z = 2.0;
  group.add(cmdPad);

  const cmdBrassRing = new Mesh(ctx.trackGeo(new TorusGeometry(3.38, 0.11, 8, 36)), ctx.materials.brass);
  cmdBrassRing.rotation.x = Math.PI / 2;
  cmdBrassRing.position.set(0, deckY + 0.24, 2.0);
  group.add(cmdBrassRing);

  const commandHolo = new Group();
  commandHolo.position.set(0, deckY + 0.34, 2.0);
  const cmdGlow = new Mesh(ctx.trackGeo(new RingGeometry(2.2, 2.55, 36)), ctx.materials.holoCyan);
  cmdGlow.rotation.x = -Math.PI / 2;
  commandHolo.add(cmdGlow);
  const cmdInner = new Mesh(ctx.trackGeo(new RingGeometry(1.1, 1.28, 6)), ctx.materials.holoCyan);
  cmdInner.rotation.x = -Math.PI / 2;
  cmdInner.position.y = 0.04;
  commandHolo.add(cmdInner);
  group.add(commandHolo);

  // Sleek Angled Aerospace Control Canopy framing the northern back arc
  const canopyGroup = new Group();
  canopyGroup.position.set(0, deckY, -11.4);

  // Swept wing-like ceramic canopy roof
  addBox(canopyGroup, ctx, 12.6, 0.52, 3.8, 0, 5.9, 0.2, ctx.materials.ceramic, {
    rotX: 0.16,
  });
  addBox(canopyGroup, ctx, 12.9, 0.18, 0.32, 0, 5.65, 2.05, ctx.materials.brass);

  // Forward-slanted panoramic aerospace control tower pod beneath the canopy
  addBox(canopyGroup, ctx, 7.6, 2.1, 2.6, 0, 3.8, -0.35, ctx.materials.darkSlate);
  addBox(canopyGroup, ctx, 6.8, 1.45, 0.18, 0, 3.95, 1.02, ctx.materials.glass, {
    cast: false,
    receive: false,
    rotX: -0.2,
  });
  addBox(canopyGroup, ctx, 5.8, 1.0, 0.12, 0, 3.85, 0.55, ctx.materials.screenBlueprint, {
    cast: false,
  });

  // 4 Swept gunmetal A-frame canopy pylons
  for (const px of [-5.2, -2.0, 2.0, 5.2]) {
    addBox(canopyGroup, ctx, 0.52, 6.1, 0.72, px, 2.9, -0.8, ctx.materials.gunmetal, {
      rotX: -0.18,
    });
    addBox(canopyGroup, ctx, 0.18, 6.1, 0.2, px, 2.9, -0.35, ctx.materials.brass, {
      rotX: -0.18,
    });
  }

  // Twin aerospace radar/comms dishes atop the canopy
  const dishGeo = ctx.trackGeo(new CylinderGeometry(0.95, 0.2, 0.42, 16));
  for (const dx of [-3.6, 3.6]) {
    const mast = new Mesh(ctx.trackGeo(new CylinderGeometry(0.1, 0.14, 1.3, 8)), ctx.materials.gunmetal);
    mast.position.set(dx, 6.7, -0.4);
    canopyGroup.add(mast);

    const dish = new Mesh(dishGeo, ctx.materials.ceramic);
    dish.position.set(dx, 7.45, -0.2);
    dish.rotation.x = 0.65;
    dish.castShadow = true;
    canopyGroup.add(dish);

    const needle = new Mesh(ctx.trackGeo(new SphereGeometry(0.14, 8, 6)), ctx.materials.lampCyan);
    needle.position.set(dx, 7.65, 0.18);
    canopyGroup.add(needle);
  }

  group.add(canopyGroup);
  root.add(group);
  return {
    plinth,
    handles: { podRingMat, commandHolo },
  };
}

/**
 * District 5: Verification & QA Arena (40, 0, -8).
 */
export function buildArenaDistrict(ctx: BuildContext, root: Group): { plinth: Mesh; handles: ArenaHandles } {
  const spec = DISTRICTS.arena;
  const group = new Group();
  group.name = "district-arena";
  group.position.set(spec.center.x, 0, spec.center.z);

  const deckY = spec.deckY; // 0.62
  const yawToPlaza = Math.atan2(-spec.center.x, -spec.center.z);

  const plinth = makeCylinderSlab(ctx, "district-plinth-arena", spec.radius, 0.02, deckY, ctx.materials.deckConcrete, 48);
  plinth.userData.districtId = "arena";
  group.add(plinth);

  const rim = new Mesh(ctx.trackGeo(new TorusGeometry(spec.radius + 0.06, 0.16, 8, 48)), ctx.materials.brass);
  rim.rotation.x = Math.PI / 2;
  rim.position.y = deckY - 0.1;
  group.add(rim);

  addDistrictEntranceStairs(group, ctx, "arena", spec.radius, yawToPlaza);

  const oriented = new Group();
  oriented.rotation.y = yawToPlaza;
  group.add(oriented);

  // Emerald floor diagnostic calibration ring
  const floorRing = new Mesh(ctx.trackGeo(new RingGeometry(5.2, 5.48, 48)), ctx.materials.conduitEmerald);
  floorRing.rotation.x = -Math.PI / 2;
  floorRing.position.y = deckY + STRATA.decalOffsetY;
  oriented.add(floorRing);

  // Circular Glass-and-Titanium Open-Top Diagnostic Chamber (radius 10.8m)
  const chamberRadius = 10.8;
  const ribCount = 8;
  for (let i = 0; i < ribCount; i += 1) {
    const a = (i / ribCount) * Math.PI * 2 + Math.PI / 8;
    const ribGroup = new Group();
    ribGroup.rotation.y = a;

    // Gunmetal footing
    addBox(ribGroup, ctx, 1.0, 1.2, 1.35, 0, deckY + 0.6, chamberRadius, ctx.materials.gunmetal);
    // Vertical titanium/ceramic structural rib curving gently inward
    addBox(ribGroup, ctx, 0.72, 6.4, 0.92, 0, deckY + 4.1, chamberRadius - 0.25, ctx.materials.ceramic, {
      rotX: -0.1,
    });
    // Brushed brass exterior rib accent
    addBox(ribGroup, ctx, 0.24, 6.6, 0.28, 0, deckY + 4.1, chamberRadius + 0.22, ctx.materials.brass, {
      rotX: -0.1,
    });
    // Upper inward cantilever bracket supporting the open crown ring
    addBox(ribGroup, ctx, 0.64, 0.65, 2.1, 0, deckY + 7.25, chamberRadius - 1.2, ctx.materials.gunmetal);

    oriented.add(ribGroup);
  }

  // Curved glass observation wall segments (leave +Z entrance portal open!)
  const glassArc = (Math.PI * 2) / ribCount;
  const wallGlassGeo = ctx.trackGeo(
    new CylinderGeometry(chamberRadius - 0.15, chamberRadius - 0.15, 4.5, 10, 1, true, 0, glassArc - 0.12),
  );
  for (let i = 0; i < ribCount; i += 1) {
    // Skip the segment facing +Z (entrance doorway toward Nexus Plaza)
    if (i === 0) continue;
    const seg = new Mesh(wallGlassGeo, ctx.materials.glass);
    seg.position.y = deckY + 2.85;
    seg.rotation.y = i * glassArc - glassArc * 0.5 + 0.06;
    oriented.add(seg);
  }

  // Open circular crown halo ring (top of chamber, completely open center for bird's-eye view!)
  const crownTorus = new Mesh(ctx.trackGeo(new TorusGeometry(chamberRadius - 1.35, 0.42, 12, 48)), ctx.materials.ceramic);
  crownTorus.rotation.x = Math.PI / 2;
  crownTorus.position.y = deckY + 7.45;
  crownTorus.castShadow = true;
  oriented.add(crownTorus);

  const crownBrass = new Mesh(ctx.trackGeo(new TorusGeometry(chamberRadius - 0.9, 0.14, 8, 48)), ctx.materials.brass);
  crownBrass.rotation.x = Math.PI / 2;
  crownBrass.position.y = deckY + 7.45;
  oriented.add(crownBrass);

  // Heavy Rotating Central Brass Diagnostic Turntable (top at deckY + 0.50 = 1.12)
  const turntable = new Group();
  turntable.name = "arena-turntable-group";
  turntable.position.set(0, deckY, 0);

  const tableDrum = makeCylinderSlab(ctx, "arena-turntable", 4.15, 0.0, 0.5, ctx.materials.gunmetal, 32);
  turntable.add(tableDrum);

  const brassPlatter = new Mesh(ctx.trackGeo(new TorusGeometry(3.92, 0.16, 10, 36)), ctx.materials.brass);
  brassPlatter.rotation.x = Math.PI / 2;
  brassPlatter.position.y = 0.48;
  turntable.add(brassPlatter);

  // Brass gear notches around the turntable rim so rotation reads crisply
  const toothGeo = ctx.trackGeo(new BoxGeometry(0.42, 0.24, 0.65));
  for (let i = 0; i < 12; i += 1) {
    const a = (i / 12) * Math.PI * 2;
    const tooth = new Mesh(toothGeo, ctx.materials.brass);
    tooth.position.set(Math.cos(a) * 4.12, 0.28, Math.sin(a) * 4.12);
    tooth.rotation.y = -a + Math.PI * 0.5;
    turntable.add(tooth);
  }
  oriented.add(turntable);

  // Suspended Glowing Containment Cube floating above the turntable (y = deckY + 2.75)
  const targetY = deckY + 2.75;
  const containmentCore = new Group();
  containmentCore.position.set(0, targetY, 0);

  const cubeInner = new Mesh(ctx.trackGeo(new BoxGeometry(1.55, 1.55, 1.55)), ctx.materials.holoEmerald);
  containmentCore.add(cubeInner);

  const cubeGlass = new Mesh(ctx.trackGeo(new BoxGeometry(1.95, 1.95, 1.95)), ctx.materials.glass);
  containmentCore.add(cubeGlass);

  const gimbalRing1 = new Mesh(ctx.trackGeo(new TorusGeometry(1.82, 0.08, 8, 28)), ctx.materials.brass);
  containmentCore.add(gimbalRing1);

  const gimbalRing2 = new Mesh(ctx.trackGeo(new TorusGeometry(2.12, 0.06, 8, 28)), ctx.materials.brass);
  gimbalRing2.rotation.x = Math.PI / 2;
  containmentCore.add(gimbalRing2);

  oriented.add(containmentCore);

  // 3 Articulated Overhead Robotic Laser Arms + Dynamic Additive Laser Beams
  const laserMat = ctx.trackMat(
    new MeshBasicMaterial({
      color: new Color(0x39e596),
      transparent: true,
      opacity: 0.68,
      blending: AdditiveBlending,
      depthWrite: false,
      side: DoubleSide,
    }),
  );

  const laserArms: Group[] = [];
  const laserBeams: Mesh[] = [];
  const armAngles = [Math.PI * 0.35, Math.PI * 1.02, Math.PI * 1.68];
  const mountR = chamberRadius - 1.55;
  const mountY = deckY + 7.2;

  for (let i = 0; i < 3; i += 1) {
    const a = armAngles[i];
    const armPivot = new Group();
    armPivot.position.set(Math.cos(a) * mountR, mountY, Math.sin(a) * mountR);
    armPivot.rotation.y = Math.atan2(-Math.cos(a), -Math.sin(a));

    // Gunmetal turret collar
    const turret = new Mesh(ctx.trackGeo(new CylinderGeometry(0.46, 0.56, 0.65, 10)), ctx.materials.gunmetal);
    armPivot.add(turret);

    // Articulated upper brass boom + ceramic forearm angled inward toward center cube
    const boom = new Group();
    boom.position.set(0, -0.3, 0);
    addBox(boom, ctx, 0.34, 0.34, 2.4, 0, -0.45, 1.15, ctx.materials.brass, { rotX: 0.38 });
    addBox(boom, ctx, 0.28, 0.28, 2.0, 0, -1.35, 2.85, ctx.materials.ceramic, { rotX: 0.62 });

    // Copper laser emitter nozzle
    const nozzle = new Mesh(ctx.trackGeo(new CylinderGeometry(0.14, 0.24, 0.55, 8)), ctx.materials.copper);
    nozzle.position.set(0, -1.92, 3.62);
    nozzle.rotation.x = Math.PI * 0.5 + 0.62;
    boom.add(nozzle);

    // Additive laser beam from emitter nozzle directly to the containment cube
    const emitterLocal = new Vector3(0, -2.15, 3.85);
    const targetLocal = new Vector3(0, targetY - mountY + 0.3, mountR);
    const beamVec = targetLocal.clone().sub(emitterLocal);
    const beamLen = beamVec.length();
    const beamGeo = ctx.trackGeo(new CylinderGeometry(0.055, 0.16, beamLen, 8, 1, true));
    const beamMesh = new Mesh(beamGeo, laserMat);
    beamMesh.position.copy(emitterLocal).addScaledVector(beamVec, 0.5);
    beamMesh.quaternion.setFromUnitVectors(new Vector3(0, 1, 0), beamVec.clone().normalize());
    boom.add(beamMesh);

    armPivot.add(boom);
    oriented.add(armPivot);
    laserArms.push(boom);
    laserBeams.push(beamMesh);
  }

  // 4 Tall Sleek Status Monolith Pillars (test, types, lint, build)
  const pillarKinds: Array<"test" | "types" | "lint" | "build"> = ["test", "types", "lint", "build"];
  const pillarAngles = [Math.PI * 0.24, Math.PI * 0.76, -Math.PI * 0.76, -Math.PI * 0.24];
  const pillarRadius = 6.75;

  const pillarMats = {} as Record<"test" | "types" | "lint" | "build", MeshBasicMaterial>;

  for (let i = 0; i < pillarKinds.length; i += 1) {
    const kind = pillarKinds[i];
    const a = pillarAngles[i];
    const px = Math.cos(a) * pillarRadius;
    const pz = Math.sin(a) * pillarRadius;

    const pMat = ctx.trackMat(new MeshBasicMaterial({ color: new Color(0x2d4d5e) }));
    pillarMats[kind] = pMat;

    const pillar = new Group();
    pillar.name = `qa-pillar-${kind}`;
    pillar.position.set(px, deckY, pz);
    pillar.rotation.y = Math.atan2(-px, -pz);

    // Pedestal base
    addBox(pillar, ctx, 1.32, 0.55, 1.32, 0, 0.275, 0, ctx.materials.darkSlate);
    // Tall sleek tapered ceramic obelisk spine
    addBox(pillar, ctx, 0.88, 5.4, 0.88, 0, 3.25, 0, ctx.materials.ceramic);
    // Vertical glowing status light bars on front & back + sides
    addBox(pillar, ctx, 0.36, 4.75, 0.94, 0, 3.25, 0, pMat, { cast: false });
    addBox(pillar, ctx, 0.94, 4.75, 0.36, 0, 3.25, 0, pMat, { cast: false });
    // Brushed brass crown cap + glowing top beacon crystal
    addBox(pillar, ctx, 1.06, 0.28, 1.06, 0, 6.08, 0, ctx.materials.brass);
    const crystal = new Mesh(ctx.trackGeo(new OctahedronGeometry(0.36, 0)), pMat);
    crystal.position.y = 6.62;
    pillar.add(crystal);

    oriented.add(pillar);
  }

  root.add(group);
  return {
    plinth,
    handles: {
      turntable,
      containmentCore,
      laserArms,
      laserBeams,
      laserMat,
      pillarMats,
    },
  };
}

/**
 * District 6: Approval Beacon Plaza & Release Dock (28, 0, 34).
 */
export function buildDockDistrict(ctx: BuildContext, root: Group): { plinth: Mesh; handles: DockHandles } {
  const spec = DISTRICTS.dock;
  const group = new Group();
  group.name = "district-dock";
  group.position.set(spec.center.x, 0, spec.center.z);

  const deckY = spec.deckY; // 0.62
  // +Z points out over the southeastern harbor water; -Z faces Nexus Plaza
  const yawToHarbor = Math.atan2(spec.center.x, spec.center.z);
  const yawToPlaza = yawToHarbor + Math.PI;

  // Deep quay plinth anchored cleanly down into the coastal harbor basin
  const plinth = makeCylinderSlab(ctx, "district-plinth-dock", spec.radius, -2.3, deckY, ctx.materials.deckConcrete, 44);
  plinth.userData.districtId = "dock";
  group.add(plinth);

  const rim = new Mesh(ctx.trackGeo(new TorusGeometry(spec.radius + 0.06, 0.16, 8, 48)), ctx.materials.brass);
  rim.rotation.x = Math.PI / 2;
  rim.position.y = deckY - 0.1;
  group.add(rim);

  addDistrictEntranceStairs(group, ctx, "dock", spec.radius, yawToPlaza);

  const oriented = new Group();
  oriented.rotation.y = yawToHarbor;
  group.add(oriented);

  // Waterside Shipping Pier extending out over the gleaming blue harbor water (top face at y = 0.72)
  addBox(oriented, ctx, 9.6, 0.42, 12.6, 0, 0.51, 16.4, ctx.materials.terracotta, {
    name: "dock-pier",
    cast: true,
    receive: true,
    staticSlab: true,
  });
  // Pier gunmetal side bumpers
  for (const side of [-4.85, 4.85]) {
    addBox(oriented, ctx, 0.28, 0.52, 12.8, side, 0.48, 16.4, ctx.materials.gunmetal);
  }
  addBox(oriented, ctx, 9.9, 0.52, 0.32, 0, 0.48, 22.75, ctx.materials.gunmetal);

  // 8 Heavy harbor pilings descending from the pier down into the blue water
  const pilingGeo = ctx.trackGeo(new CylinderGeometry(0.42, 0.5, 3.0, 10));
  const bollardGeo = ctx.trackGeo(new CylinderGeometry(0.18, 0.22, 0.56, 8));
  const bollardCapGeo = ctx.trackGeo(new CylinderGeometry(0.24, 0.24, 0.12, 8));

  for (const pz of [11.6, 15.0, 18.4, 21.8]) {
    for (const px of [-4.2, 4.2]) {
      const piling = new Mesh(pilingGeo, ctx.materials.darkSlate);
      piling.position.set(px, -1.1, pz);
      piling.castShadow = true;
      oriented.add(piling);

      const bollard = new Mesh(bollardGeo, ctx.materials.brass);
      bollard.position.set(px * 1.04, 1.0, pz);
      bollard.castShadow = true;
      oriented.add(bollard);

      const cap = new Mesh(bollardCapGeo, ctx.materials.gunmetal);
      cap.position.set(px * 1.04, 1.3, pz);
      oriented.add(cap);
    }
  }

  // 2 Stylized Harbor Loading Cranes on the pier
  const harborCranes: Group[] = [];
  for (const [idx, cx, cz] of [
    [0, -3.5, 14.5],
    [1, 3.5, 18.6],
  ] as const) {
    const craneBase = new Group();
    craneBase.position.set(cx, 0.72, cz);

    // Gunmetal gantry leg frame
    addBox(craneBase, ctx, 2.1, 2.2, 2.1, 0, 1.1, 0, ctx.materials.gunmetal);

    // Swiveling upper crane cab + angled yellow lattice jib
    const slew = new Group();
    slew.position.set(0, 2.35, 0);
    slew.rotation.y = idx === 0 ? 0.55 : -0.65;

    addBox(slew, ctx, 1.5, 1.25, 1.9, 0, 0.62, -0.2, ctx.materials.safetyYellow);
    addBox(slew, ctx, 1.1, 0.7, 0.12, 0, 0.7, 0.78, ctx.materials.glass, { cast: false });
    // Angled crane boom arm
    addBox(slew, ctx, 0.44, 0.48, 6.2, 0, 2.25, 2.4, ctx.materials.safetyYellow, { rotX: -0.52 });
    addBox(slew, ctx, 0.24, 0.24, 6.2, 0, 2.52, 2.4, ctx.materials.brass, { rotX: -0.52 });
    // Hoist cable + hook block
    const line = new Mesh(ctx.trackGeo(new CylinderGeometry(0.04, 0.04, 2.4, 6)), ctx.materials.brass);
    line.position.set(0, 2.55, 4.9);
    slew.add(line);
    addBox(slew, ctx, 0.52, 0.42, 0.52, 0, 1.25, 4.9, ctx.materials.gunmetal);

    craneBase.add(slew);
    oriented.add(craneBase);
    harborCranes.push(slew);
  }

  // Neatly Arranged Glowing Verified Cargo Crates (OrderArtifact Shipment Bay)
  const crateSpecs: Array<{ x: number; y: number; z: number; yaw: number }> = [
    { x: -3.2, y: deckY, z: 4.4, yaw: 0.05 },
    { x: -1.1, y: deckY, z: 4.4, yaw: -0.04 },
    { x: -2.1, y: deckY + 1.26, z: 4.4, yaw: 0.08 },
    { x: -3.2, y: deckY, z: 7.2, yaw: 0.0 },
    { x: -1.1, y: deckY, z: 7.2, yaw: 0.06 },
    { x: 0.8, y: 0.72, z: 13.6, yaw: 0.04 },
    { x: -0.6, y: 0.72, z: 16.8, yaw: -0.06 },
  ];

  for (const cs of crateSpecs) {
    const crate = new Group();
    crate.position.set(cs.x, cs.y, cs.z);
    crate.rotation.y = cs.yaw;
    addBox(crate, ctx, 1.72, 1.24, 1.38, 0, 0.62, 0, ctx.materials.ceramic);
    addBox(crate, ctx, 1.8, 0.22, 1.46, 0, 0.14, 0, ctx.materials.gunmetal);
    addBox(crate, ctx, 1.8, 0.22, 1.46, 0, 1.12, 0, ctx.materials.gunmetal);
    // Glowing emerald verified artifact strip
    addBox(crate, ctx, 1.4, 0.16, 1.42, 0, 0.64, 0, ctx.materials.lampEmerald, { cast: false });
    oriented.add(crate);
  }

  // Release Drone Launch Pad (top at y = 0.78, 0.16m above deckY)
  const dronePad = makeCylinderSlab(ctx, "dock-drone-pad", 3.65, deckY, 0.78, ctx.materials.darkSlate, 32);
  dronePad.position.x = 5.4;
  dronePad.position.z = 2.2;
  oriented.add(dronePad);

  const padRing = new Mesh(ctx.trackGeo(new RingGeometry(2.6, 3.05, 32)), ctx.materials.conduitCrimson);
  padRing.rotation.x = -Math.PI / 2;
  padRing.position.set(5.4, 0.78 + STRATA.decalOffsetY, 2.2);
  oriented.add(padRing);

  const padInnerRing = new Mesh(ctx.trackGeo(new RingGeometry(1.05, 1.28, 24)), ctx.materials.conduitAmber);
  padInnerRing.rotation.x = -Math.PI / 2;
  padInnerRing.position.set(5.4, 0.78 + STRATA.decalOffsetY, 2.2);
  oriented.add(padInnerRing);

  // Unmistakable Approval Beacon Lighthouse Tower on the plaza-facing corner of Dock
  const tower = new Group();
  tower.name = "approval-beacon-tower";
  tower.position.set(-5.6, deckY, -6.4);

  // Heavy octagonal stepped base + tapering lighthouse shaft
  const towerBase = new Mesh(ctx.trackGeo(new CylinderGeometry(2.35, 2.85, 2.4, 8)), ctx.materials.darkSlate);
  towerBase.position.y = 1.2;
  towerBase.castShadow = true;
  towerBase.receiveShadow = true;
  tower.add(towerBase);

  const towerShaft = new Mesh(ctx.trackGeo(new CylinderGeometry(1.48, 2.22, 10.6, 8)), ctx.materials.ceramic);
  towerShaft.position.y = 7.7;
  towerShaft.castShadow = true;
  towerShaft.receiveShadow = true;
  tower.add(towerShaft);

  // Decorative architectural copper & brass bands up the lighthouse shaft
  for (const [ry, rr] of [
    [4.4, 2.08],
    [7.8, 1.85],
    [11.2, 1.62],
  ] as const) {
    const band = new Mesh(ctx.trackGeo(new TorusGeometry(rr, 0.13, 8, 24)), ctx.materials.copper);
    band.rotation.x = Math.PI / 2;
    band.position.y = ry;
    tower.add(band);
  }

  // Warm vertical lighthouse staircase slit windows
  for (let i = 0; i < 4; i += 1) {
    const a = (i / 4) * Math.PI * 2;
    const slit = new Mesh(ctx.trackGeo(new BoxGeometry(0.24, 1.35, 0.14)), ctx.materials.lampWarm);
    slit.position.set(Math.cos(a) * 1.92, 6.2 + (i % 2) * 2.4, Math.sin(a) * 1.92);
    slit.rotation.y = -a + Math.PI * 0.5;
    tower.add(slit);
  }

  // Gallery deck + brass handrail at y = 13.1
  const gallery = new Mesh(ctx.trackGeo(new CylinderGeometry(2.35, 1.65, 0.65, 16)), ctx.materials.darkSlate);
  gallery.position.y = 13.25;
  gallery.castShadow = true;
  tower.add(gallery);

  const rail = new Mesh(ctx.trackGeo(new TorusGeometry(2.26, 0.08, 8, 28)), ctx.materials.brass);
  rail.rotation.x = Math.PI / 2;
  rail.position.y = 14.15;
  tower.add(rail);

  // Rotating Brass Lantern Cage + Dynamic Core
  const lanternCage = new Group();
  lanternCage.position.y = 14.95;

  const beaconCoreMat = ctx.trackMat(new MeshBasicMaterial({ color: new Color(0xffd27a) }));
  const lanternCore = new Mesh(ctx.trackGeo(new CylinderGeometry(0.88, 0.88, 2.15, 16)), beaconCoreMat);
  lanternCage.add(lanternCore);

  const lanternGlass = new Mesh(ctx.trackGeo(new CylinderGeometry(1.42, 1.42, 2.45, 16, 1, true)), ctx.materials.glassWarm);
  lanternCage.add(lanternGlass);

  const cageRibGeo = ctx.trackGeo(new BoxGeometry(0.14, 2.55, 0.2));
  for (let i = 0; i < 6; i += 1) {
    const a = (i / 6) * Math.PI * 2;
    const rib = new Mesh(cageRibGeo, ctx.materials.brass);
    rib.position.set(Math.cos(a) * 1.48, 0, Math.sin(a) * 1.48);
    rib.rotation.y = -a + Math.PI * 0.5;
    lanternCage.add(rib);
  }
  tower.add(lanternCage);

  // Crowning copper lantern dome + spire finial
  const capDome = new Mesh(ctx.trackGeo(new ConeGeometry(1.72, 1.75, 16)), ctx.materials.copper);
  capDome.position.y = 17.05;
  capDome.castShadow = true;
  tower.add(capDome);

  const finial = new Mesh(ctx.trackGeo(new CylinderGeometry(0.06, 0.14, 1.6, 8)), ctx.materials.brass);
  finial.position.y = 18.6;
  tower.add(finial);

  // Dramatic Translucent Pulsing Alert Beam & Concentric Halo Rings (driven by sim.approvalBeaconIntensity)
  const beaconBeamMat = ctx.trackMat(
    new MeshBasicMaterial({
      color: new Color(0xff4742),
      transparent: true,
      opacity: 0.04,
      blending: AdditiveBlending,
      depthWrite: false,
      side: DoubleSide,
    }),
  );

  const beaconBeam = new Mesh(
    ctx.trackGeo(new CylinderGeometry(3.2, 1.15, 17.0, 20, 1, true)),
    beaconBeamMat,
  );
  beaconBeam.position.y = 23.6;
  tower.add(beaconBeam);

  const beaconHaloInner = new Mesh(ctx.trackGeo(new TorusGeometry(2.6, 0.16, 8, 32)), beaconBeamMat);
  beaconHaloInner.rotation.x = Math.PI / 2;
  beaconHaloInner.position.y = 15.0;
  tower.add(beaconHaloInner);

  const beaconHaloOuter = new Mesh(ctx.trackGeo(new TorusGeometry(4.2, 0.12, 8, 36)), beaconBeamMat);
  beaconHaloOuter.rotation.x = Math.PI / 2;
  beaconHaloOuter.position.y = 15.0;
  tower.add(beaconHaloOuter);

  oriented.add(tower);
  root.add(group);

  return {
    plinth,
    handles: {
      lanternCage,
      beaconCoreMat,
      beaconBeam,
      beaconHaloInner,
      beaconHaloOuter,
      beaconBeamMat,
      harborCranes,
    },
  };
}
