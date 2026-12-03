import {
  BoxGeometry,
  type BufferGeometry,
  CapsuleGeometry,
  Color,
  CylinderGeometry,
  DoubleSide,
  Group,
  type Material,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  RingGeometry,
  SphereGeometry,
  TorusGeometry,
} from "three";

import {
  type AgentExpression,
  type CampusSimState,
  type SimAgent,
} from "./contracts";
import { createCampusFleet } from "./drones";
import { type CampusMaterials } from "./materials";

/**
 * Expressive population layer for the Dodaios Agent Factory 2.0 Campus.
 *
 * Renders:
 * 1. Articulated stylized coding-agent robots (~2.4m tall) with expressive
 *    visor eyes, floating `?`/alert status halos, carried holographic
 *    workpiece cubes that stack 1..5 core plates with revisions, and ground
 *    selection/follow rings.
 * 2. Auxiliary fleet delegated to `./drones`: specialist sub-agent helper
 *    drones (`scout`, `builder`, `qa`, `courier`), automated brass-and-glass
 *    rail carts, and ascending heavy release cargo drones.
 *
 * Every transparent halo, rotor disc, scan cone, and click proxy disables
 * depth writes (`depthWrite: false`) to prevent Z-fighting.
 */

export interface CampusActors {
  group: Group;
  interactiveMeshes: Mesh[];
  update: (
    time: number,
    sim: CampusSimState,
    still: boolean,
    selectedSessionId: string | null,
  ) => void;
  dispose: () => void;
}

const MAX_AGENTS = 12;
const WORKPIECE_PLATE_COUNT = 5;

function setMeshGroupVisible(meshes: readonly Mesh[], visible: boolean): void {
  for (let i = 0; i < meshes.length; i += 1) {
    meshes[i].visible = visible;
  }
}

function normalizeHue(hueDeg: number): number {
  return (((hueDeg % 360) + 360) % 360) / 360;
}

interface AgentGeometries {
  clickProxy: CylinderGeometry;
  ringOuter: RingGeometry;
  ringInner: RingGeometry;
  pelvis: CylinderGeometry;
  pelvisTrim: TorusGeometry;
  legStrut: CapsuleGeometry;
  kneeOrb: SphereGeometry;
  footBoot: BoxGeometry;
  torsoShell: CapsuleGeometry;
  dorsalPack: BoxGeometry;
  sashBand: TorusGeometry;
  coreBezel: TorusGeometry;
  coreOrb: SphereGeometry;
  shoulderOrb: SphereGeometry;
  upperArm: CylinderGeometry;
  forearm: CylinderGeometry;
  handOrb: SphereGeometry;
  neckPost: CylinderGeometry;
  headDome: SphereGeometry;
  earPod: CylinderGeometry;
  antennaMast: CylinderGeometry;
  antennaOrb: SphereGeometry;
  visorScreen: SphereGeometry;
  eyeFocus: CapsuleGeometry;
  eyeHappy: TorusGeometry;
  eyeDot: SphereGeometry;
  eyeAlertBar: BoxGeometry;
  questionRing: TorusGeometry;
  questionHook: TorusGeometry;
  questionStem: CylinderGeometry;
  questionDot: SphereGeometry;
  alertRing: TorusGeometry;
  workpieceShell: BoxGeometry;
  workpiecePlate: BoxGeometry;
  workpieceEmitter: RingGeometry;
  all: BufferGeometry[];
}

function createAgentGeometries(): AgentGeometries {
  const all: BufferGeometry[] = [];
  const reg = <T extends BufferGeometry>(g: T): T => {
    all.push(g);
    return g;
  };

  return {
    // Agent robot (~2.4m tall)
    clickProxy: reg(new CylinderGeometry(0.84, 0.84, 2.66, 10)),
    ringOuter: reg(new RingGeometry(0.74, 0.94, 24)),
    ringInner: reg(new RingGeometry(0.54, 0.64, 24)),
    pelvis: reg(new CylinderGeometry(0.37, 0.31, 0.18, 12)),
    pelvisTrim: reg(new TorusGeometry(0.36, 0.044, 6, 16)),
    legStrut: reg(new CapsuleGeometry(0.095, 0.42, 4, 8)),
    kneeOrb: reg(new SphereGeometry(0.105, 8, 6)),
    footBoot: reg(new BoxGeometry(0.24, 0.14, 0.36)),
    torsoShell: reg(new CapsuleGeometry(0.41, 0.34, 5, 12)),
    dorsalPack: reg(new BoxGeometry(0.46, 0.44, 0.22)),
    sashBand: reg(new TorusGeometry(0.428, 0.052, 6, 16)),
    coreBezel: reg(new TorusGeometry(0.14, 0.028, 6, 12)),
    coreOrb: reg(new SphereGeometry(0.115, 10, 8)),
    shoulderOrb: reg(new SphereGeometry(0.14, 8, 6)),
    upperArm: reg(new CylinderGeometry(0.09, 0.08, 0.32, 8)),
    forearm: reg(new CylinderGeometry(0.09, 0.072, 0.34, 8)),
    handOrb: reg(new SphereGeometry(0.085, 8, 6)),
    neckPost: reg(new CylinderGeometry(0.105, 0.125, 0.14, 8)),
    headDome: reg(new SphereGeometry(0.39, 14, 10)),
    earPod: reg(new CylinderGeometry(0.115, 0.115, 0.075, 10)),
    antennaMast: reg(new CylinderGeometry(0.018, 0.026, 0.16, 6)),
    antennaOrb: reg(new SphereGeometry(0.048, 8, 6)),
    // Centered on +Z (phi = PI/2) for a clean curved face visor
    visorScreen: reg(
      new SphereGeometry(
        0.415,
        14,
        10,
        Math.PI * 0.5 - 0.72,
        1.44,
        Math.PI * 0.32,
        Math.PI * 0.36,
      ),
    ),
    eyeFocus: reg(new CapsuleGeometry(0.038, 0.056, 4, 6)),
    eyeHappy: reg(new TorusGeometry(0.068, 0.022, 5, 10, Math.PI)),
    eyeDot: reg(new SphereGeometry(0.048, 8, 6)),
    eyeAlertBar: reg(new BoxGeometry(0.13, 0.034, 0.024)),
    questionRing: reg(new TorusGeometry(0.28, 0.026, 6, 16)),
    questionHook: reg(new TorusGeometry(0.105, 0.032, 6, 12, Math.PI * 1.4)),
    questionStem: reg(new CylinderGeometry(0.03, 0.03, 0.095, 6)),
    questionDot: reg(new SphereGeometry(0.038, 8, 6)),
    alertRing: reg(new TorusGeometry(0.32, 0.032, 6, 16)),
    workpieceShell: reg(new BoxGeometry(0.46, 0.46, 0.46)),
    workpiecePlate: reg(new BoxGeometry(0.32, 0.046, 0.32)),
    workpieceEmitter: reg(new RingGeometry(0.13, 0.2, 12)),
    all,
  };
}

interface AgentSharedMaterials {
  visor: MeshStandardMaterial;
  eyeIdle: MeshBasicMaterial;
  ringIdle: MeshBasicMaterial;
  clickProxy: MeshBasicMaterial;
}

interface AgentRig {
  group: Group;
  attached: boolean;
  sessionId: string;
  lastHue: number;
  lastExpression: AgentExpression | null;
  accentMat: MeshStandardMaterial;
  clickProxy: Mesh;
  torsoMesh: Mesh;
  headMesh: Mesh;
  ringOuter: Mesh;
  ringInner: Mesh;
  bodyGroup: Group;
  headGroup: Group;
  leftLeg: Group;
  rightLeg: Group;
  leftArm: Group;
  rightArm: Group;
  leftForearm: Group;
  rightForearm: Group;
  chestCore: Mesh;
  focusMeshes: Mesh[];
  happyMeshes: Mesh[];
  questionMeshes: Mesh[];
  questionHaloGroup: Group;
  alertMeshes: Mesh[];
  alertHaloRing: Mesh;
  idleMeshes: Mesh[];
  workpieceGroup: Group;
  workpieceShell: Mesh;
  workpieceEmitter: Mesh;
  workpiecePlates: Mesh[];
  allMeshes: Mesh[];
}

function createAgentRig(
  geos: AgentGeometries,
  campusMats: CampusMaterials,
  sharedMats: AgentSharedMaterials,
  ownedMaterials: Material[],
): AgentRig {
  const group = new Group();
  group.name = "campus-agent-robot";

  const accentMat = new MeshStandardMaterial({
    color: new Color(0x42e4ff),
    emissive: new Color(0x1db8d8),
    emissiveIntensity: 0.9,
    roughness: 0.28,
    metalness: 0.22,
  });
  ownedMaterials.push(accentMat);

  const allMeshes: Mesh[] = [];
  const track = (mesh: Mesh, castShadow = false, receiveShadow = false): Mesh => {
    mesh.castShadow = castShadow;
    mesh.receiveShadow = receiveShadow;
    allMeshes.push(mesh);
    return mesh;
  };

  // Enclosing invisible click-proxy cylinder for reliable raycasting
  const clickProxy = track(new Mesh(geos.clickProxy, sharedMats.clickProxy));
  clickProxy.name = "agent-click-proxy";
  clickProxy.position.set(0, 1.33, 0);
  group.add(clickProxy);

  // Ground selection / follow rings (y = 0.08 and y = 0.095 -> 15mm separation)
  const ringOuter = track(new Mesh(geos.ringOuter, sharedMats.ringIdle));
  ringOuter.name = "agent-selection-ring";
  ringOuter.rotation.x = -Math.PI * 0.5;
  ringOuter.position.y = 0.08;
  group.add(ringOuter);

  const ringInner = track(new Mesh(geos.ringInner, campusMats.holoCyan));
  ringInner.name = "agent-selection-ring-inner";
  ringInner.rotation.x = -Math.PI * 0.5;
  ringInner.position.y = 0.095;
  ringInner.visible = false;
  group.add(ringInner);

  // Body hierarchy (bobs subtly on walk/breath)
  const bodyGroup = new Group();
  group.add(bodyGroup);

  // Pelvis / hovering brass-trimmed base chassis
  const pelvis = track(new Mesh(geos.pelvis, campusMats.gunmetal), true, true);
  pelvis.position.set(0, 0.78, 0);
  bodyGroup.add(pelvis);

  const pelvisTrim = track(new Mesh(geos.pelvisTrim, campusMats.brass), true, false);
  pelvisTrim.rotation.x = Math.PI * 0.5;
  pelvisTrim.position.set(0, 0.77, 0);
  bodyGroup.add(pelvisTrim);

  const pelvisHoverGlow = track(new Mesh(geos.workpieceEmitter, campusMats.holoCyan));
  pelvisHoverGlow.rotation.x = -Math.PI * 0.5;
  pelvisHoverGlow.position.set(0, 0.67, 0);
  bodyGroup.add(pelvisHoverGlow);

  // Articulated legs
  const buildLeg = (side: -1 | 1): Group => {
    const legPivot = new Group();
    legPivot.position.set(side * 0.23, 0.74, 0);

    const strut = track(new Mesh(geos.legStrut, campusMats.ceramic), true, true);
    strut.position.set(0, -0.34, 0);
    legPivot.add(strut);

    const knee = track(new Mesh(geos.kneeOrb, campusMats.brass), true, false);
    knee.position.set(0, -0.34, 0.04);
    legPivot.add(knee);

    const boot = track(new Mesh(geos.footBoot, campusMats.gunmetal), true, true);
    boot.position.set(0, -0.67, 0.05);
    legPivot.add(boot);

    bodyGroup.add(legPivot);
    return legPivot;
  };
  const leftLeg = buildLeg(-1);
  const rightLeg = buildLeg(1);

  // Rounded satin ceramic torso
  const torsoMesh = track(new Mesh(geos.torsoShell, campusMats.ceramic), true, true);
  torsoMesh.name = "agent-torso";
  torsoMesh.position.set(0, 1.28, 0);
  torsoMesh.scale.set(1.06, 1.0, 0.88);
  bodyGroup.add(torsoMesh);

  const dorsalPack = track(new Mesh(geos.dorsalPack, campusMats.ceramicAccent), true, true);
  dorsalPack.position.set(0, 1.29, -0.36);
  bodyGroup.add(dorsalPack);

  // Glowing diagonal accent sash hugging the torso cleanly (zero Z-fighting)
  const sash = track(new Mesh(geos.sashBand, accentMat));
  sash.position.set(0, 1.28, 0);
  sash.scale.set(1.07, 1.0, 0.9);
  sash.rotation.set(Math.PI * 0.5, 0.52, 0);
  bodyGroup.add(sash);

  // Chest core bezel + luminous core orb
  const coreBezel = track(new Mesh(geos.coreBezel, campusMats.brass));
  coreBezel.position.set(0, 1.3, 0.37);
  bodyGroup.add(coreBezel);

  const chestCore = track(new Mesh(geos.coreOrb, accentMat));
  chestCore.position.set(0, 1.3, 0.37);
  bodyGroup.add(chestCore);

  // Articulated brass shoulders + forearms
  const buildArm = (side: -1 | 1): { arm: Group; forearm: Group } => {
    const armPivot = new Group();
    armPivot.position.set(side * 0.53, 1.48, 0);

    const shoulder = track(new Mesh(geos.shoulderOrb, campusMats.brass), true, false);
    armPivot.add(shoulder);

    const upper = track(new Mesh(geos.upperArm, campusMats.ceramic), true, true);
    upper.position.set(0, -0.2, 0);
    armPivot.add(upper);

    const forearmPivot = new Group();
    forearmPivot.position.set(0, -0.38, 0);
    armPivot.add(forearmPivot);

    const elbow = track(new Mesh(geos.kneeOrb, campusMats.brass));
    elbow.scale.setScalar(0.84);
    forearmPivot.add(elbow);

    const lower = track(new Mesh(geos.forearm, campusMats.ceramicAccent), true, true);
    lower.position.set(0, -0.19, 0);
    forearmPivot.add(lower);

    const hand = track(new Mesh(geos.handOrb, campusMats.gunmetal), true, false);
    hand.position.set(0, -0.38, 0);
    forearmPivot.add(hand);

    bodyGroup.add(armPivot);
    return { arm: armPivot, forearm: forearmPivot };
  };
  const leftArmRig = buildArm(-1);
  const rightArmRig = buildArm(1);

  // Rounded expressive head + curved dark visor
  const headGroup = new Group();
  headGroup.position.set(0, 1.7, 0);
  bodyGroup.add(headGroup);

  const neck = track(new Mesh(geos.neckPost, campusMats.gunmetal));
  neck.position.set(0, 0.06, 0);
  headGroup.add(neck);

  const headMesh = track(new Mesh(geos.headDome, campusMats.ceramic), true, true);
  headMesh.name = "agent-head";
  headMesh.position.set(0, 0.36, 0);
  headMesh.scale.set(1.12, 0.92, 1.02);
  headGroup.add(headMesh);

  for (const side of [-1, 1] as const) {
    const ear = track(new Mesh(geos.earPod, campusMats.brass));
    ear.rotation.z = Math.PI * 0.5;
    ear.position.set(side * 0.45, 0.35, 0);
    headGroup.add(ear);
  }

  const antennaMast = track(new Mesh(geos.antennaMast, campusMats.brass));
  antennaMast.position.set(0, 0.77, -0.04);
  headGroup.add(antennaMast);

  const antennaOrb = track(new Mesh(geos.antennaOrb, accentMat));
  antennaOrb.position.set(0, 0.87, -0.04);
  headGroup.add(antennaOrb);

  const visor = track(new Mesh(geos.visorScreen, sharedMats.visor));
  visor.position.set(0, 0.36, 0);
  visor.scale.set(1.12, 0.92, 1.02);
  headGroup.add(visor);

  // Expression eye sets (only active expression meshes are visible)
  const focusMeshes: Mesh[] = [];
  for (const side of [-1, 1] as const) {
    const eye = track(new Mesh(geos.eyeFocus, campusMats.lampCyan));
    eye.position.set(side * 0.155, 0.37, 0.428);
    eye.rotation.set(0, side * 0.3, -side * 0.1);
    eye.visible = false;
    headGroup.add(eye);
    focusMeshes.push(eye);
  }

  const happyMeshes: Mesh[] = [];
  for (const side of [-1, 1] as const) {
    const eye = track(new Mesh(geos.eyeHappy, campusMats.lampEmerald));
    eye.position.set(side * 0.155, 0.34, 0.428);
    eye.rotation.set(0, side * 0.3, 0);
    eye.visible = false;
    headGroup.add(eye);
    happyMeshes.push(eye);
  }

  const questionMeshes: Mesh[] = [];
  const qEyeLeft = track(new Mesh(geos.eyeDot, campusMats.lampWarm));
  qEyeLeft.position.set(-0.155, 0.36, 0.428);
  qEyeLeft.scale.set(0.92, 0.92, 0.5);
  qEyeLeft.visible = false;
  headGroup.add(qEyeLeft);
  questionMeshes.push(qEyeLeft);

  const qEyeRight = track(new Mesh(geos.eyeDot, campusMats.lampWarm));
  qEyeRight.position.set(0.155, 0.395, 0.428);
  qEyeRight.scale.set(1.18, 1.18, 0.5);
  qEyeRight.visible = false;
  headGroup.add(qEyeRight);
  questionMeshes.push(qEyeRight);

  // Floating warm amber `?` halo above head for `question` state
  const questionHaloGroup = new Group();
  questionHaloGroup.position.set(0, 1.08, 0);
  headGroup.add(questionHaloGroup);

  const qRing = track(new Mesh(geos.questionRing, campusMats.holoAmber));
  qRing.rotation.x = Math.PI * 0.5;
  qRing.visible = false;
  questionHaloGroup.add(qRing);
  questionMeshes.push(qRing);

  const qHook = track(new Mesh(geos.questionHook, campusMats.lampWarm));
  qHook.position.set(0, 0.24, 0);
  qHook.rotation.z = -Math.PI * 0.42;
  qHook.visible = false;
  questionHaloGroup.add(qHook);
  questionMeshes.push(qHook);

  const qStem = track(new Mesh(geos.questionStem, campusMats.lampWarm));
  qStem.position.set(0, 0.095, 0);
  qStem.visible = false;
  questionHaloGroup.add(qStem);
  questionMeshes.push(qStem);

  const qDot = track(new Mesh(geos.questionDot, campusMats.lampWarm));
  qDot.position.set(0, -0.02, 0);
  qDot.visible = false;
  questionHaloGroup.add(qDot);
  questionMeshes.push(qDot);

  // Alert crimson X eyes + warning halo ring
  const alertMeshes: Mesh[] = [];
  for (const side of [-1, 1] as const) {
    for (const tilt of [-Math.PI * 0.25, Math.PI * 0.25] as const) {
      const bar = track(new Mesh(geos.eyeAlertBar, campusMats.lampCrimson));
      bar.position.set(side * 0.155, 0.37, 0.428);
      bar.rotation.set(0, side * 0.3, tilt);
      bar.visible = false;
      headGroup.add(bar);
      alertMeshes.push(bar);
    }
  }
  const alertHaloRing = track(new Mesh(geos.alertRing, campusMats.holoCrimson));
  alertHaloRing.rotation.x = Math.PI * 0.5;
  alertHaloRing.position.set(0, 0.96, 0);
  alertHaloRing.visible = false;
  headGroup.add(alertHaloRing);
  alertMeshes.push(alertHaloRing);

  // Idle calm soft teal eyes
  const idleMeshes: Mesh[] = [];
  for (const side of [-1, 1] as const) {
    const eye = track(new Mesh(geos.eyeDot, sharedMats.eyeIdle));
    eye.position.set(side * 0.155, 0.36, 0.428);
    eye.rotation.set(0, side * 0.3, 0);
    eye.scale.set(1.16, 0.72, 0.45);
    eye.visible = false;
    headGroup.add(eye);
    idleMeshes.push(eye);
  }

  // Carried holographic workpiece cube (1..5 stacked glowing inner core plates)
  const workpieceGroup = new Group();
  workpieceGroup.position.set(0.62, 1.34, 0.56);
  bodyGroup.add(workpieceGroup);

  const workpieceShell = track(new Mesh(geos.workpieceShell, campusMats.glass));
  workpieceShell.visible = false;
  workpieceGroup.add(workpieceShell);

  const workpieceEmitter = track(new Mesh(geos.workpieceEmitter, campusMats.holoCyan));
  workpieceEmitter.rotation.x = -Math.PI * 0.5;
  workpieceEmitter.position.y = -0.3;
  workpieceEmitter.visible = false;
  workpieceGroup.add(workpieceEmitter);

  const workpiecePlates: Mesh[] = [];
  for (let i = 0; i < WORKPIECE_PLATE_COUNT; i += 1) {
    const plate = track(new Mesh(geos.workpiecePlate, accentMat));
    // 0.046m plate thickness + 0.022m clear gap = 0.068m spacing (zero Z-fighting)
    plate.position.y = -0.136 + i * 0.068;
    plate.visible = false;
    workpieceGroup.add(plate);
    workpiecePlates.push(plate);
  }

  return {
    group,
    attached: false,
    sessionId: "",
    lastHue: Number.NaN,
    lastExpression: null,
    accentMat,
    clickProxy,
    torsoMesh,
    headMesh,
    ringOuter,
    ringInner,
    bodyGroup,
    headGroup,
    leftLeg,
    rightLeg,
    leftArm: leftArmRig.arm,
    rightArm: rightArmRig.arm,
    leftForearm: leftArmRig.forearm,
    rightForearm: rightArmRig.forearm,
    chestCore,
    focusMeshes,
    happyMeshes,
    questionMeshes,
    questionHaloGroup,
    alertMeshes,
    alertHaloRing,
    idleMeshes,
    workpieceGroup,
    workpieceShell,
    workpieceEmitter,
    workpiecePlates,
    allMeshes,
  };
}

function applyAgentExpression(rig: AgentRig, expr: AgentExpression): void {
  if (rig.lastExpression === expr) return;
  rig.lastExpression = expr;
  setMeshGroupVisible(rig.focusMeshes, expr === "focus");
  setMeshGroupVisible(rig.happyMeshes, expr === "happy");
  setMeshGroupVisible(rig.questionMeshes, expr === "question");
  setMeshGroupVisible(rig.alertMeshes, expr === "alert");
  setMeshGroupVisible(rig.idleMeshes, expr === "idle");
}

function updateAgentRig(
  rig: AgentRig,
  agent: SimAgent,
  time: number,
  still: boolean,
  isSelected: boolean,
): void {
  rig.group.position.set(agent.pos.x, agent.pos.y, agent.pos.z);
  rig.group.rotation.y = agent.yaw;

  // Bind sessionId for raycast hit resolution
  if (rig.sessionId !== agent.sessionId) {
    rig.sessionId = agent.sessionId;
    rig.clickProxy.userData.sessionId = agent.sessionId;
    rig.torsoMesh.userData.sessionId = agent.sessionId;
    rig.headMesh.userData.sessionId = agent.sessionId;
  }

  // Update per-agent HSL accent color when hue changes
  if (rig.lastHue !== agent.hue) {
    rig.lastHue = agent.hue;
    const h = normalizeHue(agent.hue);
    rig.accentMat.color.setHSL(h, 0.85, 0.56);
    rig.accentMat.emissive.setHSL(h, 0.9, 0.42);
  }

  const phaseOffset = (agent.slotIndex + 1) * 1.37;
  const hovered = Boolean(rig.clickProxy.userData.hovered);
  const highlighted = isSelected || hovered;

  // Selection / follow ring animation
  rig.ringInner.visible = highlighted;
  if (highlighted) {
    const pulse = still ? 1.0 : 1.0 + Math.sin(time * 5.2) * 0.055;
    rig.ringOuter.scale.setScalar(pulse);
    rig.ringInner.rotation.z = still ? 0 : time * 1.4;
  } else {
    rig.ringOuter.scale.setScalar(1.0);
  }

  // Expression eyes & status halos
  applyAgentExpression(rig, agent.expression);

  // Subtle natural eye blink for focus/idle and rhythmic pulses for question/alert
  const blinkPhase = (time * 0.85 + phaseOffset) % 4.3;
  const blinkScaleY = !still && blinkPhase > 4.18 ? 0.16 : 1.0;
  if (agent.expression === "focus") {
    for (let i = 0; i < rig.focusMeshes.length; i += 1) {
      rig.focusMeshes[i].scale.y = blinkScaleY;
    }
  } else if (agent.expression === "idle") {
    for (let i = 0; i < rig.idleMeshes.length; i += 1) {
      rig.idleMeshes[i].scale.y = 0.72 * blinkScaleY;
    }
  } else if (agent.expression === "question") {
    rig.questionHaloGroup.position.y =
      1.08 + (still ? 0 : Math.sin(time * 3.8 + phaseOffset) * 0.07);
    rig.questionHaloGroup.rotation.y = still ? 0.25 : time * 1.6 + phaseOffset;
    const qPulse = still ? 1.0 : 1.0 + Math.sin(time * 6.0) * 0.09;
    rig.questionHaloGroup.scale.setScalar(qPulse);
  } else if (agent.expression === "alert") {
    const flashOn = still || Math.sin(time * 11.0 + phaseOffset) > -0.35;
    rig.alertHaloRing.visible = flashOn;
    const aPulse = still ? 1.0 : 1.0 + Math.sin(time * 11.0 + phaseOffset) * 0.16;
    rig.alertHaloRing.scale.setScalar(aPulse);
    rig.alertHaloRing.position.y = 0.96 + (still ? 0 : Math.sin(time * 8.0) * 0.04);
  }

  // Locomotion & expressive body animation
  if (agent.moving) {
    const stride = Math.sin(agent.walkPhase);
    rig.leftLeg.rotation.x = stride * 0.52;
    rig.rightLeg.rotation.x = -stride * 0.52;
    rig.leftArm.rotation.set(-stride * 0.52, 0, 0.08);
    rig.rightArm.rotation.set(stride * 0.52, 0, -0.08);
    rig.leftForearm.rotation.x = -0.34;
    rig.rightForearm.rotation.x = -0.34;
    rig.bodyGroup.position.y = still ? 0.03 : Math.abs(stride) * 0.065;
    rig.bodyGroup.rotation.x = 0.075;
    rig.headGroup.rotation.set(-0.04, still ? 0 : Math.sin(agent.walkPhase * 0.5) * 0.09, 0);
  } else {
    rig.leftLeg.rotation.x = 0;
    rig.rightLeg.rotation.x = 0;
    const breath = still ? 0 : Math.sin(time * 2.4 + phaseOffset) * 0.022;
    rig.bodyGroup.position.y = breath;
    rig.bodyGroup.rotation.x = 0;

    if (agent.state === "working") {
      // Rhythmic tapping / welding toward the carried workpiece
      const tapA = still ? 0 : Math.sin(time * 9.2 + phaseOffset);
      const tapB = still ? 0 : Math.cos(time * 9.2 + phaseOffset);
      rig.leftArm.rotation.set(-0.88 + tapA * 0.12, 0, 0.14);
      rig.rightArm.rotation.set(-0.96 + tapB * 0.14, 0, -0.18);
      rig.leftForearm.rotation.x = -0.38 + tapA * 0.24;
      rig.rightForearm.rotation.x = -0.42 + tapB * 0.26;
      rig.headGroup.rotation.set(0.09, still ? 0.12 : 0.14 + Math.sin(time * 2.8 + phaseOffset) * 0.12, 0);
    } else if (agent.expression === "question") {
      rig.leftArm.rotation.set(-0.18, 0, 0.26);
      rig.rightArm.rotation.set(-1.32, 0, -0.22);
      rig.leftForearm.rotation.x = -0.45;
      rig.rightForearm.rotation.x = -0.82;
      rig.headGroup.rotation.set(
        -0.06,
        still ? 0.14 : Math.sin(time * 1.9 + phaseOffset) * 0.22,
        0.12,
      );
    } else if (agent.expression === "happy") {
      const cheer = still ? 0 : Math.sin(time * 5.6 + phaseOffset);
      rig.bodyGroup.position.y = still ? 0.04 : Math.abs(cheer) * 0.07;
      rig.leftArm.rotation.set(-0.45 + cheer * 0.22, 0, 0.42);
      rig.rightArm.rotation.set(-0.45 - cheer * 0.22, 0, -0.42);
      rig.leftForearm.rotation.x = -0.5;
      rig.rightForearm.rotation.x = -0.5;
      rig.headGroup.rotation.set(-0.08, 0, still ? 0 : cheer * 0.09);
    } else if (agent.expression === "alert") {
      const jitter = still ? 0 : Math.sin(time * 18.0 + phaseOffset) * 0.04;
      rig.leftArm.rotation.set(-0.55, 0, 0.34 + jitter);
      rig.rightArm.rotation.set(-0.55, 0, -0.34 - jitter);
      rig.leftForearm.rotation.x = -0.42;
      rig.rightForearm.rotation.x = -0.42;
      rig.headGroup.rotation.set(0, jitter * 2.2, 0);
    } else {
      const sway = still ? 0 : Math.sin(time * 1.6 + phaseOffset) * 0.06;
      rig.leftArm.rotation.set(sway, 0, 0.12);
      rig.rightArm.rotation.set(-sway, 0, -0.12);
      rig.leftForearm.rotation.x = -0.22;
      rig.rightForearm.rotation.x = -0.22;
      rig.headGroup.rotation.set(0, still ? 0 : Math.sin(time * 1.1 + phaseOffset) * 0.18, 0);
    }
  }

  // Chest core pulse
  const coreScale =
    agent.state === "working" && !still
      ? 1.0 + Math.sin(time * 7.0 + phaseOffset) * 0.1
      : 1.0;
  rig.chestCore.scale.setScalar(coreScale);

  // Carried holographic workpiece cube
  const showWorkpiece = agent.revisions > 0 || agent.hasArtifacts || agent.state === "working";
  rig.workpieceShell.visible = showWorkpiece;
  rig.workpieceEmitter.visible = showWorkpiece;

  if (showWorkpiece) {
    const plateCount = Math.max(
      1,
      Math.min(
        WORKPIECE_PLATE_COUNT,
        agent.revisions > 0 ? agent.revisions : agent.hasArtifacts ? 2 : 1,
      ),
    );
    for (let i = 0; i < WORKPIECE_PLATE_COUNT; i += 1) {
      const plate = rig.workpiecePlates[i];
      const activePlate = i < plateCount;
      plate.visible = activePlate;
      if (activePlate) {
        const isTopWorking = i === plateCount - 1 && agent.state === "working" && !still;
        const pScale = isTopWorking ? 1.0 + Math.sin(time * 8.0 + phaseOffset) * 0.09 : 1.0;
        plate.scale.set(pScale, 1.0, pScale);
      }
    }
    const cubeBob = still ? 0 : Math.sin(time * 3.1 + phaseOffset) * 0.065;
    rig.workpieceGroup.position.set(0.62, 1.34 + cubeBob, 0.56);
    rig.workpieceGroup.rotation.y = still ? 0.45 : time * 1.35 + phaseOffset;
    rig.workpieceShell.rotation.x = still ? 0.12 : Math.sin(time * 1.8 + phaseOffset) * 0.14;
  } else {
    for (let i = 0; i < WORKPIECE_PLATE_COUNT; i += 1) {
      rig.workpiecePlates[i].visible = false;
    }
  }
}

export function createCampusActors(materials: CampusMaterials): CampusActors {
  const group = new Group();
  group.name = "campus-actors-root";

  const interactiveMeshes: Mesh[] = [];
  const ownedMaterials: Material[] = [];
  const regMat = <T extends Material>(m: T): T => {
    ownedMaterials.push(m);
    return m;
  };

  const geos = createAgentGeometries();

  const sharedMats: AgentSharedMaterials = {
    visor: regMat(
      new MeshStandardMaterial({
        color: new Color(0x0c1724),
        roughness: 0.14,
        metalness: 0.52,
      }),
    ),
    eyeIdle: regMat(new MeshBasicMaterial({ color: new Color(0x63cfc8) })),
    ringIdle: regMat(
      new MeshBasicMaterial({
        color: new Color(0x62d9f2),
        transparent: true,
        opacity: 0.28,
        depthWrite: false,
        side: DoubleSide,
      }),
    ),
    clickProxy: regMat(
      new MeshBasicMaterial({
        color: new Color(0xffffff),
        transparent: true,
        opacity: 0,
        depthWrite: false,
      }),
    ),
  };

  const fleet = createCampusFleet(group, materials);

  // Keyed map + free pool for coding-agent robots (up to 12 simultaneous)
  const activeAgents = new Map<string, AgentRig>();
  const freeAgents: AgentRig[] = [];
  const allAgentRigs: AgentRig[] = [];
  const seenAgentIds = new Set<string>();

  const attachRig = (rig: { group: Group; attached: boolean; allMeshes: Mesh[] }): void => {
    if (!rig.attached) {
      group.add(rig.group);
      rig.attached = true;
      setMeshGroupVisible(rig.allMeshes, true);
    }
  };

  const detachRig = (rig: { group: Group; attached: boolean; allMeshes: Mesh[] }): void => {
    if (rig.attached) {
      group.remove(rig.group);
      rig.attached = false;
      setMeshGroupVisible(rig.allMeshes, false);
    }
  };

  const update = (
    time: number,
    sim: CampusSimState,
    still: boolean,
    selectedSessionId: string | null,
  ): void => {
    // 1. Coding-agent robots
    interactiveMeshes.length = 0;
    seenAgentIds.clear();

    const agentLimit = Math.min(sim.agents.length, MAX_AGENTS);
    for (let i = 0; i < agentLimit; i += 1) {
      seenAgentIds.add(sim.agents[i].sessionId);
    }

    // Reclaim rigs whose sessions left the active set
    for (const [sid, rig] of activeAgents) {
      if (!seenAgentIds.has(sid)) {
        rig.clickProxy.userData.hovered = false;
        rig.lastExpression = null;
        detachRig(rig);
        activeAgents.delete(sid);
        freeAgents.push(rig);
      }
    }

    // Update or allocate rigs for active agents
    for (let i = 0; i < agentLimit; i += 1) {
      const agent = sim.agents[i];
      let rig = activeAgents.get(agent.sessionId);
      if (!rig) {
        rig = freeAgents.pop();
        if (!rig) {
          rig = createAgentRig(geos, materials, sharedMats, ownedMaterials);
          allAgentRigs.push(rig);
        }
        activeAgents.set(agent.sessionId, rig);
        attachRig(rig);
        rig.lastExpression = null;
      }

      const hovered = Boolean(rig.clickProxy.userData.hovered);
      const isSelected = selectedSessionId !== null && agent.sessionId === selectedSessionId;
      rig.ringOuter.material = isSelected || hovered ? materials.holoCyan : sharedMats.ringIdle;

      updateAgentRig(rig, agent, time, still, isSelected);
      interactiveMeshes.push(rig.clickProxy);
    }

    // 2. Sub-agent helper drones, rail carts, and ascending release cargo drones
    fleet.update(time, sim, still);
  };

  const dispose = (): void => {
    interactiveMeshes.length = 0;

    for (const rig of allAgentRigs) detachRig(rig);
    activeAgents.clear();
    freeAgents.length = 0;
    allAgentRigs.length = 0;

    fleet.dispose();

    for (const geo of geos.all) geo.dispose();
    for (const mat of ownedMaterials) mat.dispose();
    ownedMaterials.length = 0;
  };

  return {
    group,
    interactiveMeshes,
    update,
    dispose,
  };
}
