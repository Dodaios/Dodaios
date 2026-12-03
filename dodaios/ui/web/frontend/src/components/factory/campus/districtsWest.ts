import {
  BoxGeometry,
  CylinderGeometry,
  EdgesGeometry,
  Group,
  IcosahedronGeometry,
  LineSegments,
  Mesh,
  MeshBasicMaterial,
  OctahedronGeometry,
  RingGeometry,
  SphereGeometry,
  TorusGeometry,
} from "three";

import { DISTRICTS, STRATA } from "./contracts";
import {
  addBox,
  addDistrictEntranceStairs,
  addPottedOrnamentalTree,
  makeCylinderSlab,
  type BuildContext,
} from "./districtHelpers";

export interface FoundryHandles {
  craneBridges: [Group, Group];
  craneTrolleys: [Group, Group];
  forgeGlows: Mesh[];
}

export interface StudioHandles {
  holoModels: Group[];
}

export interface SpireHandles {
  holoOuterRing: Group;
  holoInnerRing: Group;
}

/**
 * District 1: Central Nexus Plaza & Mission Control Spire (0, 0, 0).
 */
export function buildSpireDistrict(ctx: BuildContext, root: Group): { plinth: Mesh; handles: SpireHandles } {
  const spec = DISTRICTS.spire;
  const group = new Group();
  group.name = "district-spire";
  group.position.set(spec.center.x, 0, spec.center.z);

  const deckY = spec.deckY; // 0.62

  // Primary stepped travertine plinth deck
  const plinth = makeCylinderSlab(ctx, "district-plinth-spire", spec.radius, 0.02, deckY, ctx.materials.plazaTile, 48);
  plinth.userData.districtId = "spire";
  group.add(plinth);

  // Brushed brass architectural bevel ring around the plinth edge
  const brassRimGeo = ctx.trackGeo(new TorusGeometry(spec.radius + 0.08, 0.16, 10, 56));
  brassRimGeo.rotateX(Math.PI / 2);
  const brassRim = new Mesh(brassRimGeo, ctx.materials.brass);
  brassRim.position.y = deckY - 0.12;
  group.add(brassRim);

  // Concentric brass & cyan compass inlay rings on the Spire plaza deck
  const innerCompass = new Mesh(ctx.trackGeo(new RingGeometry(8.6, 8.92, 48)), ctx.materials.conduitCyan);
  innerCompass.rotation.x = -Math.PI / 2;
  innerCompass.position.y = deckY + STRATA.decalOffsetY;
  group.add(innerCompass);

  const outerBrassTrim = new Mesh(ctx.trackGeo(new TorusGeometry(11.4, 0.09, 8, 48)), ctx.materials.brass);
  outerBrassTrim.rotation.x = Math.PI / 2;
  outerBrassTrim.position.y = deckY + 0.09;
  group.add(outerBrassTrim);

  // 4 stepped stone approaches from Nexus Plaza (0.14) up to Spire plinth (0.62)
  const stairAngles = [Math.PI * 0.25, Math.PI * 0.75, Math.PI * 1.25, Math.PI * 1.75];
  for (let i = 0; i < stairAngles.length; i += 1) {
    addDistrictEntranceStairs(group, ctx, "spire", spec.radius, stairAngles[i]);
  }

  // 4 curved terracotta garden planter beds in the outer Nexus Plaza quadrants (clear of causeways)
  const gardenAngles = [0.32, 1.82, -2.14, -0.82];
  const planterArcGeo = ctx.trackGeo(new CylinderGeometry(1.35, 1.2, 0.56, 8));
  for (let i = 0; i < gardenAngles.length; i += 1) {
    const a = gardenAngles[i];
    const gr = 15.6;
    const gx = Math.cos(a) * gr;
    const gz = Math.sin(a) * gr;

    const bed = new Mesh(planterArcGeo, ctx.materials.terracotta);
    bed.position.set(gx, STRATA.plazaWalkY + 0.28, gz);
    bed.scale.set(1.65, 1, 0.9);
    bed.rotation.y = -a + Math.PI * 0.5;
    bed.castShadow = true;
    bed.receiveShadow = true;
    group.add(bed);

    addPottedOrnamentalTree(group, ctx, gx, STRATA.plazaWalkY + 0.48, gz, 0.78);
  }

  // Tiered Command Spire Base Lobby (y = 0.62 .. 3.4)
  const podiumBase = new Mesh(ctx.trackGeo(new CylinderGeometry(5.1, 5.8, 1.0, 12)), ctx.materials.darkSlate);
  podiumBase.position.y = deckY + 0.5;
  podiumBase.castShadow = true;
  podiumBase.receiveShadow = true;
  group.add(podiumBase);

  const lobbyCore = new Mesh(ctx.trackGeo(new CylinderGeometry(4.2, 4.3, 2.2, 12)), ctx.materials.lampWarm);
  lobbyCore.position.y = deckY + 2.05;
  group.add(lobbyCore);

  const lobbyGlass = new Mesh(ctx.trackGeo(new CylinderGeometry(4.75, 4.85, 2.3, 24, 1, true)), ctx.materials.glassWarm);
  lobbyGlass.position.y = deckY + 2.1;
  group.add(lobbyGlass);

  const lobbyCrown = new Mesh(ctx.trackGeo(new CylinderGeometry(5.2, 4.9, 0.55, 12)), ctx.materials.ceramic);
  lobbyCrown.position.y = deckY + 3.45;
  lobbyCrown.castShadow = true;
  group.add(lobbyCrown);

  // Central fluted gunmetal elevator shaft (y = 3.8 .. 15.2)
  const shaft = new Mesh(ctx.trackGeo(new CylinderGeometry(2.35, 2.75, 11.4, 16)), ctx.materials.gunmetal);
  shaft.position.y = 9.5;
  shaft.castShadow = true;
  shaft.receiveShadow = true;
  group.add(shaft);

  // Vertical glowing cyan telemetry spines along the shaft
  const spineGeo = ctx.trackGeo(new BoxGeometry(0.18, 9.2, 0.24));
  for (let i = 0; i < 4; i += 1) {
    const a = (i / 4) * Math.PI * 2 + Math.PI * 0.25;
    const spine = new Mesh(spineGeo, ctx.materials.lampCyan);
    spine.position.set(Math.cos(a) * 2.55, 8.6, Math.sin(a) * 2.55);
    spine.rotation.y = -a + Math.PI * 0.5;
    group.add(spine);
  }

  // 4 Sweeping Tapered Gunmetal-and-Ceramic Buttress Legs supporting the Bridge
  for (let i = 0; i < 4; i += 1) {
    const a = (i / 4) * Math.PI * 2;
    const legGroup = new Group();
    legGroup.rotation.y = a;

    // Lower gunmetal foot anchor
    addBox(legGroup, ctx, 1.5, 1.4, 2.6, 0, deckY + 0.7, 6.8, ctx.materials.gunmetal);
    // Main inclined ceramic structural fin
    addBox(legGroup, ctx, 1.15, 10.6, 1.75, 0, 5.9, 5.35, ctx.materials.ceramic, {
      rotX: -0.22,
    });
    // Outer brushed brass accent blade
    addBox(legGroup, ctx, 0.32, 10.9, 0.42, 0, 6.0, 6.28, ctx.materials.brass, {
      rotX: -0.22,
    });
    // Upper gunmetal knee strut into the Overseer Bridge
    addBox(legGroup, ctx, 0.9, 2.8, 1.1, 0, 10.6, 4.7, ctx.materials.gunmetal, {
      rotX: 0.34,
    });

    group.add(legGroup);
  }

  // Panoramic Overseer Glass Bridge Ring (y = 9.8 .. 12.6, r = 5.8)
  const bridgeFloor = new Mesh(ctx.trackGeo(new CylinderGeometry(5.95, 5.2, 0.65, 32)), ctx.materials.ceramic);
  bridgeFloor.name = "spire-bridge-floor";
  bridgeFloor.position.y = 10.1;
  bridgeFloor.castShadow = true;
  bridgeFloor.receiveShadow = true;
  bridgeFloor.userData.staticSlab = true;
  group.add(bridgeFloor);

  const bridgeBrassBelt = new Mesh(ctx.trackGeo(new TorusGeometry(5.95, 0.14, 10, 48)), ctx.materials.brass);
  bridgeBrassBelt.rotation.x = Math.PI / 2;
  bridgeBrassBelt.position.y = 10.42;
  group.add(bridgeBrassBelt);

  // Warm illuminated interior command core inside the bridge
  const bridgeWarmCore = new Mesh(ctx.trackGeo(new CylinderGeometry(4.5, 4.5, 1.75, 24)), ctx.materials.lampWarm);
  bridgeWarmCore.position.y = 11.35;
  group.add(bridgeWarmCore);

  // Panoramic glass observation band
  const bridgeGlass = new Mesh(ctx.trackGeo(new CylinderGeometry(5.78, 5.58, 2.05, 32, 1, true)), ctx.materials.glassWarm);
  bridgeGlass.position.y = 11.42;
  group.add(bridgeGlass);

  // 12 Angled brushed brass window mullions around the Overseer Bridge
  const mullionGeo = ctx.trackGeo(new BoxGeometry(0.18, 2.25, 0.28));
  for (let i = 0; i < 12; i += 1) {
    const a = (i / 12) * Math.PI * 2;
    const m = new Mesh(mullionGeo, ctx.materials.brass);
    m.position.set(Math.cos(a) * 5.72, 11.42, Math.sin(a) * 5.72);
    m.rotation.y = -a + Math.PI * 0.5;
    m.rotation.x = -0.1;
    m.castShadow = true;
    group.add(m);
  }

  // Cantilevered Overseer Bridge Roof
  const bridgeRoof = new Mesh(ctx.trackGeo(new CylinderGeometry(5.4, 6.15, 0.62, 32)), ctx.materials.ceramic);
  bridgeRoof.name = "spire-bridge-roof";
  bridgeRoof.position.y = 12.68;
  bridgeRoof.castShadow = true;
  bridgeRoof.receiveShadow = true;
  bridgeRoof.userData.staticSlab = true;
  group.add(bridgeRoof);

  // Upper Crown Drum (y = 13.0 .. 15.3)
  const crownDrum = new Mesh(ctx.trackGeo(new CylinderGeometry(3.95, 4.45, 2.3, 24)), ctx.materials.darkSlate);
  crownDrum.position.y = 14.15;
  crownDrum.castShadow = true;
  group.add(crownDrum);

  const crownRim = new Mesh(ctx.trackGeo(new TorusGeometry(3.96, 0.16, 10, 40)), ctx.materials.brass);
  crownRim.rotation.x = Math.PI / 2;
  crownRim.position.y = 15.28;
  group.add(crownRim);

  // Gleaming Geodesic Glass-and-Brass Dome (y = 15.2 .. 19.2)
  const domeRadius = 3.85;
  const domeGeo = ctx.trackGeo(new IcosahedronGeometry(domeRadius, 1));
  const domeGlass = new Mesh(domeGeo, ctx.materials.glass);
  domeGlass.position.y = 15.25;
  domeGlass.scale.set(1, 1.05, 1);
  group.add(domeGlass);

  // Geodesic brass structural lattice over the glass dome
  const domeWireGeo = ctx.trackGeo(new EdgesGeometry(domeGeo));
  const domeLatticeMat = ctx.trackMat(new MeshBasicMaterial({ color: 0xd9a84e }));
  const domeLattice = new LineSegments(domeWireGeo, domeLatticeMat);
  domeLattice.position.copy(domeGlass.position);
  domeLattice.scale.set(1.015, 1.065, 1.015);
  group.add(domeLattice);

  // Warm inner observatory core glowing beneath the geodesic dome
  const domeHeart = new Mesh(ctx.trackGeo(new OctahedronGeometry(1.55, 0)), ctx.materials.lampCyan);
  domeHeart.position.y = 16.4;
  group.add(domeHeart);

  // Crowning Antenna Spire (y = 19.2 .. 24.6)
  const mast = new Mesh(ctx.trackGeo(new CylinderGeometry(0.08, 0.34, 5.4, 12)), ctx.materials.brass);
  mast.position.y = 21.85;
  mast.castShadow = true;
  group.add(mast);

  for (const [ry, rr] of [
    [20.4, 1.15],
    [22.0, 0.78],
  ] as const) {
    const halo = new Mesh(ctx.trackGeo(new TorusGeometry(rr, 0.07, 8, 24)), ctx.materials.brass);
    halo.rotation.x = Math.PI / 2;
    halo.position.y = ry;
    group.add(halo);
  }

  const spireTip = new Mesh(ctx.trackGeo(new SphereGeometry(0.32, 12, 10)), ctx.materials.lampCyan);
  spireTip.position.y = 24.65;
  group.add(spireTip);

  // Rotating Translucent Cyan Holographic Campus Rings around the Spire
  const holoOuterRing = new Group();
  holoOuterRing.position.y = 6.2;
  const outerRingMesh = new Mesh(ctx.trackGeo(new RingGeometry(7.9, 8.65, 48)), ctx.materials.holoCyan);
  outerRingMesh.rotation.x = -Math.PI / 2;
  holoOuterRing.add(outerRingMesh);

  const tickGeo = ctx.trackGeo(new BoxGeometry(0.18, 0.08, 0.95));
  for (let i = 0; i < 12; i += 1) {
    const a = (i / 12) * Math.PI * 2;
    const tick = new Mesh(tickGeo, ctx.materials.holoCyan);
    tick.position.set(Math.cos(a) * 8.95, 0, Math.sin(a) * 8.95);
    tick.rotation.y = -a + Math.PI * 0.5;
    holoOuterRing.add(tick);
  }
  group.add(holoOuterRing);

  const holoInnerRing = new Group();
  holoInnerRing.position.y = 7.1;
  const innerRingMesh = new Mesh(ctx.trackGeo(new RingGeometry(6.35, 6.72, 40)), ctx.materials.holoCyan);
  innerRingMesh.rotation.x = -Math.PI / 2;
  holoInnerRing.add(innerRingMesh);
  group.add(holoInnerRing);

  root.add(group);
  return {
    plinth,
    handles: { holoOuterRing, holoInnerRing },
  };
}

/**
 * District 2: Blueprint & Research Studio (-36, 0, -24).
 */
export function buildStudioDistrict(ctx: BuildContext, root: Group): { plinth: Mesh; handles: StudioHandles } {
  const spec = DISTRICTS.studio;
  const group = new Group();
  group.name = "district-studio";
  group.position.set(spec.center.x, 0, spec.center.z);

  const deckY = spec.deckY;
  const yawToPlaza = Math.atan2(-spec.center.x, -spec.center.z);

  const plinth = makeCylinderSlab(ctx, "district-plinth-studio", spec.radius, 0.02, deckY, ctx.materials.deckConcrete, 44);
  plinth.userData.districtId = "studio";
  group.add(plinth);

  const rim = new Mesh(ctx.trackGeo(new TorusGeometry(spec.radius + 0.06, 0.14, 8, 48)), ctx.materials.brass);
  rim.rotation.x = Math.PI / 2;
  rim.position.y = deckY - 0.1;
  group.add(rim);

  addDistrictEntranceStairs(group, ctx, "studio", spec.radius, yawToPlaza);

  const oriented = new Group();
  oriented.rotation.y = yawToPlaza;
  group.add(oriented);

  // Cyan entrance apron inlay
  const apronInlay = new Mesh(ctx.trackGeo(new BoxGeometry(3.8, 0.025, 4.2)), ctx.materials.conduitCyan);
  apronInlay.position.set(0, deckY + STRATA.decalOffsetY, 9.8);
  oriented.add(apronInlay);

  // Warm ceramic side wing walls framing the sunlit conservatory
  for (const side of [-1, 1]) {
    const wx = side * 8.1;
    // Lower warm ceramic gallery wall
    addBox(oriented, ctx, 1.3, 3.1, 13.8, wx, deckY + 1.55, -0.6, ctx.materials.ceramic);
    // Terracotta architectural coping band
    addBox(oriented, ctx, 1.48, 0.34, 14.1, wx, deckY + 3.25, -0.6, ctx.materials.terracotta);
    // Clerestory warm glass band above the ceramic wall
    addBox(oriented, ctx, 0.25, 1.8, 12.6, side * 7.65, deckY + 4.2, -0.6, ctx.materials.glassWarm, {
      cast: false,
      receive: false,
    });
  }

  // 6 Rhythmic Curved Steel-and-Brass Barrel Vault Arch Ribs
  const vaultRadius = 7.8;
  const archSpanZ = [-6.8, -4.1, -1.4, 1.3, 4.0, 6.4];
  const gunmetalRibGeo = ctx.trackGeo(new TorusGeometry(vaultRadius, 0.24, 10, 28, Math.PI));
  const brassFlangeGeo = ctx.trackGeo(new TorusGeometry(vaultRadius + 0.22, 0.09, 8, 28, Math.PI));

  for (let i = 0; i < archSpanZ.length; i += 1) {
    const rz = archSpanZ[i];
    const rib = new Mesh(gunmetalRibGeo, ctx.materials.gunmetal);
    rib.position.set(0, deckY + 2.9, rz);
    rib.castShadow = true;
    oriented.add(rib);

    const flange = new Mesh(brassFlangeGeo, ctx.materials.brass);
    flange.position.set(0, deckY + 2.9, rz);
    oriented.add(flange);
  }

  // Longitudinal brass purlins tying the 6 barrel-vault ribs together
  const purlinGeo = ctx.trackGeo(new CylinderGeometry(0.11, 0.11, 13.6, 8));
  purlinGeo.rotateX(Math.PI / 2);
  for (const angle of [Math.PI * 0.2, Math.PI * 0.36, Math.PI * 0.5, Math.PI * 0.64, Math.PI * 0.8]) {
    const purlin = new Mesh(purlinGeo, ctx.materials.brass);
    purlin.position.set(
      Math.cos(angle) * (vaultRadius + 0.04),
      deckY + 2.9 + Math.sin(angle) * (vaultRadius + 0.04),
      -0.2,
    );
    oriented.add(purlin);
  }

  // Sunlit Translucent Glass Barrel Vault Shell (open front skylight bay for crisp bird's-eye view)
  const glassVaultGeo = ctx.trackGeo(
    new CylinderGeometry(vaultRadius - 0.06, vaultRadius - 0.06, 10.8, 28, 1, true, 0, Math.PI),
  );
  glassVaultGeo.rotateZ(Math.PI / 2);
  glassVaultGeo.rotateY(Math.PI / 2);
  const glassVault = new Mesh(glassVaultGeo, ctx.materials.glass);
  glassVault.position.set(0, deckY + 2.9, -1.5);
  oriented.add(glassVault);

  // Rear Data-Archive Wall + Glowing Shelves + Panoramic Blueprint Screen
  addBox(oriented, ctx, 14.4, 5.8, 0.9, 0, deckY + 2.9, -7.2, ctx.materials.ceramicAccent);
  addBox(oriented, ctx, 6.2, 3.1, 0.18, 0, deckY + 3.4, -6.65, ctx.materials.screenBlueprint, {
    cast: false,
  });
  // Brass frame around rear blueprint display
  addBox(oriented, ctx, 6.5, 0.16, 0.24, 0, deckY + 5.0, -6.62, ctx.materials.brass);
  addBox(oriented, ctx, 6.5, 0.16, 0.24, 0, deckY + 1.8, -6.62, ctx.materials.brass);

  // Glowing data-archive shelf units flanking the display
  for (const sx of [-5.2, 5.2]) {
    addBox(oriented, ctx, 3.2, 4.4, 1.0, sx, deckY + 2.2, -6.4, ctx.materials.darkSlate);
    for (let shelf = 0; shelf < 4; shelf += 1) {
      addBox(
        oriented,
        ctx,
        2.7,
        0.24,
        0.18,
        sx,
        deckY + 1.0 + shelf * 0.95,
        -5.85,
        shelf % 2 === 0 ? ctx.materials.lampCyan : ctx.materials.lampWarm,
        { cast: false },
      );
    }
  }

  // 2 Wide Angled Holographic Blueprint Tables with Floating Wireframe Hologram Models
  const holoModels: Group[] = [];
  const tableConfigs = [
    { x: -3.5, z: 0.8, yaw: 0.22 },
    { x: 3.5, z: 0.8, yaw: -0.22 },
  ];

  for (let i = 0; i < tableConfigs.length; i += 1) {
    const tc = tableConfigs[i];
    const tableGroup = new Group();
    tableGroup.position.set(tc.x, deckY, tc.z);
    tableGroup.rotation.y = tc.yaw;

    // Pedestal legs
    addBox(tableGroup, ctx, 4.2, 0.26, 2.5, 0, 0.13, 0, ctx.materials.gunmetal);
    addBox(tableGroup, ctx, 0.55, 1.15, 1.4, -1.5, 0.72, 0, ctx.materials.darkSlate);
    addBox(tableGroup, ctx, 0.55, 1.15, 1.4, 1.5, 0.72, 0, ctx.materials.darkSlate);

    // Angled tabletop frame + glowing blueprint display surface
    const topGroup = new Group();
    topGroup.position.set(0, 1.38, 0);
    topGroup.rotation.x = 0.18;
    addBox(topGroup, ctx, 4.6, 0.22, 2.9, 0, 0, 0, ctx.materials.brass);
    addBox(topGroup, ctx, 4.25, 0.08, 2.55, 0, 0.12, 0, ctx.materials.screenBlueprint, {
      cast: false,
    });
    tableGroup.add(topGroup);

    // Floating holographic architectural model hovering above the blueprint table
    const holo = new Group();
    holo.position.set(0, 2.7, 0);

    const holoBase = new Mesh(ctx.trackGeo(new RingGeometry(0.95, 1.18, 24)), ctx.materials.holoCyan);
    holoBase.rotation.x = -Math.PI / 2;
    holoBase.position.y = -0.55;
    holo.add(holoBase);

    const holoShapeGeo =
      i === 0
        ? ctx.trackGeo(new OctahedronGeometry(0.95, 0))
        : ctx.trackGeo(new IcosahedronGeometry(0.88, 0));
    const holoCore = new Mesh(holoShapeGeo, ctx.materials.holoCyan);
    holo.add(holoCore);

    const holoRing = new Mesh(ctx.trackGeo(new TorusGeometry(1.15, 0.04, 6, 24)), ctx.materials.holoAmber);
    holoRing.rotation.x = Math.PI * 0.35;
    holo.add(holoRing);

    tableGroup.add(holo);
    holoModels.push(holo);
    oriented.add(tableGroup);
  }

  // Potted indoor trees framing the bright open studio terrace
  addPottedOrnamentalTree(oriented, ctx, -5.8, deckY, 6.2, 0.85);
  addPottedOrnamentalTree(oriented, ctx, 5.8, deckY, 6.2, 0.85);

  root.add(group);
  return {
    plinth,
    handles: { holoModels },
  };
}

/**
 * District 3: Code Foundry (-36, 0, 24).
 */
export function buildFoundryDistrict(ctx: BuildContext, root: Group): { plinth: Mesh; handles: FoundryHandles } {
  const spec = DISTRICTS.foundry;
  const group = new Group();
  group.name = "district-foundry";
  group.position.set(spec.center.x, 0, spec.center.z);

  const deckY = spec.deckY;
  const yawToPlaza = Math.atan2(-spec.center.x, -spec.center.z);

  // Heavy industrial foundry floor with hazard striping
  const plinth = makeCylinderSlab(ctx, "district-plinth-foundry", spec.radius, 0.02, deckY, ctx.materials.foundryFloor, 44);
  plinth.userData.districtId = "foundry";
  group.add(plinth);

  const bumper = new Mesh(ctx.trackGeo(new TorusGeometry(spec.radius + 0.08, 0.18, 8, 48)), ctx.materials.copper);
  bumper.rotation.x = Math.PI / 2;
  bumper.position.y = deckY - 0.1;
  group.add(bumper);

  addDistrictEntranceStairs(group, ctx, "foundry", spec.radius, yawToPlaza);

  const oriented = new Group();
  oriented.rotation.y = yawToPlaza;
  group.add(oriented);

  // Amber glowing floor power conduits feeding the foundry bay
  const mainTrack = new Mesh(ctx.trackGeo(new BoxGeometry(0.42, 0.025, 16.5)), ctx.materials.conduitAmber);
  mainTrack.position.set(0, deckY + STRATA.decalOffsetY, 1.2);
  oriented.add(mainTrack);

  // Industrial Cathedral-Windowed Side Walls (open cutaway roof for overhead camera visibility)
  const bayZs = [-8.0, -4.8, -1.6, 1.6, 4.8, 8.0];
  for (const side of [-1, 1]) {
    const wx = side * 8.6;
    // Concrete wainscoting curb
    addBox(oriented, ctx, 1.1, 1.7, 17.2, wx, deckY + 0.85, 0, ctx.materials.darkSlate);
    // Heavy upper cornice beam
    addBox(oriented, ctx, 1.25, 0.85, 17.4, wx, deckY + 8.6, 0, ctx.materials.gunmetal);
    // Copper decorative cornice rail
    addBox(oriented, ctx, 1.4, 0.22, 17.6, wx, deckY + 9.1, 0, ctx.materials.copper);

    // Cathedral structural columns
    for (const bz of bayZs) {
      addBox(oriented, ctx, 1.05, 8.6, 0.95, wx, deckY + 4.3, bz, ctx.materials.gunmetal);
      addBox(oriented, ctx, 1.2, 8.4, 0.2, wx, deckY + 4.3, bz, ctx.materials.copper);
    }

    // Tall warm cathedral windows between bays
    for (let i = 0; i < bayZs.length - 1; i += 1) {
      const midZ = (bayZs[i] + bayZs[i + 1]) * 0.5;
      addBox(oriented, ctx, 0.22, 6.2, 2.25, wx, deckY + 4.9, midZ, ctx.materials.glassWarm, {
        cast: false,
        receive: false,
      });
      // Vertical cathedral mullion bar
      addBox(oriented, ctx, 0.34, 6.2, 0.14, wx, deckY + 4.9, midZ, ctx.materials.gunmetal);
    }
  }

  // Front & rear open skylight gable trusses (leaving center completely open!)
  for (const gz of [-8.0, 8.0]) {
    addBox(oriented, ctx, 18.2, 0.65, 0.72, 0, deckY + 8.85, gz, ctx.materials.gunmetal);
    addBox(oriented, ctx, 10.2, 0.45, 0.52, -4.2, deckY + 9.85, gz, ctx.materials.copper, {
      rotZ: 0.22,
    });
    addBox(oriented, ctx, 10.2, 0.45, 0.52, 4.2, deckY + 9.85, gz, ctx.materials.copper, {
      rotZ: -0.22,
    });
  }

  // Rear Furnace / Forge Wall with 3 Glowing Amber Forge Vents & Twin Copper Stacks
  addBox(oriented, ctx, 17.2, 7.2, 1.4, 0, deckY + 3.6, -8.8, ctx.materials.darkSlate);
  const forgeGlows: Mesh[] = [];
  for (const vx of [-4.6, 0, 4.6]) {
    addBox(oriented, ctx, 3.0, 3.6, 0.5, vx, deckY + 2.3, -7.95, ctx.materials.gunmetal);
    const glow = addBox(oriented, ctx, 2.3, 2.7, 0.16, vx, deckY + 2.3, -7.7, ctx.materials.lampWarm, {
      cast: false,
    });
    forgeGlows.push(glow);
    // Vent louver bars
    for (let l = 0; l < 4; l += 1) {
      addBox(oriented, ctx, 2.5, 0.14, 0.34, vx, deckY + 1.3 + l * 0.65, -7.58, ctx.materials.copper);
    }
  }
  for (const cx of [-5.2, 5.2]) {
    const stack = new Mesh(ctx.trackGeo(new CylinderGeometry(0.75, 1.05, 6.2, 12)), ctx.materials.copper);
    stack.position.set(cx, deckY + 10.2, -9.2);
    stack.castShadow = true;
    oriented.add(stack);

    const stackRing = new Mesh(ctx.trackGeo(new TorusGeometry(0.82, 0.14, 8, 16)), ctx.materials.gunmetal);
    stackRing.rotation.x = Math.PI / 2;
    stackRing.position.set(cx, deckY + 13.1, -9.2);
    oriented.add(stackRing);
  }

  // Twin heavy gunmetal overhead I-beam crane rails
  for (const rx of [-7.75, 7.75]) {
    addBox(oriented, ctx, 0.52, 0.72, 16.8, rx, deckY + 6.95, 0, ctx.materials.gunmetal);
    addBox(oriented, ctx, 0.22, 0.14, 16.8, rx, deckY + 7.38, 0, ctx.materials.safetyYellow);
  }

  // 2 Animated Safety-Yellow Overhead Bridge Gantry Cranes
  const craneBridges: Group[] = [];
  const craneTrolleys: Group[] = [];

  for (let c = 0; c < 2; c += 1) {
    const bridge = new Group();
    bridge.name = `foundry-crane-${c}`;
    bridge.position.set(0, deckY + 7.55, c === 0 ? -3.0 : 3.2);

    // Twin safety-yellow overhead girders
    addBox(bridge, ctx, 15.8, 0.68, 0.42, 0, 0.28, -0.58, ctx.materials.safetyYellow);
    addBox(bridge, ctx, 15.8, 0.68, 0.42, 0, 0.28, 0.58, ctx.materials.safetyYellow);
    // Gunmetal end-trucks riding the rails
    addBox(bridge, ctx, 0.78, 0.72, 2.2, -7.75, 0.16, 0, ctx.materials.gunmetal);
    addBox(bridge, ctx, 0.78, 0.72, 2.2, 7.75, 0.16, 0, ctx.materials.gunmetal);
    // Amber warning strobe beacons on each end-truck
    addBox(bridge, ctx, 0.28, 0.28, 0.28, -7.75, 0.66, 0, ctx.materials.lampWarm, { cast: false });
    addBox(bridge, ctx, 0.28, 0.28, 0.28, 7.75, 0.66, 0, ctx.materials.lampWarm, { cast: false });

    // Sliding trolley + suspended glowing amber code-module hoist
    const trolley = new Group();
    trolley.position.set(c === 0 ? -2.4 : 2.4, -0.2, 0);
    addBox(trolley, ctx, 1.55, 0.52, 1.45, 0, 0.15, 0, ctx.materials.gunmetal);

    // Twin hoist cables
    const cableGeo = ctx.trackGeo(new CylinderGeometry(0.05, 0.05, 2.6, 6));
    for (const ox of [-0.4, 0.4]) {
      const cable = new Mesh(cableGeo, ctx.materials.brass);
      cable.position.set(ox, -1.35, 0);
      trolley.add(cable);
    }

    // Suspended glowing amber code-module crate
    addBox(trolley, ctx, 1.65, 1.15, 1.25, 0, -2.95, 0, ctx.materials.gunmetal);
    addBox(trolley, ctx, 1.28, 0.76, 1.32, 0, -2.95, 0, ctx.materials.lampWarm, { cast: false });
    addBox(trolley, ctx, 1.85, 1.35, 1.45, 0, -2.95, 0, ctx.materials.holoAmber, {
      cast: false,
      receive: false,
    });

    bridge.add(trolley);
    oriented.add(bridge);
    craneBridges.push(bridge);
    craneTrolleys.push(trolley);
  }

  // 4 Distinct Bespoke Code Workbenches arranged cleanly in 2x2 bays
  const benchCoords: Array<{ x: number; z: number; yaw: number }> = [
    { x: -4.1, z: -3.2, yaw: 0.18 },
    { x: 4.1, z: -3.2, yaw: -0.18 },
    { x: -4.1, z: 3.4, yaw: -0.14 },
    { x: 4.1, z: 3.4, yaw: 0.14 },
  ];

  for (let b = 0; b < benchCoords.length; b += 1) {
    const bc = benchCoords[b];
    const bench = new Group();
    bench.position.set(bc.x, deckY, bc.z);
    bench.rotation.y = bc.yaw;

    // Workbench steel frame & butcher-block/slate desk surface
    addBox(bench, ctx, 4.1, 0.18, 2.1, 0, 1.08, 0, ctx.materials.darkSlate);
    addBox(bench, ctx, 0.24, 1.05, 1.8, -1.85, 0.52, 0, ctx.materials.gunmetal);
    addBox(bench, ctx, 0.24, 1.05, 1.8, 1.85, 0.52, 0, ctx.materials.gunmetal);
    // Copper rear tool riser
    addBox(bench, ctx, 4.0, 0.9, 0.16, 0, 1.55, -0.92, ctx.materials.copper);

    // Curved 3-panel multi-monitor code array
    addBox(bench, ctx, 1.45, 0.92, 0.12, 0, 1.75, -0.45, ctx.materials.gunmetal);
    addBox(bench, ctx, 1.32, 0.78, 0.06, 0, 1.75, -0.37, ctx.materials.screenCode, { cast: false });

    for (const side of [-1, 1]) {
      const wing = new Group();
      wing.position.set(side * 1.28, 1.75, -0.22);
      wing.rotation.y = -side * 0.36;
      addBox(wing, ctx, 1.18, 0.86, 0.1, 0, 0, 0, ctx.materials.gunmetal);
      addBox(wing, ctx, 1.06, 0.72, 0.06, 0, 0, 0.06, ctx.materials.screenCode, { cast: false });
      bench.add(wing);
    }

    // Overhead brass articulated workbench task lamp
    addBox(bench, ctx, 0.1, 1.45, 0.1, 1.65, 1.85, -0.78, ctx.materials.brass);
    addBox(bench, ctx, 1.35, 0.1, 0.24, 1.02, 2.55, -0.42, ctx.materials.brass);
    addBox(bench, ctx, 1.15, 0.08, 0.18, 1.02, 2.48, -0.42, ctx.materials.lampWarm, { cast: false });

    oriented.add(bench);
  }

  root.add(group);
  return {
    plinth,
    handles: {
      craneBridges: [craneBridges[0], craneBridges[1]],
      craneTrolleys: [craneTrolleys[0], craneTrolleys[1]],
      forgeGlows,
    },
  };
}
