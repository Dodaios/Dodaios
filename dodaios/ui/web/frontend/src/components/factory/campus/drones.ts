import {
  AdditiveBlending,
  BoxGeometry,
  type BufferGeometry,
  CapsuleGeometry,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DoubleSide,
  Group,
  type Material,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  SphereGeometry,
  TorusGeometry,
} from "three";

import {
  type CampusSimState,
  type DroneRole,
  type SimDrone,
  type SimRailCart,
  type SimReleaseFlight,
} from "./contracts";
import { type CampusMaterials } from "./materials";

/**
 * Automated auxiliary fleet layer for the Dodaios Agent Factory 2.0 Campus.
 *
 * Renders:
 * 1. Specialist sub-agent helper drones (`scout`, `builder`, `qa`, `courier`)
 *    with spinning translucent rotors and thruster plumes.
 * 2. Automated brass-and-glass rail carts carrying luminous software cubes.
 * 3. Ascending heavy release cargo drones lifting sealed golden-emerald
 *    artifact crates into the sky and fading out cleanly at altitude.
 *
 * Every transparent halo, rotor disc, and scan cone disables depth writes
 * (`depthWrite: false`) to prevent Z-fighting.
 */

export interface CampusFleet {
  update: (time: number, sim: CampusSimState, still: boolean) => void;
  dispose: () => void;
}

const MAX_DRONES = 12;
const MAX_CARTS = 5;
const MAX_RELEASES = 4;

function setMeshGroupVisible(meshes: readonly Mesh[], visible: boolean): void {
  for (let i = 0; i < meshes.length; i += 1) {
    meshes[i].visible = visible;
  }
}

function clamp01(value: number): number {
  if (value <= 0) return 0;
  if (value >= 1) return 1;
  return value;
}

interface FleetGeometries {
  // Drones
  scoutOrb: SphereGeometry;
  scoutLensRing: TorusGeometry;
  scoutIris: SphereGeometry;
  scoutFin: BoxGeometry;
  scoutMast: CylinderGeometry;
  rotorLarge: CylinderGeometry;
  rotorMedium: CylinderGeometry;
  rotorSmall: CylinderGeometry;
  thrusterCone: ConeGeometry;
  builderBody: BoxGeometry;
  builderArm: BoxGeometry;
  builderCore: SphereGeometry;
  builderWeldArm: CylinderGeometry;
  builderWeldTip: SphereGeometry;
  qaHull: CylinderGeometry;
  qaRim: TorusGeometry;
  qaTurret: CylinderGeometry;
  qaBeacon: SphereGeometry;
  qaScanCone: ConeGeometry;
  courierHull: CapsuleGeometry;
  courierBelly: BoxGeometry;
  courierNacelle: CylinderGeometry;
  courierCanisterCore: CylinderGeometry;
  courierCanisterShell: CylinderGeometry;
  courierClasp: BoxGeometry;
  // Rail carts
  cartChassis: BoxGeometry;
  cartFlatbed: BoxGeometry;
  cartWheel: CylinderGeometry;
  cartRailGlass: BoxGeometry;
  cartLampBar: BoxGeometry;
  cartCubeOuter: BoxGeometry;
  cartCubeCore: BoxGeometry;
  // Release cargo drones
  releaseChassis: BoxGeometry;
  releaseBoom: BoxGeometry;
  releaseShroud: TorusGeometry;
  releaseRotor: CylinderGeometry;
  releaseThruster: ConeGeometry;
  releaseStrut: CylinderGeometry;
  releaseCrate: BoxGeometry;
  releaseSealBand: BoxGeometry;
  releaseCrateAura: BoxGeometry;
  all: BufferGeometry[];
}

function createFleetGeometries(): FleetGeometries {
  const all: BufferGeometry[] = [];
  const reg = <T extends BufferGeometry>(g: T): T => {
    all.push(g);
    return g;
  };

  return {
    // Sub-agent helper drones
    scoutOrb: reg(new SphereGeometry(0.3, 12, 10)),
    scoutLensRing: reg(new TorusGeometry(0.14, 0.028, 6, 12)),
    scoutIris: reg(new SphereGeometry(0.108, 8, 6)),
    scoutFin: reg(new BoxGeometry(0.42, 0.042, 0.24)),
    scoutMast: reg(new CylinderGeometry(0.03, 0.045, 0.16, 6)),
    rotorLarge: reg(new CylinderGeometry(0.54, 0.54, 0.014, 14)),
    rotorMedium: reg(new CylinderGeometry(0.32, 0.32, 0.014, 12)),
    rotorSmall: reg(new CylinderGeometry(0.24, 0.24, 0.014, 10)),
    thrusterCone: reg(new ConeGeometry(0.15, 0.38, 10, 1, true)),
    builderBody: reg(new BoxGeometry(0.52, 0.16, 0.52)),
    builderArm: reg(new BoxGeometry(1.12, 0.06, 0.085)),
    builderCore: reg(new SphereGeometry(0.185, 10, 8)),
    builderWeldArm: reg(new CylinderGeometry(0.034, 0.028, 0.28, 6)),
    builderWeldTip: reg(new SphereGeometry(0.054, 8, 6)),
    qaHull: reg(new CylinderGeometry(0.44, 0.48, 0.16, 8)),
    qaRim: reg(new TorusGeometry(0.47, 0.04, 5, 8)),
    qaTurret: reg(new CylinderGeometry(0.16, 0.2, 0.14, 8)),
    qaBeacon: reg(new SphereGeometry(0.075, 8, 6)),
    qaScanCone: reg(new ConeGeometry(0.72, 1.85, 12, 1, true)),
    courierHull: reg(new CapsuleGeometry(0.22, 0.44, 5, 10)),
    courierBelly: reg(new BoxGeometry(0.34, 0.12, 0.56)),
    courierNacelle: reg(new CylinderGeometry(0.085, 0.095, 0.24, 8)),
    courierCanisterCore: reg(new CylinderGeometry(0.105, 0.105, 0.34, 8)),
    courierCanisterShell: reg(new CylinderGeometry(0.145, 0.145, 0.38, 8)),
    courierClasp: reg(new BoxGeometry(0.05, 0.16, 0.05)),

    // Automated rail carts
    cartChassis: reg(new BoxGeometry(0.74, 0.12, 1.14)),
    cartFlatbed: reg(new BoxGeometry(0.88, 0.08, 1.28)),
    cartWheel: reg(new CylinderGeometry(0.11, 0.11, 0.085, 10)),
    cartRailGlass: reg(new BoxGeometry(0.03, 0.22, 0.96)),
    cartLampBar: reg(new BoxGeometry(0.46, 0.05, 0.036)),
    cartCubeOuter: reg(new BoxGeometry(0.5, 0.5, 0.5)),
    cartCubeCore: reg(new BoxGeometry(0.28, 0.28, 0.28)),

    // Ascending release cargo drones
    releaseChassis: reg(new BoxGeometry(0.92, 0.26, 1.36)),
    releaseBoom: reg(new BoxGeometry(2.14, 0.09, 0.14)),
    releaseShroud: reg(new TorusGeometry(0.42, 0.045, 6, 12)),
    releaseRotor: reg(new CylinderGeometry(0.385, 0.385, 0.016, 12)),
    releaseThruster: reg(new ConeGeometry(0.18, 0.54, 8, 1, true)),
    releaseStrut: reg(new CylinderGeometry(0.032, 0.032, 0.54, 6)),
    releaseCrate: reg(new BoxGeometry(0.86, 0.62, 0.86)),
    releaseSealBand: reg(new BoxGeometry(0.9, 0.13, 0.9)),
    releaseCrateAura: reg(new BoxGeometry(0.98, 0.72, 0.98)),
    all,
  };
}

interface FleetSharedMaterials {
  droneScout: MeshStandardMaterial;
  droneBuilder: MeshStandardMaterial;
  droneQa: MeshStandardMaterial;
  rotorDisc: MeshBasicMaterial;
}

interface DroneRig {
  group: Group;
  role: DroneRole;
  attached: boolean;
  rotors: Mesh[];
  thrusters: Mesh[];
  scanCone: Mesh | null;
  weldArm: Group | null;
  canister: Group | null;
  allMeshes: Mesh[];
}

interface CartRig {
  group: Group;
  attached: boolean;
  lastColorHex: number;
  cubeMat: MeshBasicMaterial;
  cubeGroup: Group;
  wheels: Mesh[];
  allMeshes: Mesh[];
}

interface ReleaseRig {
  group: Group;
  attached: boolean;
  hullMat: MeshStandardMaterial;
  rotors: Mesh[];
  thrusters: Mesh[];
  sealBand: Mesh;
  crateAura: Mesh;
  allMeshes: Mesh[];
}

function createDroneRig(
  role: DroneRole,
  geos: FleetGeometries,
  campusMats: CampusMaterials,
  sharedMats: FleetSharedMaterials,
): DroneRig {
  const group = new Group();
  group.name = `campus-drone-${role}`;
  const rotors: Mesh[] = [];
  const thrusters: Mesh[] = [];
  const allMeshes: Mesh[] = [];
  let scanCone: Mesh | null = null;
  let weldArm: Group | null = null;
  let canister: Group | null = null;

  const track = (mesh: Mesh, castShadow = false): Mesh => {
    mesh.castShadow = castShadow;
    allMeshes.push(mesh);
    return mesh;
  };

  if (role === "scout") {
    // Sleek Sapphire Blue optical orb + side stabilizer fins
    const orb = track(new Mesh(geos.scoutOrb, sharedMats.droneScout), true);
    group.add(orb);

    const lensRing = track(new Mesh(geos.scoutLensRing, campusMats.brass));
    lensRing.position.set(0, 0.02, 0.27);
    group.add(lensRing);

    const iris = track(new Mesh(geos.scoutIris, campusMats.lampCyan));
    iris.position.set(0, 0.02, 0.24);
    group.add(iris);

    for (const side of [-1, 1] as const) {
      const fin = track(new Mesh(geos.scoutFin, campusMats.ceramic), true);
      fin.position.set(side * 0.36, -0.02, -0.04);
      fin.rotation.set(0, -side * 0.22, -side * 0.16);
      group.add(fin);
    }

    const mast = track(new Mesh(geos.scoutMast, campusMats.brass));
    mast.position.set(0, 0.32, 0);
    group.add(mast);

    const rotor = track(new Mesh(geos.rotorLarge, sharedMats.rotorDisc));
    rotor.position.set(0, 0.4, 0);
    group.add(rotor);
    rotors.push(rotor);

    const thruster = track(new Mesh(geos.thrusterCone, campusMats.holoCyan));
    thruster.rotation.x = Math.PI;
    thruster.position.set(0, -0.42, 0);
    group.add(thruster);
    thrusters.push(thruster);
  } else if (role === "builder") {
    // Sturdy Warm Amber quad-rotor with mini welding arm & amber core
    const body = track(new Mesh(geos.builderBody, campusMats.gunmetal), true);
    group.add(body);

    for (const angle of [Math.PI * 0.25, -Math.PI * 0.25] as const) {
      const arm = track(new Mesh(geos.builderArm, campusMats.brass), true);
      arm.rotation.y = angle;
      arm.position.y = 0.02;
      group.add(arm);
    }

    const core = track(new Mesh(geos.builderCore, sharedMats.droneBuilder));
    core.position.set(0, 0.11, 0);
    group.add(core);

    const armPositions: [number, number][] = [
      [-0.39, -0.39],
      [0.39, -0.39],
      [-0.39, 0.39],
      [0.39, 0.39],
    ];
    for (const [rx, rz] of armPositions) {
      const rotor = track(new Mesh(geos.rotorSmall, sharedMats.rotorDisc));
      rotor.position.set(rx, 0.12, rz);
      group.add(rotor);
      rotors.push(rotor);
    }

    weldArm = new Group();
    weldArm.position.set(0, -0.1, 0.16);
    const weldRod = track(new Mesh(geos.builderWeldArm, campusMats.brass));
    weldRod.position.set(0, -0.13, 0.06);
    weldRod.rotation.x = 0.42;
    weldArm.add(weldRod);

    const weldTip = track(new Mesh(geos.builderWeldTip, campusMats.lampWarm));
    weldTip.position.set(0, -0.25, 0.12);
    weldArm.add(weldTip);
    group.add(weldArm);

    const thruster = track(new Mesh(geos.thrusterCone, campusMats.holoAmber));
    thruster.rotation.x = Math.PI;
    thruster.position.set(0, -0.28, -0.06);
    group.add(thruster);
    thrusters.push(thruster);
  } else if (role === "qa") {
    // Emerald Green octagonal scanner disc + downward emerald scan cone
    const hull = track(new Mesh(geos.qaHull, campusMats.ceramic), true);
    group.add(hull);

    const rim = track(new Mesh(geos.qaRim, sharedMats.droneQa));
    rim.rotation.x = Math.PI * 0.5;
    rim.rotation.z = Math.PI / 8;
    group.add(rim);

    const turret = track(new Mesh(geos.qaTurret, campusMats.gunmetal), true);
    turret.position.set(0, 0.14, 0);
    group.add(turret);

    const beacon = track(new Mesh(geos.qaBeacon, campusMats.lampEmerald));
    beacon.position.set(0, 0.24, 0);
    group.add(beacon);

    const rotor = track(new Mesh(geos.rotorLarge, sharedMats.rotorDisc));
    rotor.position.set(0, 0.28, 0);
    group.add(rotor);
    rotors.push(rotor);

    scanCone = track(new Mesh(geos.qaScanCone, campusMats.holoEmerald));
    scanCone.position.set(0, -1.02, 0);
    group.add(scanCone);

    const thruster = track(new Mesh(geos.thrusterCone, campusMats.holoCyan));
    thruster.rotation.x = Math.PI;
    thruster.scale.setScalar(0.75);
    thruster.position.set(0, -0.26, 0);
    group.add(thruster);
    thrusters.push(thruster);
  } else {
    // Brushed Gold dual-rotor cargo pod carrying a glowing cyan data canister
    const hull = track(new Mesh(geos.courierHull, campusMats.brass), true);
    hull.rotation.x = Math.PI * 0.5;
    group.add(hull);

    const belly = track(new Mesh(geos.courierBelly, campusMats.ceramic), true);
    belly.position.set(0, -0.14, 0);
    group.add(belly);

    for (const side of [-1, 1] as const) {
      const nacelle = track(new Mesh(geos.courierNacelle, campusMats.gunmetal), true);
      nacelle.position.set(side * 0.44, 0.04, 0);
      group.add(nacelle);

      const rotor = track(new Mesh(geos.rotorMedium, sharedMats.rotorDisc));
      rotor.position.set(side * 0.44, 0.2, 0);
      group.add(rotor);
      rotors.push(rotor);

      const thruster = track(new Mesh(geos.thrusterCone, campusMats.holoCyan));
      thruster.rotation.x = Math.PI;
      thruster.position.set(side * 0.44, -0.24, 0);
      group.add(thruster);
      thrusters.push(thruster);
    }

    // Suspended miniature glowing cyan data canister underneath
    canister = new Group();
    canister.position.set(0, -0.38, 0);

    for (const zOff of [-0.14, 0.14] as const) {
      const clasp = track(new Mesh(geos.courierClasp, campusMats.brass));
      clasp.position.set(0, 0.12, zOff);
      canister.add(clasp);
    }

    const core = track(new Mesh(geos.courierCanisterCore, campusMats.lampCyan));
    core.rotation.x = Math.PI * 0.5;
    canister.add(core);

    const shell = track(new Mesh(geos.courierCanisterShell, campusMats.glass));
    shell.rotation.x = Math.PI * 0.5;
    canister.add(shell);

    group.add(canister);
  }

  return {
    group,
    role,
    attached: false,
    rotors,
    thrusters,
    scanCone,
    weldArm,
    canister,
    allMeshes,
  };
}

function updateDroneRig(
  rig: DroneRig,
  drone: SimDrone,
  time: number,
  still: boolean,
): void {
  const bob = still ? 0 : Math.sin(time * 3.1 + drone.bobPhase) * 0.14;
  rig.group.position.set(drone.pos.x, drone.pos.y + bob, drone.pos.z);

  const power = Math.max(0.15, Math.min(1.6, drone.thrusterPower));
  const roll = still ? 0 : Math.sin(time * 2.2 + drone.bobPhase) * 0.085;
  const pitch = still ? 0 : 0.065 * Math.min(1.0, power);
  rig.group.rotation.set(pitch, drone.yaw, roll);

  // Spin translucent rotor discs
  for (let i = 0; i < rig.rotors.length; i += 1) {
    const dir = i % 2 === 0 ? 1 : -1;
    rig.rotors[i].rotation.y = still ? i * 0.5 : time * (16 + (drone.id % 4) * 2) * dir;
  }

  // Downward thruster pulse scaled by drone.thrusterPower
  const pulse = still ? 1.0 : 0.88 + Math.sin(time * 18.0 + drone.bobPhase) * 0.16;
  const radiusScale = 0.72 + power * 0.34;
  const lengthScale = (0.45 + power * 0.8) * pulse;
  for (let i = 0; i < rig.thrusters.length; i += 1) {
    rig.thrusters[i].scale.set(radiusScale, lengthScale, radiusScale);
  }

  // Specialist flair animations
  if (rig.scanCone) {
    const scanPulse = still ? 1.0 : 0.92 + Math.sin(time * 4.5 + drone.bobPhase) * 0.14;
    rig.scanCone.scale.set(scanPulse, 0.8 + power * 0.25, scanPulse);
    rig.scanCone.rotation.y = still ? 0 : time * 1.4;
  }
  if (rig.weldArm) {
    rig.weldArm.rotation.x = still ? 0 : Math.sin(time * 7.5 + drone.bobPhase) * 0.24;
  }
  if (rig.canister) {
    rig.canister.rotation.z = still ? 0 : Math.sin(time * 2.5 + drone.bobPhase) * 0.09;
  }
}

function createCartRig(
  geos: FleetGeometries,
  campusMats: CampusMaterials,
  ownedMaterials: Material[],
): CartRig {
  const group = new Group();
  group.name = "campus-rail-cart";

  const cubeMat = new MeshBasicMaterial({
    color: new Color(0x42e4ff),
    transparent: true,
    opacity: 0.58,
    blending: AdditiveBlending,
    depthWrite: false,
    side: DoubleSide,
  });
  ownedMaterials.push(cubeMat);

  const allMeshes: Mesh[] = [];
  const track = (mesh: Mesh, castShadow = false): Mesh => {
    mesh.castShadow = castShadow;
    allMeshes.push(mesh);
    return mesh;
  };

  // Undercarriage (y = 0.09..0.21) cleanly below flatbed (y = 0.23..0.31)
  const chassis = track(new Mesh(geos.cartChassis, campusMats.gunmetal), true);
  chassis.position.set(0, 0.15, 0);
  group.add(chassis);

  const flatbed = track(new Mesh(geos.cartFlatbed, campusMats.brass), true);
  flatbed.position.set(0, 0.27, 0);
  group.add(flatbed);

  // 4 compact brass wheels
  const wheels: Mesh[] = [];
  const wheelCoords: [number, number][] = [
    [-0.4, -0.38],
    [0.4, -0.38],
    [-0.4, 0.38],
    [0.4, 0.38],
  ];
  for (const [wx, wz] of wheelCoords) {
    const wheel = track(new Mesh(geos.cartWheel, campusMats.brass));
    wheel.rotation.z = Math.PI * 0.5;
    wheel.position.set(wx, 0.11, wz);
    group.add(wheel);
    wheels.push(wheel);
  }

  // Side glass rails
  for (const side of [-1, 1] as const) {
    const glassRail = track(new Mesh(geos.cartRailGlass, campusMats.glass));
    glassRail.position.set(side * 0.39, 0.43, 0);
    group.add(glassRail);
  }

  // Front & rear warm headlamps
  for (const zDir of [-1, 1] as const) {
    const lamp = track(new Mesh(geos.cartLampBar, campusMats.lampWarm));
    lamp.position.set(0, 0.27, zDir * 0.65);
    group.add(lamp);
  }

  // Luminous translucent software cube floating & rotating on flatbed
  const cubeGroup = new Group();
  cubeGroup.position.set(0, 0.68, 0);
  group.add(cubeGroup);

  const cubeOuter = track(new Mesh(geos.cartCubeOuter, cubeMat));
  cubeGroup.add(cubeOuter);

  const cubeCore = track(new Mesh(geos.cartCubeCore, campusMats.ceramic));
  cubeCore.rotation.set(0.45, 0.65, 0);
  cubeGroup.add(cubeCore);

  return {
    group,
    attached: false,
    lastColorHex: -1,
    cubeMat,
    cubeGroup,
    wheels,
    allMeshes,
  };
}

function updateCartRig(
  rig: CartRig,
  cart: SimRailCart,
  time: number,
  still: boolean,
): void {
  rig.group.position.set(cart.pos.x, cart.pos.y, cart.pos.z);
  rig.group.rotation.y = cart.yaw;

  if (rig.lastColorHex !== cart.colorHex) {
    rig.lastColorHex = cart.colorHex;
    rig.cubeMat.color.setHex(cart.colorHex);
  }

  const wheelSpin = cart.progress * 24.0;
  for (let i = 0; i < rig.wheels.length; i += 1) {
    rig.wheels[i].rotation.x = wheelSpin;
  }

  const bob = still ? 0 : Math.sin(time * 3.4 + cart.id * 1.1) * 0.065;
  rig.cubeGroup.position.y = 0.68 + bob;
  rig.cubeGroup.rotation.y = still ? 0.55 : time * 1.45 + cart.id;
  rig.cubeGroup.rotation.x = still ? 0.14 : Math.sin(time * 1.9 + cart.id) * 0.18;
}

function createReleaseRig(
  geos: FleetGeometries,
  campusMats: CampusMaterials,
  sharedMats: FleetSharedMaterials,
  ownedMaterials: Material[],
): ReleaseRig {
  const group = new Group();
  group.name = "campus-release-carrier";

  // Single fadeable brushed-gold hull/crate material per release slot (max 4 slots)
  const hullMat = new MeshStandardMaterial({
    color: new Color(0xd6a44e),
    roughness: 0.34,
    metalness: 0.66,
    transparent: false,
    opacity: 1.0,
    depthWrite: true,
  });
  ownedMaterials.push(hullMat);

  const rotors: Mesh[] = [];
  const thrusters: Mesh[] = [];
  const allMeshes: Mesh[] = [];
  const track = (mesh: Mesh, castShadow = false): Mesh => {
    mesh.castShadow = castShadow;
    allMeshes.push(mesh);
    return mesh;
  };

  // Heavy quad-rotor carrier chassis + booms
  const chassis = track(new Mesh(geos.releaseChassis, hullMat), true);
  group.add(chassis);

  for (const angle of [Math.PI * 0.25, -Math.PI * 0.25] as const) {
    const boom = track(new Mesh(geos.releaseBoom, hullMat), true);
    boom.rotation.y = angle;
    boom.position.y = 0.05;
    group.add(boom);
  }

  const rotorOffsets: [number, number][] = [
    [-0.78, -0.78],
    [0.78, -0.78],
    [-0.78, 0.78],
    [0.78, 0.78],
  ];
  for (const [rx, rz] of rotorOffsets) {
    const shroud = track(new Mesh(geos.releaseShroud, hullMat));
    shroud.rotation.x = Math.PI * 0.5;
    shroud.position.set(rx, 0.12, rz);
    group.add(shroud);

    const rotor = track(new Mesh(geos.releaseRotor, sharedMats.rotorDisc));
    rotor.position.set(rx, 0.14, rz);
    group.add(rotor);
    rotors.push(rotor);

    const thruster = track(new Mesh(geos.releaseThruster, campusMats.holoEmerald));
    thruster.rotation.x = Math.PI;
    thruster.position.set(rx, -0.24, rz);
    group.add(thruster);
    thrusters.push(thruster);
  }

  // 4 suspension struts holding the sealed golden-emerald artifact crate
  const strutOffsets: [number, number][] = [
    [-0.32, -0.32],
    [0.32, -0.32],
    [-0.32, 0.32],
    [0.32, 0.32],
  ];
  for (const [sx, sz] of strutOffsets) {
    const strut = track(new Mesh(geos.releaseStrut, hullMat));
    strut.position.set(sx, -0.32, sz);
    group.add(strut);
  }

  const crate = track(new Mesh(geos.releaseCrate, hullMat), true);
  crate.position.set(0, -0.68, 0);
  group.add(crate);

  // Emerald seal band proud of crate by 20mm (zero Z-fighting)
  const sealBand = track(new Mesh(geos.releaseSealBand, campusMats.holoEmerald));
  sealBand.position.set(0, -0.68, 0);
  group.add(sealBand);

  const crateAura = track(new Mesh(geos.releaseCrateAura, campusMats.holoEmerald));
  crateAura.position.set(0, -0.68, 0);
  group.add(crateAura);

  return {
    group,
    attached: false,
    hullMat,
    rotors,
    thrusters,
    sealBand,
    crateAura,
    allMeshes,
  };
}

function updateReleaseRig(
  rig: ReleaseRig,
  release: SimReleaseFlight,
  slotIndex: number,
  time: number,
  still: boolean,
): void {
  const p = clamp01(release.progress);
  const swayX = still ? 0 : Math.sin(time * 2.1 + slotIndex * 1.7) * 0.14 * (1 - p * 0.5);
  const swayZ = still ? 0 : Math.cos(time * 1.8 + slotIndex * 1.3) * 0.14 * (1 - p * 0.5);
  rig.group.position.set(release.pos.x + swayX, release.pos.y, release.pos.z + swayZ);
  rig.group.rotation.y = still ? 0.4 + slotIndex * 0.7 : time * 0.45 + slotIndex * 1.1;

  // Smooth fade-in at liftoff and clean fade-out near top of ascent
  const fadeIn = p < 0.06 ? p / 0.06 : 1.0;
  const fadeOutT = p > 0.72 ? clamp01((1.0 - p) / 0.28) : 1.0;
  const fadeOut = fadeOutT * fadeOutT * (3.0 - 2.0 * fadeOutT);
  const alpha = fadeIn * fadeOut;

  if (alpha < 0.98) {
    rig.hullMat.transparent = true;
    rig.hullMat.depthWrite = false;
    rig.hullMat.opacity = alpha;
  } else {
    rig.hullMat.transparent = false;
    rig.hullMat.depthWrite = true;
    rig.hullMat.opacity = 1.0;
  }

  const scale = 0.75 + 0.25 * fadeOut;
  rig.group.scale.setScalar(scale);

  // Spin heavy carrier rotors & fade thrusters / emerald aura cleanly with alpha
  const glowVisible = alpha > 0.06;
  for (let i = 0; i < rig.rotors.length; i += 1) {
    const dir = i % 2 === 0 ? 1 : -1;
    rig.rotors[i].rotation.y = still ? i * 0.4 : time * 18.0 * dir;
    rig.rotors[i].visible = glowVisible;
  }
  const thrustPulse = (still ? 1.0 : 0.9 + Math.sin(time * 16.0 + slotIndex) * 0.16) * alpha;
  for (let i = 0; i < rig.thrusters.length; i += 1) {
    rig.thrusters[i].visible = glowVisible;
    rig.thrusters[i].scale.set(alpha, thrustPulse, alpha);
  }
  const auraPulse = (still ? 1.0 : 1.0 + Math.sin(time * 5.0 + slotIndex) * 0.04) * alpha;
  rig.sealBand.visible = glowVisible;
  rig.sealBand.scale.setScalar(0.85 + 0.15 * alpha);
  rig.crateAura.visible = glowVisible;
  rig.crateAura.scale.setScalar(auraPulse);
}

export function createCampusFleet(
  parentGroup: Group,
  materials: CampusMaterials,
): CampusFleet {
  const ownedMaterials: Material[] = [];
  const regMat = <T extends Material>(m: T): T => {
    ownedMaterials.push(m);
    return m;
  };

  const geos = createFleetGeometries();

  const sharedMats: FleetSharedMaterials = {
    droneScout: regMat(
      new MeshStandardMaterial({
        color: new Color(0x2878f0),
        emissive: new Color(0x0f3b8c),
        emissiveIntensity: 0.45,
        roughness: 0.26,
        metalness: 0.35,
      }),
    ),
    droneBuilder: regMat(
      new MeshStandardMaterial({
        color: new Color(0xffa42e),
        emissive: new Color(0xc76708),
        emissiveIntensity: 0.65,
        roughness: 0.3,
        metalness: 0.28,
      }),
    ),
    droneQa: regMat(
      new MeshStandardMaterial({
        color: new Color(0x2ad984),
        emissive: new Color(0x0d7a46),
        emissiveIntensity: 0.55,
        roughness: 0.28,
        metalness: 0.3,
      }),
    ),
    rotorDisc: regMat(
      new MeshBasicMaterial({
        color: new Color(0xd6f4ff),
        transparent: true,
        opacity: 0.3,
        depthWrite: false,
        side: DoubleSide,
      }),
    ),
  };

  // Keyed map + per-role free pools for sub-agent helper drones (up to 12)
  const activeDrones = new Map<number, DroneRig>();
  const freeDronesByRole: Record<DroneRole, DroneRig[]> = {
    scout: [],
    builder: [],
    qa: [],
    courier: [],
  };
  const allDroneRigs: DroneRig[] = [];
  const seenDroneIds = new Set<number>();

  // Fixed pool of 5 rail carts
  const cartPool: CartRig[] = [];
  for (let i = 0; i < MAX_CARTS; i += 1) {
    const rig = createCartRig(geos, materials, ownedMaterials);
    setMeshGroupVisible(rig.allMeshes, false);
    cartPool.push(rig);
  }

  // Lazy pool of up to 4 ascending release cargo drones
  const releasePool: ReleaseRig[] = [];

  const attachRig = (rig: { group: Group; attached: boolean; allMeshes: Mesh[] }): void => {
    if (!rig.attached) {
      parentGroup.add(rig.group);
      rig.attached = true;
      setMeshGroupVisible(rig.allMeshes, true);
    }
  };

  const detachRig = (rig: { group: Group; attached: boolean; allMeshes: Mesh[] }): void => {
    if (rig.attached) {
      parentGroup.remove(rig.group);
      rig.attached = false;
      setMeshGroupVisible(rig.allMeshes, false);
    }
  };

  const update = (time: number, sim: CampusSimState, still: boolean): void => {
    // 1. Sub-agent helper drone swarm (up to 12 pooled)
    seenDroneIds.clear();
    let activeDroneCount = 0;
    for (let i = 0; i < sim.drones.length && activeDroneCount < MAX_DRONES; i += 1) {
      const drone = sim.drones[i];
      if (!drone.active) continue;
      seenDroneIds.add(drone.id);
      activeDroneCount += 1;
    }

    for (const [id, rig] of activeDrones) {
      if (!seenDroneIds.has(id)) {
        detachRig(rig);
        activeDrones.delete(id);
        freeDronesByRole[rig.role].push(rig);
      }
    }

    let renderedDrones = 0;
    for (let i = 0; i < sim.drones.length && renderedDrones < MAX_DRONES; i += 1) {
      const drone = sim.drones[i];
      if (!drone.active) continue;
      renderedDrones += 1;

      let rig = activeDrones.get(drone.id);
      if (rig && rig.role !== drone.role) {
        detachRig(rig);
        freeDronesByRole[rig.role].push(rig);
        activeDrones.delete(drone.id);
        rig = undefined;
      }
      if (!rig) {
        rig = freeDronesByRole[drone.role].pop();
        if (!rig) {
          rig = createDroneRig(drone.role, geos, materials, sharedMats);
          allDroneRigs.push(rig);
        }
        activeDrones.set(drone.id, rig);
        attachRig(rig);
      }

      updateDroneRig(rig, drone, time, still);
    }

    // 2. Automated rail carts (5 pooled)
    for (let i = 0; i < MAX_CARTS; i += 1) {
      const rig = cartPool[i];
      const cart = sim.carts[i];
      if (!cart || !cart.active) {
        detachRig(rig);
        continue;
      }
      attachRig(rig);
      updateCartRig(rig, cart, time, still);
    }

    // 3. Ascending release cargo drones
    const releaseLimit = Math.min(sim.releases.length, MAX_RELEASES);
    while (releasePool.length < releaseLimit) {
      const rig = createReleaseRig(geos, materials, sharedMats, ownedMaterials);
      setMeshGroupVisible(rig.allMeshes, false);
      releasePool.push(rig);
    }
    for (let i = 0; i < releasePool.length; i += 1) {
      const rig = releasePool[i];
      if (i >= releaseLimit || sim.releases[i].progress >= 1.0) {
        detachRig(rig);
        continue;
      }
      attachRig(rig);
      updateReleaseRig(rig, sim.releases[i], i, time, still);
    }
  };

  const dispose = (): void => {
    for (const rig of allDroneRigs) detachRig(rig);
    activeDrones.clear();
    freeDronesByRole.scout.length = 0;
    freeDronesByRole.builder.length = 0;
    freeDronesByRole.qa.length = 0;
    freeDronesByRole.courier.length = 0;
    allDroneRigs.length = 0;

    for (const rig of cartPool) detachRig(rig);
    cartPool.length = 0;

    for (const rig of releasePool) detachRig(rig);
    releasePool.length = 0;

    for (const geo of geos.all) geo.dispose();
    for (const mat of ownedMaterials) mat.dispose();
    ownedMaterials.length = 0;
  };

  return {
    update,
    dispose,
  };
}
